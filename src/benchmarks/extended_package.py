"""Generate a fixed second request for the remaining ERP operator families."""

import hashlib
import json
import re
from pathlib import Path
from src.benchmarks.gpu_package import MODEL

# The suffix contains the public output field contract. All variants run each turn.
TASKS = """
markup: Profit as a percentage of cost. {markup:percent}
margin: Profit as a percentage of sales. {margin:percent}
balances: Positive stock by SKU and warehouse. {товар} {склад} {остаток} {единица}
shortage: Demand exceeding inventory. {товар} {склад} {нехватка}
procurement: Price the shortfall by joining purchase prices and computing total cost. {товар} {склад} {нехватка} {цена_закупки:money} {сумма_закупки:money}
debtors: Positive balances for customers. {контрагент} {долг:money}
unpaid: Positive balances excluding customers who paid during a period. {контрагент} {долг:money}
paid: Positive balances only for customers with payments during a period. {контрагент} {долг:money}
customer_balance: Sales minus receipts for one party across all orders. {контрагент} {долг:money}
statement: Reconcile opening and closing balances. {контрагент} {входящий_остаток:money} {реализации:money} {оплаты:money} {исходящий_остаток:money}
payroll_total: Whole company payroll. {начислено:money} {ндфл:money} {на_руки:money}
biggest: Largest posted order by buyer type. {контрагент} {заказ}
customer: Look up a single counterparty. {контрагент}
order_contact: Reach buyer on one order. {заказ} {контрагент} {контактное_лицо} {телефон:phone}
birthdays: People born in selected month. {фио} {дата_рождения:date}
duplicates: Confirm duplicate cards by multiple matching attributes. {код_1} {код_2}
relocation: Delivery address change requests. {заказ} {контрагент} {адрес}
unsigned: Sender of unsigned message. {контрагент} {телефон:phone}
invoice: Bill for items in a letter. {товар} {количество} {единица} {цена:money} {сумма:money}
reminder: Compute debt for ONE SPECIFIC ORDER, draft a polite Russian reminder starting with Уважаемый {контрагент}, Напоминаем об оплате заказа {заказ} на сумму {долг:money} руб.
""".strip()
OPS = """profit_over_cost profit_over_revenue positive_stock demand_minus_stock price_shortfall
sales_minus_receipts opening_and_turnover sum_payroll maximum_order party_details order_join_contacts
birth_month match_phone_name address_events resolve_sender sum_invoice_lines order_minus_payments"""
PROMPT = (
    """For each task, choose a business operation (op), the row constraint (scope), and author a concise natural Russian answer template using exactly the placeholders shown. For reminder include the word Напоминаем. Never supply facts.
Operations: """
    + OPS
    + """
Scope for sales_minus_receipts: positive (all debtors), anti_payments (without payments in period), inner_payments (with payments in period), single_party (one customer). For other operations scope is default.
The operation order_minus_payments is only for a specific order. For customer balances always use sales_minus_receipts. To calculate procurement costs use price_shortfall. For all tasks use labels before the placeholders and separate fields with commas.
"""
    + TASKS
)


def make():
    root = Path("configs/models")
    folder = root / "packages/extended_gpu"
    folder.mkdir(exist_ok=True)
    branches = {}

    def obj(props):
        return dict(
            type="object",
            properties=props,
            required=list(props),
            additionalProperties=False,
        )

    for line in TASKS.splitlines():
        task = line.partition(":")[0]
        slots = re.findall(r"\{[^}]+\}", line)
        label = r"[А-Яа-яЁё ,.:!—%-]{0,40}"
        pattern = "^" + label + label.join(re.escape(s) for s in slots) + label + "$"
        scopes = (
            ["positive", "anti_payments", "inner_payments", "single_party"]
            if task in {"debtors", "unpaid", "paid", "customer_balance"}
            else ["default"]
        )
        # Limit the decoder to operators accepting the same key type.
        allowed = OPS.split()
        if task in {"reminder", "order_contact"}:
            allowed = ["order_join_contacts", "order_minus_payments", "maximum_order"]
        elif scopes != ["default"]:
            allowed = ["sales_minus_receipts", "opening_and_turnover", "party_details"]
        branches[task] = obj(
            dict(
                op=dict(type="string", enum=allowed),
                scope=dict(type="string", enum=scopes),
                template=dict(type="string", pattern=pattern),
            )
        )
    body = dict(
        model=MODEL,
        messages=[dict(role="user", content=PROMPT)],
        stream=False,
        format=obj(branches),
        options=dict(temperature=0, seed=7, num_ctx=4096, num_predict=2500),
    )
    data = json.dumps(body, separators=(",", ":")).encode()
    requests = []
    for i, buf in enumerate(
        [(root / "packages/compact_gpu_v2/request_00.body").read_bytes(), data]
    ):
        name = f"request_{i:02}.body"
        (folder / name).write_bytes(buf)
        requests.append(
            dict(index=i, file=name, sha256=hashlib.sha256(buf).hexdigest())
        )
    (folder / "manifest.json").write_text(
        json.dumps(
            dict(package_id=folder.name, version="1", requests=requests), indent=2
        )
        + "\n"
    )
    config = json.loads((root / "gateway_gpu.json").read_text())
    config.update(package_id=folder.name, model_slug="qwen3-full")
    (root / "gateway_full.json").write_text(json.dumps(config, indent=2) + "\n")


def build_chat():
    """Publish a separate static request pair for a chat-completions API."""
    root = Path("configs/models")
    cfg = json.loads((root / "gateway_live.json").read_text())
    folder = root / "packages/extended_chat"
    folder.mkdir(exist_ok=True)
    records = []
    for i in range(2):
        name = f"request_{i:02}.body"
        source = json.loads((root / "packages/extended_gpu" / name).read_bytes())
        payload = dict(
            model=cfg["model_slug"],
            messages=source["messages"],
            temperature=0,
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": f"erp_part_{i}",
                    "strict": True,
                    "schema": source["format"],
                },
            },
        )
        buf = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        (folder / name).write_bytes(buf)
        records.append(dict(index=i, file=name, sha256=hashlib.sha256(buf).hexdigest()))
    (folder / "manifest.json").write_text(
        json.dumps(
            dict(package_id=folder.name, version="1", requests=records), indent=2
        )
        + "\n"
    )
    cfg.update(package_id=folder.name)
    (root / "gateway_live.json").write_text(json.dumps(cfg, indent=2) + "\n")


if __name__ == "__main__":
    make()
    build_chat()
