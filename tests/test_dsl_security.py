from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from src.models import dsl
from src.models.authority import SecurityProfile, default_profile
from src.models.compiler import compile_program
from src.models.dsl import parse_cloud_programs, strict_json_loads
from src.models.errors import (
    AccessDeniedError,
    DuplicateKeyError,
    ProgramExecutionError,
    ProgramValidationError,
    SemanticVerificationError,
    SlotValidationError,
)
from src.models.executor import ProgramExecutor
from src.models.schema import RELATIONS
from src.models.semantic import SemanticIntent
from tests.fixtures import create_synthetic_db


def _all_programs() -> dict:
    p = Path("configs/models/packages/opaque_v1/response_00.fixture.json")
    return json.loads(p.read_text(encoding="utf-8"))["programs"]


def _revenue_program() -> dict:
    return {
        "name": "revenue_total",
        "slots": ["org", "period"],
        "steps": [
            {"id": "s", "op": "relation", "name": "sales"},
            {"id": "f", "op": "filter", "from": "s", "where": [
                {"field": "org_id", "op": "in_slot", "slot": "org"},
                {"field": "date", "op": "in_period", "slot": "period"},
            ]},
            {"id": "a", "op": "aggregate", "from": "f", "group_by": [],
             "aggs": [{"as": "revenue", "fn": "sum", "field": "amount"}]},
            {"id": "m", "op": "map", "from": "a",
             "assign": {"revenue": {"coalesce": [{"ref": "revenue"}, {"const": 0}]}}},
        ],
        "output": {"shape": "scalar", "from": "m", "field": "revenue",
                   "template": "Выручка: {revenue:money} руб."},
    }


def _intent_revenue(period: dict) -> SemanticIntent:
    return SemanticIntent(
        task="revenue",
        slots={"org": ["org-1"], "period": period},
        checks=[
            {"kind": "relation", "name": "sales"},
            {"kind": "filter", "relation": "sales", "field": "date",
             "op": "in_period", "slot": "period", "exclusive_sources": True},
            {"kind": "aggregate", "relation": "sales", "fn": "sum",
             "field": "amount", "alias": "revenue", "no_group": True},
            {"kind": "output_exact", "fields": ["revenue"]},
            {"kind": "output_shape", "shape": "scalar"},
        ],
    )


def test_duplicate_json_keys_rejected():
    with pytest.raises(DuplicateKeyError):
        parse_cloud_programs(b'{"programs":{"a":{},"a":{}}}')
    with pytest.raises(DuplicateKeyError):
        strict_json_loads('{"a":1,"b":{"x":2,"x":3}}')


def test_nan_deep_json_and_trailing_rejected():
    with pytest.raises(ProgramValidationError):
        strict_json_loads('{"programs": NaN}')
    deep = "{" + '"a":' * 30 + "1" + "}" * 30
    with pytest.raises(ProgramValidationError):
        strict_json_loads(deep)
    with pytest.raises(ProgramValidationError):
        parse_cloud_programs(b'{"programs":{}} trailing')


def test_invalid_program_structures_rejected():
    progs = _all_programs()
    base = progs["revenue_total"]
    # Unknown operator.
    bad = json.loads(json.dumps(base)); bad["steps"][0]["op"] = "sql"
    with pytest.raises(ProgramValidationError):
        parse_cloud_programs(json.dumps({"programs": {"bad": bad}}).encode())
    # Arbitrary SQL string / foreign field.
    bad = json.loads(json.dumps(base)); bad["steps"][1]["where"][0]["field"] = "1=1; DROP TABLE sales"
    with pytest.raises(ProgramValidationError):
        parse_cloud_programs(json.dumps({"programs": {"bad": bad}}).encode())
    # Extra slot.
    bad = json.loads(json.dumps(base)); bad["slots"].append("unknown_slot")
    with pytest.raises(ProgramValidationError):
        parse_cloud_programs(json.dumps({"programs": {"bad": bad}}).encode())
    # Literal digits invented in template.
    bad = json.loads(json.dumps(base)); bad["output"]["template"] = "Выручка 999 руб."
    with pytest.raises(ProgramValidationError):
        parse_cloud_programs(json.dumps({"programs": {"bad": bad}}).encode())
    # Markup injection.
    bad = json.loads(json.dumps(base)); bad["output"]["template"] = "<script>alert(1)</script> {revenue}"
    with pytest.raises(ProgramValidationError):
        parse_cloud_programs(json.dumps({"programs": {"bad": bad}}).encode())
    # Arbitrary numeric literal in filter.
    bad = json.loads(json.dumps(base)); bad["steps"][1]["where"][0] = {
        "field": "org_id", "op": "eq", "value": "secret-org"
    }
    with pytest.raises(ProgramValidationError):
        parse_cloud_programs(json.dumps({"programs": {"bad": bad}}).encode())
    # Too many steps.
    bad = json.loads(json.dumps(base))
    bad["steps"] = bad["steps"] * 20
    with pytest.raises(ProgramValidationError):
        parse_cloud_programs(json.dumps({"programs": {"bad": bad}}).encode())


def test_every_packaged_program_is_valid():
    progs = _all_programs()
    payload = json.dumps({"programs": progs}, ensure_ascii=False).encode()
    parsed = parse_cloud_programs(payload)
    assert set(parsed.programs) == set(progs)
    assert len(parsed.programs) >= 50


def test_validator_rejects_extra_or_missing_slot_bindings(tmp_path):
    prog = _revenue_program()
    period = {"start": "2026-10-01T00:00:00", "end": "2026-11-01T00:00:00"}
    with pytest.raises(SlotValidationError):
        compile_program(prog, {"org": ["org-1"]})
    with pytest.raises(SlotValidationError):
        compile_program(prog, {"org": ["org-1"], "period": period, "extra": 1})
    with pytest.raises(SlotValidationError):
        compile_program(prog, {"org": [], "period": period})
    with pytest.raises(SlotValidationError):
        compile_program(prog, {"org": ["org-1"], "period": {"start": "2026-11-01T00:00:00",
                                                            "end": "2026-10-01T00:00:00"}})


def test_authority_checked_before_any_database_access(tmp_path, monkeypatch):
    db = create_synthetic_db(tmp_path / "company.sqlite")
    prog = _revenue_program()
    period = {"start": "2026-10-01T00:00:00", "end": "2026-11-01T00:00:00"}
    bindings = {"org": ["org-1"], "period": period}
    intent = _intent_revenue(period)
    narrow = SecurityProfile(
        name="no_sales",
        allowed_relations=frozenset(RELATIONS) - {"sales"},
    )
    executor = ProgramExecutor(db, profile=narrow)
    import src.models.executor as ex_mod
    def must_not_open(*a, **k):
        raise AssertionError("database read happened before authority denial")
    monkeypatch.setattr(ex_mod, "open_readonly", must_not_open)
    with pytest.raises(AccessDeniedError):
        executor.execute(prog, bindings, question="Какая выручка у ООО Ромашка за октябрь 2026 года?",
                         intent=intent, program_name="revenue_total")


def test_field_level_authority_denied_before_read(tmp_path, monkeypatch):
    db = create_synthetic_db(tmp_path / "company.sqlite")
    prog = _revenue_program()
    period = {"start": "2026-10-01T00:00:00", "end": "2026-11-01T00:00:00"}
    bindings = {"org": ["org-1"], "period": period}
    intent = _intent_revenue(period)
    narrow = SecurityProfile(
        name="no_amount",
        allowed_relations=frozenset(RELATIONS),
        allowed_fields={"sales": frozenset(RELATIONS["sales"]) - {"amount"}},
    )
    executor = ProgramExecutor(db, profile=narrow)
    import src.models.executor as ex_mod
    monkeypatch.setattr(ex_mod, "open_readonly", lambda *a, **k: (_ for _ in ()).throw(AssertionError("read")))
    with pytest.raises(AccessDeniedError):
        executor.execute(prog, bindings, question="Какая выручка у ООО Ромашка за октябрь 2026 года?",
                         intent=intent, program_name="revenue_total")


def test_invalid_plan_does_not_read_database(tmp_path, monkeypatch):
    db = create_synthetic_db(tmp_path / "company.sqlite")
    prog = _revenue_program()
    prog["steps"][0]["name"] = "nonexistent_relation"
    import src.models.executor as ex_mod
    monkeypatch.setattr(ex_mod, "open_readonly", lambda *a, **k: (_ for _ in ()).throw(AssertionError("read")))
    executor = ProgramExecutor(db, profile=default_profile())
    with pytest.raises(ProgramValidationError):
        executor.execute(prog, {"org": ["org-1"], "period": {"start": "2026-10-01T00:00:00",
                                                             "end": "2026-11-01T00:00:00"}},
                         question="выручка за октябрь 2026",
                         intent=_intent_revenue({"start": "2026-10-01T00:00:00",
                                                 "end": "2026-11-01T00:00:00"}))


def test_semantic_verifier_rejects_negation_dropped_and_wrong_role(tmp_path):
    db = create_synthetic_db(tmp_path / "company.sqlite")
    progs = _all_programs()
    period = {"start": "2026-10-01T00:00:00", "end": "2026-11-01T00:00:00"}
    q = "Покажи первых пять покупателей с положительным долгом без оплат за ноябрь 2026 года и добавь телефон."
    bindings = {
        "org": ["org-1", "org-2"], "as_of": {"start": "2026-01-01T00:00:00",
                                             "end": "2026-12-01T00:00:00"},
        "payment_period": {"start": "2026-11-01T00:00:00", "end": "2026-12-01T00:00:00"},
        "limit": 5,
    }
    intent = SemanticIntent(
        task="debt_without_payments",
        checks=[
            {"kind": "relation", "name": "sales"},
            {"kind": "relation", "name": "payments"},
            {"kind": "anti_join", "right_relation": "payments"},
            {"kind": "output_exact", "fields": ["контрагент", "долг", "телефон"]},
        ],
    )
    executor = ProgramExecutor(db, profile=default_profile())
    # Type-correct but semantically wrong plan: payment_period filter moved
    # from the payments branch to the sales branch, so the negation is applied
    # to the wrong operation. The independent verifier must reject it.
    wrong = json.loads(json.dumps(progs["debt_without_payments_phone"]))
    for step in wrong["steps"]:
        if step["id"] == "fpp":
            step["where"] = [{"field": "org_id", "op": "in_slot", "slot": "org"}]
        elif step["id"] == "fs":
            step["where"].append({"field": "date", "op": "in_period", "slot": "payment_period"})
    with pytest.raises(SemanticVerificationError):
        executor.execute(wrong, bindings, question=q,
                         intent=intent, program_name="debt_without_payments_phone")
    # Correct branch passes on synthetic dataset.
    res = executor.execute(progs["debt_without_payments_phone"], bindings, question=q,
                           intent=intent, program_name="debt_without_payments_phone")
    assert res.data == [{"контрагент": "ООО Клиент", "долг": 200, "телефон": "9001112233"}]

    # Role-specific question rejects plan without the role filter.
    q_role = "У какого покупателя-физического лица самый крупный проведённый заказ и с кем там связаться?"
    intent_role = SemanticIntent(
        task="largest_order",
        checks=[{"kind": "relation", "name": "orders"},
                {"kind": "filter", "field": "party_type", "op": "eq",
                 "value": "Физическое лицо"}],
    )
    with pytest.raises(SemanticVerificationError):
        executor.execute(progs["largest_order_any_contact"],
                         {"period": {"start": "2026-01-01T00:00:00", "end": "2026-12-01T00:00:00"}},
                         question=q_role, intent=intent_role,
                         program_name="largest_order_any_contact")


def test_result_depends_on_cloud_program_not_local_solver(tmp_path):
    db = create_synthetic_db(tmp_path / "company.sqlite")
    period = {"start": "2026-10-01T00:00:00", "end": "2026-11-01T00:00:00"}
    bindings = {"org": ["org-1"], "period": period}
    intent = _intent_revenue(period)
    executor = ProgramExecutor(db, profile=default_profile())
    q = "Какая выручка у ООО Ромашка за октябрь 2026 года?"
    p1 = _revenue_program()
    r1 = executor.execute(p1, bindings, question=q, intent=intent, program_name="revenue_total")
    assert r1.data == 500
    # Swap the cloud-authored text template: same local data/query, different answer text.
    p2 = json.loads(json.dumps(p1))
    p2["output"]["template"] = "Итоговая выручка: {revenue:money} руб."
    r2 = executor.execute(p2, bindings, question=q, intent=intent, program_name="revenue_total")
    assert r2.data == 500
    assert r2.text != r1.text
    # A wrong semantic program is rejected rather than silently computing.
    p3 = json.loads(json.dumps(p1))
    p3["steps"][0]["name"] = "orders"
    with pytest.raises(SemanticVerificationError):
        executor.execute(p3, bindings, question=q, intent=intent, program_name="revenue_total")


def test_arithmetic_and_projection_shape(tmp_path):
    db = create_synthetic_db(tmp_path / "company.sqlite")
    executor = ProgramExecutor(db, profile=default_profile())
    progs = _all_programs()
    period = {"start": "2026-10-01T00:00:00", "end": "2026-11-01T00:00:00"}
    q = "Какая валовая прибыль у ООО Ромашка за октябрь 2026 года?"
    bindings = {"org": ["org-1"], "period": period}
    intent = SemanticIntent(task="gross_profit", checks=[])
    res = executor.execute(progs["gross_profit_total"], bindings, question=q,
                           intent=intent, program_name="gross_profit_total")
    # o-1 lines: 2*200 - 2*100 = 200; service 100 - 0 = 100 => total 300.
    assert res.data == 300
