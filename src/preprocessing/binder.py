"""Local question binder: intent, slots and semantic verification contract.

Runs strictly after the opaque cloud cycle.  No local argument or entity is
sent to the cloud.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.models.semantic import SemanticIntent
from src.preprocessing.entities import EntityIndex, NamedEntity
from src.preprocessing.nlp import (
    FULL_PERIOD,
    TODAY,
    extract_email,
    extract_order_number,
    extract_phone,
    is_context_refinement,
    month_num,
    parse_as_of,
    parse_event_period,
    parse_limit,
    parse_payment_period,
    parse_period,
    previous_month_period,
    raw_lower,
    sanitize_question,
)


@dataclass
class BoundQuestion:
    question: str
    status: str  # ok | clarification | unsupported
    task: str = ""
    program_name: str = ""
    canonical_slots: dict[str, Any] = field(default_factory=dict)
    intent: SemanticIntent | None = None
    message: str = ""
    notes: list[str] = field(default_factory=list)


class QuestionBinder:
    def __init__(self, db_path: Path | str, *, event_provider: Any = None):
        self.db_path = Path(db_path)
        self.index = EntityIndex(db_path)
        self.event_provider = event_provider

    # -- helpers ---------------------------------------------------------
    def _orgs(self, question: str) -> list[str]:
        matches, _ = self.index.resolve_organizations(question)
        if matches:
            return [m.entity_id for m in matches]
        return [o.entity_id for o in self.index.organizations]

    def _warehouses(self, question: str) -> list[str]:
        matches = self.index.resolve_warehouses(question)
        if matches:
            return [m.entity_id for m in matches]
        return [w.entity_id for w in self.index.warehouses]

    def _products(self, question: str) -> list[str]:
        matches, _ = self.index.resolve_products(question)
        return [m.entity_id for m in matches]

    def _party_ids(self, question: str) -> list[str]:
        matches, _ = self.index.resolve_parties(question)
        # Merge confirmed duplicate cards of the same person only when they
        # share normalized phone and compatible surname/initial.
        if len(matches) > 1:
            merged = self._merge_confirmed_duplicates(matches)
            if merged is not None:
                return [m.entity_id for m in merged]
        return [m.entity_id for m in matches]

    def _party_status(self, question: str) -> tuple[list[str], str]:
        matches, _ = self.index.resolve_parties(question)
        if not matches:
            return [], "none"
        if len(matches) > 1:
            merged = self._merge_confirmed_duplicates(matches)
            if merged is not None:
                return [m.entity_id for m in merged], "ok"
            return [m.entity_id for m in matches], "ambiguous"
        return [matches[0].entity_id], "ok"

    def _employee_status(self, question: str) -> tuple[list[str], str]:
        matches, _ = self.index.resolve_employees(question)
        if not matches:
            return [], "none"
        if len(matches) > 1:
            return [m.entity_id for m in matches], "ambiguous"
        return [matches[0].entity_id], "ok"

    def _product_status(self, question: str) -> tuple[list[str], str]:
        matches, _ = self.index.resolve_products(question)
        if not matches:
            return [], "none"
        if len(matches) > 1:
            return [m.entity_id for m in matches], "ambiguous"
        return [matches[0].entity_id], "ok"

    @staticmethod
    def _merge_confirmed_duplicates(matches: list[NamedEntity]) -> list[NamedEntity] | None:
        phones = {m.raw.get("phone_norm") for m in matches}
        if len(phones) != 1 or "" in phones:
            return None
        surnames = {m.stem_tokens[0] for m in matches if m.stem_tokens}
        initials = {m.stem_tokens[1][:1] for m in matches if len(m.stem_tokens) > 1 and m.stem_tokens[1]}
        if len(surnames) == 1 and len(initials) <= 1:
            return matches
        return None

    def _employee_ids(self, question: str) -> list[str]:
        matches, _ = self.index.resolve_employees(question)
        return [m.entity_id for m in matches]

    def _order_ids(self, question: str) -> list[str]:
        order = self.index.resolve_order(question)
        if order:
            return [order["order_id"]]
        return []

    def _month(self, question: str) -> int:
        q = raw_lower(question)
        m = re.search(
            r"(январ[ьяе]?|феврал[ьяе]?|март[ае]?|апрел[ьяе]?|ма[йяею]|июн[ьяе]?|"
            r"июл[ьяе]?|август[ае]?|сентябр[ьяе]?|октябр[ьяе]?|ноябр[ьяе]?|декабр[ьяе]?)",
            q, re.IGNORECASE,
        )
        if m:
            mn = month_num(m.group(1))
            if mn:
                return mn
        if re.search(r"сегодня|сейчас|текущ", q):
            return TODAY.month
        return TODAY.month

    def _default_slots(self, question: str) -> dict[str, Any]:
        q = raw_lower(question)
        main_text = re.sub(
            r"без\s+(?:оплат|оплаты|платеж\w*|поступлен\w*)\s+за\s+[^,.;?!]+", " ",
            q, flags=re.IGNORECASE,
        )
        period = parse_period(main_text) or parse_period(question) or dict(FULL_PERIOD)
        as_of = parse_as_of(question) or dict(FULL_PERIOD)
        payment_period = parse_payment_period(question) or dict(FULL_PERIOD)
        event_period = parse_event_period(question)
        return {
            "org": self._orgs(question),
            "period": period,
            "as_of": as_of,
            "payment_period": payment_period,
            "event_period": event_period,
            "product": self._products(question),
            "warehouse": self._warehouses(question),
            "party": self._party_ids(question),
            "employee": self._employee_ids(question),
            "order": self._order_ids(question),
            "limit": parse_limit(question, default=200),
            "month": self._month(question),
            "group": self.index.resolve_group(question) or [],
            "message": [],
        }

    # -- follow-up context ----------------------------------------------
    def rebind(self, previous: BoundQuestion, question: str) -> BoundQuestion:
        """Apply a pure period refinement to the previous turn of this session."""
        if previous.status != "ok" or previous.intent is None:
            return BoundQuestion(question, "clarification",
                                 message="Нет предыдущего вопроса в этой сессии для уточнения периода.")
        q = raw_lower(question)
        explicit = parse_period(question)
        if explicit is not None:
            new_period = explicit
        else:
            # Relative "предыдущий/прошлый месяц": shift the relevant previous
            # period if it was a single month, otherwise use previous calendar month.
            if previous.task in {"complaints", "address_change", "unsigned_sender"}:
                base = previous.canonical_slots.get("event_period")
            elif previous.task in {"debt_without_payments", "debt_with_payments"}:
                base = previous.canonical_slots.get("payment_period")
            elif previous.task == "stock":
                base = previous.canonical_slots.get("as_of")
            elif previous.task == "birthdays":
                # birthdays use month number; handled below
                base = None
            else:
                base = previous.canonical_slots.get("period")
            if previous.task == "birthdays":
                if base is not None and previous.intent.slots.get("month"):
                    prev_month = int(previous.intent.slots["month"])
                    new_month = 12 if prev_month == 1 else prev_month - 1
                else:
                    new_month = 12 if TODAY.month == 1 else TODAY.month - 1
                slots = dict(previous.canonical_slots)
                slots["month"] = new_month
                intent = SemanticIntent(
                    task=previous.intent.task, slots=dict(slots),
                    checks=list(previous.intent.checks),
                    requested_fields=list(previous.intent.requested_fields),
                    meta=dict(previous.intent.meta),
                )
                return BoundQuestion(question, "ok", previous.task, previous.program_name,
                                     slots, intent)
            new_period = previous_month_period(base)
        slots = dict(previous.canonical_slots)
        # Update only period-bearing slots; entity filters and limit stay from
        # the same session's previous turn.
        if previous.task in {"complaints", "address_change", "unsigned_sender"}:
            slots["event_period"] = new_period
        elif previous.task in {"debt_without_payments", "debt_with_payments"}:
            slots["payment_period"] = new_period
            slots["period"] = new_period
        elif previous.task == "stock":
            slots["as_of"] = {"start": new_period["start"], "end": new_period["end"]}
        elif previous.task in {"revenue", "gross_profit", "markup", "margin",
                               "salary", "reconciliation", "orders_by_person",
                               "largest_order", "debt"}:
            slots["period"] = new_period
        else:
            slots["period"] = new_period
            slots["event_period"] = new_period
        intent = SemanticIntent(
            task=previous.intent.task, slots=dict(slots),
            checks=list(previous.intent.checks),
            requested_fields=list(previous.intent.requested_fields),
            meta=dict(previous.intent.meta),
        )
        return BoundQuestion(question, "ok", previous.task, previous.program_name,
                             slots, intent)

    # -- main ------------------------------------------------------------
    def bind(self, question: str) -> BoundQuestion:
        sanitized = sanitize_question(question)
        if not sanitized:
            return BoundQuestion(question, "clarification",
                                 message="Задайте вопрос по данным компании.")
        question_original = question
        question = sanitized
        q = raw_lower(question)
        slots = self._default_slots(question)

        if not q.strip():
            return BoundQuestion(question_original, "clarification",
                                 message="Задайте вопрос по данным компании.")

        # --- Text/work tasks -------------------------------------------
        if re.search(r"сч[её]т|счет", q) and re.search(r"письм|собер|выстав|сформир|позиц", q):
            return self._bind_invoice(question, q, slots)

        if re.search(r"напомин", q):
            return self._bind_reminder(question, q, slots)

        if re.search(r"неподписанн|без\s+подписи", q):
            return self._bind_unsigned(question, q, slots)

        if re.search(r"жаловал|жалоб", q):
            prog = "complaints_list"
            checks = [
                {"kind": "relation", "name": "events"},
                {"kind": "filter", "relation": "events", "field": "event_type",
                 "op": "eq", "value": "delivery_delay_complaint"},
                {"kind": "filter", "relation": "events", "field": "event_date",
                 "op": "in_period", "slot": "event_period", "exclusive_sources": True},
                {"kind": "filter", "relation": "events", "field": "direction",
                 "op": "eq", "value": "входящее"},
                {"kind": "output_exact", "fields": ["заказ", "контрагент"]},
                {"kind": "output_shape", "shape": "records"},
            ]
            return self._ok(question, "complaints", prog, slots, checks)

        if re.search(r"адрес\w*\s+доставк", q) and re.search(r"просил|уточнить|сменить|измен|прислал|кто", q):
            prog = "address_requests"
            checks = [
                {"kind": "relation", "name": "events"},
                {"kind": "filter", "relation": "events", "field": "event_type",
                 "op": "eq", "value": "address_request"},
                {"kind": "filter", "relation": "events", "field": "event_date",
                 "op": "in_period", "slot": "event_period", "exclusive_sources": True},
                {"kind": "output_exact", "fields": ["заказ", "контрагент", "адрес"]},
                {"kind": "output_contains", "columns": ["new_address"]},
                {"kind": "output_shape", "shape": "records"},
            ]
            return self._ok(question, "address_change", prog, slots, checks)

        if re.search(r"задвоен|дубл|две\s+карточк|объединить\s+как\s+дубл|одинаков\w*\s+карточк", q):
            prog = "duplicates"
            checks = [
                {"kind": "relation", "name": "duplicate_candidates"},
                {"kind": "filter", "field": "same_phone", "op": "eq", "value": 1},
                {"kind": "filter", "field": "same_surname", "op": "eq", "value": 1},
                {"kind": "filter", "field": "same_initial", "op": "eq", "value": 1},
                {"kind": "output_exact", "fields": ["код_1", "код_2"]},
                {"kind": "output_shape", "shape": "records"},
            ]
            return self._ok(question, "duplicates", prog, slots, checks)

        if re.search(r"поздрав|день\s+рожд|дни\s+рожд|дню\s+рожд|дата\s+рожд|даты\s+рожд", q):
            return self._bind_birthdays(question, q, slots)

        # --- Salary / employees ----------------------------------------
        if re.search(r"начислен|зарплат|зарплате|выдан\w*\s+на\s+руки|на\s+руки|ндфл|удержан|оклад", q):
            return self._bind_salary(question, q, slots)

        # --- Reconciliation --------------------------------------------
        if re.search(r"акт\s+сверк|сверк", q):
            return self._bind_reconciliation(question, q, slots)

        # --- Debtor family ---------------------------------------------
        if re.search(r"долг|должник|задолженност|\bдолж(?:ен|на|но|ны)\b", q):
            return self._bind_debt(question, q, slots)

        # --- Order number / contact lookup -----------------------------
        if extract_order_number(question):
            return self._bind_order_question(question, q, slots)

        # --- Largest order ---------------------------------------------
        if re.search(r"самый\s+крупн|наибольш|крупнейш|максимальн", q) and "заказ" in q:
            return self._bind_largest_order(question, q, slots)

        # --- Orders by person ------------------------------------------
        if "заказ" in q and (slots["party"] or re.search(r"заказы\s+у|были\s+у|клиент|контрагент", q)):
            return self._bind_orders_person(question, q, slots)

        # --- Party lookups ---------------------------------------------
        if re.search(r"телефон|почт|email|e-mail|контакт|с\s+кем\s+связаться|кому\s+принадлеж|чей\s+это|кто\s+это", q):
            return self._bind_party_lookup(question, q, slots)

        # --- Stock / shortage / purchases ------------------------------
        if re.search(r"нехватк|не\s+хватает|дефицит", q) or re.search(
            r"что\s+пора\s+закупать|что\s+закупить|пора\s+закупать|закупк|дозаказать|"
            r"(?:что|чего)\s+(?:нужно|надо)\s+закуп|докупить", q
        ):
            return self._bind_shortage(question, q, slots)

        if re.search(r"остаток|остатки|наличи", q) and re.search(r"склад|товар|позиц|остаток|остатки", q):
            return self._bind_stock(question, q, slots)

        # --- Accounting figures ----------------------------------------
        if re.search(r"выручк", q):
            return self._bind_revenue(question, q, slots)

        if re.search(r"валов\w*\s+прибыл|прибыл", q):
            return self._bind_gross_profit(question, q, slots)

        if re.search(r"наценк", q):
            return self._bind_margin(question, q, slots, "markup")

        if re.search(r"маржа|маржинальн|маржинальност|рентабельн", q):
            return self._bind_margin(question, q, slots, "margin")

        return BoundQuestion(
            question, "unsupported",
            message="Не удалось определить поддерживаемую учётную задачу. Уточните формулировку.",
        )

    # -- task builders ---------------------------------------------------
    def _ok(self, question: str, task: str, program: str, slots: dict[str, Any],
            checks: list[dict[str, Any]], notes: list[str] | None = None,
            requested_fields: list[str] | None = None) -> BoundQuestion:
        intent = SemanticIntent(
            task=task, slots=dict(slots), checks=checks,
            requested_fields=requested_fields or [],
        )
        return BoundQuestion(question, "ok", task, program, dict(slots), intent,
                             notes=notes or [])

    def _bind_revenue(self, question: str, q: str, slots: dict[str, Any]) -> BoundQuestion:
        if re.search(r"по\s+организац|в\s+разрезе\s+организац", q):
            prog = "revenue_by_org"
            checks = [
                {"kind": "relation", "name": "sales"},
                {"kind": "filter", "relation": "sales", "field": "date",
                 "op": "in_period", "slot": "period", "exclusive_sources": True},
                {"kind": "filter", "relation": "sales", "field": "org_id",
                 "op": "in_slot", "slot": "org"},
                {"kind": "aggregate", "relation": "sales", "fn": "sum",
                 "field": "amount", "alias": "revenue"},
                {"kind": "output_exact", "fields": ["организация", "выручка"]},
                {"kind": "output_shape", "shape": "records"},
            ]
        else:
            prog = "revenue_total"
            checks = [
                {"kind": "relation", "name": "sales"},
                {"kind": "filter", "relation": "sales", "field": "date",
                 "op": "in_period", "slot": "period", "exclusive_sources": True},
                {"kind": "filter", "relation": "sales", "field": "org_id",
                 "op": "in_slot", "slot": "org"},
                {"kind": "aggregate", "relation": "sales", "fn": "sum",
                 "field": "amount", "alias": "revenue", "no_group": True},
                {"kind": "output_exact", "fields": ["revenue"]},
                {"kind": "output_shape", "shape": "scalar"},
            ]
        return self._ok(question, "revenue", prog, slots, checks)

    def _bind_gross_profit(self, question: str, q: str, slots: dict[str, Any]) -> BoundQuestion:
        prog = "gross_profit_total"
        checks = [
            {"kind": "relation", "name": "sale_lines"},
            {"kind": "filter", "relation": "sale_lines", "field": "date",
             "op": "in_period", "slot": "period", "exclusive_sources": True},
            {"kind": "filter", "relation": "sale_lines", "field": "org_id",
             "op": "in_slot", "slot": "org"},
            {"kind": "aggregate", "relation": "sale_lines", "fn": "sum",
             "field": "profit", "alias": "profit", "no_group": True},
            {"kind": "output_exact", "fields": ["profit"]},
            {"kind": "output_shape", "shape": "scalar"},
        ]
        return self._ok(question, "gross_profit", prog, slots, checks)

    def _bind_margin(self, question: str, q: str, slots: dict[str, Any], kind: str) -> BoundQuestion:
        if kind == "markup":
            prog = "markup_percent"
            field = "markup"
            template_check = ["markup"]
        else:
            prog = "margin_percent"
            field = "margin"
            template_check = ["margin"]
        checks = [
            {"kind": "relation", "name": "sale_lines"},
            {"kind": "filter", "relation": "sale_lines", "field": "date",
             "op": "in_period", "slot": "period", "exclusive_sources": True},
            {"kind": "filter", "relation": "sale_lines", "field": "org_id",
             "op": "in_slot", "slot": "org"},
            {"kind": "aggregate", "relation": "sale_lines", "fn": "sum",
             "field": "line_amount", "alias": "revenue"},
            {"kind": "aggregate", "relation": "sale_lines", "fn": "sum",
             "field": "cost", "alias": "cost"},
            {"kind": "output_exact", "fields": template_check},
            {"kind": "output_shape", "shape": "scalar"},
        ]
        return self._ok(question, kind, prog, slots, checks)

    def _bind_stock(self, question: str, q: str, slots: dict[str, Any]) -> BoundQuestion:
        product_ids, product_status = self._product_status(question)
        if product_status == "ambiguous":
            return BoundQuestion(question, "clarification",
                                 message="Уточните номенклатуру: найдено несколько подходящих позиций.")
        if product_status == "ok":
            slots["product"] = product_ids
        if not slots["product"]:
            if re.search(r"остатки|список|все\s+позиц|по\s+товар|какие\s+остатк", q):
                slots["product"] = [p.entity_id for p in self.index.products if not p.deleted]
            else:
                return BoundQuestion(question, "clarification",
                                     message="Укажите товар или позицию для остатка.")
        if re.search(r"остатки|список|все\s+позиц|по\s+товар|какие\s+остатк", q):
            prog = "stock_balance_list"
            checks = [
                {"kind": "relation", "name": "stock_moves"},
                {"kind": "filter", "relation": "stock_moves", "field": "period",
                 "op": "before_period_end", "slot": "as_of", "exclusive_sources": True},
                {"kind": "filter", "relation": "stock_moves", "field": "nomenclature_id",
                 "op": "in_slot", "slot": "product"},
                {"kind": "filter", "relation": "stock_moves", "field": "warehouse_id",
                 "op": "in_slot", "slot": "warehouse"},
                {"kind": "aggregate", "relation": "stock_moves", "fn": "sum",
                 "field": "movement_qty", "alias": "balance"},
                {"kind": "output_exact", "fields": ["товар", "склад", "остаток", "единица"]},
                {"kind": "output_shape", "shape": "records"},
            ]
            return self._ok(question, "stock", prog, slots, checks)
        prog = "stock_balance_scalar"
        checks = [
            {"kind": "relation", "name": "stock_moves"},
            {"kind": "filter", "relation": "stock_moves", "field": "period",
             "op": "before_period_end", "slot": "as_of", "exclusive_sources": True},
            {"kind": "filter", "relation": "stock_moves", "field": "nomenclature_id",
             "op": "in_slot", "slot": "product"},
            {"kind": "filter", "relation": "stock_moves", "field": "warehouse_id",
             "op": "in_slot", "slot": "warehouse"},
            {"kind": "aggregate", "relation": "stock_moves", "fn": "sum",
             "field": "movement_qty", "alias": "balance", "no_group": True},
            {"kind": "output_exact", "fields": ["balance"]},
            {"kind": "output_shape", "shape": "scalar"},
        ]
        return self._ok(question, "stock", prog, slots, checks)

    def _bind_shortage(self, question: str, q: str, slots: dict[str, Any]) -> BoundQuestion:
        purchases = bool(re.search(
            r"что\s+пора\s+закупать|что\s+закупить|пора\s+закупать|закупк|дозаказать|"
            r"(?:что|чего)\s+(?:нужно|надо)\s+закуп|докупить", q
        ))
        prog = "purchases_list" if purchases else "shortage_list"
        checks = [
            {"kind": "relation", "name": "order_lines"},
            {"kind": "relation", "name": "stock_moves"},
            {"kind": "relation", "name": "sales"},
            {"kind": "anti_join", "left_relation": "order_lines", "right_relation": "sales"},
            {"kind": "filter", "relation": "order_lines", "field": "posted", "op": "eq", "value": 1},
            {"kind": "filter", "relation": "order_lines", "field": "deleted", "op": "eq", "value": 0},
            {"kind": "filter", "relation": "order_lines", "field": "status", "op": "in",
             "value": ["В работе", "Ожидает оплаты"]},
            {"kind": "filter", "relation": "order_lines", "field": "warehouse_id",
             "op": "in_slot", "slot": "warehouse"},
            {"kind": "filter", "relation": "stock_moves", "field": "period",
             "op": "before_period_end", "slot": "as_of", "exclusive_sources": True},
            {"kind": "aggregate", "relation": "order_lines", "fn": "sum",
             "field": "qty", "alias": "demand_qty"},
            {"kind": "aggregate", "relation": "stock_moves", "fn": "sum",
             "field": "movement_qty", "alias": "stock_qty"},
            {"kind": "filter", "field": "shortage", "op": "gt", "value": 0},
            {"kind": "output_shape", "shape": "records"},
        ]
        if purchases:
            checks.append({"kind": "relation", "name": "nomenclature"})
            checks.append({"kind": "output_exact",
                           "fields": ["товар", "склад", "нехватка", "цена_закупки", "сумма_закупки"]})
        else:
            checks.append({"kind": "output_exact", "fields": ["товар", "склад", "нехватка"]})
        return self._ok(question, "purchases" if purchases else "shortage", prog, slots, checks)

    def _bind_debt(self, question: str, q: str, slots: dict[str, Any]) -> BoundQuestion:
        without = bool(re.search(
            r"\bбез\s+(?:оплат|оплаты|платеж|платежей|поступлен)|"
            r"\bне\s+было\s+оплат|\bне\s+платил|\bнет\s+оплат", q
        ))
        with_pay = bool(re.search(
            r"\bс\s+оплатами|\bбыли\s+оплаты|\bкоторые\s+платили|"
            r"\bпроизводили\s+оплаты|\bимели\s+оплаты|\bоплачивал|"
            r"(?<!не\s)\bплатили\b", q
        )) and not without
        phone = bool(re.search(r"телефон", q))
        contact = bool(re.search(r"контакт|контактное\s+лицо|с\s+кем\s+(?:там\s+)?связаться", q))
        if re.search(r"без\s+телефон", q):
            phone = False
        if re.search(r"без\s+контакт", q):
            contact = False
        if re.search(r"с\s+кем\s+(?:там\s+)?связаться", q) and not re.search(r"без\s+телефон", q):
            contact = True
            phone = True
        party_ids, party_status = self._party_status(question)
        list_cues = bool(re.search(
            r"должник|кто\s+(?:из|должен|.*больше)|покажи|какие\s+(?:контрагент|покупател|клиент)|"
            r"список|все\s+|первые|первых|топ|из\s+контрагент|из\s+покупател",
            q,
        ))
        specific_cues = bool(re.search(
            r"долг\s+у\b|задолженност\w*\s+у\b|долг\s+(?:клиента|контрагента|покупателя|ип|ооо|физлица)|"
            r"задолженност\w*\s+(?:клиента|контрагента|покупателя|ип|ооо|физлица)",
            q,
        ))
        wants_specific_party = (specific_cues or (party_status != "none" and not list_cues)) and not without and not with_pay
        if wants_specific_party:
            if party_status == "ambiguous":
                return BoundQuestion(question, "clarification",
                                     message="Найдено несколько контрагентов с таким описанием; уточните, кто имеется в виду.")
            if party_status == "none":
                return BoundQuestion(question, "clarification",
                                     message="Контрагент не найден; уточните ФИО, название или телефон.")
            slots["party"] = party_ids
            prog = "debt_party"
            checks = [
                {"kind": "relation", "name": "sales"},
                {"kind": "relation", "name": "payments"},
                {"kind": "filter", "relation": "sales", "field": "party_id",
                 "op": "in_slot", "slot": "party"},
                {"kind": "filter", "relation": "payments", "field": "party_id",
                 "op": "in_slot", "slot": "party"},
                {"kind": "filter", "relation": "sales", "field": "date",
                 "op": "before_period_end", "slot": "as_of", "exclusive_sources": True},
                {"kind": "filter", "relation": "payments", "field": "date",
                 "op": "before_period_end", "slot": "as_of", "exclusive_sources": True},
                {"kind": "aggregate", "relation": "sales", "fn": "sum", "field": "amount"},
                {"kind": "aggregate", "relation": "payments", "fn": "sum", "field": "amount"},
                {"kind": "output_exact", "fields": ["контрагент", "долг"]},
                {"kind": "output_shape", "shape": "object"},
            ]
            return self._ok(question, "debt", prog, slots, checks)

        top = bool(re.search(
            r"кто\s+из\s+.*(?:больше\s+всех|сильнее\s+всех)|"
            r"кто\s+.*должен\s+больше\s+всех|"
            r"самый\s+(?:крупный\s+)?должник|"
            r"какой\s+контрагент\s+должен\s+больше\s+всех|"
            r"кто\s+должен\s+больше\s+всех",
            q,
        ))
        if without:
            prefix = "debt_without_payments"
        elif with_pay:
            prefix = "debt_with_payments"
        else:
            prefix = "top_debtor" if top else "debtors"
        if without or with_pay:
            suffix = "contact_phone" if (contact and phone) else (
                "contact" if contact else ("phone" if phone else "basic"))
            prog = f"{prefix}_{suffix}"
            if prog not in self._known_programs_placeholder():
                # Only basic/phone exist for with_period; handle based on name.
                if with_pay:
                    prog = f"{prefix}_{'phone' if phone else 'basic'}"
            fields = ["контрагент", "долг"]
            if contact:
                fields.append("контактное_лицо")
            if phone:
                fields.append("телефон")
            checks = self._debt_checks(without=without, with_pay=with_pay, phone=phone,
                                       contact=contact, top_object=False, fields=fields)
            return self._ok(question, "debt_without_payments" if without else "debt_with_payments",
                            prog, slots, checks)
        if top:
            suffix = "contact_phone" if (contact and phone) else (
                "contact" if contact else ("phone" if phone else "basic"))
            prog = f"top_debtor_{suffix}"
            fields = ["контрагент", "долг"]
            if contact:
                fields.append("контактное_лицо")
            if phone:
                fields.append("телефон")
            checks = self._debt_checks(without=False, with_pay=False, phone=phone,
                                       contact=contact, top_object=True, fields=fields)
            return self._ok(question, "debt", prog, slots, checks)
        suffix = "contact_phone" if (contact and phone) else (
            "contact" if contact else ("phone" if phone else "basic"))
        prog = f"debtors_{suffix}"
        fields = ["контрагент", "долг"]
        if contact:
            fields.append("контактное_лицо")
        if phone:
            fields.append("телефон")
        checks = self._debt_checks(without=False, with_pay=False, phone=phone,
                                   contact=contact, top_object=False, fields=fields)
        return self._ok(question, "debt", prog, slots, checks)

    @staticmethod
    def _known_programs_placeholder() -> set[str]:
        return set()

    def _debt_checks(self, *, without: bool, with_pay: bool, phone: bool, contact: bool,
                     top_object: bool, fields: list[str]) -> list[dict[str, Any]]:
        checks: list[dict[str, Any]] = [
            {"kind": "relation", "name": "sales"},
            {"kind": "relation", "name": "payments"},
            {"kind": "filter", "relation": "sales", "field": "date",
             "op": "before_period_end", "slot": "as_of", "exclusive_sources": True},
            {"kind": "filter", "relation": "payments", "field": "date",
             "op": "before_period_end", "slot": "as_of", "exclusive_sources": True},
            {"kind": "filter", "relation": "sales", "field": "org_id",
             "op": "in_slot", "slot": "org"},
            {"kind": "filter", "relation": "payments", "field": "org_id",
             "op": "in_slot", "slot": "org"},
            {"kind": "filter", "field": "debt", "op": "gt", "value": 0},
            {"kind": "aggregate", "relation": "sales", "fn": "sum", "field": "amount"},
            {"kind": "aggregate", "relation": "payments", "fn": "sum", "field": "amount"},
            {"kind": "output_exact", "fields": fields},
            {"kind": "output_shape", "shape": "object" if top_object else "records"},
        ]
        if phone or contact:
            checks.append({"kind": "relation", "name": "counterparties"})
        if phone:
            checks.append({"kind": "output_contains", "columns": ["phone_norm"]})
        if contact:
            checks.append({"kind": "output_contains", "columns": ["contact_clean"]})
        if without:
            checks += [
                {"kind": "filter", "relation": "payments", "field": "date",
                 "op": "in_period", "slot": "payment_period", "exclusive_sources": True},
                {"kind": "anti_join", "right_relation": "payments"},
            ]
        if with_pay:
            checks += [
                {"kind": "filter", "relation": "payments", "field": "date",
                 "op": "in_period", "slot": "payment_period", "exclusive_sources": True},
                {"kind": "join", "right_relation": "payments"},
            ]
        return checks

    def _bind_reconciliation(self, question: str, q: str, slots: dict[str, Any]) -> BoundQuestion:
        party_ids, party_status = self._party_status(question)
        if party_status == "ambiguous":
            return BoundQuestion(question, "clarification",
                                 message="Найдено несколько контрагентов для акта сверки; уточните запись.")
        if party_status != "ok":
            return BoundQuestion(question, "clarification",
                                 message="Укажите контрагента или ИП для акта сверки.")
        slots["party"] = party_ids
        if not slots["party"]:
            return BoundQuestion(question, "clarification",
                                 message="Укажите контрагента или ИП для акта сверки.")
        prog = "reconciliation"
        checks = [
            {"kind": "relation", "name": "sales"},
            {"kind": "relation", "name": "payments"},
            {"kind": "relation", "name": "counterparties"},
            {"kind": "filter", "relation": "sales", "field": "party_id",
             "op": "in_slot", "slot": "party"},
            {"kind": "filter", "relation": "payments", "field": "party_id",
             "op": "in_slot", "slot": "party"},
            {"kind": "filter", "relation": "sales", "field": "date",
             "op": "before_period_start", "slot": "period", "exclusive_sources": True},
            {"kind": "filter", "relation": "payments", "field": "date",
             "op": "before_period_start", "slot": "period", "exclusive_sources": True},
            {"kind": "filter", "relation": "sales", "field": "date",
             "op": "in_period", "slot": "period", "exclusive_sources": True},
            {"kind": "filter", "relation": "payments", "field": "date",
             "op": "in_period", "slot": "period", "exclusive_sources": True},
            {"kind": "output_exact", "fields": [
                "контрагент", "входящий_остаток", "реализации", "оплаты", "исходящий_остаток"]},
            {"kind": "output_shape", "shape": "object"},
        ]
        return self._ok(question, "reconciliation", prog, slots, checks)

    def _bind_salary(self, question: str, q: str, slots: dict[str, Any]) -> BoundQuestion:
        emp_ids, emp_status = self._employee_status(question)
        if emp_status == "ambiguous":
            return BoundQuestion(question, "clarification",
                                 message="Найдено несколько сотрудников с таким описанием; уточните ФИО.")
        if emp_status == "ok":
            slots["employee"] = emp_ids
        # Never widen a named or unresolved employee to the company's payroll.
        total = bool(re.search(r"всего|всем\s+сотрудник|по\s+организац|фонд|общ(?:ая|ий|ее|ую)\b", q))
        if emp_status == "ok":
            include_ndfl = bool(re.search(r"ндфл|удержан|налог", q))
            prog = "salary_employee_full" if include_ndfl else "salary_employee"
            fields = ["начислено"] + (["ндфл"] if include_ndfl else []) + ["на_руки"]
            checks = [
                {"kind": "relation", "name": "payroll"},
                {"kind": "filter", "relation": "payroll", "field": "employee_id",
                 "op": "in_slot", "slot": "employee"},
                {"kind": "filter", "relation": "payroll", "field": "date" if False else "period",
                 "op": "in_period", "slot": "period", "exclusive_sources": True},
                {"kind": "filter", "relation": "payroll", "field": "org_id",
                 "op": "in_slot", "slot": "org"},
                {"kind": "aggregate", "relation": "payroll", "fn": "sum", "field": "accrued"},
                {"kind": "aggregate", "relation": "payroll", "fn": "sum", "field": "payout"},
                {"kind": "output_exact", "fields": fields},
                {"kind": "output_shape", "shape": "object"},
            ]
            if include_ndfl:
                checks.insert(-2, {"kind": "aggregate", "relation": "payroll",
                                   "fn": "sum", "field": "ndfl"})
            return self._ok(question, "salary", prog, slots, checks)
        if not slots["employee"] and slots["party"]:
            # A name was mentioned but not found among employees -> do not fall back to all.
            return BoundQuestion(question, "clarification",
                                 message="Сотрудник не найден или указан неоднозначно.")
        if not total or re.search(r"\bу\s+|сотрудник(?:а|у|е)\s+", q):
            return BoundQuestion(question, "clarification",
                                 message="Укажите ФИО сотрудника.")
        prog = "salary_total"
        checks = [
            {"kind": "relation", "name": "payroll"},
            {"kind": "filter", "relation": "payroll", "field": "period",
             "op": "in_period", "slot": "period", "exclusive_sources": True},
            {"kind": "filter", "relation": "payroll", "field": "org_id",
             "op": "in_slot", "slot": "org"},
            {"kind": "aggregate", "relation": "payroll", "fn": "sum", "field": "accrued"},
            {"kind": "aggregate", "relation": "payroll", "fn": "sum", "field": "ndfl"},
            {"kind": "aggregate", "relation": "payroll", "fn": "sum", "field": "payout"},
            {"kind": "output_exact", "fields": ["начислено", "ндфл", "на_руки"]},
            {"kind": "output_shape", "shape": "object"},
        ]
        return self._ok(question, "salary", prog, slots, checks)

    def _bind_orders_person(self, question: str, q: str, slots: dict[str, Any]) -> BoundQuestion:
        party_ids, party_status = self._party_status(question)
        if party_status == "ambiguous":
            return BoundQuestion(question, "clarification",
                                 message="Найдено несколько клиентов с таким описанием; уточните, о ком речь.")
        if party_status != "ok":
            return BoundQuestion(question, "clarification",
                                 message="Не удалось однозначно определить клиента.")
        slots["party"] = party_ids
        if not slots["party"]:
            return BoundQuestion(question, "clarification",
                                 message="Не удалось однозначно определить клиента.")
        exclude_cancelled = bool(re.search(r"(?:кроме|без|исключая)\s+отмен", q))
        prog = "orders_by_person_exclude_cancelled" if exclude_cancelled else "orders_by_person"
        checks = [
            {"kind": "relation", "name": "orders"},
            {"kind": "filter", "relation": "orders", "field": "party_id",
             "op": "in_slot", "slot": "party"},
            {"kind": "filter", "relation": "orders", "field": "posted", "op": "eq", "value": 1},
            {"kind": "filter", "relation": "orders", "field": "deleted", "op": "eq", "value": 0},
            {"kind": "filter", "relation": "orders", "field": "date",
             "op": "in_period", "slot": "period", "exclusive_sources": True},
            {"kind": "output_exact", "fields": ["заказ", "сумма"]},
            {"kind": "output_shape", "shape": "records"},
        ]
        if exclude_cancelled:
            checks.append({"kind": "filter", "relation": "orders", "field": "status",
                           "op": "ne", "value": "Отменён"})
        return self._ok(question, "orders_by_person", prog, slots, checks)

    def _bind_largest_order(self, question: str, q: str, slots: dict[str, Any]) -> BoundQuestion:
        if re.search(r"организац|юрлиц|юридическ", q):
            role = "legal"
        elif re.search(r"физическ|физлиц", q):
            role = "individual"
        elif re.search(r"\bип\b|индивидуальн\w*\s+предпринимател", q):
            role = "ip"
        else:
            role = "any"
        with_contact = bool(re.search(r"с\s+кем|связаться|контакт|телефон", q))
        prog = f"largest_order_{role}_{'contact' if with_contact else 'basic'}"
        fields = ["контрагент", "заказ"] + (
            ["контактное_лицо", "телефон"] if with_contact else [])
        role_type = {"legal": "Юридическое лицо", "individual": "Физическое лицо",
                     "ip": "Индивидуальный предприниматель"}.get(role)
        checks: list[dict[str, Any]] = [
            {"kind": "relation", "name": "orders"},
            {"kind": "relation", "name": "counterparties"},
            {"kind": "filter", "relation": "orders", "field": "posted", "op": "eq", "value": 1},
            {"kind": "filter", "relation": "orders", "field": "deleted", "op": "eq", "value": 0},
            {"kind": "filter", "relation": "orders", "field": "date",
             "op": "in_period", "slot": "period", "exclusive_sources": True},
            {"kind": "output_exact", "fields": fields},
            {"kind": "output_shape", "shape": "object"},
        ]
        if role_type:
            checks.append({"kind": "filter", "field": "party_type", "op": "eq", "value": role_type})
        if with_contact:
            checks.append({"kind": "output_contains", "columns": ["contact_clean", "phone_norm"]})
        return self._ok(question, "largest_order", prog, slots, checks)

    def _bind_party_lookup(self, question: str, q: str, slots: dict[str, Any]) -> BoundQuestion:
        party_ids, party_status = self._party_status(question)
        if party_status == "ambiguous":
            return BoundQuestion(question, "clarification",
                                 message="Найдено несколько контрагентов; уточните запись.")
        if party_status != "ok":
            return BoundQuestion(question, "clarification",
                                 message="Не удалось однозначно определить контрагента.")
        slots["party"] = party_ids
        if not slots["party"]:
            return BoundQuestion(question, "clarification",
                                 message="Не удалось однозначно определить контрагента.")
        wants_email = bool(re.search(r"почт|email|e-mail", q))
        # In a party-lookup task the word "телефон" is usually a requested
        # output field unless it is the lookup identifier itself.
        phone_identifier = bool(re.search(
            r"кому\s+принадлежит\s+телефон|чей\s+(?:это\s+)?телефон|"
            r"кто\s+.*по\s+телефону|найдите\s+.*по\s+телефону|"
            r"\bпо\s+телефону\b|\bс\s+телефоном\s*[+\d]|\bтелефон\s*[+\d]",
            q,
        ))
        wants_phone = ("телефон" in q and not phone_identifier) or bool(
            re.search(r"какой\s+(?:у\s+него\s+)?телефон|его\s+телефон|добав\w*\s+телефон", q)
        )
        wants_contact = bool(re.search(r"контакт|с\s+кем\s+(?:там\s+)?связаться", q))
        if re.search(r"без\s+телефон", q):
            wants_phone = False
        if re.search(r"без\s+контакт", q):
            wants_contact = False
        if re.search(r"с\s+кем\s+(?:там\s+)?связаться", q) and not re.search(r"без\s+телефон", q):
            wants_contact = True
            wants_phone = True
        if wants_contact and wants_phone and wants_email:
            prog = "party_full"
            fields = ["контрагент", "контактное_лицо", "телефон", "электронная_почта"]
        elif wants_contact and wants_phone:
            prog = "party_contact_phone"
            fields = ["контрагент", "контактное_лицо", "телефон"]
        elif wants_contact and wants_email:
            prog = "party_contact_email"
            fields = ["контрагент", "контактное_лицо", "электронная_почта"]
        elif wants_contact:
            prog = "party_contact"
            fields = ["контрагент", "контактное_лицо"]
        elif wants_email:
            prog = "party_email"
            fields = ["контрагент", "электронная_почта"]
        elif wants_phone:
            prog = "party_phone"
            fields = ["контрагент", "телефон"]
        else:
            prog = "party_name"
            fields = ["контрагент"]
        checks = [
            {"kind": "relation", "name": "counterparties"},
            {"kind": "filter", "relation": "counterparties", "field": "party_id",
             "op": "in_slot", "slot": "party"},
            {"kind": "output_exact", "fields": fields},
            {"kind": "output_shape", "shape": "object"},
        ]
        if "phone_norm" in [c for c in ()]:
            pass
        if wants_phone:
            checks.append({"kind": "output_contains", "columns": ["phone_norm"]})
        if wants_email:
            checks.append({"kind": "output_contains", "columns": ["email"]})
        if wants_contact:
            checks.append({"kind": "output_contains", "columns": ["contact_clean"]})
        return self._ok(question, "party_lookup", prog, slots, checks)

    def _bind_order_question(self, question: str, q: str, slots: dict[str, Any]) -> BoundQuestion:
        if not slots["order"]:
            return BoundQuestion(question, "clarification",
                                 message="Заказ с таким номером не найден.")
        wants_contact = bool(re.search(r"с\s+кем|связаться|контакт|телефон", q))
        if wants_contact:
            prog = "order_contact"
            fields = ["заказ", "контрагент", "контактное_лицо", "телефон"]
        else:
            prog = "order_info"
            fields = ["заказ", "контрагент", "сумма"]
        checks: list[dict[str, Any]] = [
            {"kind": "relation", "name": "orders"},
            {"kind": "filter", "relation": "orders", "field": "order_id",
             "op": "in_slot", "slot": "order"},
            {"kind": "output_exact", "fields": fields},
            {"kind": "output_shape", "shape": "object"},
        ]
        if wants_contact:
            checks.append({"kind": "relation", "name": "counterparties"})
            checks.append({"kind": "output_contains", "columns": ["contact_clean", "phone_norm"]})
        return self._ok(question, "order_lookup", prog, slots, checks)

    def _bind_birthdays(self, question: str, q: str, slots: dict[str, Any]) -> BoundQuestion:
        employees = bool(re.search(r"сотрудник|должност|коллег", q))
        phone = bool(re.search(r"телефон", q))
        if employees:
            prog = "birthdays_employees"
            fields = ["фио", "должность", "дата_рождения"]
            checks = [
                {"kind": "relation", "name": "employees"},
                {"kind": "filter", "relation": "employees", "field": "birth_month",
                 "op": "eq_slot", "slot": "month", "exclusive_sources": True},
                {"kind": "output_exact", "fields": fields},
                {"kind": "output_shape", "shape": "records"},
            ]
        else:
            prog = "birthdays_parties_phone" if phone else "birthdays_parties"
            fields = ["фио", "дата_рождения"] + (["телефон"] if phone else [])
            checks = [
                {"kind": "relation", "name": "counterparties"},
                {"kind": "filter", "relation": "counterparties", "field": "birth_month",
                 "op": "eq_slot", "slot": "month", "exclusive_sources": True},
                {"kind": "filter", "relation": "counterparties", "field": "deleted",
                 "op": "eq", "value": 0},
                {"kind": "output_exact", "fields": fields},
                {"kind": "output_shape", "shape": "records"},
            ]
            if phone:
                checks.append({"kind": "output_contains", "columns": ["phone_norm"]})
        return self._ok(question, "birthdays", prog, slots, checks)

    # -- text/work tasks delegated to local index ------------------------
    def _bind_invoice(self, question: str, q: str, slots: dict[str, Any]) -> BoundQuestion:
        if getattr(self.event_provider, "invoices_available", True) is False:
            return BoundQuestion(
                question, "index_unavailable",
                message="Локальный индекс писем недоступен; собрать счёт невозможно.",
            )
        resolver = getattr(self.event_provider, "find_invoice_messages", None)
        if resolver is None:
            return BoundQuestion(question, "unsupported",
                                 message="Индекс писем недоступен; счёт собрать нельзя.")
        messages = resolver(question)
        if not messages:
            return BoundQuestion(question, "clarification",
                                 message="Не удалось однозначно найти письмо клиента с заказом.")
        slots["message"] = messages
        prog = "invoice_list"
        checks = [
            {"kind": "relation", "name": "invoice_items"},
            {"kind": "filter", "relation": "invoice_items", "field": "message_id",
             "op": "in_slot", "slot": "message"},
            {"kind": "output_exact",
             "fields": ["товар", "количество", "единица", "цена", "сумма"]},
            {"kind": "output_shape", "shape": "records"},
        ]
        return self._ok(question, "invoice", prog, slots, checks)

    def _bind_reminder(self, question: str, q: str, slots: dict[str, Any]) -> BoundQuestion:
        order = self.index.resolve_order(question)
        if not order:
            # No order number: if a unique counterparty is named, use its
            # largest order with a positive outstanding balance locally.
            party_ids, party_status = self._party_status(question)
            if party_status == "ambiguous":
                return BoundQuestion(question, "clarification",
                                     message="Найдено несколько контрагентов; уточните, кому напоминание.")
            if party_status == "ok" and party_ids:
                from src.preprocessing.db import read_only_connection
                with read_only_connection(self.db_path) as con:
                    ph = ",".join("?" for _ in party_ids)
                    row = con.execute(
                        f'''WITH s AS (SELECT "ЗаказКлиента_Key" k, SUM("СуммаДокумента") v
                                      FROM "Document_РеализацияТоваровУслуг"
                                      WHERE "Posted"=1 AND "DeletionMark"=0 GROUP BY 1),
                                    p AS (SELECT "ЗаказКлиента_Key" k, SUM("СуммаДокумента") v
                                      FROM "Document_ПоступлениеДенежныхСредств"
                                      WHERE "Posted"=1 GROUP BY 1)
                             SELECT o."Ref_Key", o."Number" FROM "Document_ЗаказКлиента" o
                             LEFT JOIN s ON s.k=o."Ref_Key" LEFT JOIN p ON p.k=o."Ref_Key"
                             WHERE o."Posted"=1 AND o."DeletionMark"=0
                               AND o."Контрагент_Key" IN ({ph})
                               AND COALESCE(s.v,0)-COALESCE(p.v,0) > 0
                             ORDER BY COALESCE(s.v,0)-COALESCE(p.v,0) DESC, o."Number"
                             LIMIT 1''',
                        tuple(party_ids),
                    ).fetchone()
                if row:
                    order = {"order_id": row[0], "number": row[1]}
            if not order:
                return BoundQuestion(question, "clarification",
                                     message="Укажите номер заказа или однозначного должника для напоминания.")
        slots["order"] = [order["order_id"]]
        prog = "payment_reminder"
        checks = [
            {"kind": "relation", "name": "orders"},
            {"kind": "relation", "name": "sales"},
            {"kind": "relation", "name": "payments"},
            {"kind": "filter", "relation": "orders", "field": "order_id",
             "op": "in_slot", "slot": "order"},
            {"kind": "aggregate", "relation": "sales", "fn": "sum", "field": "amount"},
            {"kind": "aggregate", "relation": "payments", "fn": "sum", "field": "amount"},
            {"kind": "output_exact", "fields": ["заказ", "контрагент", "долг"]},
            {"kind": "output_shape", "shape": "object"},
        ]
        return self._ok(question, "reminder", prog, slots, checks)

    def _bind_unsigned(self, question: str, q: str, slots: dict[str, Any]) -> BoundQuestion:
        if getattr(self.event_provider, "events_available", True) is False:
            return BoundQuestion(
                question, "index_unavailable",
                message="Локальный индекс сообщений недоступен; ответ невозможен.",
            )
        resolver = getattr(self.event_provider, "resolve_unsigned", None)
        if resolver is not None:
            status, message = resolver(question)
            if status == "clarification":
                return BoundQuestion(question, "clarification", message=message)
            if status == "unsupported":
                return BoundQuestion(question, "unsupported", message=message)
        prog = "unsigned_sender"
        checks = [
            {"kind": "relation", "name": "events"},
            {"kind": "filter", "relation": "events", "field": "event_type",
             "op": "eq", "value": "unsigned_message"},
            {"kind": "filter", "relation": "events", "field": "event_date",
             "op": "in_period", "slot": "event_period", "exclusive_sources": True},
            {"kind": "output_exact", "fields": ["контрагент", "телефон"]},
            {"kind": "output_shape", "shape": "object"},
            {"kind": "output_contains", "columns": ["resolved_party_name", "resolved_phone"]},
        ]
        return self._ok(question, "unsigned_sender", prog, slots, checks)
