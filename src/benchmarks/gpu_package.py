"""Build the static Ollama request. No database or example files used."""

import re
import hashlib
import json
from pathlib import Path

MODEL = "qwen3:4b-instruct-2507-q4_K_M"
PROMPT = """Design each query as a JSON object with source, scope (apply all named filters), join, reduce and template. Use these exact codes.
sources: sales=posted shipments (organization, date, revenue amount), stock_moves=signed inventory, payroll=wages, orders=all orders with customer, status, order number and amount, events=messages, sale_lines=profit only (no revenue and no orders).
scopes: single_order (by order ID), organization_period, employee_organization_period, product_warehouse_cutoff, customer_valid_period (including cancelled), customer_active_valid_period (exclude cancelled), legal_valid_period (ALL legal entities including cancelled), incoming_delay_message_period.
join: none or customer_contacts (left join by party_id when phone needed).
reduce: lookup (one row), sum_profit, revenue_by_organization, sum_amount, sum_movement, sum_payroll (no tax output), sum_payroll_tax (includes tax), max_amount, order_by_number, distinct_pairs_by_number.
template is a natural Russian answer sentence, e.g. "Сумма {итог:money} руб." Use ALL given placeholders for that task. No other placeholders, digits or markup. Do not copy query operators into the template.
Contracts:
order_info: single order selected by ID, no aggregation, show number, customer and amount. {заказ} {контрагент} {сумма:money}
gross_profit_total: total gross profit from line items by organization and period. {profit:money}
revenue_by_org: sum shipment amounts grouped by organization for period in descending total order. {организация} {выручка:money}
revenue_total: revenue from shipments by organization and period. {revenue:money}
stock_balance_scalar: net signed movement for product and warehouse through cutoff. {balance}
salary_employee: gross accrued and take-home pay for employee, organization and period. Label amounts Начислено and На руки. {начислено:money} {на_руки:money}
orders_by_person: valid orders for a customer in period in number order. {заказ} {сумма:money}
largest_order_legal_contact: largest posted order across ALL legal entities in period including cancelled, no customer filter, join contacts before ranking. {заказ} {контрагент} {контактное_лицо} {телефон:phone}
complaints_list: distinct pairs from incoming delivery delay complaints within message date interval, sorted and limited. {заказ} {контрагент}
salary_employee_full: gross pay, tax and take-home pay for employee, organization and period. Label amounts Начислено, НДФЛ, На руки. {начислено:money} {ндфл:money} {на_руки:money}
orders_by_person_exclude_cancelled: valid orders excluding cancelled for customer in period in number order. {заказ} {сумма:money}
Use only the operator names above. Do not write SQL."""
NAMES = [
    line.split(":")[0]
    for line in PROMPT.splitlines()
    if "{" in line and ":" in line and " " not in line.split(":")[0]
]


def main():
    directory = Path("configs/models/packages/compact_gpu_v2")
    directory.mkdir(exist_ok=True)

    def obj(props):
        return dict(
            type="object",
            properties=props,
            required=list(props),
            additionalProperties=False,
        )

    def choices(text):
        return {"type": "string", "enum": text.split()}

    branch = obj(
        dict(
            source=choices("sales stock_moves payroll orders events sale_lines"),
            scope=choices(
                "single_order organization_period employee_organization_period product_warehouse_cutoff customer_valid_period customer_active_valid_period legal_valid_period incoming_delay_message_period"
            ),
            join=choices("none customer_contacts"),
            reduce=choices(
                "lookup sum_profit revenue_by_organization sum_amount sum_movement sum_payroll sum_payroll_tax max_amount order_by_number distinct_pairs_by_number"
            ),
            template={"type": "string"},
        )
    )
    branches = {}
    for line in PROMPT.splitlines():
        task = line.partition(":")[0]
        if task not in NAMES:
            continue
        # Enforce exact field names and order while letting the model author labels.
        slots = re.findall(r"\{[^}]+\}", line)
        label = r"[А-Яа-яЁё ,.:—-]{0,40}"
        pattern = "^" + label + label.join(re.escape(s) for s in slots) + label + "$"
        branches[task] = obj(
            {**branch["properties"], "template": {"type": "string", "pattern": pattern}}
        )
    spec = obj(branches)
    body = dict(
        model=MODEL,
        messages=[dict(role="user", content=PROMPT)],
        stream=False,
        format=spec,
        options=dict(temperature=0, seed=7, num_ctx=4096, num_predict=1800),
    )
    data = json.dumps(body, separators=(",", ":")).encode()
    (directory / "request_00.body").write_bytes(data)
    descriptor = dict(
        index=0, file="request_00.body", sha256=hashlib.sha256(data).hexdigest()
    )
    manifest = dict(package_id=directory.name, version="1", requests=[descriptor])
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    main()
