"""Independent semantic verification of selected cloud programs.

The verifier receives the original question (raw text), the locally bound
intent, and the selected program AST.  It checks structural claims from the
intent and separately re-derives critical conditions from the question text:
negation ("без оплат"), role-only filters ("только ..."), end-of-day
semantics ("на конец"), absence/request of contact fields, and the period
attached to each operation.  A valid-by-types but semantically wrong program
is rejected before any data is read.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from src.models.analyzer import ProgramAnalysis, analyze_program
from src.models.errors import SemanticVerificationError


@dataclass
class SemanticIntent:
    task: str
    slots: dict[str, Any] = field(default_factory=dict)
    checks: list[dict[str, Any]] = field(default_factory=list)
    requested_fields: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)


MONTH_STEMS = [
    ("январ", 1), ("феврал", 2), ("март", 3), ("апрел", 4), ("ма", 5),
    ("июн", 6), ("июл", 7), ("август", 8), ("сентябр", 9), ("октябр", 10),
    ("ноябр", 11), ("декабр", 12),
]
MONTH_RE = (
    r"(январ[ьяе]?|феврал[ьяе]?|март[ае]?|апрел[ьяе]?|ма[йяе]|июн[ьяе]?|"
    r"июл[ьяе]?|август[ае]?|сентябр[ьяе]?|октябр[ьяе]?|ноябр[ьяе]?|декабр[ьяе]?)"
)
MONTH_NOM = {
    1: "январь", 2: "февраль", 3: "март", 4: "апрель", 5: "май", 6: "июнь",
    7: "июль", 8: "август", 9: "сентябрь", 10: "октябрь", 11: "ноябрь", 12: "декабрь",
}


def _month_num(word: str) -> int | None:
    w = word.lower().replace("ё", "е")
    for stem, num in MONTH_STEMS:
        if w.startswith(stem):
            # resolve "ма" ambiguity: only май/мая/мае/маю
            if stem == "ма" and w not in {"май", "мая", "мае", "маю"}:
                continue
            return num
    return None


def _month_range(year: int, month: int) -> dict[str, str]:
    start = date(year, month, 1)
    end = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return {"start": f"{start.isoformat()}T00:00:00", "end": f"{end.isoformat()}T00:00:00"}


def _period_from_months(year: int, m1: int, m2: int) -> dict[str, str]:
    start = date(year, m1, 1)
    end = date(year + 1, 1, 1) if m2 == 12 else date(year, m2 + 1, 1)
    return {"start": f"{start.isoformat()}T00:00:00", "end": f"{end.isoformat()}T00:00:00"}


class SemanticVerifier:
    def verify(
        self,
        question: str,
        intent: SemanticIntent,
        bindings: dict[str, Any],
        program: dict[str, Any],
        analysis: ProgramAnalysis | None = None,
    ) -> list[str]:
        analysis = analysis or analyze_program(program)
        notes: list[str] = []
        self._check_intent_checks(intent, analysis, notes)
        self._check_independent_question(question, intent, bindings, analysis, notes)
        return notes

    # ------------------------------------------------------------------
    def _check_intent_checks(
        self, intent: SemanticIntent, analysis: ProgramAnalysis, notes: list[str]
    ) -> None:
        for check in intent.checks:
            kind = check.get("kind")
            if kind == "relation":
                if check["name"] not in analysis.relations:
                    raise SemanticVerificationError(f"Required relation missing: {check['name']}")
            elif kind == "forbid_relation":
                if check["name"] in analysis.relations:
                    raise SemanticVerificationError(f"Forbidden relation used: {check['name']}")
            elif kind == "slot_used":
                if check["slot"] not in analysis.slots:
                    raise SemanticVerificationError(f"Required slot not used: {check['slot']}")
            elif kind == "filter":
                ok = False
                for leaf in analysis.filter_leaves:
                    if leaf.field != check.get("field"):
                        continue
                    if check.get("op") is not None and leaf.op != check["op"]:
                        continue
                    if check.get("slot") is not None and leaf.slot != check["slot"]:
                        continue
                    if "value" in check and leaf.value != check["value"]:
                        continue
                    if check.get("relation") is not None:
                        rels = check["relation"] if isinstance(check["relation"], list) else [check["relation"]]
                        if not any(r in leaf.origins for r in rels):
                            continue
                        if check.get("exclusive_sources") and leaf.step_sources != frozenset(rels):
                            continue
                    if check.get("in_value") is not None:
                        val = check["in_value"]
                        if isinstance(leaf.value, list):
                            if val not in leaf.value:
                                continue
                        elif leaf.value != val:
                            continue
                    ok = True
                    break
                if not ok:
                    raise SemanticVerificationError(
                        f"Required filter missing/misapplied: {check}"
                    )
            elif kind == "aggregate":
                ok = False
                for agg in analysis.aggregates:
                    if agg.fn != check.get("fn"):
                        continue
                    if check.get("field") is not None and agg.field != check["field"]:
                        continue
                    if check.get("alias") is not None and agg.alias != check["alias"]:
                        continue
                    if check.get("relation") is not None and check["relation"] not in agg.origins:
                        continue
                    if check.get("no_group") and agg.group_by:
                        continue
                    ok = True
                    break
                if not ok:
                    raise SemanticVerificationError(f"Required aggregate missing: {check}")
            elif kind == "anti_join":
                ok = any(
                    check["right_relation"] in aj.right_sources
                    and (check.get("left_relation") is None or check["left_relation"] in aj.left_sources)
                    for aj in analysis.anti_joins
                )
                if not ok:
                    raise SemanticVerificationError(f"Required anti-join missing: {check}")
            elif kind == "join":
                ok = any(
                    check["right_relation"] in j.right_sources
                    and (check.get("left_relation") is None or check["left_relation"] in j.left_sources)
                    for j in analysis.joins
                )
                if not ok:
                    raise SemanticVerificationError(f"Required join missing: {check}")
            elif kind == "output_shape":
                if analysis.output_shape != check["shape"]:
                    raise SemanticVerificationError(
                        f"Output shape {analysis.output_shape!r} != {check['shape']!r}"
                    )
            elif kind == "output_exact":
                fields = set(analysis.output_aliases) if analysis.output_shape in {"object", "records"} else (
                    {analysis.output_scalar_field} if analysis.output_scalar_field else set()
                )
                if fields != set(check["fields"]):
                    raise SemanticVerificationError(
                        f"Output fields differ: {sorted(fields)} != {sorted(check['fields'])}"
                    )
            elif kind == "output_contains":
                columns = set(analysis.output_aliases.values()) if analysis.output_aliases else set()
                if analysis.output_scalar_field:
                    columns.add(analysis.output_scalar_field)
                missing = [c for c in check["columns"] if c not in columns]
                if missing:
                    raise SemanticVerificationError(f"Output misses fields: {missing}")
            elif kind == "output_forbids":
                columns = set(analysis.output_aliases.values()) if analysis.output_aliases else set()
                if analysis.output_scalar_field:
                    columns.add(analysis.output_scalar_field)
                present = [c for c in check["columns"] if c in columns]
                if present:
                    raise SemanticVerificationError(f"Output contains forbidden fields: {present}")
            elif kind == "hook":
                # Custom python hook registered by binder is never trusted to
                # read data; it only inspects analysis.  Not used in MVP.
                raise SemanticVerificationError("Unsupported semantic hook check")
            else:
                raise SemanticVerificationError(f"Unknown semantic check kind: {kind}")

    # ------------------------------------------------------------------
    def _check_independent_question(
        self,
        question: str,
        intent: SemanticIntent,
        bindings: dict[str, Any],
        analysis: ProgramAnalysis,
        notes: list[str],
    ) -> None:
        q = " ".join(question.lower().replace("ё", "е").split())
        # 1. Negation "без оплат" must be applied to payments with the bound period.
        without_payments = bool(re.search(
            r"\bбез\s+(?:оплат|оплаты|платеж|платежей|поступлен)|"
            r"\bне\s+было\s+оплат|\bне\s+платил|\bнет\s+оплат",
            q,
        ))
        with_payments = bool(re.search(
            r"\bс\s+оплатами|\bбыли\s+оплаты|\bкоторые\s+платили|"
            r"\bпроизводили\s+оплаты|\bимели\s+оплаты",
            q,
        ))
        if without_payments and intent.task != "debt_without_payments":
            # Only debt compositions define this pattern; another task must not
            # silently drop the negation.
            raise SemanticVerificationError(
                "Question contains payment negation but selected program is not a negation branch"
            )
        if without_payments:
            if "payment_period" not in bindings:
                raise SemanticVerificationError("Payment period binding missing")
            filtered_payment_steps = {
                leaf.step for leaf in analysis.filter_leaves
                if leaf.slot == "payment_period" and leaf.field == "date"
                and leaf.op == "in_period" and leaf.origins == frozenset({"payments"})
            }
            if not filtered_payment_steps:
                raise SemanticVerificationError(
                    "Negation 'без оплат' requires payments filtered by payment_period"
                )
            ok = False
            for aj in analysis.anti_joins:
                if "payments" in aj.right_sources and (aj.right_steps & filtered_payment_steps):
                    ok = True
                    break
            if not ok:
                raise SemanticVerificationError(
                    "Negation 'без оплат' is not applied as an anti-join of period payments"
                )
            notes.append("negation: payments excluded by payment_period via anti_join")
        if with_payments:
            if intent.task not in {"debt_with_payments"}:
                raise SemanticVerificationError(
                    "Question requires positive payment activity branch but selected program differs"
                )
            filtered_payment_steps = {
                leaf.step for leaf in analysis.filter_leaves
                if leaf.slot == "payment_period" and leaf.field == "date"
                and leaf.op == "in_period" and leaf.origins == frozenset({"payments"})
            }
            ok = any(
                "payments" in j.right_sources and (j.right_steps & filtered_payment_steps)
                for j in analysis.joins
            )
            if not ok:
                raise SemanticVerificationError(
                    "Period payment activity is not joined into positive debtors branch"
                )
            notes.append("positive payment activity: payments filtered by payment_period joined")

        # 2. Period attached to the payment exclusion must match text "без оплат за <month> <year>".
        m = re.search(
            rf"без\s+(?:оплат|оплаты|платеж\w*|поступлен\w*)\s+за\s+{MONTH_RE}\s+(\d{{4}})",
            q,
        )
        if m:
            month = _month_num(m.group(1))
            year = int(m.group(2))
            expected = _month_range(year, month)  # type: ignore[arg-type]
            bound = bindings.get("payment_period")
            if bound != expected:
                raise SemanticVerificationError(
                    "payment_period binding does not match period in 'без оплат за ...'"
                )

        # 3. Main period "за <month> <year>" or "за <m1>–<m2> <year>".
        if "без оплат" not in q and "без платеж" not in q:
            mrange = re.search(
                rf"(?:за|с)\s+{MONTH_RE}\s*[-–—]\s*{MONTH_RE}\s+(\d{{4}})", q
            )
            if mrange:
                m1, m2 = _month_num(mrange.group(1)), _month_num(mrange.group(2))
                expected = _period_from_months(int(mrange.group(3)), m1, m2)  # type: ignore[arg-type]
                for slot_name in ("period", "debt_period", "event_period"):
                    if slot_name in bindings and bindings[slot_name] != expected:
                        raise SemanticVerificationError(
                            f"{slot_name} binding does not match period range in question"
                        )
            else:
                with_period = re.search(rf"(?:с\s+{MONTH_RE}\s+по\s+{MONTH_RE}|за)\s+{MONTH_RE}\s+(\d{{4}})", q)
                if with_period:
                    # Extract the month following 'за' or 'по' correctly.
                    mm = re.search(rf"(?:за|по)\s+{MONTH_RE}\s+(\d{{4}})", q)
                    if mm:
                        month = _month_num(mm.group(1))
                        expected = _month_range(int(mm.group(2)), month)  # type: ignore[arg-type]
                        for slot_name in ("period", "debt_period", "event_period"):
                            if slot_name in bindings and bindings[slot_name] != expected:
                                raise SemanticVerificationError(
                                    f"{slot_name} binding does not match month in question"
                                )

        # 4. "на конец дня <day> <month> <year>" as-of check.
        mdate = re.search(
            rf"на\s+конец\s+(?:дня\s+)?(\d{{1,2}})\s+{MONTH_RE}\s+(\d{{4}})", q
        )
        if not mdate:
            mdate = re.search(rf"на\s+(\d{{1,2}})\s+{MONTH_RE}\s+(\d{{4}})", q)
        if mdate or "на конец" in q or "по состоянию на" in q:
            if mdate:
                d = date(int(mdate.group(3)), _month_num(mdate.group(2)), int(mdate.group(1)))  # type: ignore[arg-type]
                expected_end = f"{(d + timedelta(days=1)).isoformat()}T00:00:00"
                slot = "as_of" if "as_of" in bindings else ("period" if "period" in bindings else None)
                if slot and bindings[slot].get("end") != expected_end:
                    raise SemanticVerificationError(
                        f"{slot} end does not match end-of-day date in question"
                    )
            has_end_condition = any(
                leaf.op == "before_period_end"
                and leaf.field in {"period", "date"}
                and leaf.slot in {"as_of", "period"}
                for leaf in analysis.filter_leaves
            )
            if not has_end_condition and analysis.relations & {"stock_moves", "sales", "payments"}:
                raise SemanticVerificationError(
                    "End-of-day semantics require a before-period-end filter on the date field"
                )
            notes.append("as-of date condition verified")

        # 5. Role filters ("только ...", specific buyer role phrases).
        role_map = [
            (r"только\s+(?:организац|юридическ|юрлиц)", "Юридическое лицо"),
            (r"только\s+(?:физлиц|физическ)", "Физическое лицо"),
            (r"только\s+(?:ип\b|индивидуальн)", "Индивидуальный предприниматель"),
            (r"покупателя-организац|организации-покупателя|покупатель-организац", "Юридическое лицо"),
            (r"покупателя-физическ|покупатель-физическ|покупателя-физлиц", "Физическое лицо"),
        ]
        for pattern, expected_type in role_map:
            if re.search(pattern, q):
                ok = any(
                    leaf.field in {"party_type", "type"}
                    and (
                        leaf.value == expected_type
                        or (isinstance(leaf.value, list) and expected_type in leaf.value)
                    )
                    for leaf in analysis.filter_leaves
                )
                if not ok:
                    raise SemanticVerificationError(
                        f"Role filter {expected_type!r} required by question is missing"
                    )
                notes.append(f"role filter verified: {expected_type}")

        # 6. Exclusion of cancelled orders when explicitly requested.
        if re.search(r"(?:кроме|без|исключая)\s+отмен", q):
            ok = any(
                leaf.field == "status"
                and (
                    (leaf.op in {"ne", "not_in"} and (
                        leaf.value == "Отменён"
                        or (isinstance(leaf.value, list) and "Отменён" in leaf.value)
                    ))
                )
                for leaf in analysis.filter_leaves
            )
            if not ok:
                raise SemanticVerificationError(
                    "Cancelled-order exclusion explicitly requested but not applied"
                )
            notes.append("cancelled-order exclusion verified")

        # 7. Requested/forbidden contact fields must match program output.
        output_columns = set(analysis.output_aliases.values()) if analysis.output_aliases else set()
        output_names = set(analysis.output_aliases.keys()) if analysis.output_aliases else set()
        if analysis.output_scalar_field:
            output_columns.add(analysis.output_scalar_field)
            output_names.add(analysis.output_scalar_field)
        has_phone_output = bool(
            output_columns & {"phone", "phone_norm", "resolved_phone"}
            or any("телефон" in n.lower() for n in output_names)
        )
        clauses = [c.strip() for c in re.split(r"[.!?]+", q) if c.strip()]
        phone_identifier_only = bool(re.search(
            r"кому\s+принадлежит\s+телефон|чей\s+(?:это\s+)?телефон|"
            r"кто\s+.*по\s+телефону|найдите\s+.*по\s+телефону", q
        ))
        phone_requested = False
        for clause in clauses:
            if "телефон" in clause:
                if re.search(r"кому\s+принадлежит\s+телефон|чей\s+(?:это\s+)?телефон", clause) and not re.search(
                    r"какой|каков|укаж|назови|дай|добав|покаж|его\s+телефон", clause
                ):
                    continue
                if re.search(r"\bс\s+телефоном\s*[+\d]|\bтелефон\s*[+\d]", clause) and not re.search(
                    r"какой|каков|укаж|назови|дай|добав|покаж|его\s+телефон", clause
                ):
                    continue
                if re.search(
                    r"(?:какой|каков\w*|укаж\w*|назови\w*|дай\w*|добав\w*|покаж\w*|"
                    r"вывед\w*|нужен|нужн\w*)[^.!?]*телефон|"
                    r"\bего\s+телефон\b|\bих\s+телефон\b|"
                    r"с\s+телефоном|номер\s+телефона|телефон\s+(?:у|контрагента|клиента|покупател)",
                    clause,
                ):
                    phone_requested = True
        if phone_identifier_only and "добавь" not in q and not re.search(
            r"какой\s+(?:у\s+него\s+)?телефон", q
        ):
            # "какой телефон" still requests output; pure identifier lookup does not.
            if not re.search(r"(?:назови|укаж|дай|добав|покаж)\w*[^.!?]*телефон", q):
                phone_requested = False
        phone_forbidden = bool(re.search(r"без\s+телефон|не\s+показыва\w*\s+телефон", q))
        if phone_forbidden:
            if has_phone_output:
                raise SemanticVerificationError("Phone field present although question forbids it")
        elif phone_requested:
            if not has_phone_output:
                raise SemanticVerificationError("Question asks for phone but program output lacks it")
        has_contact_output = bool(
            output_columns & {"contact", "contact_clean"}
            or any("контакт" in n.lower() for n in output_names)
        )
        contact_requested = bool(re.search(r"контакт|с\s+кем\s+(?:там\s+)?связаться", q))
        if contact_requested:
            if not has_contact_output:
                raise SemanticVerificationError("Question asks for contact person but output lacks it")
            if "с кем" in q and not has_phone_output:
                raise SemanticVerificationError("Question 'с кем связаться' requires phone output")
        has_email_output = bool(
            "email" in output_columns or any("почт" in n.lower() or "email" in n.lower() for n in output_names)
        )
        email_requested = bool(re.search(r"электронн\w*\s+почт|email|e-mail", q))
        if email_requested and not has_email_output:
            raise SemanticVerificationError("Question asks for email but output lacks it")

        # 8. Text/event family checks derived independently from question.
        if re.search(r"жаловал|жалоб", q):
            if "events" not in analysis.relations:
                raise SemanticVerificationError("Complaint question requires verified event index relation")
            ok = any(
                leaf.field == "event_type"
                and (
                    leaf.value == "delivery_delay_complaint"
                    or (isinstance(leaf.value, list) and "delivery_delay_complaint" in leaf.value)
                )
                for leaf in analysis.filter_leaves
            )
            if not ok:
                raise SemanticVerificationError("Complaint question requires event_type filter")
        if re.search(r"неподписанн|без\s+подписи", q):
            if "events" not in analysis.relations:
                raise SemanticVerificationError("Unsigned message requires verified event index")
            ok = any(
                leaf.field == "event_type"
                and (
                    leaf.value == "unsigned_message"
                    or (isinstance(leaf.value, list) and "unsigned_message" in leaf.value)
                )
                for leaf in analysis.filter_leaves
            )
            if not ok:
                raise SemanticVerificationError("Unsigned message program lacks event_type filter")
        if re.search(r"адрес\w*\s+доставк", q) and re.search(r"просил|уточнить|сменить|измен|прислал", q):
            if "events" not in analysis.relations:
                raise SemanticVerificationError("Address request question requires event index")
            ok = any(
                leaf.field == "event_type"
                and (
                    leaf.value == "address_request"
                    or (isinstance(leaf.value, list) and "address_request" in leaf.value)
                )
                for leaf in analysis.filter_leaves
            )
            if not ok:
                raise SemanticVerificationError("Address request program lacks event_type filter")
