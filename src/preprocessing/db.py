"""Read-only access to the company SQLite database.

Only metadata and aggregates are exposed through helpers.  The connection is
opened with ``mode=ro`` and ``query_only`` so no runtime component can modify
the company data.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

TABLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "Catalog_Организации": ("Ref_Key", "Description", "ИНН"),
    "Catalog_Склады": ("Ref_Key", "Description"),
    "Catalog_Номенклатура": (
        "Ref_Key", "Code", "Description", "Группа", "ЕдиницаИзмерения",
        "ЦенаЗакупки", "ЦенаПродажи", "DeletionMark",
    ),
    "Catalog_Контрагенты": (
        "Ref_Key", "Code", "Description", "ТипКонтрагента", "ИНН", "Телефон",
        "ЭлектроннаяПочта", "Адрес", "ДатаРождения", "КонтактноеЛицо",
        "КаналПродаж", "ОсновнойМенеджер_Key", "DeletionMark", "Комментарий",
    ),
    "Catalog_ФизическиеЛица": (
        "Ref_Key", "Description", "ДатаРождения", "ИНН", "СНИЛС",
        "ПаспортныеДанные", "АдресРегистрации", "Телефон",
    ),
    "Catalog_Сотрудники": (
        "Ref_Key", "Code", "ФизическоеЛицо_Key", "Description", "Должность",
        "Оклад", "Организация_Key",
    ),
    "Document_ЗаказКлиента": (
        "Ref_Key", "Number", "Date", "Posted", "DeletionMark",
        "Организация_Key", "Контрагент_Key", "Менеджер_Key", "Статус",
        "СуммаДокумента", "АдресДоставки", "Комментарий",
    ),
    "Document_ЗаказКлиента_Товары": (
        "Ref_Key", "LineNumber", "Номенклатура_Key", "Склад_Key",
        "Количество", "Цена", "СкидкаПроцент", "Сумма",
    ),
    "Document_РеализацияТоваровУслуг": (
        "Ref_Key", "Number", "Date", "Posted", "DeletionMark",
        "ЗаказКлиента_Key", "Организация_Key", "Контрагент_Key",
        "СуммаДокумента",
    ),
    "Document_ПоступлениеДенежныхСредств": (
        "Ref_Key", "Number", "Date", "Posted", "Организация_Key",
        "Контрагент_Key", "ЗаказКлиента_Key", "СуммаДокумента",
        "НазначениеПлатежа",
    ),
    "Document_ПоступлениеТоваровУслуг": (
        "Ref_Key", "Number", "Date", "Posted", "Организация_Key",
        "Контрагент_Key", "СуммаДокумента",
    ),
    "Document_ПоступлениеТоваровУслуг_Товары": (
        "Ref_Key", "LineNumber", "Номенклатура_Key", "Количество",
        "Цена", "Сумма",
    ),
    "Document_НачислениеЗарплаты": (
        "Период", "Организация_Key", "Сотрудник_Key", "Начислено",
        "НДФЛ", "КВыплате",
    ),
    "AccumulationRegister_ТоварыНаСкладах": (
        "Period", "Recorder", "RecordType", "Номенклатура_Key",
        "Склад_Key", "Количество",
    ),
    "InformationRegister_Сообщения": (
        "Номер", "Дата", "Канал", "Направление", "Контрагент_Key",
        "ЗаказКлиента_Key", "Текст",
    ),
}


class SchemaError(RuntimeError):
    """Raised when the expected learning-set schema does not match."""


@dataclass(frozen=True)
class TableStats:
    name: str
    rows: int


def open_readonly(db_path: Path | str) -> sqlite3.Connection:
    path = Path(db_path)
    if not path.is_file():
        raise FileNotFoundError(f"Database not found: {path}")
    uri = f"file:{path.resolve().as_posix()}?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA query_only = ON")
    return con


def validate_schema(con: sqlite3.Connection) -> list[TableStats]:
    """Verify required tables and columns; return row counts."""
    placeholders = ",".join("?" for _ in TABLE_COLUMNS)
    existing = {
        r[0]
        for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    missing_tables = [t for t in TABLE_COLUMNS if t not in existing]
    if missing_tables:
        raise SchemaError(f"Missing tables: {missing_tables}")
    for table, expected in TABLE_COLUMNS.items():
        actual = [r[1] for r in con.execute(f'PRAGMA table_info("{table}")')]
        missing_cols = [c for c in expected if c not in actual]
        if missing_cols:
            raise SchemaError(f"{table}: missing columns {missing_cols}")
    stats: list[TableStats] = []
    for table in TABLE_COLUMNS:
        count = con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
        stats.append(TableStats(table, int(count)))
    return stats


def validate_data_dir(data_dir: Path | str) -> list[TableStats]:
    data_dir = Path(data_dir)
    db = data_dir / "company.sqlite"
    examples = data_dir / "examples.json"
    if not examples.is_file():
        raise FileNotFoundError(f"examples.json not found in {data_dir}")
    with read_only_connection(db) as con:
        return validate_schema(con)


@contextmanager
def read_only_connection(db_path: Path | str) -> Iterator[sqlite3.Connection]:
    con = open_readonly(db_path)
    try:
        yield con
    finally:
        con.close()


def query_rows(con: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
    return list(con.execute(sql, params))


def scalar(con: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> Any:
    row = con.execute(sql, params).fetchone()
    return row[0] if row else None
