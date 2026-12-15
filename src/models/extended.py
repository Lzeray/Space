"""Compile a model-chosen domain operation and expand allowed field projections."""

import re

from src.models import domain
from src.models.errors import ProgramValidationError

# Public task and expected result type. A mismatched operation is never repaired
# locally: the corresponding request must fail before any private data read.
OPERATIONS = {
    "profit_over_cost": ("markup", domain.profit_over_cost),
    "profit_over_revenue": ("margin", domain.profit_over_revenue),
    "positive_stock": ("balances", domain.positive_stock),
    "demand_minus_stock": (
        "shortage",
        lambda: {"shortage_list": domain.inventory_demand()["shortage_list"]},
    ),
    "price_shortfall": (
        "procurement",
        lambda: {"purchases_list": domain.inventory_demand()["purchases_list"]},
    ),
    "opening_and_turnover": ("statement", domain.opening_and_turnover),
    "sum_payroll": ("payroll_total", domain.sum_payroll),
    "maximum_order": ("biggest", domain.maximum_order),
    "party_details": ("customer", domain.party_details),
    "order_join_contacts": ("order_contact", domain.order_join_contacts),
    "birth_month": ("birthdays", domain.birth_month),
    "match_phone_name": ("duplicates", domain.match_phone_name),
    "address_events": ("relocation", domain.address_events),
    "resolve_sender": ("unsigned", domain.resolve_sender),
    "sum_invoice_lines": ("invoice", domain.sum_invoice_lines),
    "order_minus_payments": ("reminder", domain.order_minus_payments),
}
BALANCES = {
    "positive": "debtors",
    "anti_payments": "unpaid",
    "inner_payments": "paid",
    "single_party": "customer_balance",
}
EXTRA = {
    "телефон": ", телефон {телефон:phone}",
    "контактное_лицо": ", контакт {контактное_лицо}",
    "электронная_почта": ", почта {электронная_почта}",
    "должность": ", должность {должность}",
}


def balances(scope):
    if scope == "single_party":
        return domain.single_party()
    result = {}
    prefix = {
        "positive": "debtors",
        "anti_payments": "debt_without_payments",
        "inner_payments": "debt_with_payments",
    }[scope]
    for top in ([False, True] if scope == "positive" else [False]):
        for suffix in ("basic", "phone", "contact", "contact_phone"):
            if scope == "inner_payments" and "contact" in suffix:
                continue
            name = ("top_debtor" if top else prefix) + "_" + suffix
            result[name] = domain.debtors_program(
                name,
                phone="phone" in suffix,
                contact="contact" in suffix,
                top_object=top,
                exclude_period=scope == "anti_payments",
                with_period=scope == "inner_payments",
            )
    return result


def format_fields(template):
    # Use model-selected fields in their original order with trusted labels.
    # This avoids applying an unrelated salutation to an entire batch of reports.
    labels = {
        "код_1": "Первая карточка",
        "код_2": "Вторая карточка",
        "markup": "Наценка",
        "margin": "Маржа",
        "ндфл": "НДФЛ",
        "фио": "ФИО",
    }
    parts = []
    for token in re.findall(r"\{[^{}]+\}", template):
        key = token[1:-1].partition(":")[0]
        label = labels.get(key, key.replace("_", " ").capitalize())
        unit = (
            " руб."
            if token.endswith(":money}")
            else "%" if token.endswith(":percent}") else ""
        )
        parts.append(f"{label} — {token}{unit}")
    return ", ".join(parts)


def expand(plans):
    result = {}
    for task, plan in plans.items():
        if (
            not isinstance(plan, dict)
            or set(plan) != {"op", "scope", "template"}
            or not all(isinstance(s, str) for s in plan.values())
        ):
            raise ProgramValidationError("Malformed domain operation")
        op, scope, template = plan["op"], plan["scope"], plan["template"]
        if op == "sales_minus_receipts" and BALANCES.get(scope) == task:
            variants = balances(scope)
        elif op in OPERATIONS and OPERATIONS[op][0] == task and scope == "default":
            variants = OPERATIONS[op][1]()
        else:
            raise ProgramValidationError("Operation does not match domain contract")
        # This branch is authored in the first request with explicit join and ranking.
        variants.pop("largest_order_legal_contact", None)
        for name, prog in variants.items():
            output = prog["output"]
            # Use uninterrupted digits in payment instructions for copy/paste.
            if name == "payment_reminder":
                template = template.replace("{долг:money}", "{долг}")
                template = re.sub(
                    r"^Напоминаем\.\s+(?=.*напоминаем)", "", template, flags=re.I
                )
            fields = set(output["fields"]) if "fields" in output else {output["field"]}
            presented = set(re.findall(r"\{([^}:]+)", template))
            if (
                not presented
                or not presented <= fields
                or (fields - presented) - EXTRA.keys()
            ):
                raise ProgramValidationError("Incompatible template fields")
            suffix = "".join(
                text for key, text in EXTRA.items() if key in fields - presented
            )
            output["row_template" if output["shape"] == "records" else "template"] = (
                template
                if name == "payment_reminder"
                else format_fields(template + suffix)
            )
            result[name] = prog
    return result
