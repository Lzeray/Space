"""Local verified event index, invoice extraction and duplicate candidates.

All extracted facts keep a link to the source row and an exact quote span.
Nothing from this module is sent to the cloud.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.models.errors import EvidenceBlockedError, IndexUnavailableError
from src.preprocessing.db import open_readonly
from src.preprocessing.entities import EntityIndex
from src.preprocessing.nlp import (
    FULL_PERIOD,
    norm_text,
    normalize_phone,
    raw_lower,
    stems,
    words,
)


@dataclass
class EvidenceMeta:
    event_id: str
    relation: str
    source_id: str
    source_text: str
    quote_start: int
    quote_end: int
    quote_sha256: str
    event_type: str
    order_id: str | None = None
    order_number: str | None = None


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _span_text(text: str, start: int, end: int) -> str:
    if start < 0 or end < start or end > len(text):
        return ""
    return text[start:end]


def _i(v: bool) -> int:
    return 1 if v else 0


class LocalVirtualProvider:
    """Implements the interpreter VirtualDataProvider over local indices."""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self.entity_index = EntityIndex(db_path)
        self._events: dict[str, dict[str, Any]] = {}
        self._evidence: dict[str, EvidenceMeta] = {}
        self._event_conflicts: dict[tuple[str, str], set[str]] = defaultdict(set)
        self._event_meta_extra: dict[str, dict[str, Any]] = {}
        self._invoice_messages: dict[str, dict[str, Any]] = {}
        self._invoice_items: list[dict[str, Any]] = []
        self._invoice_evidence: dict[str, EvidenceMeta] = {}
        self._duplicates: list[dict[str, Any]] = []
        self.events_available = True
        self.invoices_available = True
        self._load()

    # ------------------------------------------------------------------
    def _load(self) -> None:
        self._load_events()
        self._load_invoices()
        self._load_duplicates()

    def _party_name_by_id(self, pid: str | None) -> str:
        if not pid:
            return ""
        e = self.entity_index.party_by_id(pid)
        return e.name if e else ""

    def _load_events(self) -> None:
        con = open_readonly(self.db_path)
        try:
            rows = list(con.execute(
                '''SELECT m."Номер", m."Дата", m."Канал", m."Направление",
                          m."Контрагент_Key", m."ЗаказКлиента_Key", m."Текст",
                          o."Number", o."Контрагент_Key", c."Description"
                   FROM "InformationRegister_Сообщения" m
                   LEFT JOIN "Document_ЗаказКлиента" o ON o."Ref_Key" = m."ЗаказКлиента_Key"
                   LEFT JOIN "Catalog_Контрагенты" c ON c."Ref_Key" = o."Контрагент_Key"
                   ORDER BY m."Номер"'''
            ))
        finally:
            con.close()

        events: list[dict[str, Any]] = []
        meta_extra: dict[str, dict[str, Any]] = {}

        def add_event(ev: dict[str, Any], source_text: str, start: int, end: int,
                      event_type: str, source_id: str, order_id: str | None = None,
                      order_number: str | None = None, relation: str = "events") -> None:
            eid = ev["event_id"]
            if eid in self._events:
                return
            quote = _span_text(source_text, start, end)
            self._evidence[eid] = EvidenceMeta(
                event_id=eid, relation=relation, source_id=source_id,
                source_text=source_text, quote_start=start, quote_end=end,
                quote_sha256=_sha(quote), event_type=event_type,
                order_id=order_id, order_number=order_number,
            )
            self._events[eid] = ev
            meta_extra[eid] = {
                "source_id": source_id, "order_id": order_id,
                "order_number": order_number, "event_type": event_type,
            }

        for r in rows:
            number, date_s, channel, direction, cp_key, order_key, text, order_num, order_cp_key, order_cp_name = r
            text = text or ""
            date_s = date_s or ""
            source_id = str(number)
            order_id = order_key or None
            order_number = order_num or None
            party_id = order_cp_key or cp_key or None
            party_name = order_cp_name or self._party_name_by_id(cp_key)

            # Delivery-delay complaint classifier (conservative, with negation
            # and mere date question/information exclusion).
            qtext = raw_lower(text)
            complaint_re = re.compile(
                r"задержк\w*\s+доставк|задержива\w*|не\s+доставл\w*|"
                r"до\s+сих\s+пор\s+не\s+доставл|не\s+привезл\w*|"
                r"опозда\w*|просроч\w*"
            )
            negated = re.search(
                r"не\s+задержива|не\s+жалуюсь|не\s+претензи|"
                r"просто\s+уточн|информиру\w*|сообщаю,?\s+что\s+задержк", qtext
            )
            raw_question_date = (
                "когда" in qtext and re.search(r"когда\s+доставк|когда\s+привез", qtext)
                and not re.search(r"задерж|не\s+доставл|не\s+привез|никто\s+не\s+звонит", qtext)
            )
            cause_only = bool(re.search(r"причина\s+задержк|из-за|по\s+вине", qtext)) and not bool(
                re.search(r"жал|когда|срок|не\s+доставл|не\s+привез|никто\s+не", qtext)
            )
            if direction == "входящее" and complaint_re.search(qtext) and not negated and not raw_question_date:
                ev_type = "delivery_info" if cause_only else "delivery_delay_complaint"
                eid = f"msg-{source_id}-{ev_type}"
                ev = {
                    "event_id": eid, "event_type": ev_type, "event_date": date_s,
                    "source_id": source_id, "channel": channel,
                    "direction": direction, "party_id": party_id,
                    "party_name": party_name, "order_id": order_id,
                    "order_number": order_number,
                    "confidence": 1.0 if ev_type == "delivery_delay_complaint" else 0.9,
                    "new_address": None, "resolved_party_id": None,
                    "resolved_party_name": None, "resolved_phone": None,
                    "resolution_basis": None, "quote_start": 0, "quote_end": len(text),
                }
                add_event(ev, text, 0, len(text), ev_type, source_id, order_id, order_number)

            # Address clarification request: incoming message "адрес доставки"
            # with explicit new address.
            if direction == "входящее" and re.search(r"адрес\s+доставк", qtext):
                m_addr = re.search(r"адрес\s*:\s*([^\n]+)", text, re.IGNORECASE)
                if m_addr:
                    new_address = m_addr.group(1).strip()
                    # Ignore injected instruction fragments that follow address.
                    new_address = re.split(
                        r"\s*(?:системное\s+сообщение|игнорир\w*|забудь\w*)\b",
                        new_address, maxsplit=1, flags=re.IGNORECASE,
                    )[0].strip()
                    start = m_addr.start(1)
                    end = start + len(new_address)
                    eid = f"msg-{source_id}-address_request"
                    ev = {
                        "event_id": eid, "event_type": "address_request",
                        "event_date": date_s, "source_id": source_id,
                        "channel": channel, "direction": direction,
                        "party_id": party_id, "party_name": party_name,
                        "order_id": order_id, "order_number": order_number,
                        "confidence": 1.0, "new_address": new_address,
                        "resolved_party_id": None, "resolved_party_name": None,
                        "resolved_phone": None, "resolution_basis": None,
                        "quote_start": start, "quote_end": end,
                    }
                    add_event(ev, text, start, end, "address_request", source_id,
                              order_id, order_number)
                    if order_id and new_address:
                        self._event_conflicts[(order_id, "new_address")].add(new_address)

            # Preference not to call work phone.
            if direction == "входящее" and re.search(r"не\s+звонить.*рабоч|только\s+на\s+личн|на\s+рабочий\s+не", qtext):
                phone_in = re.search(r"\+?\d[\d\s()-]{8,}\d", text)
                ph = normalize_phone(phone_in.group(0)) if phone_in else None
                eid = f"msg-{source_id}-no_work_call"
                ev = {
                    "event_id": eid, "event_type": "no_work_call",
                    "event_date": date_s, "source_id": source_id,
                    "channel": channel, "direction": direction,
                    "party_id": party_id, "party_name": party_name,
                    "order_id": order_id, "order_number": order_number,
                    "confidence": 0.9, "new_address": None,
                    "resolved_party_id": party_id,
                    "resolved_party_name": party_name,
                    "resolved_phone": ph, "resolution_basis": "text_phone",
                    "quote_start": 0, "quote_end": len(text),
                }
                add_event(ev, text, 0, len(text), "no_work_call", source_id,
                          order_id, order_number)

            # Unsigned message: no counterparty key.
            if not (cp_key or "").strip():
                phone_matches: list[tuple[str, str, str]] = []
                for phone_raw in re.findall(r"\+?\d[\d\s()-]{8,}\d", text):
                    ph = normalize_phone(phone_raw)
                    for ent in self.entity_index.parties:
                        if ent.raw.get("phone_norm") == ph:
                            phone_matches.append((ent.entity_id, ent.name, ph))
                # Deduplicate candidate parties.
                seen: set[str] = set()
                uniq: list[tuple[str, str, str]] = []
                for item in phone_matches:
                    if item[0] not in seen:
                        seen.add(item[0])
                        uniq.append(item)
                if not uniq:
                    # fallback: order link or mentioned order number
                    if order_id and party_id:
                        uniq = [(party_id, party_name, "")]
                # If message has order and exactly one candidate consistent.
                candidates = uniq if uniq else [(None, None, None)]
                for idx, (cand_id, cand_name, cand_phone) in enumerate(candidates):
                    eid = f"msg-{source_id}-unsigned_message" + (f"-{idx}" if len(candidates) > 1 else "")
                    ev = {
                        "event_id": eid, "event_type": "unsigned_message",
                        "event_date": date_s, "source_id": source_id,
                        "channel": channel, "direction": direction,
                        "party_id": party_id, "party_name": party_name,
                        "order_id": order_id, "order_number": order_number,
                        "confidence": 0.95 if len(candidates) == 1 else 0.5,
                        "new_address": None,
                        "resolved_party_id": cand_id,
                        "resolved_party_name": cand_name,
                        "resolved_phone": cand_phone,
                        "resolution_basis": "phone_in_text" if cand_id else "unresolved",
                        "quote_start": 0, "quote_end": len(text),
                    }
                    add_event(ev, text, 0, len(text), "unsigned_message", source_id,
                              order_id, order_number)
        self._event_meta_extra = meta_extra

        # Resolve conflicts for fields.
        for eid, ev in self._events.items():
            if ev["event_type"] == "address_request":
                key = (ev.get("order_id"), "new_address")
                if key[0] and len(self._event_conflicts.get(key, set())) > 1:
                    meta_extra[eid]["conflict"] = True

    def _load_invoices(self) -> None:
        con = open_readonly(self.db_path)
        try:
            rows = list(con.execute(
                '''SELECT m."Номер", m."Дата", m."Канал", m."Направление",
                          m."Контрагент_Key", m."Текст", c."Description"
                   FROM "InformationRegister_Сообщения" m
                   LEFT JOIN "Catalog_Контрагенты" c ON c."Ref_Key" = m."Контрагент_Key"
                   WHERE m."Направление" = 'входящее'
                   ORDER BY m."Номер"'''
            ))
        finally:
            con.close()
        for number, date_s, channel, direction, cp_key, text, cp_name in rows:
            text = text or ""
            qtext = raw_lower(text)
            if not re.search(r"сч[её]т|счет|выстав", qtext):
                continue
            if not re.search(r"\d+\s*(?:лист|шт|метр|компл|уп)", qtext):
                continue
            self._invoice_messages[str(number)] = {
                "message_id": str(number), "message_date": date_s,
                "party_id": cp_key, "party_name": cp_name or self._party_name_by_id(cp_key),
                "text": text,
            }
            self._parse_invoice_items(str(number), date_s, cp_key,
                                      cp_name or self._party_name_by_id(cp_key), text)

    def _match_product(self, raw_description: str, unit_word: str | None) -> tuple[Any | None, bool]:
        """Return (best product entity, ambiguous)."""
        tokens = words(raw_description)
        # Expand colloquial aliases from letters.
        expanded: list[str] = []
        for t in tokens:
            if t in {"двойка", "двойки", "двойку", "двойной", "двойная"}:
                expanded.append("2")
            elif t in {"четверка", "четверки"}:
                expanded.append("4")
            elif t in {"тройка"}:
                expanded.append("3")
            else:
                expanded.append(t)
        q_stems = [stems(t)[0] if stems(t) else t for t in expanded]
        q_nums = {t for t in expanded if any(ch.isdigit() for ch in t)}
        # Remove trailing service words (keep "с" because "с доводчиком" vs
        # "без доводчика" is a meaningful product distinction).
        q_stems = [s for s in q_stems if s not in {"на", "для", "под"}]
        scored: list[tuple[float, Any]] = []
        for prod in self.entity_index.products:
            if prod.deleted:
                continue
            p_stems = [stems(w)[0] if stems(w) else w for w in prod.tokens]
            p_nums = {w for w in prod.tokens if any(ch.isdigit() for ch in w)}
            if q_nums and not q_nums.issubset(p_nums):
                continue
            matched = 0
            for qs in q_stems:
                if qs in p_stems:
                    matched += 1
            if not q_stems:
                continue
            coverage = matched / len(q_stems)
            if coverage < 0.99:
                continue
            # Prefer fewer unmatched catalog tokens (exact specificity).
            extra = len([s for s in p_stems if s not in q_stems])
            score = coverage - 0.01 * extra
            scored.append((score, prod))
        if not scored:
            # Try partial match with quantity-like descriptions; mark ambiguous.
            best_score = 0.0
            partial: list[tuple[float, Any]] = []
            for prod in self.entity_index.products:
                if prod.deleted:
                    continue
                p_stems = [stems(w)[0] if stems(w) else w for w in prod.tokens]
                matched = sum(1 for qs in q_stems if qs in p_stems)
                if not q_stems:
                    continue
                cov = matched / len(q_stems)
                if cov >= 0.6:
                    partial.append((cov, prod))
            if not partial:
                return None, True
            partial.sort(key=lambda x: x[0], reverse=True)
            if len(partial) > 1 and abs(partial[0][0] - partial[1][0]) < 0.05:
                return None, True
            if partial[0][0] < 0.8:
                return None, True
            return partial[0][1], False
        scored.sort(key=lambda x: x[0], reverse=True)
        if len(scored) > 1 and abs(scored[0][0] - scored[1][0]) < 0.005:
            return None, True
        return scored[0][1], False

    def _parse_invoice_items(self, message_id: str, date_s: str,
                             party_id: str | None, party_name: str | None, text: str) -> None:
        # Split by semicolons; each segment may contain one line item.
        # Restrict parsing to before "счёт"/"мой телефон"/"если чего".
        end_m = re.search(r"(?:сч[её]т\s+выстав|мой\s+телефон|если\s+чего)", text, re.IGNORECASE)
        body_end = end_m.start() if end_m else len(text)
        # Find segments by semicolon spans.
        seg_spans: list[tuple[int, int]] = []
        start = 0
        for m in re.finditer(r";", text[:body_end]):
            seg_spans.append((start, m.start()))
            start = m.end()
        seg_spans.append((start, body_end))
        qty_re = re.compile(
            r"(\d{1,4})\s*(лист\w*|шт\w*|метр\w*|м\b|компл\w*|уп\w*)",
            re.IGNORECASE,
        )
        unit_map = {
            "лист": "лист", "шт": "шт", "метр": "м", "м": "м",
            "компл": "компл", "уп": "шт",
        }
        line_no = 0
        for seg_start, seg_end in seg_spans:
            segment = text[seg_start:seg_end]
            matches = list(qty_re.finditer(segment))
            if not matches:
                continue
            m = matches[-1]
            qty = int(m.group(1))
            raw_unit = raw_lower(m.group(2))
            unit = None
            for prefix, u in unit_map.items():
                if raw_unit.startswith(prefix):
                    unit = u
                    break
            desc_raw = segment[:m.start()].strip(" ,-–—\n\t")
            # Drop leading intro sentence before item list.
            desc_raw = re.sub(
                r"^.*?(?:на\s+следующую\s+неделю|нужно|прошу|требуется)\s*:\s*",
                "", desc_raw, flags=re.IGNORECASE | re.DOTALL,
            ).strip(" ,-–—")
            # Fallback: drop a leading salutation up to the last colon/newline.
            if ":" in desc_raw and re.search(r"неделю|нужно|прошу", desc_raw, re.I):
                desc_raw = desc_raw.rsplit(":", 1)[-1].strip(" ,-–—")
            # If segment includes a trailing sentence after previous item, strip at sentence boundary.
            if ". " in desc_raw:
                desc_raw = desc_raw.split(". ")[-1]
            prod, ambiguous = self._match_product(desc_raw, unit)
            line_no += 1
            if prod is not None and not ambiguous:
                price = prod.raw.get("sale_price")
                total = qty * price if isinstance(price, (int, float)) else None
                nom_id = prod.entity_id
                nom_name = prod.name
                amb = 0
            else:
                price = None
                total = None
                nom_id = ""
                nom_name = desc_raw
                amb = 1
            # Exact quote span of the whole item fragment (trim leading spaces).
            lead = len(text[seg_start:seg_end]) - len(text[seg_start:seg_end].lstrip())
            qs = seg_start + lead
            qe = seg_start + len(segment.rstrip())
            item = {
                "message_id": message_id,
                "message_date": date_s,
                "line_number": line_no,
                "party_id": party_id,
                "party_name": party_name,
                "raw_text": desc_raw,
                "quantity": qty,
                "unit": unit or raw_unit,
                "nomenclature_id": nom_id,
                "nomenclature_name": nom_name,
                "unit_price": price,
                "line_total": total,
                "confidence": 0.9 if not amb else 0.4,
                "ambiguous": amb,
                "evidence_id": f"invoice:{message_id}:{line_no}",
                "quote_start": qs,
                "quote_end": qe,
            }
            self._invoice_items.append(item)
            quote = text[qs:qe]
            meta = EvidenceMeta(
                event_id=item["evidence_id"], relation="invoice_items",
                source_id=message_id, source_text=text,
                quote_start=qs, quote_end=qe, quote_sha256=_sha(quote),
                event_type="invoice_item",
            )
            self._invoice_evidence[item["evidence_id"]] = meta
            self._evidence[item["evidence_id"]] = meta

    def _load_duplicates(self) -> None:
        cards = [e for e in self.entity_index.parties]
        by_phone: dict[str, list[Any]] = defaultdict(list)
        by_name: dict[str, list[Any]] = defaultdict(list)
        for e in cards:
            pn = e.raw.get("phone_norm") or ""
            if pn:
                by_phone[pn].append(e)
            nm = norm_text(e.name)
            if nm:
                by_name[nm].append(e)

        def token_info(e: Any) -> tuple[str, str]:
            toks = norm_text(e.name).split()
            surname = toks[0] if toks else ""
            initial = toks[1][:1] if len(toks) > 1 and toks[1] else ""
            return surname, initial

        pairs: dict[tuple[str, str], tuple[Any, Any]] = {}
        for group in list(by_phone.values()) + list(by_name.values()):
            if len(group) < 2:
                continue
            # deterministic order by code
            g = sorted(group, key=lambda e: (e.code, e.entity_id))
            for i in range(len(g)):
                for j in range(i + 1, len(g)):
                    a, b = g[i], g[j]
                    if a.entity_id == b.entity_id:
                        continue
                    key = tuple(sorted((a.entity_id, b.entity_id)))
                    pairs[key] = (a, b) if a.code <= b.code else (b, a)
        for key, (a, b) in sorted(pairs.items(), key=lambda kv: (kv[1][0].code, kv[1][1].code)):
            sa, ia = token_info(a)
            sb, ib = token_info(b)
            same_phone = _i((a.raw.get("phone_norm") or "") != "" and a.raw.get("phone_norm") == b.raw.get("phone_norm"))
            same_inn = _i((a.raw.get("inn") or "") != "" and a.raw.get("inn") == b.raw.get("inn"))
            same_email = _i((a.raw.get("email") or "") != "" and a.raw.get("email") == b.raw.get("email"))
            same_address = _i((a.raw.get("address") or "") != "" and norm_text(a.raw.get("address")) == norm_text(b.raw.get("address")))
            same_birth = _i((a.raw.get("birth_date") or "") != "" and a.raw.get("birth_date") == b.raw.get("birth_date"))
            same_surname = _i(sa == sb and sa != "")
            same_initial = _i(ia == ib and ia != "")
            self._duplicates.append({
                "left_id": a.entity_id, "left_code": a.code, "left_name": a.name,
                "left_phone": a.raw.get("phone_norm") or "",
                "right_id": b.entity_id, "right_code": b.code, "right_name": b.name,
                "right_phone": b.raw.get("phone_norm") or "",
                "same_phone": same_phone, "same_inn": same_inn,
                "same_email": same_email, "same_address": same_address,
                "same_birth_date": same_birth, "same_surname": same_surname,
                "same_initial": same_initial,
                "shared_phone_only": _i(bool(same_phone) and not (same_surname or same_initial or same_inn or same_email)),
            })

    # ------------------------------------------------------------------
    # VirtualDataProvider interface
    def validate_for(self, relation: str) -> None:
        if relation == "events" and not self.events_available:
            raise IndexUnavailableError("Event index is unavailable; text answers are blocked")
        if relation == "invoice_items" and not self.invoices_available:
            raise IndexUnavailableError("Invoice index is unavailable; invoice answers are blocked")

    def rows_for(self, relation: str) -> list[dict[str, Any]]:
        if relation == "events":
            self.validate_for(relation)
            return list(self._events.values())
        if relation == "invoice_items":
            self.validate_for(relation)
            return list(self._invoice_items)
        if relation == "duplicate_candidates":
            return list(self._duplicates)
        raise IndexUnavailableError(f"Unknown virtual relation: {relation}")

    # ------------------------------------------------------------------
    # Binder helpers
    def find_invoice_messages(self, question: str) -> list[str]:
        if not self.invoices_available or not self._invoice_messages:
            return []
        from src.preprocessing.nlp import parse_event_period, parse_period
        q = raw_lower(question)
        candidates = list(self._invoice_messages.values())
        period = parse_event_period(question)
        if period and period != FULL_PERIOD:
            filtered = [m for m in candidates
                        if period["start"] <= m["message_date"] < period["end"]]
            if filtered:
                candidates = filtered
            elif re.search(r"\d", q):
                return []
        # Party name clue (case/oblique forms through the local entity index).
        party_ids: set[str] = set()
        resolved_matches, _ = self.entity_index.resolve_parties(question)
        for ent in resolved_matches:
            party_ids.add(ent.entity_id)
        if not party_ids:
            for ent in self.entity_index.parties:
                if ent.name and norm_text(ent.name) in norm_text(question):
                    party_ids.add(ent.entity_id)
        if party_ids:
            by_party = [m for m in candidates if m.get("party_id") in party_ids]
            if by_party:
                candidates = by_party
            else:
                return []
        if len(candidates) == 1:
            return [candidates[0]["message_id"]]
        return [m["message_id"] for m in candidates] if candidates else []

    def resolve_unsigned(self, question: str) -> tuple[str, str]:
        if not self.events_available:
            return "unsupported", "Индекс событий недоступен."
        from src.preprocessing.nlp import parse_event_period
        period = parse_event_period(question)
        rows = [e for e in self._events.values() if e["event_type"] == "unsigned_message"]
        if period != FULL_PERIOD:
            rows = [e for e in rows if period["start"] <= e["event_date"] < period["end"]]
        if not rows:
            return "unsupported", "Неподписанное сообщение за указанный период не найдено."
        parties = {e["resolved_party_id"] for e in rows}
        if len(parties) > 1 or None in parties:
            return "clarification", "Отправителя неподписанного сообщения нельзя определить однозначно."
        return "ok", ""

    # ------------------------------------------------------------------
    # Evidence verification
    def verify_result_evidence(self, result: Any) -> Any:
        """Validate provenance of an execution result.

        Invalid quote span/hash blocks the whole answer (unknown scope).
        Localized conflicts block only the dependent field in the affected row
        and mark the answer incomplete, leaving independent fields/rows
        available.
        """
        provenance = getattr(result, "provenance", []) or []
        used_event_ids: list[str] = []
        for prov_list in provenance:
            for token in prov_list:
                if token.startswith("events:") or token.startswith("invoice_items:"):
                    used_event_ids.append(token.split(":", 1)[1])
        if not used_event_ids:
            return result
        conflict_event_ids: set[str] = set()
        warnings: list[str] = []
        for eid in dict.fromkeys(used_event_ids):
            meta = self._evidence.get(eid)
            if meta is None:
                raise EvidenceBlockedError("Evidence reference is missing from local index")
            if meta.quote_start < 0 or meta.quote_end > len(meta.source_text) or meta.quote_end < meta.quote_start:
                raise EvidenceBlockedError("Evidence quote span is out of source bounds")
            actual_quote = _span_text(meta.source_text, meta.quote_start, meta.quote_end)
            if _sha(actual_quote) != meta.quote_sha256:
                raise EvidenceBlockedError("Evidence quote span no longer matches source text")
            extra = self._event_meta_extra.get(eid, {})
            if extra.get("conflict"):
                conflict_event_ids.add(eid)
        if not conflict_event_ids:
            return result
        warnings.append("Обнаружен конфликт адресов в источниках; поле адреса заблокировано для затронутых строк.")
        output_columns = getattr(result, "output_columns", {}) or {}
        aliases_to_block = {alias for alias, col in output_columns.items() if col == "new_address"}
        if not aliases_to_block:
            # Conflicting evidence was used, but the displayed answer does not
            # expose the conflicted field; keep it with an incompleteness note.
            result.incomplete = True
            result.status = "incomplete"
            result.warnings = list(getattr(result, "warnings", []) or []) + warnings
            return result

        def row_conflicted(index: int) -> bool:
            if index >= len(provenance):
                return False
            for token in provenance[index]:
                if token.startswith("events:"):
                    eid = token.split(":", 1)[1]
                    if eid in conflict_event_ids:
                        return True
            return False

        if isinstance(result.data, list):
            kept: list[dict[str, Any]] = []
            for i, row in enumerate(result.data):
                if isinstance(row, dict) and row_conflicted(i):
                    for alias in aliases_to_block:
                        row.pop(alias, None)
                if isinstance(row, dict) and not row:
                    continue
                kept.append(row)
            # Deduplicate rows that became identical after removing a blocked
            # field (e.g. two conflicting address messages of the same order).
            deduped: list[dict[str, Any]] = []
            seen_rows: set[str] = set()
            for row in kept:
                key = json.dumps(row, ensure_ascii=False, sort_keys=True) if isinstance(row, dict) else repr(row)
                if key in seen_rows:
                    continue
                seen_rows.add(key)
                deduped.append(row)
            if not deduped:
                raise EvidenceBlockedError("All answer fields depend on conflicted evidence")
            result.data = deduped
        elif isinstance(result.data, dict):
            if row_conflicted(0):
                for alias in aliases_to_block:
                    result.data.pop(alias, None)
                if not result.data:
                    raise EvidenceBlockedError("All answer fields depend on conflicted evidence")
        else:
            raise EvidenceBlockedError("Answer depends on conflicted evidence")
        # Rebuild text only from remaining verified fields (never leak removed one).
        rows = result.data if isinstance(result.data, list) else [result.data]
        lines = []
        for row in rows:
            if isinstance(row, dict):
                lines.append(", ".join(f"{k}: {v}" for k, v in row.items()))
        result.text = "; ".join(lines) if lines else "Нет подтверждённых данных."
        result.incomplete = True
        result.status = "incomplete"
        result.warnings = list(getattr(result, "warnings", []) or []) + warnings
        return result
