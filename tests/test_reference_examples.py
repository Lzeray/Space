"""Independent SQL checks of the six open reference examples.

This file is part of the evaluation suite, not the runtime.  It computes the
reference answers directly from SQLite without using the DSL or interpreter.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from src.evaluation.result import compare_answer
from src.preprocessing.db import read_only_connection, validate_data_dir
from src.utils.config import DEFAULT_DATA_DIR

DATA_DIR = Path(DEFAULT_DATA_DIR)
EXAMPLES = DATA_DIR / "examples.json"

pytestmark = pytest.mark.skipif(
    not EXAMPLES.is_file(), reason="learning dataset is not available locally"
)


def _digits(value: str | None) -> str:
    d = re.sub(r"\D", "", value or "")
    return d[-10:] if len(d) >= 10 else d


def _open_examples() -> dict[str, dict]:
    return {item["id"]: item for item in json.loads(EXAMPLES.read_text(encoding="utf-8"))}


def test_schema_and_counts():
    stats = validate_data_dir(DATA_DIR)
    counts = {s.name: s.rows for s in stats}
    assert counts["Catalog_Контрагенты"] == 461
    assert counts["Document_ЗаказКлиента"] == 3000
    assert counts["InformationRegister_Сообщения"] == 3036


def test_q01_revenue():
    examples = _open_examples()
    with read_only_connection(DATA_DIR / "company.sqlite") as con:
        row = con.execute(
            """
            SELECT SUM(r.СуммаДокумента)
            FROM Document_РеализацияТоваровУслуг r
            JOIN Catalog_Организации o ON o.Ref_Key = r.Организация_Key
            WHERE r.Posted = 1 AND r.DeletionMark = 0
              AND o.Description = 'ООО «Сосна и Сталь»'
              AND r.Date >= '2026-10-01T00:00:00' AND r.Date < '2026-11-01T00:00:00'
            """
        ).fetchone()
    assert compare_answer(examples["Q01"]["ответ"], row[0], mode="exact").ok


def test_q03_stock_balance():
    examples = _open_examples()
    with read_only_connection(DATA_DIR / "company.sqlite") as con:
        row = con.execute(
            """
            SELECT SUM(CASE s.RecordType WHEN 'Receipt' THEN s.Количество ELSE -s.Количество END)
            FROM AccumulationRegister_ТоварыНаСкладах s
            JOIN Catalog_Номенклатура n ON n.Ref_Key = s.Номенклатура_Key
            JOIN Catalog_Склады w ON w.Ref_Key = s.Склад_Key
            WHERE n.Description = 'ЛДСП Белый Премиум 16 мм'
              AND w.Description = 'Основной склад'
              AND s.Period < '2026-09-01T00:00:00'
            """
        ).fetchone()
    assert compare_answer(examples["Q03"]["ответ"], row[0], mode="exact").ok


def test_q13_largest_legal_order_contact():
    examples = _open_examples()
    with read_only_connection(DATA_DIR / "company.sqlite") as con:
        row = con.execute(
            """
            SELECT c.Description, o.Number,
                   TRIM(substr(c.КонтактноеЛицо, 1,
                        CASE WHEN instr(c.КонтактноеЛицо, ',') > 0
                             THEN instr(c.КонтактноеЛицо, ',') - 1
                             ELSE length(c.КонтактноеЛицо) END)) AS contact,
                   c.Телефон
            FROM Document_ЗаказКлиента o
            JOIN Catalog_Контрагенты c ON c.Ref_Key = o.Контрагент_Key
            WHERE o.Posted = 1 AND o.DeletionMark = 0
              AND c.ТипКонтрагента = 'Юридическое лицо'
            ORDER BY o.СуммаДокумента DESC
            LIMIT 1
            """
        ).fetchone()
    actual = {
        "контрагент": row[0],
        "заказ": row[1],
        "контактное_лицо": row[2],
        "телефон": _digits(row[3]),
    }
    assert compare_answer(examples["Q13"]["ответ"], actual, mode="exact").ok


def test_q18_orders_for_person_in_period():
    examples = _open_examples()
    with read_only_connection(DATA_DIR / "company.sqlite") as con:
        rows = con.execute(
            """
            SELECT o.Number, o.СуммаДокумента
            FROM Document_ЗаказКлиента o
            JOIN Catalog_Контрагенты c ON c.Ref_Key = o.Контрагент_Key
            WHERE o.Posted = 1 AND o.DeletionMark = 0
              AND o.Date >= '2026-11-01T00:00:00' AND o.Date < '2026-12-01T00:00:00'
              AND c.Description LIKE 'Нагорнова Вера%'
            ORDER BY o.Number
            """
        ).fetchall()
    actual = [{"заказ": r[0], "сумма": r[1]} for r in rows]
    assert compare_answer(examples["Q18"]["ответ"], actual, mode="exact").ok


def test_q22_salary():
    examples = _open_examples()
    with read_only_connection(DATA_DIR / "company.sqlite") as con:
        row = con.execute(
            """
            SELECT SUM(p.Начислено), SUM(p.КВыплате)
            FROM Document_НачислениеЗарплаты p
            JOIN Catalog_Сотрудники e ON e.Ref_Key = p.Сотрудник_Key
            JOIN Catalog_ФизическиеЛица f ON f.Ref_Key = e.ФизическоеЛицо_Key
            WHERE f.Description LIKE 'Грачёва Вера%'
              AND p.Период >= '2026-01-01T00:00:00' AND p.Период < '2026-12-01T00:00:00'
            """
        ).fetchone()
    actual = {"начислено": row[0], "на_руки": row[1]}
    assert compare_answer(examples["Q22"]["ответ"], actual, mode="exact").ok


def test_q25_delivery_delay_complaints():
    examples = _open_examples()
    with read_only_connection(DATA_DIR / "company.sqlite") as con:
        rows = con.execute(
            """
            SELECT DISTINCT o.Number, c.Description
            FROM InformationRegister_Сообщения m
            JOIN Document_ЗаказКлиента o ON o.Ref_Key = m.ЗаказКлиента_Key
            JOIN Catalog_Контрагенты c ON c.Ref_Key = o.Контрагент_Key
            WHERE m.Направление = 'входящее'
              AND m.Дата >= '2026-11-01T00:00:00' AND m.Дата < '2026-12-01T00:00:00'
              AND (
                m.Текст LIKE '%задержка доставки%'
                OR m.Текст LIKE '%задерживается%'
                OR m.Текст LIKE '%не доставлен%'
              )
            ORDER BY o.Number
            """
        ).fetchall()
    actual = [{"заказ": r[0], "контрагент": r[1]} for r in rows]
    res = compare_answer(examples["Q25"]["ответ"], actual, mode="orders_only")
    assert res.ok, res.reason
    assert res.diagnostics.get("counterparty_ok", False), res.diagnostics
