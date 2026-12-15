"""Build the immutable opaque cloud package and its test response fixture.

The prompt is static and public: it contains no question text, DB rows or
user data.  The test response fixture is a pre-approved synthetic cloud
response used only by the explicitly labelled test transport.  Live mode asks
the provider to author programs for the same public task contract.

Usage: python scripts/build_opaque_package.py
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
PKG = ROOT / "configs" / "models" / "packages" / "opaque_v1"


from src.models import domain
from src.models.domain import rel, filt, agg, mp, sort, srt, obj, records, scalar, sel, distinct, salary_program

def build_programs() -> dict[str, dict]:
    P: dict[str, dict] = {}

    # --- A. Accounting -----------------------------------------------------
    P["revenue_total"] = scalar(
        "revenue_total", ["org", "period"],
        [rel("s", "sales"),
         filt("f", "s", [
             {"field": "org_id", "op": "in_slot", "slot": "org"},
             {"field": "date", "op": "in_period", "slot": "period"},
         ]),
         agg("a", "f", [], [{"as": "revenue", "fn": "sum", "field": "amount"}]),
         mp("m", "a", {"revenue": {"coalesce": [{"ref": "revenue"}, {"const": 0}]}})],
        "revenue", "Выручка составляет {revenue:money} руб.",
        "Revenue from valid posted realizations in period for organizations.",
    )
    P["revenue_by_org"] = records(
        "revenue_by_org", ["org", "period", "limit"],
        [rel("s", "sales"),
         filt("f", "s", [
             {"field": "org_id", "op": "in_slot", "slot": "org"},
             {"field": "date", "op": "in_period", "slot": "period"},
         ]),
         agg("a", "f", ["org_name"], [{"as": "revenue", "fn": "sum", "field": "amount"}]),
         mp("m", "a", {"revenue": {"coalesce": [{"ref": "revenue"}, {"const": 0}]}}),
         sort("srt", "m", [srt("revenue", "desc"), srt("org_name")], {"slot": "limit"})],
        {"организация": "org_name", "выручка": "revenue"},
        "{организация} — {выручка:money} руб.",
        "Revenue broken down by organization.",
    )

    P["gross_profit_total"] = scalar(
        "gross_profit_total", ["org", "period"],
        [rel("l", "sale_lines"),
         filt("f", "l", [
             {"field": "org_id", "op": "in_slot", "slot": "org"},
             {"field": "date", "op": "in_period", "slot": "period"},
         ]),
         agg("a", "f", [], [{"as": "profit", "fn": "sum", "field": "profit"}]),
         mp("m", "a", {"profit": {"coalesce": [{"ref": "profit"}, {"const": 0}]}})],
        "profit", "Валовая прибыль составляет {profit:money} руб.",
        "Gross profit by realization lines (line amount minus quantity times purchase price).",
    )
    P.update(domain.profit_over_cost())
    P.update(domain.profit_over_revenue())
    P["stock_balance_scalar"] = scalar(
        "stock_balance_scalar", ["product", "warehouse", "as_of"],
        [rel("sm", "stock_moves"),
         filt("f", "sm", [
             {"field": "nomenclature_id", "op": "in_slot", "slot": "product"},
             {"field": "warehouse_id", "op": "in_slot", "slot": "warehouse"},
             {"field": "period", "op": "before_period_end", "slot": "as_of"},
         ]),
         agg("a", "f", [], [{"as": "balance", "fn": "sum", "field": "movement_qty"}]),
         mp("m", "a", {"balance": {"coalesce": [{"ref": "balance"}, {"const": 0}]}})],
        "balance", "Остаток на складе: {balance}.",
        "Stock balance strictly before the as-of boundary.",
    )
    P.update(domain.positive_stock())
    P.update(domain.inventory_demand())
    # --- Debtors family ----------------------------------------------------
    P.update(domain.debtor_variants())
    P.update(domain.single_party())
    P.update(domain.opening_and_turnover())
    # --- Salary ------------------------------------------------------------
    P["salary_employee"] = salary_program(
        "salary_employee", ["employee", "org", "period"], False, True)
    P["salary_employee_full"] = salary_program(
        "salary_employee_full", ["employee", "org", "period"], True, True)
    P.update(domain.sum_payroll())

    # --- Orders by person --------------------------------------------------
    def orders_person_program(name: str, exclude_cancelled: bool) -> dict:
        where = [
            {"field": "party_id", "op": "in_slot", "slot": "party"},
            {"field": "posted", "op": "eq", "value": 1},
            {"field": "deleted", "op": "eq", "value": 0},
            {"field": "date", "op": "in_period", "slot": "period"},
        ]
        if exclude_cancelled:
            where.append({"field": "status", "op": "ne", "value": "Отменён"})
        return records(
            name, ["party", "period"],
            [rel("o", "orders"), filt("f", "o", where),
             sort("srt", "f", [srt("number")], 200)],
            {"заказ": "number", "сумма": "amount"},
            "{заказ} — {сумма:money} руб.",
            "Valid orders of one counterparty in period.",
            empty_template="Заказов не найдено.",
        )

    P["orders_by_person"] = orders_person_program("orders_by_person", False)
    P["orders_by_person_exclude_cancelled"] = orders_person_program(
        "orders_by_person_exclude_cancelled", True)

    # --- Largest order with optional contact ------------------------------
    P.update(domain.maximum_order())
    # --- Party details / order info ---------------------------------------
    P.update(domain.party_details())
    P["order_info"] = obj(
        "order_info", ["order"],
        [rel("o", "orders"),
         filt("f", "o", [{"field": "order_id", "op": "in_slot", "slot": "order"}]),
         sort("srt", "f", [srt("number")], 1)],
        {"заказ": "number", "контрагент": "party_name", "сумма": "amount"},
        "Заказ {заказ} у {контрагент} на сумму {сумма:money} руб.",
        "Basic information for an order number.",
    )
    P.update(domain.order_join_contacts())
    # --- Birthdays ---------------------------------------------------------
    P.update(domain.birth_month())
    P.update(domain.match_phone_name())
    # --- Events / text tasks ----------------------------------------------
    P["complaints_list"] = records(
        "complaints_list", ["event_period", "limit"],
        [rel("e", "events"),
         filt("f", "e", [
             {"field": "event_type", "op": "eq", "value": "delivery_delay_complaint"},
             {"field": "event_date", "op": "in_period", "slot": "event_period"},
             {"field": "direction", "op": "eq", "value": "входящее"},
         ]),
         sel("s", "f", {"order_number": "order_number", "party_name": "party_name"}),
         distinct("dst", "s"),
         sort("srt", "dst", [srt("order_number")], {"slot": "limit"})],
        {"заказ": "order_number", "контрагент": "party_name"},
        "{заказ} — {контрагент}",
        "Incoming messages complaining about delivery delay in the period.",
        empty_template="Жалоб не найдено.",
    )
    P.update(domain.address_events())
    P.update(domain.resolve_sender())
    P.update(domain.sum_invoice_lines())
    P.update(domain.order_minus_payments())
    return P


PROMPT = """Ты — облачный планировщик защищённого шлюза. Ты не видишь данные компании, вопрос сотрудника и результаты запросов. Сгенерируй параметрические программы ответа на строгом JSON DSL для ВСЕХ перечисленных ветвей. Ответ — только один JSON-объект вида {"programs": {имя: программа}} без пояснений и без Markdown.

Публичные абстрактные отношения (реальные имена таблиц скрыты):
sales(sale_id, number, date, org_id, org_name, party_id, party_name, party_type, order_id, amount) — проведённые неудалённые реализации;
sale_lines(..., line_number, nomenclature_id, nomenclature_name, group, unit, qty, price, discount, line_amount, purchase_price, cost, profit) — строки заказов в реализациях; profit = line_amount - qty*purchase_price;
orders(order_id, number, date, posted, deleted, status, org_id, org_name, party_id, party_name, party_type, manager_id, amount, address, comment);
order_lines(..., order_id, number, date, posted, deleted, status, org_id, org_name, party_id, party_name, party_type, warehouse_id, warehouse_name, line_number, nomenclature_id, nomenclature_name, group, unit, qty, price, discount, line_amount, purchase_price);
payments(payment_id, number, date, org_id, org_name, party_id, party_name, order_id, amount, purpose);
stock_moves(period, recorder, record_type, movement_qty, qty, nomenclature_id, nomenclature_name, group, unit, warehouse_id, warehouse_name);
nomenclature(nomenclature_id, code, name, group, unit, purchase_price, sale_price, deleted);
counterparties(party_id, code, name, type, inn, phone, phone_norm, email, address, birth_date, birth_month, birth_day, contact, contact_clean, manager_id, deleted, comment);
organizations(org_id, name, inn); warehouses(warehouse_id, name);
employees(employee_id, code, person_id, name, position, salary, org_id, org_name, birth_date, birth_month, birth_day, phone, inn);
payroll(period, org_id, org_name, employee_id, employee_name, accrued, ndfl, payout);
events(event_id, event_type, event_date, source_id, channel, direction, party_id, party_name, order_id, order_number, confidence, new_address, resolved_party_id, resolved_party_name, resolved_phone, resolution_basis, quote_start, quote_end);
invoice_items(message_id, message_date, line_number, party_id, party_name, raw_text, quantity, unit, nomenclature_id, nomenclature_name, unit_price, line_total, confidence, ambiguous, evidence_id, quote_start, quote_end);
duplicate_candidates(left_id, left_code, left_name, left_phone, right_id, right_code, right_name, right_phone, same_phone, same_inn, same_email, same_address, same_birth_date, same_surname, same_initial, shared_phone_only).

Слоты (объявляй в "slots" только реально используемые, типы фиксированы): org, party, product, warehouse, employee, order, message, group — списки идентификаторов/значений; period, as_of, payment_period, event_period — полуоткрытые периоды [start,end); limit — целое 1..200; month — месяц 1..12.

Формат программы: {"name": имя, "slots": [...], "steps": [...], "output": {...}}.
Шаги (строго без лишних ключей):
relation: {"id","op":"relation","name": отношение}
filter: {"id","op":"filter","from": id, "where": список условий (И) или {"any":[...]}/{"all":[...]}/{"not":...}}; условия: {"field","op":"eq|ne|gt|gte|lt|lte","value": допустимый публичный литерал}; "in|not_in" со списком из публичных статусов/типов; "in_slot|eq_slot|not_in_slot" с {"slot"}; "in_period|before_period_start|before_period_end|on_or_after_period_start" с {"slot"}; "is_null|not_null". Числовые литералы только 0, 1, 100; строковые только значения публичных перечислений (статусы, типы контрагентов, event_type, channel, direction, record_type). Для публичных перечислений используй точные значения: статусы "В работе","Закрыт","Ожидает оплаты","Отменён"; типы "Физическое лицо","Индивидуальный предприниматель","Юридическое лицо"; event_type "delivery_delay_complaint","address_request","unsigned_message"; direction "входящее","исходящее","внутреннее".
map: {"id","op":"map","from": id, "assign": {новое_имя: выражение}}. Выражения: {"ref":"поле"}, {"const": 0|1|100|true|false|null}, {"add":[a,b]}, {"sub":[a,b]}, {"mul":[a,b]}, {"div":[a,b]} (деление на ноль даёт null), {"round":[expr,цифры 0..6]}, {"coalesce":[a,b]}, {"nullif":[a,b]}, {"neg":a}, {"trim":a}, {"max":[a,b]}, {"min":[a,b]}, {"concat":[a,b]}.
select: {"id","op":"select","from": id, "fields": {псевдоним: поле}}.
aggregate: {"id","op":"aggregate","from": id, "group_by": [...], "aggs": [{"as": псевдоним, "fn":"sum|count|min|max|avg|count_distinct", "field": поле}]} (для count field можно опустить).
join: {"id","op":"join","left": id, "right": id, "how":"inner|left", "on": [[левое_поле, правое_поле], ...], "fields": {псевдоним: "left.поле" или "right.поле"}}.
anti_join: {"id","op":"anti_join","left": id, "right": id, "on": [[левое_поле, правое_поле], ...]}.
distinct: {"id","op":"distinct","from": id}.
sort: {"id","op":"sort","from": id, "by": [{"field": поле, "dir":"asc|desc"}], "limit": целое 1..200 или {"slot":"limit"}}.
Идентификаторы шагов только латиница/нижний регистр; поля и псевдонимы — из схемы/латиница либо русские псевдонимы вывода.

Вывод output: {"shape":"scalar"|"object"|"records"|"text", "from": id, ...}. scalar: "field" (поле) и "template". object: "fields" {русский_псевдоним: поле} и "template". records: "fields", "row_template", необязательный "empty_template". text: "template". В шаблонах русский текст, фигурные плейсхолдеры {псевдоним} или {псевдоним:money|date|percent|phone}; в буквальном тексте шаблона ЗАПРЕЩЕНЫ цифры и угловые скобки; плейсхолдеры только из полей вывода. Никаких выдуманных чисел и разметки.

Правила предметной области: выручка — сумма проведённых неудалённых реализаций по дате; валовая прибыль — сумма profit по sale_lines; наценка = profit/cost*100, маржинальность = profit/line_amount*100; долг контрагента = реализации минус оплаты; остаток = сумма movement_qty до конца as_of (period < end, op before_period_end); нехватка = спрос открытых непроведённых? Нет: спрос открытых непогашенных заказов (posted=1, deleted=0, status in "В работе"/"Ожидает оплаты", исключить заказы, у которых есть реализация через anti_join с sales) минус остаток; жалоба на задержку — входящее сообщение event_type delivery_delay_complaint; зарплата — суммы accrued, ndfl, payout по payroll; дни рождения — birth_month = month.

Сгенерируй программы с ровно такими именами и контрактами:
revenue_total(org,period) scalar revenue; revenue_by_org(org,period,limit) records организация,выручка; gross_profit_total(org,period) scalar profit; markup_percent(org,period) scalar markup; margin_percent(org,period) scalar margin; stock_balance_scalar(product,warehouse,as_of) scalar balance; stock_balance_list(product,warehouse,as_of,limit) records товар,склад,остаток,единица; shortage_list(warehouse,as_of,limit) records товар,склад,нехватка; purchases_list(warehouse,as_of,limit) records товар,склад,нехватка,цена_закупки,сумма_закупки.
Должники (slots org,as_of[,payment_period][,limit], сортировка долг desc, party_name asc, debt>0): debtors_basic records контрагент,долг; debtors_phone records +телефон; debtors_contact records +контактное_лицо; debtors_contact_phone records +оба; top_debtor_basic(org,as_of) object контрагент,долг limit 1; top_debtor_phone object +телефон; top_debtor_contact_phone object +оба. debt_without_payments_basic(org,as_of,payment_period,limit) records контрагент,долг (anti_join платежей за payment_period); debt_without_payments_phone (+телефон); debt_without_payments_contact (+контактное_лицо); debt_without_payments_contact_phone (+оба). debt_with_payments_basic(org,as_of,payment_period,limit) records контрагент,долг (inner join с платежами за payment_period); debt_with_payments_phone (+телефон). debt_party(party,as_of) object контрагент,долг. reconciliation(party,period) object контрагент,входящий_остаток,реализации,оплаты,исходящий_остаток (opening = реализации до start минус оплаты до start; closing = opening + реализации за период - оплаты за период).
salary_employee(employee,org,period) object начислено,на_руки; salary_employee_full(employee,org,period) object начислено,ндфл,на_руки; salary_total(org,period) object начислено,ндфл,на_руки.
orders_by_person(party,period) records заказ,сумма; orders_by_person_exclude_cancelled(party,period) records заказ,сумма (status != Отменён).
largest_order_legal_contact/legal_basic/individual_contact/individual_basic/ip_contact/ip_basic/any_contact/any_basic(period) object: contact-вариант контрагент,заказ,контактное_лицо,телефон; basic-вариант контрагент,заказ; фильтр posted=1,deleted=0,date in period, party_type для legal/individual/ip; сортировка amount desc, number asc, limit 1.
party_name(party) object контрагент; party_phone(party) object контрагент,телефон; party_email(party) object контрагент,электронная_почта; party_contact(party) object контрагент,контактное_лицо; party_contact_phone +телефон; party_contact_email +электронная_почта; party_full +оба.
order_info(order) object заказ,контрагент,сумма; order_contact(order) object заказ,контрагент,контактное_лицо,телефон.
birthdays_parties(month,limit) records фио,дата_рождения; birthdays_parties_phone(month,limit) records фио,дата_рождения,телефон; birthdays_employees(month,limit) records фио,должность,дата_рождения.
duplicates(limit) records код_1,код_2: duplicate_candidates same_phone=1 и same_surname=1 и same_initial=1, сортировка left_code,right_code.
complaints_list(event_period,limit) records заказ,контрагент: events event_type delivery_delay_complaint, event_date in event_period, direction входящее, distinct order_number,party_name, sort order_number.
address_requests(event_period,limit) records заказ,контрагент,адрес: events event_type address_request, event_date in event_period, distinct order_number,party_name,new_address, sort order_number.
unsigned_sender(event_period) object контрагент,телефон: events event_type unsigned_message, event_date in event_period, sort event_date, limit 1.
invoice_list(message,limit) records товар,количество,единица,цена,сумма: invoice_items message_id in message, sort line_number.
payment_reminder(order) object заказ,контрагент,долг: сумма реализации по заказу минус сумма оплат по заказу; шаблон напоминания с заказом, контрагентом и долгом.

Не используй ничего вне перечисленных операций, отношений, полей, слотов и имён программ. Верни только JSON с programs."""


def build_package() -> None:
    PKG.mkdir(parents=True, exist_ok=True)
    programs = build_programs()
    # Validate every program structurally before writing.
    from src.models.dsl import parse_cloud_programs
    fixture = json.dumps({"programs": programs}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    parsed = parse_cloud_programs(fixture)
    assert set(parsed.programs) == set(programs)
    body = json.dumps({
        "model": "cloud-planner",
        "messages": [
            {"role": "system", "content": "Return only strict JSON for the approved public program contract. Never invent data or request private values."},
            {"role": "user", "content": PROMPT},
        ],
        "temperature": 0,
    }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    (PKG / "request_00.body").write_bytes(body)
    (PKG / "response_00.fixture.json").write_bytes(fixture)
    manifest = {
        "package_id": "opaque_v1",
        "version": "1.0.0",
        "description": "Single fixed opaque cloud package containing the public domain contract and DSL.",
        "requests": [{
            "index": 0,
            "file": "request_00.body",
            "sha256": hashlib.sha256(body).hexdigest(),
            "content_type": "application/json",
        }],
        "test_response": "response_00.fixture.json",
    }
    (PKG / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": "ok", "programs": len(programs), "body_bytes": len(body), "fixture_bytes": len(fixture)}))


if __name__ == "__main__":
    build_package()
