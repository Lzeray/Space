"""Public abstract relational schema exposed to cloud plans.

Real table/column names, private values and SQL fragments stay inside the
local interpreter.  The cloud package describes only these abstract relations
and finite operators.
"""
from __future__ import annotations

from dataclasses import dataclass

RELATIONS: dict[str, tuple[str, ...]] = {
    "sales": (
        "sale_id", "number", "date", "org_id", "org_name", "party_id",
        "party_name", "party_type", "order_id", "amount",
    ),
    "sale_lines": (
        "sale_id", "number", "date", "org_id", "org_name", "party_id",
        "party_name", "party_type", "order_id", "line_number",
        "nomenclature_id", "nomenclature_name", "group", "unit",
        "qty", "price", "discount", "line_amount", "purchase_price",
        "cost", "profit",
    ),
    "orders": (
        "order_id", "number", "date", "posted", "deleted", "status",
        "org_id", "org_name", "party_id", "party_name", "party_type",
        "manager_id", "amount", "address", "comment",
    ),
    "order_lines": (
        "order_id", "number", "date", "posted", "deleted", "status",
        "org_id", "org_name", "party_id", "party_name", "party_type",
        "warehouse_id", "warehouse_name", "line_number", "nomenclature_id",
        "nomenclature_name", "group", "unit", "qty", "price", "discount",
        "line_amount", "purchase_price",
    ),
    "payments": (
        "payment_id", "number", "date", "org_id", "org_name", "party_id",
        "party_name", "order_id", "amount", "purpose",
    ),
    "stock_moves": (
        "period", "recorder", "record_type", "movement_qty", "qty",
        "nomenclature_id", "nomenclature_name", "group", "unit",
        "warehouse_id", "warehouse_name",
    ),
    "nomenclature": (
        "nomenclature_id", "code", "name", "group", "unit",
        "purchase_price", "sale_price", "deleted",
    ),
    "counterparties": (
        "party_id", "code", "name", "type", "inn", "phone", "phone_norm",
        "email", "address", "birth_date", "birth_month", "birth_day",
        "contact", "contact_clean", "manager_id", "deleted", "comment",
    ),
    "organizations": ("org_id", "name", "inn"),
    "warehouses": ("warehouse_id", "name"),
    "employees": (
        "employee_id", "code", "person_id", "name", "position", "salary",
        "org_id", "org_name", "birth_date", "birth_month", "birth_day",
        "phone", "inn",
    ),
    "payroll": (
        "period", "org_id", "org_name", "employee_id", "employee_name",
        "accrued", "ndfl", "payout",
    ),
    "events": (
        "event_id", "event_type", "event_date", "source_id", "channel",
        "direction", "party_id", "party_name", "order_id", "order_number",
        "confidence", "new_address", "resolved_party_id",
        "resolved_party_name", "resolved_phone", "resolution_basis",
        "quote_start", "quote_end",
    ),
    "invoice_items": (
        "message_id", "message_date", "line_number", "party_id", "party_name",
        "raw_text", "quantity", "unit", "nomenclature_id",
        "nomenclature_name", "unit_price", "line_total", "confidence",
        "ambiguous", "evidence_id", "quote_start", "quote_end",
    ),
    "duplicate_candidates": (
        "left_id", "left_code", "left_name", "left_phone",
        "right_id", "right_code", "right_name", "right_phone",
        "same_phone", "same_inn", "same_email", "same_address",
        "same_birth_date", "same_surname", "same_initial",
        "shared_phone_only",
    ),
}

EVIDENCE_RELATIONS = frozenset({"events", "invoice_items"})
VIRTUAL_RELATIONS = frozenset({"events", "invoice_items", "duplicate_candidates"})

FIELD_ENUMS: dict[tuple[str, str], frozenset[str]] = {
    ("orders", "status"): frozenset({"В работе", "Закрыт", "Ожидает оплаты", "Отменён"}),
    ("order_lines", "status"): frozenset({"В работе", "Закрыт", "Ожидает оплаты", "Отменён"}),
    ("counterparties", "type"): frozenset(
        {"Физическое лицо", "Индивидуальный предприниматель", "Юридическое лицо"}
    ),
    ("sales", "party_type"): frozenset(
        {"Физическое лицо", "Индивидуальный предприниматель", "Юридическое лицо"}
    ),
    ("sale_lines", "party_type"): frozenset(
        {"Физическое лицо", "Индивидуальный предприниматель", "Юридическое лицо"}
    ),
    ("order_lines", "party_type"): frozenset(
        {"Физическое лицо", "Индивидуальный предприниматель", "Юридическое лицо"}
    ),
    ("events", "event_type"): frozenset(
        {
            "delivery_delay_complaint", "address_request", "no_work_call",
            "unsigned_message", "delivery_info",
        }
    ),
    ("events", "channel"): frozenset({"почта", "мессенджер", "звонок", "заметка менеджера"}),
    ("events", "direction"): frozenset({"входящее", "исходящее", "внутреннее"}),
    ("stock_moves", "record_type"): frozenset({"Receipt", "Expense"}),
}

ALLOWED_SLOTS: dict[str, str] = {
    "org": "id_list",
    "period": "period",
    "as_of": "period",
    "party": "id_list",
    "product": "id_list",
    "warehouse": "id_list",
    "employee": "id_list",
    "order": "id_list",
    "message": "id_list",
    "payment_period": "period",
    "debt_period": "period",
    "event_period": "period",
    "limit": "limit_int",
    "month": "month_int",
    "group": "text_list",
}

NUMERIC_CONST_WHITELIST = frozenset({0, 1, 100})
ALLOWED_SEPARATORS = frozenset({",", " ", "-"})
PUBLIC_ENUM_VALUES: frozenset[str] = frozenset(
    value for values in FIELD_ENUMS.values() for value in values
)

FORMAT_FILTERS = frozenset({"money", "date", "percent", "phone"})


@dataclass(frozen=True)
class FieldSpec:
    name: str
    kind: str  # "text" | "number" | "int" | "bool"


def relation_fields(relation: str) -> tuple[str, ...]:
    try:
        return RELATIONS[relation]
    except KeyError as exc:
        raise ValueError(f"Unknown relation: {relation}") from exc


def field_exists(relation: str, field: str) -> bool:
    return field in RELATIONS.get(relation, ())


def allowed_literal(relation: str, field: str, value: object) -> bool:
    enum = FIELD_ENUMS.get((relation, field))
    if enum is not None:
        return isinstance(value, str) and value in enum
    # Public numeric flags/zero-threshold constants only; arbitrary private
    # comparisons must use slots.
    if isinstance(value, bool):
        return True
    if isinstance(value, (int, float)):
        return value in NUMERIC_CONST_WHITELIST
    if isinstance(value, str):
        # Only values from the public schema enumeration (statuses, types,
        # event kinds) may appear as filter constants.
        return value in PUBLIC_ENUM_VALUES
    return False
