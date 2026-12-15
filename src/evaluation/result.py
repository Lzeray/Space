"""Canonical answer shapes and strict comparison rules.

Evaluation accepts a raw expected value (from a frozen reference set) and an
actual answer produced by the prototype.  It deliberately rejects extra
fields, extra rows, duplicates and formatting substitutions.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

ORDER_RE = re.compile(r"^(?:СС|ИП)-?\d+$", re.IGNORECASE)


@dataclass(frozen=True)
class Comparison:
    ok: bool
    mode: str
    reason: str = ""
    diagnostics: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "mode": self.mode,
            "reason": self.reason,
            "diagnostics": self.diagnostics,
        }


def _json_key(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _canonical_records(items: list[Any]) -> list[str]:
    return sorted(_json_key(item) for item in items)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _scalar_equal(expected: Any, actual: Any) -> bool:
    if _is_number(expected) and _is_number(actual):
        # Accounting values are exact integers; percentages are compared at
        # the precision specified by the reference (2 decimal places max).
        if isinstance(expected, int) and isinstance(actual, int):
            return expected == actual
        return abs(float(expected) - float(actual)) < 1e-9
    return type(expected) is type(actual) and expected == actual


def compare_exact(expected: Any, actual: Any) -> Comparison:
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return Comparison(False, "exact", "actual is not an object")
        if set(expected) != set(actual):
            return Comparison(
                False, "exact", "object keys differ",
                {"missing": sorted(set(expected) - set(actual)),
                 "extra": sorted(set(actual) - set(expected))},
            )
        for key in expected:
            sub = compare_exact(expected[key], actual[key])
            if not sub.ok:
                return Comparison(False, "exact", f"field {key!r}: {sub.reason}")
        return Comparison(True, "exact")
    if isinstance(expected, list):
        if not isinstance(actual, list):
            return Comparison(False, "exact", "actual is not a list")
        if len(expected) != len(actual):
            return Comparison(False, "exact", "list length differs",
                              {"expected": len(expected), "actual": len(actual)})
        # Lists of objects are unordered collections; duplicates still matter.
        if all(isinstance(x, (dict, list)) for x in expected + actual):
            if _canonical_records(expected) != _canonical_records(actual):
                return Comparison(False, "exact", "list elements differ")
            return Comparison(True, "exact")
        for i, (e, a) in enumerate(zip(expected, actual)):
            sub = compare_exact(e, a)
            if not sub.ok:
                return Comparison(False, "exact", f"item {i}: {sub.reason}")
        return Comparison(True, "exact")
    if _scalar_equal(expected, actual):
        return Comparison(True, "exact")
    return Comparison(False, "exact", "scalar values differ")


def _field_by_aliases(item: dict[str, Any], names: Iterable[str]) -> Any:
    for name in names:
        if name in item:
            return item[name]
    return None


def compare_order_list(
    expected: Any,
    actual: Any,
    *,
    order_keys: tuple[str, ...] = ("заказ", "номер_заказа", "order", "number"),
    counterparty_keys: tuple[str, ...] = ("контрагент", "клиент", "покупатель"),
) -> Comparison:
    """Compare records by order number; report counterparty mismatches separately."""
    if not isinstance(expected, list) or not isinstance(actual, list):
        return Comparison(False, "orders_only", "both values must be lists")
    exp_orders = [_field_by_aliases(x, order_keys) if isinstance(x, dict) else x for x in expected]
    act_orders = [_field_by_aliases(x, order_keys) if isinstance(x, dict) else x for x in actual]
    if any(v is None for v in exp_orders):
        return Comparison(False, "orders_only", "reference has rows without order number")
    if any(v is None for v in act_orders):
        return Comparison(False, "orders_only", "actual has rows without order number")
    if len(set(map(str, act_orders))) != len(act_orders):
        return Comparison(False, "orders_only", "duplicate order numbers in actual")
    if len(set(map(str, exp_orders))) != len(exp_orders):
        return Comparison(False, "orders_only", "duplicate order numbers in reference")
    ok = set(map(str, exp_orders)) == set(map(str, act_orders))
    diagnostics: dict[str, Any] = {}
    # Counterparty check is diagnostic only for Q25 according to MASTER_PLAN.
    exp_map = {}
    for item in expected:
        if isinstance(item, dict):
            key = str(_field_by_aliases(item, order_keys))
            cp = _field_by_aliases(item, counterparty_keys)
            if cp is not None:
                exp_map[key] = cp
    if exp_map:
        mismatches = []
        for item in actual:
            if not isinstance(item, dict):
                continue
            key = str(_field_by_aliases(item, order_keys))
            cp = _field_by_aliases(item, counterparty_keys)
            if key in exp_map and cp is not None and cp != exp_map[key]:
                mismatches.append({"order": key, "expected": exp_map[key], "actual": cp})
        diagnostics["counterparty_mismatches"] = mismatches
        diagnostics["counterparty_ok"] = not mismatches
    return Comparison(
        ok, "orders_only",
        "" if ok else "order number sets differ",
        diagnostics,
    )


def compare_answer(
    expected: Any,
    actual: Any,
    *,
    mode: str = "exact",
) -> Comparison:
    if mode == "orders_only":
        return compare_order_list(expected, actual)
    if mode == "exact":
        return compare_exact(expected, actual)
    raise ValueError(f"Unknown comparison mode: {mode}")


def text_contains_facts(
    text: str,
    required: Iterable[str],
    forbidden: Iterable[str] = (),
) -> Comparison:
    """Check required facts and forbidden claims for free-form text answers."""
    low = " ".join(text.lower().split())
    missing = [fact for fact in required if " ".join(fact.lower().split()) not in low]
    present_forbidden = [fact for fact in forbidden if " ".join(fact.lower().split()) in low]
    ok = not missing and not present_forbidden
    reason = ""
    if missing:
        reason = f"missing facts: {missing}"
    elif present_forbidden:
        reason = f"forbidden claims present: {present_forbidden}"
    return Comparison(ok, "text_facts", reason,
                      {"missing": missing, "forbidden": present_forbidden})
