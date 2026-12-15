"""Lower model-selected relational operators to the regular validated DSL."""

from __future__ import annotations

import json
import re

from src.models.dsl import parse_cloud_programs, strict_json_loads
from src.models.errors import ProgramValidationError


def lower(name, plan):
    if not isinstance(plan, dict) or set(plan) != {
        "source",
        "scope",
        "join",
        "reduce",
        "template",
    }:
        raise ProgramValidationError("Invalid compact plan")
    if not all(isinstance(v, str) for v in plan.values()):
        raise ProgramValidationError("Expected strings in compact plan")
    source, scope, join, op, template = (
        plan[k] for k in ("source", "scope", "join", "reduce", "template")
    )
    steps = [{"op": "relation", "name": source, "id": "src"}]
    slots, predicates = [], []

    def slot(field, key, operator="in_slot"):
        slots.append(key)
        predicates.append(dict(field=field, op=operator, slot=key))

    def literal(field, value, operator="eq"):
        predicates.append(dict(field=field, op=operator, value=value))

    def step(kind, **kwargs):
        steps.append(
            {"id": f"s{len(steps)}", "op": kind, "from": steps[-1]["id"], **kwargs}
        )

    if scope in ("organization_period", "employee_organization_period"):
        if scope.startswith("employee"):
            slot("employee_id", "employee")
        slot("org_id", "org")
        slot("period" if source == "payroll" else "date", "period", "in_period")
    elif scope == "single_order":
        slot("order_id", "order")
    elif scope == "product_warehouse_cutoff":
        slot("nomenclature_id", "product")
        slot("warehouse_id", "warehouse")
        slot("period", "as_of", "before_period_end")
    elif scope in (
        "customer_valid_period",
        "customer_active_valid_period",
        "legal_valid_period",
    ):
        literal("posted", 1)
        literal("deleted", 0)
        slot("date", "period", "in_period")
        if scope == "legal_valid_period":
            literal("party_type", "Юридическое лицо")
        else:
            slot("party_id", "party")
            if scope == "customer_active_valid_period":
                literal("status", "Отменён", "ne")
    elif scope == "incoming_delay_message_period":
        literal("event_type", "delivery_delay_complaint")
        literal("direction", "входящее")
        slot("event_date", "event_period", "in_period")
    else:
        raise ProgramValidationError("Unknown scope")
    step("filter", where=predicates)
    if join == "customer_contacts":
        left = steps[-1]["id"]
        steps.append(dict(op="relation", id="cp", name="counterparties"))
        steps.append(
            dict(
                op="join",
                id="joined",
                left=left,
                right="cp",
                how="left",
                on=[["party_id", "party_id"]],
                fields={
                    key: side + "." + key
                    for side, keys in (
                        ("left", ["party_name", "number", "amount"]),
                        ("right", ["contact_clean", "phone_norm"]),
                    )
                    for key in keys
                },
            )
        )
    elif join != "none":
        raise ProgramValidationError("Unknown join")

    def sort(key, limit):
        by = [dict(field=key, dir="asc")]
        if key == "amount":
            by = [dict(field="amount", dir="desc"), dict(field="number", dir="asc")]
        step("sort", by=by, limit=limit)

    sums = {
        "sum_profit": {"profit": "profit"},
        "revenue_by_organization": {"revenue": "amount"},
        "sum_amount": {"revenue": "amount"},
        "sum_movement": {"balance": "movement_qty"},
        "sum_payroll": {"accrued": "accrued", "payout": "payout"},
        "sum_payroll_tax": {"accrued": "accrued", "ndfl": "ndfl", "payout": "payout"},
    }
    if op in sums:
        fields = sums[op]
        step(
            "aggregate",
            group_by=["org_name"] if op == "revenue_by_organization" else [],
            aggs=[{"as": k, "fn": "sum", "field": v} for k, v in fields.items()],
        )
        step(
            "map", assign={k: {"coalesce": [{"ref": k}, {"const": 0}]} for k in fields}
        )
        if op == "revenue_by_organization":
            slots.append("limit")
            step(
                "sort",
                by=[
                    dict(field="revenue", dir="desc"),
                    dict(field="org_name", dir="asc"),
                ],
                limit={"slot": "limit"},
            )
            out = dict(
                shape="records",
                fields={"организация": "org_name", "выручка": "revenue"},
            )
        elif len(fields) == 1:
            out = dict(shape="scalar", field=next(iter(fields)))
        else:
            labels = {"accrued": "начислено", "ndfl": "ндфл", "payout": "на_руки"}
            out = dict(shape="object", fields={labels[k]: k for k in fields})
    elif op == "lookup":
        out = dict(
            shape="object",
            fields={"контрагент": "party_name", "заказ": "number", "сумма": "amount"},
        )
    elif op == "order_by_number":
        sort("number", 200)
        out = dict(shape="records", fields={"заказ": "number", "сумма": "amount"})
    elif op == "max_amount":
        sort("amount", 1)
        out = dict(
            shape="object",
            fields={
                "контрагент": "party_name",
                "заказ": "number",
                "контактное_лицо": "contact_clean",
                "телефон": "phone_norm",
            },
        )
    elif op == "distinct_pairs_by_number":
        step(
            "select",
            fields={"order_number": "order_number", "party_name": "party_name"},
        )
        step("distinct")
        slots.append("limit")
        sort("order_number", {"slot": "limit"})
        out = dict(
            shape="records",
            fields={"заказ": "order_number", "контрагент": "party_name"},
        )
    else:
        raise ProgramValidationError("Unknown reduction")
    out["from"] = steps[-1]["id"]
    out["row_template" if out["shape"] == "records" else "template"] = template
    required = set(out["fields"]) if "fields" in out else {out["field"]}
    if set(re.findall(r"\{([^}:]+)", template)) != required:
        raise ProgramValidationError("Incomplete answer template")
    return dict(name=name, slots=slots, steps=steps, output=out)


def decode_response(payload: bytes, *, compact=False, chat=False, extended=False):
    """Reject truncated messages, tool calls and ambiguous envelopes."""
    if not compact and not chat:
        return parse_cloud_programs(payload)
    obj = strict_json_loads(payload)
    if not isinstance(obj, dict):
        raise ProgramValidationError("Missing chat envelope")
    if compact and not chat:
        if obj.get("done") is not True or obj.get("done_reason") != "stop":
            raise ProgramValidationError("Incomplete model generation")
        msg = obj.get("message")
    else:
        choices = obj.get("choices")
        if (
            not isinstance(choices, list)
            or len(choices) != 1
            or not isinstance(choices[0], dict)
            or choices[0].get("finish_reason") != "stop"
        ):
            raise ProgramValidationError("Expected one completed choice")
        msg = choices[0].get("message")
    if (
        not isinstance(msg, dict)
        or msg.get("role") != "assistant"
        or msg.get("tool_calls")
        or msg.get("function_call")
        or not isinstance(msg.get("content"), str)
    ):
        raise ProgramValidationError("Invalid assistant message")
    data = msg["content"].encode()
    if compact:
        plans = strict_json_loads(data)
        if not isinstance(plans, dict) or not 1 <= len(plans) <= 80:
            raise ProgramValidationError("Invalid compact response")
        if extended:
            from src.models.extended import expand

            programs = expand(plans)
        else:
            programs = {k: lower(k, v) for k, v in plans.items()}
        data = json.dumps({"programs": programs}, ensure_ascii=False).encode()
    return parse_cloud_programs(data)
