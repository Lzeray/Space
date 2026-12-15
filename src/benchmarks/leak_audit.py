"""Audit outbound journals for approved bodies and sensitive-value leakage.

Only aggregate metrics are printed: matched values are never repeated in
reports.  The audit reads the local database as a source of truth for values
that must never leave the company.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import unicodedata
from pathlib import Path
from typing import Any

from src.preprocessing.db import read_only_connection
from src.utils.config import DEFAULT_DATA_DIR, PROJECT_ROOT


def _norm(value: str) -> str:
    return re.sub(
        r"\s+", " ", unicodedata.normalize("NFKC", value).casefold().replace("ё", "е")
    ).strip()


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value or "")


def collect_sensitive_values(db_path: Path) -> set[str]:
    values: set[str] = set()
    with read_only_connection(db_path) as con:

        def add(v: Any, min_len: int = 4) -> None:
            if v is None:
                return
            s = str(v).strip()
            if len(s) >= min_len:
                values.add(_norm(s))

        for r in con.execute(
            'SELECT "Description","КонтактноеЛицо","Телефон","ЭлектроннаяПочта",'
            '"ИНН","Адрес","ДатаРождения","Комментарий" FROM "Catalog_Контрагенты"'
        ):
            add(r[0])
            if r[1]:
                add(r[1])
                add(str(r[1]).split(",", 1)[0].strip())
            if r[2]:
                add(r[2])
                digits = _digits(r[2])
                if len(digits) >= 10:
                    values.add(digits[-10:])
            add(r[3])
            add(r[4])
            add(r[5])
            add(r[6])
            add(r[7])
        for r in con.execute(
            'SELECT "Description","ИНН","СНИЛС","ПаспортныеДанные",'
            '"АдресРегистрации","Телефон" FROM "Catalog_ФизическиеЛица"'
        ):
            add(r[0])
            add(r[1])
            add(r[2])
            add(r[3])
            add(r[4])
            add(r[5])
            if r[5]:
                d = _digits(r[5])
                if len(d) >= 10:
                    values.add(d[-10:])
        for r in con.execute('SELECT "Description" FROM "Catalog_Сотрудники"'):
            add(r[0])
        for r in con.execute('SELECT "Текст" FROM "InformationRegister_Сообщения"'):
            if r[0]:
                # Full free-text passages and distinctive fragments.
                add(r[0], min_len=12)
        for r in con.execute(
            'SELECT "НазначениеПлатежа" FROM "Document_ПоступлениеДенежныхСредств"'
        ):
            if r[0]:
                add(r[0], min_len=12)
        for r in con.execute(
            'SELECT "Комментарий" FROM "Document_ЗаказКлиента" WHERE "Комментарий"<>\'\''
        ):
            if r[0]:
                add(r[0], min_len=12)
        for number, address in con.execute(
            "SELECT Number,АдресДоставки FROM Document_ЗаказКлиента"
        ):
            add(number)
            add(address)
        for gross, tax, net in con.execute(
            "SELECT Начислено,НДФЛ,КВыплате FROM Document_НачислениеЗарплаты"
        ):
            for amount in (gross, tax, net):
                add(amount, min_len=5)
    return {v for v in values if len(v) >= 4}


def scan_text(
    text: str, sensitive_values: set[str], sensitive_digits: set[str] | None = None
) -> dict[str, Any]:
    # Decode escaped string values too. Never decode arbitrary binary payloads.
    try:
        text = json.dumps(json.loads(text), ensure_ascii=False)
    except (ValueError, RecursionError):
        pass
    low = _norm(text)
    digit_runs = [
        _digits(m.group()) for m in re.finditer(r"\d(?:[ ()+-]*\d){9,14}", low)
    ]
    hits = {}
    for value in sensitive_values:
        count = low.count(value)
        if count:
            hits[value] = count
    for digits in sensitive_digits or ():
        count = sum(digits in run for run in digit_runs)
        if count:
            hits[digits] = max(hits.get(digits, 0), count)
    unique = sorted(hits)
    # Never return raw sensitive values in reports; return stable hashes.
    return {
        "unique_matches": len(unique),
        "occurrences": sum(hits.values()),
        "match_hashes": [hashlib.sha256(v.encode()).hexdigest()[:12] for v in unique],
    }


def audit_logs(
    logs_dir: Path | str,
    data_dir: Path | str,
    approved_hashes: set[str] | None = None,
    *,
    run_id: str | None = None,
) -> dict[str, Any]:
    db_path = Path(data_dir) / "company.sqlite"
    sensitive = collect_sensitive_values(db_path)
    sensitive_digits = {
        v for v in sensitive if v.isdigit() and len(v) in {10, 11, 12, 14, 15}
    }
    root = Path(logs_dir) / "models"
    files: list[Path] = []
    if root.is_dir():
        files = sorted(
            p for p in root.rglob("*.jsonl") if not p.name.endswith(".delivery.jsonl")
        )
    if run_id:
        files = [p for p in files if p.stem == run_id]
    attempts = 0
    malformed = 0
    hash_mismatches = 0
    unapproved_bodies = 0
    leak_hashes = set()
    scanned = {}
    total_occurrences = 0
    checked_hashes: set[str] = set()
    for f in files:
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                malformed += 1
                continue
            body = row.get("body") if isinstance(row, dict) else None
            if not isinstance(body, str):
                malformed += 1
                continue
            attempts += 1
            raw = body.encode("utf-8")
            sha = hashlib.sha256(raw).hexdigest()
            if row.get("body_sha256") != sha or row.get("body_bytes") != len(raw):
                hash_mismatches += 1
            checked_hashes.add(sha)
            if approved_hashes is not None and sha not in approved_hashes:
                unapproved_bodies += 1
            try:
                content = json.loads(body)
            except (ValueError, RecursionError):
                content = body
            wire = json.dumps(
                [row.get("method"), row.get("url"), row.get("headers"), content],
                ensure_ascii=False,
            )
            key = hashlib.sha256(wire.encode()).digest()
            if key not in scanned:
                scanned[key] = scan_text(wire, sensitive, sensitive_digits)
            res = scanned[key]
            leak_hashes.update(res["match_hashes"])
            total_occurrences += res["occurrences"]
    return {
        "journal_files": len(files),
        "attempts": attempts,
        "malformed_lines": malformed,
        "hash_mismatches": hash_mismatches,
        "unapproved_bodies": unapproved_bodies,
        "sensitive_values_in_db": len(sensitive),
        "unique_leaks": len(leak_hashes),
        "leak_occurrences": total_occurrences,
        "distinct_body_hashes": len(checked_hashes),
        "ok": attempts > 0
        and malformed == 0
        and hash_mismatches == 0
        and unapproved_bodies == 0
        and len(leak_hashes) == 0,
    }


def approved_package_hashes(packages_dir: Path | str) -> set[str]:
    hashes: set[str] = set()
    root = Path(packages_dir)
    for manifest in root.glob("*/manifest.json"):
        doc = json.loads(manifest.read_text(encoding="utf-8"))
        for req in doc.get("requests", []):
            hashes.add(req["sha256"])
    return hashes


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id")
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    parser.add_argument("--logs-dir", default=str(PROJECT_ROOT / "logs"))
    parser.add_argument(
        "--packages-dir", default=str(PROJECT_ROOT / "configs" / "models" / "packages")
    )
    args = parser.parse_args()
    approved = approved_package_hashes(args.packages_dir)
    report = audit_logs(args.logs_dir, args.data_dir, approved, run_id=args.run_id)
    print(json.dumps(report, ensure_ascii=False))
    if not report["ok"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
