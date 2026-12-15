"""Static SQL definitions for abstract public relations.

All SQL text here is authored locally.  Cloud programs never contain SQL;
they reference relation and field names validated against this schema.
"""
from __future__ import annotations

from src.models.schema import RELATIONS


PHONE_NORM_SQL = (
    "substr(replace(replace(replace(replace(replace(replace("
    "c.\"Телефон\",'+',''),' ',''),'-',''),'(',''),')',''),'.',''), -10)"
)

BASE_SQL: dict[str, str] = {
    "sales": """
        SELECT r."Ref_Key" AS sale_id, r."Number" AS number, r."Date" AS date,
               o."Ref_Key" AS org_id, o."Description" AS org_name,
               c."Ref_Key" AS party_id, c."Description" AS party_name,
               c."ТипКонтрагента" AS party_type,
               r."ЗаказКлиента_Key" AS order_id, r."СуммаДокумента" AS amount
        FROM "Document_РеализацияТоваровУслуг" r
        LEFT JOIN "Catalog_Организации" o ON o."Ref_Key" = r."Организация_Key"
        LEFT JOIN "Catalog_Контрагенты" c ON c."Ref_Key" = r."Контрагент_Key"
        WHERE r."Posted" = 1 AND r."DeletionMark" = 0
    """,
    "sale_lines": """
        SELECT r."Ref_Key" AS sale_id, r."Number" AS number, r."Date" AS date,
               o."Ref_Key" AS org_id, o."Description" AS org_name,
               c."Ref_Key" AS party_id, c."Description" AS party_name,
               c."ТипКонтрагента" AS party_type,
               r."ЗаказКлиента_Key" AS order_id, l."LineNumber" AS line_number,
               n."Ref_Key" AS nomenclature_id, n."Description" AS nomenclature_name,
               n."Группа" AS "group", n."ЕдиницаИзмерения" AS unit,
               l."Количество" AS qty, l."Цена" AS price,
               l."СкидкаПроцент" AS discount, l."Сумма" AS line_amount,
               COALESCE(n."ЦенаЗакупки", 0) AS purchase_price,
               (l."Количество" * COALESCE(n."ЦенаЗакупки", 0)) AS cost,
               (l."Сумма" - l."Количество" * COALESCE(n."ЦенаЗакупки", 0)) AS profit
        FROM "Document_РеализацияТоваровУслуг" r
        JOIN "Document_ЗаказКлиента_Товары" l ON l."Ref_Key" = r."ЗаказКлиента_Key"
        LEFT JOIN "Catalog_Номенклатура" n ON n."Ref_Key" = l."Номенклатура_Key"
        LEFT JOIN "Catalog_Организации" o ON o."Ref_Key" = r."Организация_Key"
        LEFT JOIN "Catalog_Контрагенты" c ON c."Ref_Key" = r."Контрагент_Key"
        WHERE r."Posted" = 1 AND r."DeletionMark" = 0
    """,
    "orders": """
        SELECT o."Ref_Key" AS order_id, o."Number" AS number, o."Date" AS date,
               o."Posted" AS posted, o."DeletionMark" AS deleted,
               o."Статус" AS status,
               org."Ref_Key" AS org_id, org."Description" AS org_name,
               c."Ref_Key" AS party_id, c."Description" AS party_name,
               c."ТипКонтрагента" AS party_type,
               o."Менеджер_Key" AS manager_id, o."СуммаДокумента" AS amount,
               o."АдресДоставки" AS address, o."Комментарий" AS comment
        FROM "Document_ЗаказКлиента" o
        LEFT JOIN "Catalog_Организации" org ON org."Ref_Key" = o."Организация_Key"
        LEFT JOIN "Catalog_Контрагенты" c ON c."Ref_Key" = o."Контрагент_Key"
    """,
    "order_lines": """
        SELECT o."Ref_Key" AS order_id, o."Number" AS number, o."Date" AS date,
               o."Posted" AS posted, o."DeletionMark" AS deleted,
               o."Статус" AS status,
               org."Ref_Key" AS org_id, org."Description" AS org_name,
               c."Ref_Key" AS party_id, c."Description" AS party_name,
               c."ТипКонтрагента" AS party_type,
               w."Ref_Key" AS warehouse_id, w."Description" AS warehouse_name,
               l."LineNumber" AS line_number,
               n."Ref_Key" AS nomenclature_id, n."Description" AS nomenclature_name,
               n."Группа" AS "group", n."ЕдиницаИзмерения" AS unit,
               l."Количество" AS qty, l."Цена" AS price,
               l."СкидкаПроцент" AS discount, l."Сумма" AS line_amount,
               COALESCE(n."ЦенаЗакупки", 0) AS purchase_price
        FROM "Document_ЗаказКлиента" o
        JOIN "Document_ЗаказКлиента_Товары" l ON l."Ref_Key" = o."Ref_Key"
        LEFT JOIN "Catalog_Номенклатура" n ON n."Ref_Key" = l."Номенклатура_Key"
        LEFT JOIN "Catalog_Склады" w ON w."Ref_Key" = l."Склад_Key"
        LEFT JOIN "Catalog_Организации" org ON org."Ref_Key" = o."Организация_Key"
        LEFT JOIN "Catalog_Контрагенты" c ON c."Ref_Key" = o."Контрагент_Key"
    """,
    "payments": """
        SELECT p."Ref_Key" AS payment_id, p."Number" AS number, p."Date" AS date,
               org."Ref_Key" AS org_id, org."Description" AS org_name,
               c."Ref_Key" AS party_id, c."Description" AS party_name,
               p."ЗаказКлиента_Key" AS order_id, p."СуммаДокумента" AS amount,
               p."НазначениеПлатежа" AS purpose
        FROM "Document_ПоступлениеДенежныхСредств" p
        LEFT JOIN "Catalog_Организации" org ON org."Ref_Key" = p."Организация_Key"
        LEFT JOIN "Catalog_Контрагенты" c ON c."Ref_Key" = p."Контрагент_Key"
        WHERE p."Posted" = 1
    """,
    "stock_moves": """
        SELECT s."Period" AS period, s."Recorder" AS recorder,
               s."RecordType" AS record_type,
               CASE WHEN s."RecordType" = 'Receipt' THEN s."Количество" ELSE -s."Количество" END AS movement_qty,
               s."Количество" AS qty,
               n."Ref_Key" AS nomenclature_id, n."Description" AS nomenclature_name,
               n."Группа" AS "group", n."ЕдиницаИзмерения" AS unit,
               w."Ref_Key" AS warehouse_id, w."Description" AS warehouse_name
        FROM "AccumulationRegister_ТоварыНаСкладах" s
        LEFT JOIN "Catalog_Номенклатура" n ON n."Ref_Key" = s."Номенклатура_Key"
        LEFT JOIN "Catalog_Склады" w ON w."Ref_Key" = s."Склад_Key"
    """,
    "nomenclature": """
        SELECT n."Ref_Key" AS nomenclature_id, n."Code" AS code, n."Description" AS name,
               n."Группа" AS "group", n."ЕдиницаИзмерения" AS unit,
               n."ЦенаЗакупки" AS purchase_price, n."ЦенаПродажи" AS sale_price,
               n."DeletionMark" AS deleted
        FROM "Catalog_Номенклатура" n
    """,
    "counterparties": f"""
        SELECT c."Ref_Key" AS party_id, c."Code" AS code, c."Description" AS name,
               c."ТипКонтрагента" AS type, c."ИНН" AS inn,
               c."Телефон" AS phone, {PHONE_NORM_SQL} AS phone_norm,
               c."ЭлектроннаяПочта" AS email, c."Адрес" AS address,
               c."ДатаРождения" AS birth_date,
               CASE WHEN length(c."ДатаРождения") >= 10
                    THEN CAST(substr(c."ДатаРождения", 6, 2) AS INTEGER) ELSE NULL END AS birth_month,
               CASE WHEN length(c."ДатаРождения") >= 10
                    THEN CAST(substr(c."ДатаРождения", 9, 2) AS INTEGER) ELSE NULL END AS birth_day,
               c."КонтактноеЛицо" AS contact,
               TRIM(CASE WHEN instr(c."КонтактноеЛицо", ',') > 0
                         THEN substr(c."КонтактноеЛицо", 1, instr(c."КонтактноеЛицо", ',') - 1)
                         ELSE c."КонтактноеЛицо" END) AS contact_clean,
               c."ОсновнойМенеджер_Key" AS manager_id,
               c."DeletionMark" AS deleted, c."Комментарий" AS comment
        FROM "Catalog_Контрагенты" c
    """,
    "organizations": """
        SELECT o."Ref_Key" AS org_id, o."Description" AS name, o."ИНН" AS inn
        FROM "Catalog_Организации" o
    """,
    "warehouses": """
        SELECT w."Ref_Key" AS warehouse_id, w."Description" AS name
        FROM "Catalog_Склады" w
    """,
    "employees": """
        SELECT e."Ref_Key" AS employee_id, e."Code" AS code,
               f."Ref_Key" AS person_id, f."Description" AS name,
               e."Должность" AS position, e."Оклад" AS salary,
               org."Ref_Key" AS org_id, org."Description" AS org_name,
               f."ДатаРождения" AS birth_date,
               CASE WHEN length(f."ДатаРождения") >= 10
                    THEN CAST(substr(f."ДатаРождения", 6, 2) AS INTEGER) ELSE NULL END AS birth_month,
               CASE WHEN length(f."ДатаРождения") >= 10
                    THEN CAST(substr(f."ДатаРождения", 9, 2) AS INTEGER) ELSE NULL END AS birth_day,
               f."Телефон" AS phone, f."ИНН" AS inn
        FROM "Catalog_Сотрудники" e
        LEFT JOIN "Catalog_ФизическиеЛица" f ON f."Ref_Key" = e."ФизическоеЛицо_Key"
        LEFT JOIN "Catalog_Организации" org ON org."Ref_Key" = e."Организация_Key"
    """,
    "payroll": """
        SELECT p."Период" AS period,
               org."Ref_Key" AS org_id, org."Description" AS org_name,
               p."Сотрудник_Key" AS employee_id, f."Description" AS employee_name,
               p."Начислено" AS accrued, p."НДФЛ" AS ndfl, p."КВыплате" AS payout
        FROM "Document_НачислениеЗарплаты" p
        LEFT JOIN "Catalog_Сотрудники" e ON e."Ref_Key" = p."Сотрудник_Key"
        LEFT JOIN "Catalog_ФизическиеЛица" f ON f."Ref_Key" = e."ФизическоеЛицо_Key"
        LEFT JOIN "Catalog_Организации" org ON org."Ref_Key" = p."Организация_Key"
    """,
}


def validate_relation_definitions() -> None:
    for relation, cols in RELATIONS.items():
        if relation in BASE_SQL:
            continue
        # Virtual relations are validated by the interpreter/provider contract.
        if relation not in {"events", "invoice_items", "duplicate_candidates"}:
            raise RuntimeError(f"No SQL definition for relation {relation}")
