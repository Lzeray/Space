"""Local entity lookup tables loaded read-only from the company database."""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.preprocessing.db import open_readonly
from src.preprocessing.nlp import (
    STOPWORDS,
    norm_text,
    normalize_phone,
    raw_lower,
    stem_token,
    stems,
    words,
)

GENERIC_NAME_STEMS = frozenset(stem_token(w) for w in STOPWORDS) | frozenset(
    stem_token(w) for w in [
        "клиент", "клиента", "клиенту", "клиентом", "клиенте", "клиенты",
        "клиентов", "клиентам", "покупатель", "покупателя", "покупателю",
        "покупателей", "контрагент", "контрагента", "контрагенту",
        "контрагентов", "должник", "должника", "должнику", "должников",
        "неизвестный", "неизвестного", "неизвестная", "неизвестной",
        "организация", "организации", "организацию", "компания", "компании",
        "фирма", "фирмы", "человек", "человека", "люди", "лицо", "лица",
        "долг", "долга", "долгу", "долгом", "телефон", "телефона",
        "телефону", "телефоном", "адрес", "адреса", "почта", "почты",
        "фио", "данные", "данных", "сотрудник", "сотрудника", "сотрудники",
        "сотрудников", "заказ", "заказа", "заказы", "заказов", "счет",
        "счёта", "письмо", "письма", "больше", "всех", "сильнее",
    ]
)


@dataclass
class NamedEntity:
    entity_id: str
    code: str
    name: str
    kind: str
    tokens: tuple[str, ...]
    stem_tokens: tuple[str, ...]
    raw: dict[str, Any]
    deleted: bool = False


def _name_tokens(name: str) -> tuple[list[str], list[str]]:
    ws = words(name)
    # Remove legal form prefixes from matching tokens but keep type separately.
    filtered: list[str] = []
    for w in ws:
        if w in {"ооо", "ип", "ао", "зао", "пао"}:
            continue
        filtered.append(w)
    return filtered, [stem_token(w) for w in filtered]


class EntityIndex:
    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self.organizations: list[NamedEntity] = []
        self.warehouses: list[NamedEntity] = []
        self.products: list[NamedEntity] = []
        self.parties: list[NamedEntity] = []
        self.employees: list[NamedEntity] = []
        self.orders: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        con = open_readonly(self.db_path)
        try:
            for r in con.execute('SELECT "Ref_Key","Description","ИНН" FROM "Catalog_Организации"'):
                toks, st = _name_tokens(r[1])
                self.organizations.append(NamedEntity(
                    r[0], "", r[1], "organization", tuple(toks), tuple(st),
                    {"inn": r[2]},
                ))
            for r in con.execute('SELECT "Ref_Key","Description" FROM "Catalog_Склады"'):
                toks, st = _name_tokens(r[1])
                self.warehouses.append(NamedEntity(
                    r[0], "", r[1], "warehouse", tuple(toks), tuple(st), {},
                ))
            for r in con.execute(
                'SELECT "Ref_Key","Code","Description","Группа","ЕдиницаИзмерения",'
                '"ЦенаЗакупки","ЦенаПродажи","DeletionMark" FROM "Catalog_Номенклатура"'
            ):
                toks, st = _name_tokens(r[2])
                self.products.append(NamedEntity(
                    r[0], str(r[1] or ""), r[2], "product", tuple(toks), tuple(st),
                    {"group": r[3], "unit": r[4], "purchase_price": r[5],
                     "sale_price": r[6]},
                    bool(r[7]),
                ))
            for r in con.execute(
                'SELECT "Ref_Key","Code","Description","ТипКонтрагента","ИНН",'
                '"Телефон","ЭлектроннаяПочта","Адрес","ДатаРождения",'
                '"КонтактноеЛицо","DeletionMark" FROM "Catalog_Контрагенты"'
            ):
                toks, st = _name_tokens(r[2])
                self.parties.append(NamedEntity(
                    r[0], str(r[1] or ""), r[2], "party", tuple(toks), tuple(st),
                    {
                        "type": r[3], "inn": (r[4] or "").strip(),
                        "phone": r[5] or "", "phone_norm": normalize_phone(r[5]),
                        "email": (r[6] or "").strip().lower(),
                        "address": r[7] or "", "birth_date": r[8] or "",
                        "contact": r[9] or "",
                    },
                    bool(r[10]),
                ))
            for r in con.execute(
                '''SELECT e."Ref_Key", e."Code", f."Description", e."Должность",
                          e."Оклад", e."Организация_Key", f."Телефон", f."ИНН"
                   FROM "Catalog_Сотрудники" e
                   LEFT JOIN "Catalog_ФизическиеЛица" f
                     ON f."Ref_Key" = e."ФизическоеЛицо_Key"'''
            ):
                toks, st = _name_tokens(r[2] or "")
                self.employees.append(NamedEntity(
                    r[0], str(r[1] or ""), r[2] or "", "employee", tuple(toks), tuple(st),
                    {"position": r[3], "salary": r[4], "org_id": r[5],
                     "phone": r[6] or "", "phone_norm": normalize_phone(r[6]),
                     "inn": (r[7] or "").strip()},
                ))
            for r in con.execute(
                'SELECT "Ref_Key","Number","Контрагент_Key","party_name" '
                'FROM (SELECT o."Ref_Key","Number","Контрагент_Key", c."Description" AS party_name '
                '      FROM "Document_ЗаказКлиента" o '
                '      LEFT JOIN "Catalog_Контрагенты" c ON c."Ref_Key"=o."Контрагент_Key")'
            ):
                self.orders[str(r[1])] = {
                    "order_id": r[0], "number": r[1],
                    "party_id": r[2], "party_name": r[3],
                }
        finally:
            con.close()

    # ------------------------------------------------------------------
    @staticmethod
    def _token_set(text: str) -> list[str]:
        return stems(text)

    @staticmethod
    def _initial_match(query_tokens: list[str], entity_raw_tokens: tuple[str, ...]) -> tuple[int, int]:
        """Match multi-word names allowing initials and case forms."""
        q_raw = [w for w in words(query_tokens)] if isinstance(query_tokens, str) else query_tokens
        # q_raw is list of normalized tokens (not stems) in practice.
        pass

    def _resolve_named(
        self,
        question: str,
        entities: list[NamedEntity],
        *,
        min_score: float = 0.62,
        require_person_like: bool = False,
        exclude_deleted: bool = True,
    ) -> tuple[list[NamedEntity], list[tuple[NamedEntity, float]]]:
        named_kind = bool(entities) and entities[0].kind in {"party", "employee", "organization"}
        all_q_tokens = words(question)
        q_norm = " " + norm_text(question) + " "
        # Exact full-name presence wins even when the name contains a generic
        # role word (e.g. a company literally named "ООО Клиент").
        exact_matches: list[NamedEntity] = []
        for ent in entities:
            if exclude_deleted and ent.deleted:
                continue
            en_norm = norm_text(ent.name)
            if en_norm and f" {en_norm} " in q_norm:
                exact_matches.append(ent)
        if exact_matches:
            return exact_matches, [(e, 1.0) for e in exact_matches]
        if named_kind:
            # Single-letter tokens are initials only when they were written as
            # initials in the original question (e.g. "Д. Д."); ordinary
            # one-letter prepositions/conjunctions must not match initials.
            initials = {
                m.group(1).lower().replace("ё", "е")
                for m in re.finditer(r"(?:^|[\s(])([А-ЯЁA-Z])\.", question)
            }
            q_tokens = [
                w for w in all_q_tokens
                if (len(w) == 1 and w in initials)
                or (len(w) > 1 and stem_token(w) not in GENERIC_NAME_STEMS)
            ]
        else:
            q_tokens = list(all_q_tokens)
        q_stems = [stem_token(w) for w in q_tokens]
        by_stem: dict[str, list[int]] = {}
        for i, st in enumerate(q_stems):
            by_stem.setdefault(st, []).append(i)
        scored: list[tuple[NamedEntity, float]] = []
        # Quoted phrases get a strong bonus if exact substring of name.
        quoted = [norm_text(x) for x in re.findall(r"[«\"']([^»\"']+)[»\"']", question)]
        for ent in entities:
            if exclude_deleted and ent.deleted:
                continue
            if not ent.tokens:
                continue
            matched = 0
            matched_query_indices: set[int] = set()
            for idx, (raw_tok, st) in enumerate(zip(ent.tokens, ent.stem_tokens)):
                hit = False
                if st in by_stem:
                    # Single-letter tokens in entity (initials) compare letters.
                    if len(raw_tok) == 1:
                        for qi in by_stem[st]:
                            if len(q_tokens[qi]) == 1:
                                hit = True
                                matched_query_indices.add(qi)
                    else:
                        for qi in by_stem[st]:
                            if q_tokens[qi] != raw_tok and len(q_tokens[qi]) > 1:
                                matched_query_indices.add(qi)
                            hit = True
                            break
                if hit:
                    matched += 1
            if matched == 0:
                continue
            # Require numeric tokens in product names matched; numeric mismatch
            # when query mentions same unit/value should lower score.
            ent_cov = matched / len(ent.tokens)
            q_cov = len(matched_query_indices) / max(1, min(len(q_tokens), len(ent.tokens) + 2))
            # For persons, require at least 2 matched tokens unless one very
            # distinctive long token or entity single-token company word.
            if require_person_like and len(ent.tokens) >= 2 and matched < 2:
                continue
            score = 0.65 * ent_cov + 0.35 * min(1.0, len(matched_query_indices) / max(2, len(ent.tokens)))
            if quoted and any(qq and qq in norm_text(ent.name) for qq in quoted):
                score += 0.35
            # Numeric mismatch penalty for products (e.g., 16 vs 18).
            num_ent = {w for w in ent.tokens if any(ch.isdigit() for ch in w)}
            num_q = {w for w in q_tokens if any(ch.isdigit() for ch in w)}
            if num_ent:
                if not num_ent.issubset(num_q):
                    score *= 0.35
                else:
                    score += 0.05
            if any(len(w) == 1 for w in ent.tokens):
                # initial-based matches require at least one full token
                full = sum(
                    1 for w in ent.tokens
                    if len(w) > 1 and stem_token(w) in q_stems
                )
                if full == 0:
                    score *= 0.5
            scored.append((ent, round(score, 4)))
        scored.sort(key=lambda x: x[1], reverse=True)
        best = scored[0][1] if scored else 0.0
        if best < min_score:
            # A partial surname-only match can still be ambiguous; return tied
            # candidates so the binder asks for clarification instead of
            # silently picking one or reporting "not found".
            if best >= 0.28:
                ties = [e for e, s in scored if abs(s - best) <= 0.02]
                if len(ties) >= 2:
                    return ties, scored[:8]
            return [], scored[:5]
        top = [e for e, s in scored if s >= max(min_score, best - 0.08)]
        # Prefer active non-deleted cards if available.
        active = [e for e in top if not e.deleted]
        if active:
            top = active
        return top, scored[:8]

    # ------------------------------------------------------------------
    def resolve_organizations(self, question: str) -> tuple[list[NamedEntity], bool]:
        q = raw_lower(question)
        if not any(k in q for k in (
            "выручк", "прибыл", "наценк", "маржа", "маржин", "рентабельн",
            "организац", "ооо", "фирм", "компан", "зарплат", "начислен",
            "удержан", "ндфл", "налог", "валовая",
        )):
            # Still match explicit legal org name if present.
            if "ооо" not in q and "сосна" not in q and "сталь" not in q:
                return [], False
        matches, _ = self._resolve_named(question, self.organizations, min_score=0.55)
        return matches, bool(matches)

    def resolve_warehouses(self, question: str) -> list[NamedEntity]:
        q = raw_lower(question)
        if "шоурум" in q:
            return [e for e in self.warehouses if "шоурум" in raw_lower(e.name)]
        if "фурнитур" in q:
            return [e for e in self.warehouses if "фурнитур" in raw_lower(e.name)]
        if "основн" in q:
            return [e for e in self.warehouses if "основн" in raw_lower(e.name)]
        matches, _ = self._resolve_named(question, self.warehouses, min_score=0.55)
        return matches

    def resolve_products(self, question: str) -> tuple[list[NamedEntity], bool]:
        quoted = re.findall(r"[«\"']([^»\"']+)[»\"']", question)
        if quoted:
            for phrase in quoted:
                matches, _ = self._resolve_named(phrase, self.products, min_score=0.65,
                                                 exclude_deleted=True)
                if matches:
                    return matches, True
        matches, scored = self._resolve_named(question, self.products, min_score=0.66,
                                              exclude_deleted=True)
        # Filter products with weak overlap caused by generic words.
        if matches:
            best = scored[0][1] if scored else 0
            top = [e for e in matches if any(e.entity_id == ee.entity_id for ee, s in scored if s >= best - 0.12)]
            return (top or matches), True
        return [], False

    def resolve_group(self, question: str) -> list[str] | None:
        q = raw_lower(question)
        mapping = {
            "плит": "Плиты", "кромк": "Кромка", "фурнитур": "Фурнитура",
            "столешниц": "Столешницы", "готов": "Готовая мебель", "услуг": "Услуги",
        }
        for k, v in mapping.items():
            if k in q:
                # Only when not part of a product phrase? Use when explicitly "группа X" or "по X".
                if "по " + k in q or "групп" in q or "категор" in q:
                    return [v]
        return None

    def resolve_parties(
        self, question: str, *, exclude_deleted: bool = True
    ) -> tuple[list[NamedEntity], bool]:
        # Phone / email / INN direct identifiers first.
        from src.preprocessing.nlp import extract_email, extract_inn, extract_order_number, extract_phone
        q = raw_lower(question)
        email = extract_email(question)
        if email:
            matches = [e for e in self.parties if e.raw.get("email") == email
                       and (not exclude_deleted or not e.deleted)]
            if matches:
                return matches, True
        ord_num = extract_order_number(question)
        if ord_num and ord_num in self.orders:
            pid = self.orders[ord_num]["party_id"]
            matches = [e for e in self.parties if e.entity_id == pid]
            if matches:
                return matches, True
        if "инн" in q:
            inn = extract_inn(question)
            if inn:
                matches = [e for e in self.parties if e.raw.get("inn") == inn
                           and (not exclude_deleted or not e.deleted)]
                if matches:
                    return matches, True
        phone = extract_phone(question)
        if phone and ("телефон" in q or re.search(r"\+7|8[\s(-]", question) or len(re.sub(r"\D", "", question)) == 11):
            matches = [e for e in self.parties if e.raw.get("phone_norm") == phone
                       and (not exclude_deleted or not e.deleted)]
            if not matches:
                matches = [e for e in self.parties if e.raw.get("phone_norm") == phone]
            if matches:
                return matches, True
        inn = extract_inn(question)
        if inn:
            matches = [e for e in self.parties if e.raw.get("inn") == inn
                       and (not exclude_deleted or not e.deleted)]
            if matches:
                return matches, True
        matches, scored = self._resolve_named(
            question, self.parties, min_score=0.58,
            require_person_like=False, exclude_deleted=exclude_deleted,
        )
        # Merge confirmed duplicate cards of the same person (same normalized
        # phone and compatible surname/initial) even if only one spelling was
        # mentioned in the question.
        if matches and exclude_deleted:
            expanded = list(matches)
            ids = {e.entity_id for e in expanded}
            for m in matches:
                pn = m.raw.get("phone_norm") or ""
                if not pn or len(m.tokens) < 2:
                    continue
                mtoks = norm_text(m.name).split()
                if len(mtoks) < 2:
                    continue
                surname, initial = mtoks[0], mtoks[1][:1]
                for other in self.parties:
                    if other.entity_id in ids or other.deleted:
                        continue
                    if (other.raw.get("phone_norm") or "") != pn:
                        continue
                    toks = norm_text(other.name).split()
                    if toks and toks[0] == surname and len(toks) > 1 and toks[1][:1] == initial:
                        expanded.append(other)
                        ids.add(other.entity_id)
            matches = expanded
        return (matches or []), bool(matches)

    def resolve_employees(self, question: str) -> tuple[list[NamedEntity], bool]:
        matches, _ = self._resolve_named(question, self.employees, min_score=0.6)
        return matches, bool(matches)

    def resolve_order(self, question: str) -> dict[str, Any] | None:
        from src.preprocessing.nlp import extract_order_number
        num = extract_order_number(question)
        if num:
            return self.orders.get(num)
        return None

    def party_by_id(self, party_id: str) -> NamedEntity | None:
        for e in self.parties:
            if e.entity_id == party_id:
                return e
        return None
