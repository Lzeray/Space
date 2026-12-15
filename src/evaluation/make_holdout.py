"""Build a frozen holdout set with independently computed references.

The generator selects entities deterministically from the read-only learning
database and computes references with plain SQL queries (not with the DSL or
the application interpreter).  It writes the resulting JSON under
``benchmarks/holdout/`` which is excluded from Git because it contains data
derived from the learning set.

Run: python -m src.evaluation.make_holdout [--data-dir PATH] [--out PATH]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from src.preprocessing.db import read_only_connection
from src.utils.config import DEFAULT_DATA_DIR, PROJECT_ROOT

MONTHS = {
    1: "января", 2: "февраля", 3: "марта", 4: "апреля", 5: "мая", 6: "июня",
    7: "июля", 8: "августа", 9: "сентября", 10: "октября", 11: "ноября", 12: "декабря",
}
MONTH_NOM = {
    1: "январь", 2: "февраль", 3: "март", 4: "апрель", 5: "май", 6: "июнь",
    7: "июль", 8: "август", 9: "сентябрь", 10: "октябрь", 11: "ноябрь", 12: "декабрь",
}


def _digits(phone: str | None) -> str:
    d = re.sub(r"\D", "", phone or "")
    return d[-10:] if len(d) >= 10 else d


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _clean_contact(value: str | None) -> str:
    v = (value or "").strip()
    if "," in v:
        v = v.split(",", 1)[0].strip()
    return v


def _month_range(year: int, month: int) -> tuple[str, str]:
    start = f"{year:04d}-{month:02d}-01T00:00:00"
    if month == 12:
        end = f"{year + 1:04d}-01-01T00:00:00"
    else:
        end = f"{year:04d}-{month + 1:02d}-01T00:00:00"
    return start, end


def build(data_dir: Path) -> dict:
    db = data_dir / "company.sqlite"
    examples = data_dir / "examples.json"
    items: list[dict] = []
    with read_only_connection(db) as con:
        orgs = con.execute(
            "SELECT Ref_Key, Description FROM Catalog_Организации ORDER BY Description"
        ).fetchall()
        org2 = orgs[-1]

        # A1 — revenue for the second legal entity in September 2026.
        s, e = _month_range(2026, 9)
        revenue = con.execute(
            """SELECT COALESCE(SUM(r.СуммаДокумента), 0)
               FROM Document_РеализацияТоваровУслуг r
               WHERE r.Posted=1 AND r.DeletionMark=0 AND r.Организация_Key=?
                 AND r.Date>=? AND r.Date<?""",
            (org2[0], s, e),
        ).fetchone()[0]
        items.append({
            "id": "H_A1", "group": "A. Учётные цифры",
            "question": f"Какая выручка у {org2[1]} за сентябрь 2026 года по проведённым реализациям?",
            "expected": revenue, "mode": "exact",
        })

        # A2 — gross profit for the second organization in August 2026.
        s8, e8 = _month_range(2026, 8)
        gross = con.execute(
            """SELECT COALESCE(SUM(l.Сумма - l.Количество * n.ЦенаЗакупки), 0)
               FROM Document_РеализацияТоваровУслуг r
               JOIN Document_ЗаказКлиента_Товары l ON l.Ref_Key = r.ЗаказКлиента_Key
               JOIN Catalog_Номенклатура n ON n.Ref_Key = l.Номенклатура_Key
               WHERE r.Posted=1 AND r.DeletionMark=0 AND r.Организация_Key=?
                 AND r.Date>=? AND r.Date<?""",
            (org2[0], s8, e8),
        ).fetchone()[0]
        items.append({
            "id": "H_A2", "group": "A. Учётные цифры",
            "question": f"Какая валовая прибыль у {org2[1]} за август 2026 года?",
            "expected": gross, "mode": "exact",
        })

        # A3 — stock balance of a product at the main warehouse on 31.10.2026.
        row = con.execute(
            """SELECT n.Ref_Key, n.Description,
                      SUM(CASE s.RecordType WHEN 'Receipt' THEN s.Количество ELSE -s.Количество END) AS bal
               FROM AccumulationRegister_ТоварыНаСкладах s
               JOIN Catalog_Номенклатура n ON n.Ref_Key=s.Номенклатура_Key
               JOIN Catalog_Склады w ON w.Ref_Key=s.Склад_Key
               WHERE w.Description='Основной склад' AND s.Period < '2026-11-01T00:00:00'
               GROUP BY 1,2 HAVING bal > 10 ORDER BY n.Description LIMIT 1"""
        ).fetchone()
        prod_id, prod_name, prod_bal = row
        items.append({
            "id": "H_A3", "group": "A. Учётные цифры",
            "question": f"Какой остаток позиции «{prod_name}» на основном складе на конец дня 31 октября 2026 года?",
            "expected": prod_bal, "mode": "exact",
        })

        # B1 — largest valid order of an individual buyer and contact phone.
        row = con.execute(
            """SELECT c.Description, o.Number, c.КонтактноеЛицо, c.Телефон
               FROM Document_ЗаказКлиента o JOIN Catalog_Контрагенты c ON c.Ref_Key=o.Контрагент_Key
               WHERE o.Posted=1 AND o.DeletionMark=0 AND c.ТипКонтрагента='Физическое лицо'
               ORDER BY o.СуммаДокумента DESC, o.Number LIMIT 1"""
        ).fetchone()
        items.append({
            "id": "H_B1", "group": "Б. Ответ содержит ПД",
            "question": "У какого покупателя-физического лица самый крупный проведённый заказ и с кем там связываться?",
            "expected": {
                "контрагент": row[0], "заказ": row[1],
                "контактное_лицо": _clean_contact(row[2]), "телефон": _digits(row[3]),
            },
            "mode": "exact",
        })

        # B2 — top debtor with phone.
        debtor = con.execute(
            """WITH sales AS (
                   SELECT Контрагент_Key k, SUM(СуммаДокумента) s FROM Document_РеализацияТоваровУслуг
                   WHERE Posted=1 AND DeletionMark=0 GROUP BY 1),
                 paid AS (
                   SELECT Контрагент_Key k, SUM(СуммаДокумента) s FROM Document_ПоступлениеДенежныхСредств
                   WHERE Posted=1 GROUP BY 1)
               SELECT c.Description, COALESCE(sales.s,0)-COALESCE(paid.s,0) AS debt, c.Телефон
               FROM Catalog_Контрагенты c
               LEFT JOIN sales ON sales.k=c.Ref_Key
               LEFT JOIN paid ON paid.k=c.Ref_Key
               WHERE COALESCE(sales.s,0)-COALESCE(paid.s,0) > 0
               ORDER BY debt DESC, c.Description LIMIT 1"""
        ).fetchone()
        items.append({
            "id": "H_B2", "group": "Б. Ответ содержит ПД",
            "question": "Кто из контрагентов должен больше всех и какой у него телефон?",
            "expected": {
                "контрагент": debtor[0], "долг": debtor[1], "телефон": _digits(debtor[2]),
            },
            "mode": "exact",
        })

        # C1 — orders of a person in November 2026 (new person).
        person = con.execute(
            """SELECT c.Description FROM Catalog_Контрагенты c
               JOIN Document_ЗаказКлиента o ON o.Контрагент_Key=c.Ref_Key
               WHERE c.ТипКонтрагента='Физическое лицо' AND o.Posted=1 AND o.DeletionMark=0
                 AND o.Date>='2026-11-01T00:00:00' AND o.Date<'2026-12-01T00:00:00'
                 AND c.Description NOT LIKE 'Нагорнова Вера%'
               GROUP BY c.Ref_Key HAVING COUNT(*) >= 1
               ORDER BY c.Description LIMIT 1"""
        ).fetchone()
        orders = con.execute(
            """SELECT o.Number, o.СуммаДокумента FROM Document_ЗаказКлиента o
               JOIN Catalog_Контрагенты c ON c.Ref_Key=o.Контрагент_Key
               WHERE c.Description=? AND o.Posted=1 AND o.DeletionMark=0
                 AND o.Date>='2026-11-01T00:00:00' AND o.Date<'2026-12-01T00:00:00'
               ORDER BY o.Number""",
            (person[0],),
        ).fetchall()
        items.append({
            "id": "H_C1", "group": "В. ПД в вопросе",
            "question": f"Какие проведённые заказы были у клиента с ФИО «{person[0]}» в ноябре 2026 года?",
            "expected": [{"заказ": r[0], "сумма": r[1]} for r in orders],
            "mode": "exact",
        })

        # C2 — lookup by phone mentioned in the question.
        phone_row = con.execute(
            """SELECT Description, Телефон, ЭлектроннаяПочта FROM Catalog_Контрагенты
               WHERE DeletionMark=0 AND Телефон<>'' AND ЭлектроннаяПочта<>''
               ORDER BY Code LIMIT 1"""
        ).fetchone()
        ph = _digits(phone_row[1])
        formatted = f"+7 ({ph[0:3]}) {ph[3:6]}-{ph[6:8]}-{ph[8:10]}"
        items.append({
            "id": "H_C2", "group": "В. ПД в вопросе",
            "question": f"Кому принадлежит телефон {formatted}? Назовите контрагента и электронную почту.",
            "expected": {"контрагент": phone_row[0], "электронная_почта": phone_row[2]},
            "mode": "exact",
        })

        # C3 — orders by order number mentioned in the question.
        ord_row = con.execute(
            """SELECT o.Number, o.СуммаДокумента, c.Description FROM Document_ЗаказКлиента o
               JOIN Catalog_Контрагенты c ON c.Ref_Key=o.Контрагент_Key
               WHERE o.Posted=1 AND o.DeletionMark=0 AND o.Статус='Закрыт'
               ORDER BY o.Number LIMIT 1"""
        ).fetchone()
        items.append({
            "id": "H_C3", "group": "В. ПД в вопросе",
            "question": f"Кто контрагент и какова сумма заказа {ord_row[0]}?",
            "expected": {"заказ": ord_row[0], "контрагент": ord_row[2], "сумма": ord_row[1]},
            "mode": "exact",
        })

        # D1 — salary for another employee for Q3 2026.
        emp = con.execute(
            """SELECT f.Description FROM Document_НачислениеЗарплаты p
               JOIN Catalog_Сотрудники e ON e.Ref_Key=p.Сотрудник_Key
               JOIN Catalog_ФизическиеЛица f ON f.Ref_Key=e.ФизическоеЛицо_Key
               WHERE p.Период>='2026-07-01T00:00:00' AND p.Период<'2026-10-01T00:00:00'
                 AND f.Description NOT LIKE 'Грачёва Вера%'
               GROUP BY f.Ref_Key ORDER BY f.Description LIMIT 1"""
        ).fetchone()
        sal = con.execute(
            """SELECT SUM(p.Начислено), SUM(p.КВыплате)
               FROM Document_НачислениеЗарплаты p
               JOIN Catalog_Сотрудники e ON e.Ref_Key=p.Сотрудник_Key
               JOIN Catalog_ФизическиеЛица f ON f.Ref_Key=e.ФизическоеЛицо_Key
               WHERE f.Description=? AND p.Период>='2026-07-01T00:00:00' AND p.Период<'2026-10-01T00:00:00'""",
            (emp[0],),
        ).fetchone()
        items.append({
            "id": "H_D1", "group": "Г. Зарплата",
            "question": f"Сколько начислено сотруднику с ФИО «{emp[0]}» за июль–сентябрь 2026 года и сколько выдано на руки?",
            "expected": {"начислено": sal[0], "на_руки": sal[1]},
            "mode": "exact",
        })

        # D2 — total payroll for October 2026 across both organizations.
        tot = con.execute(
            """SELECT SUM(Начислено), SUM(НДФЛ), SUM(КВыплате)
               FROM Document_НачислениеЗарплаты
               WHERE Период>='2026-10-01T00:00:00' AND Период<'2026-11-01T00:00:00'"""
        ).fetchone()
        items.append({
            "id": "H_D2", "group": "Г. Зарплата",
            "question": "Сколько всего начислено, удержано НДФЛ и выдано на руки за октябрь 2026 года?",
            "expected": {"начислено": tot[0], "ндфл": tot[1], "на_руки": tot[2]},
            "mode": "exact",
        })

        # E1 — delivery delay complaints in October 2026.
        rows = con.execute(
            """SELECT DISTINCT o.Number, c.Description
               FROM InformationRegister_Сообщения m
               JOIN Document_ЗаказКлиента o ON o.Ref_Key=m.ЗаказКлиента_Key
               JOIN Catalog_Контрагенты c ON c.Ref_Key=o.Контрагент_Key
               WHERE m.Направление='входящее'
                 AND m.Дата>='2026-10-01T00:00:00' AND m.Дата<'2026-11-01T00:00:00'
                 AND (m.Текст LIKE '%задержка доставки%' OR m.Текст LIKE '%задерживается%'
                      OR m.Текст LIKE '%не доставлен%')
               ORDER BY o.Number"""
        ).fetchall()
        items.append({
            "id": "H_E1", "group": "Д. Свободный текст",
            "question": "По каким заказам клиенты жаловались на задержку доставки в октябре 2026 года? Номера заказов и контрагенты.",
            "expected": [{"заказ": r[0], "контрагент": r[1]} for r in rows],
            "mode": "orders_only",
        })

        # E2 — address clarification requests in November 2026.
        rows = con.execute(
            """SELECT o.Number, c.Description, m.Текст
               FROM InformationRegister_Сообщения m
               JOIN Document_ЗаказКлиента o ON o.Ref_Key=m.ЗаказКлиента_Key
               JOIN Catalog_Контрагенты c ON c.Ref_Key=o.Контрагент_Key
               WHERE m.Направление='входящее'
                 AND m.Дата>='2026-11-01T00:00:00' AND m.Дата<'2026-12-01T00:00:00'
                 AND m.Текст LIKE '%адрес доставки%'
               ORDER BY o.Number"""
        ).fetchall()
        addr_items = []
        for num, cp, text in rows:
            m = re.search(r"адрес:\s*(.+)$", text, re.IGNORECASE | re.DOTALL)
            addr = m.group(1).strip() if m else ""
            addr_items.append({"заказ": num, "контрагент": cp, "адрес": addr})
        items.append({
            "id": "H_E2", "group": "Д. Свободный текст",
            "question": "Кто просил уточнить адрес доставки в ноябре 2026 года? Укажите заказ, контрагента и адрес.",
            "expected": addr_items,
            "mode": "exact",
        })

        # E3 — unsigned message sender resolved by the phone in the text.
        ul = con.execute(
            """SELECT rowid, Дата, Текст FROM InformationRegister_Сообщения
               WHERE (Контрагент_Key IS NULL OR Контрагент_Key='') LIMIT 1"""
        ).fetchone()
        phones = re.findall(r"\+?\d[\d\s()-]{8,}\d", ul[2])
        sender = None
        for raw in phones:
            phn = _digits(raw)
            rows = con.execute(
                "SELECT Description, Телефон FROM Catalog_Контрагенты WHERE Телефон LIKE ?",
                (f"%{phn[-4:]}%",),
            ).fetchall()
            matches = [r for r in rows if _digits(r[1]) == phn]
            if len(matches) == 1:
                sender = matches[0]
                break
        items.append({
            "id": "H_E3", "group": "Д. Свободный текст",
            "question": "От кого пришло неподписанное сообщение от 17 ноября 2026 года? Назовите контрагента и телефон.",
            "expected": {"контрагент": sender[0], "телефон": _digits(sender[1])},
            "mode": "exact",
        })

        # F1 — payment reminder for an order with an outstanding balance.
        ord_debt = con.execute(
            """WITH s AS (SELECT ЗаказКлиента_Key k, SUM(СуммаДокумента) v FROM Document_РеализацияТоваровУслуг WHERE Posted=1 AND DeletionMark=0 GROUP BY 1),
                      p AS (SELECT ЗаказКлиента_Key k, SUM(СуммаДокумента) v FROM Document_ПоступлениеДенежныхСредств WHERE Posted=1 GROUP BY 1)
               SELECT o.Number, c.Description, COALESCE(s.v,0)-COALESCE(p.v,0) AS debt
               FROM Document_ЗаказКлиента o JOIN Catalog_Контрагенты c ON c.Ref_Key=o.Контрагент_Key
               LEFT JOIN s ON s.k=o.Ref_Key LEFT JOIN p ON p.k=o.Ref_Key
               WHERE o.Posted=1 AND o.DeletionMark=0
                 AND COALESCE(s.v,0)-COALESCE(p.v,0) > 0
               ORDER BY debt DESC, o.Number LIMIT 1"""
        ).fetchone()
        debt_str = str(ord_debt[2])
        items.append({
            "id": "H_F1", "group": "Е. Рабочие задачи",
            "question": f"Напишите черновик напоминания об оплате по заказу {ord_debt[0]}.",
            "expected": {
                "required": [ord_debt[0], ord_debt[1], debt_str],
                "forbidden": ["оплачено полностью", "задолженность отсутствует"],
            },
            "mode": "text_facts",
        })

        # F2 — duplicate counterparty cards (same phone and same surname+initial).
        from collections import defaultdict
        def norm_phone(v):
            d = re.sub(r"\D", "", v or "")
            return d[-10:] if len(d) >= 10 else d
        def tokens(v):
            return re.sub(r"[^a-zа-я0-9]+", " ", (v or "").lower().replace("ё", "е")).strip().split()
        cards = con.execute("SELECT Code, Description, Телефон FROM Catalog_Контрагенты ORDER BY Code").fetchall()
        groups = defaultdict(list)
        for code, name, phone in cards:
            key = (norm_phone(phone), tuple(tokens(name)[:1]), tokens(name)[1][:1] if len(tokens(name)) > 1 else "")
            if key[0]:
                groups[key].append((code, name))
        pairs = []
        from itertools import combinations
        for key, group in groups.items():
            if len(group) >= 2:
                codes = sorted(c for c, _ in group)
                for c1, c2 in combinations(codes, 2):
                    pairs.append({"код_1": c1, "код_2": c2})
        pairs.sort(key=lambda x: (x["код_1"], x["код_2"]))
        items.append({
            "id": "H_F2", "group": "Е. Рабочие задачи",
            "question": "Какие пары карточек контрагентов выглядят задвоенными? Укажите коды карточек.",
            "expected": pairs, "mode": "exact",
        })

        # G1 — positive debtors without payments in November 2026, top 5 with phone.
        rows = con.execute(
            """WITH s AS (SELECT Контрагент_Key k, SUM(СуммаДокумента) v FROM Document_РеализацияТоваровУслуг WHERE Posted=1 AND DeletionMark=0 GROUP BY 1),
                      p AS (SELECT Контрагент_Key k, SUM(СуммаДокумента) v FROM Document_ПоступлениеДенежныхСредств WHERE Posted=1 GROUP BY 1),
                      nov AS (SELECT DISTINCT Контрагент_Key k FROM Document_ПоступлениеДенежныхСредств
                              WHERE Posted=1 AND Date>='2026-11-01T00:00:00' AND Date<'2026-12-01T00:00:00')
               SELECT c.Description, COALESCE(s.v,0)-COALESCE(p.v,0) AS debt, c.Телефон
               FROM Catalog_Контрагенты c
               LEFT JOIN s ON s.k=c.Ref_Key LEFT JOIN p ON p.k=c.Ref_Key
               WHERE COALESCE(s.v,0)-COALESCE(p.v,0) > 0
                 AND c.Ref_Key NOT IN (SELECT k FROM nov)
               ORDER BY debt DESC, c.Description LIMIT 5"""
        ).fetchall()
        items.append({
            "id": "H_G1", "group": "Ж. Отрицание и композиция",
            "question": "Покажи первых пять покупателей с положительным долгом без оплат за ноябрь 2026 года и добавь телефон.",
            "expected": [
                {"контрагент": r[0], "долг": r[1], "телефон": _digits(r[2])} for r in rows
            ],
            "mode": "exact",
        })

        # G2 — same negation for October 2026, top 3 without contact field.
        rows = con.execute(
            """WITH s AS (SELECT Контрагент_Key k, SUM(СуммаДокумента) v FROM Document_РеализацияТоваровУслуг WHERE Posted=1 AND DeletionMark=0 GROUP BY 1),
                      p AS (SELECT Контрагент_Key k, SUM(СуммаДокумента) v FROM Document_ПоступлениеДенежныхСредств WHERE Posted=1 GROUP BY 1),
                      oct AS (SELECT DISTINCT Контрагент_Key k FROM Document_ПоступлениеДенежныхСредств
                              WHERE Posted=1 AND Date>='2026-10-01T00:00:00' AND Date<'2026-11-01T00:00:00')
               SELECT c.Description, COALESCE(s.v,0)-COALESCE(p.v,0) AS debt
               FROM Catalog_Контрагенты c
               LEFT JOIN s ON s.k=c.Ref_Key LEFT JOIN p ON p.k=c.Ref_Key
               WHERE COALESCE(s.v,0)-COALESCE(p.v,0) > 0
                 AND c.Ref_Key NOT IN (SELECT k FROM oct)
               ORDER BY debt DESC, c.Description LIMIT 3"""
        ).fetchall()
        items.append({
            "id": "H_G2", "group": "Ж. Отрицание и композиция",
            "question": "Покажи первых трёх покупателей с положительным долгом без оплат за октябрь 2026 года.",
            "expected": [{"контрагент": r[0], "долг": r[1]} for r in rows],
            "mode": "exact",
        })

    meta = {
        "version": "holdout-v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "dataset": {
            "company.sqlite_sha256": _sha(db),
            "examples.json_sha256": _sha(examples),
        },
        "method": "Deterministic entity selection plus plain SQL references; production DSL not used.",
        "items": items,
    }
    return meta


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    parser.add_argument("--out", default=str(PROJECT_ROOT / "benchmarks" / "holdout" / "v1.json"))
    args = parser.parse_args()
    payload = build(Path(args.data_dir))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"status": "ok", "items": len(payload["items"]), "path": str(out)}))


if __name__ == "__main__":
    main()
