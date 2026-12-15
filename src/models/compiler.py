"""Compile a validated JSON AST to a parameterized SQLite SELECT.

No model string is ever concatenated into SQL.  Identifiers come from the
validated public schema; values are bound through parameters.  Virtual
relations are materialized from locally verified rows as JSON arrays bound as
SQL parameters.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from src.models.errors import ProgramValidationError, SlotValidationError
from src.models.relations import BASE_SQL
from src.models.schema import ALLOWED_SLOTS, EVIDENCE_RELATIONS, RELATIONS, VIRTUAL_RELATIONS


@dataclass
class CompiledProgram:
    sql: str
    params: list[Any]
    has_provenance: bool
    output_step: str
    footer_sql: str | None = None
    footer_has_provenance: bool = False


def validate_bindings(slots: list[str], bindings: dict[str, Any]) -> dict[str, Any]:
    declared = set(slots)
    provided = set(bindings)
    missing = declared - provided
    if missing:
        raise SlotValidationError(f"Missing slot bindings: {sorted(missing)}")
    extra = provided - declared
    if extra:
        raise SlotValidationError(f"Unexpected slot bindings: {sorted(extra)}")
    out: dict[str, Any] = {}
    for slot in slots:
        value = bindings[slot]
        kind = ALLOWED_SLOTS[slot]
        if kind == "id_list":
            if not isinstance(value, list) or not value or len(value) > 500 or any(
                not isinstance(x, (str, int)) or not str(x) for x in value
            ):
                raise SlotValidationError(f"Slot {slot} must be a non-empty id list")
            out[slot] = [str(x) for x in value]
        elif kind == "text_list":
            if not isinstance(value, list) or not value or len(value) > 20 or any(
                not isinstance(x, str) or not x or len(x) > 100 for x in value
            ):
                raise SlotValidationError(f"Slot {slot} must be a non-empty text list")
            out[slot] = list(value)
        elif kind == "period":
            if not isinstance(value, dict) or set(value) != {"start", "end"}:
                raise SlotValidationError(f"Slot {slot} must be period {{start,end}}")
            start, end = value["start"], value["end"]
            if not isinstance(start, str) or not isinstance(end, str):
                raise SlotValidationError(f"Slot {slot} dates must be ISO strings")
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", start) or not re.fullmatch(
                r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", end
            ):
                raise SlotValidationError(f"Slot {slot} dates must be YYYY-MM-DDTHH:MM:SS")
            if start >= end:
                raise SlotValidationError(f"Slot {slot} period start must be before end")
            out[slot] = {"start": start, "end": end}
        elif kind == "limit_int":
            if not isinstance(value, int) or isinstance(value, bool) or not (1 <= value <= 200):
                raise SlotValidationError(f"Slot {slot} must be integer 1..200")
            out[slot] = value
        elif kind == "month_int":
            if not isinstance(value, int) or isinstance(value, bool) or not (1 <= value <= 12):
                raise SlotValidationError(f"Slot {slot} must be month 1..12")
            out[slot] = value
        else:  # pragma: no cover
            raise SlotValidationError(f"Unsupported slot kind: {kind}")
    return out


def compile_program(
    program: dict[str, Any],
    bindings: dict[str, Any],
    virtual_rows: dict[str, list[dict[str, Any]]] | None = None,
) -> CompiledProgram:
    from src.models.dsl import validate_program_structure

    validate_program_structure(program)
    bound = validate_bindings(list(program.get("slots", [])), bindings)
    virtual_rows = virtual_rows or {}
    params: list[Any] = []
    ctes: list[str] = []
    schemas: dict[str, tuple[str, ...]] = {}
    has_prov: dict[str, bool] = {}

    def q(name: str) -> str:
        return '"' + name.replace('"', '""') + '"'

    def add_cte(sid: str, sql: str) -> None:
        ctes.append(f"{q(sid)} AS ({sql})")

    def compile_condition(cond: Any, columns: tuple[str, ...]) -> str:
        if isinstance(cond, list):
            return " AND ".join(compile_condition(c, columns) for c in cond)
        if "all" in cond:
            return "(" + " AND ".join(compile_condition(c, columns) for c in cond["all"]) + ")"
        if "any" in cond:
            return "(" + " OR ".join(compile_condition(c, columns) for c in cond["any"]) + ")"
        if "not" in cond:
            return "(NOT " + compile_condition(cond["not"], columns) + ")"
        fld = q(cond["field"])
        op = cond["op"]
        if op in {"eq", "ne", "gt", "gte", "lt", "lte"}:
            value = cond["value"]
            if isinstance(value, bool):
                value = 1 if value else 0
            params.append(value)
            sqlop = {"eq": "=", "ne": "!=", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[op]
            return f"({fld} {sqlop} ?)"
        if op in {"in", "not_in"}:
            vals = cond["value"]
            if not vals:
                return "0=1"
            placeholders = ",".join("?" for _ in vals)
            for v in vals:
                params.append(1 if v is True else 0 if v is False else v)
            return f"({fld} {'IN' if op == 'in' else 'NOT IN'} ({placeholders}))"
        if op in {"eq_slot", "ne_slot", "in_slot", "not_in_slot"}:
            slot = cond["slot"]
            value = bound[slot]
            if not isinstance(value, list):
                value = [value]
            if not value:
                return "0=1" if op in {"eq_slot", "in_slot"} else "1=1"
            placeholders = ",".join("?" for _ in value)
            params.extend(value)
            neg = op in {"ne_slot", "not_in_slot"}
            return f"({fld} {'NOT IN' if neg else 'IN'} ({placeholders}))"
        if op in {"in_period", "before_period_start", "before_period_end", "on_or_after_period_start"}:
            period = bound[cond["slot"]]
            if op == "in_period":
                params.extend([period["start"], period["end"]])
                return f"({fld} >= ? AND {fld} < ?)"
            if op == "before_period_start":
                params.append(period["start"])
                return f"({fld} < ?)"
            if op == "before_period_end":
                params.append(period["end"])
                return f"({fld} < ?)"
            params.append(period["start"])
            return f"({fld} >= ?)"
        if op == "is_null":
            return f"({fld} IS NULL)"
        if op == "not_null":
            return f"({fld} IS NOT NULL)"
        raise ProgramValidationError(f"Unsupported condition: {op}")

    def compile_expr(expr: Any) -> str:
        key, val = next(iter(expr.items()))
        if key == "ref":
            return q(val)
        if key == "const":
            if val is None or isinstance(val, bool):
                params.append(val)
                return "?"
            if isinstance(val, (int, float)):
                params.append(val)
                return "?"
            raise ProgramValidationError("Unsupported expression constant")
        if key == "add":
            return "(" + " + ".join(compile_expr(x) for x in val) + ")"
        if key == "sub":
            return f"({compile_expr(val[0])} - {compile_expr(val[1])})"
        if key == "mul":
            return "(" + " * ".join(compile_expr(x) for x in val) + ")"
        if key == "div":
            return f"(CAST({compile_expr(val[0])} AS REAL) / NULLIF({compile_expr(val[1])}, 0))"
        if key == "neg":
            return f"(-({compile_expr(val)}))"
        if key == "coalesce":
            return "COALESCE(" + ", ".join(compile_expr(x) for x in val) + ")"
        if key == "nullif":
            return f"NULLIF({compile_expr(val[0])}, {compile_expr(val[1])})"
        if key == "round":
            return f"ROUND({compile_expr(val[0])}, {int(val[1])})"
        if key == "substr_before":
            sep = val[1]
            params.append(sep)
            ex = compile_expr(val[0])
            return (f"(CASE WHEN instr({ex}, ?) > 0 THEN trim(substr({ex}, 1, instr({ex}, ?) - 1)) "
                    f"ELSE trim({ex}) END)")
        if key == "trim":
            return f"TRIM({compile_expr(val)})"
        if key == "phone_norm":
            return f"phone_norm({compile_expr(val)})"
        if key == "concat":
            return "(" + " || ".join(f"COALESCE(CAST({compile_expr(x)} AS TEXT), '')" for x in val) + ")"
        if key == "max":
            return f"MAX({compile_expr(val[0])}, {compile_expr(val[1])})"
        if key == "min":
            return f"MIN({compile_expr(val[0])}, {compile_expr(val[1])})"
        raise ProgramValidationError(f"Unsupported expression: {key}")

    for step in program["steps"]:
        sid = step["id"]
        op = step["op"]
        if op == "relation":
            rel = step["name"]
            if rel in BASE_SQL:
                sql = f"SELECT * FROM ({BASE_SQL[rel]})"
            elif rel in VIRTUAL_RELATIONS:
                if rel not in virtual_rows:
                    raise ProgramValidationError(f"Virtual relation {rel} unavailable")
                rows = virtual_rows[rel]
                cols = RELATIONS[rel]
                sel = [f"json_extract(value, '$.{c}') AS {q(c)}" for c in cols]
                if rel in EVIDENCE_RELATIONS:
                    if rel == "events":
                        prov_expr = "('events:' || json_extract(value, '$.event_id'))"
                    else:
                        prov_expr = (
                            "('invoice_items:' || COALESCE(json_extract(value, '$.evidence_id'), "
                            "json_extract(value, '$.message_id')))"
                        )
                    sel.append(f"{prov_expr} AS \"__prov\"")
                sql = f"SELECT {', '.join(sel)} FROM json_each(?)"
                params.append(json.dumps(rows, ensure_ascii=False, separators=(",", ":")))
            else:
                raise ProgramValidationError(f"Unknown relation {rel}")
            add_cte(sid, sql)
            schemas[sid] = RELATIONS[rel]
            has_prov[sid] = rel in EVIDENCE_RELATIONS
        elif op == "filter":
            src = step["from"]
            where = compile_condition(step["where"], schemas[src])
            add_cte(sid, f"SELECT * FROM {q(src)} WHERE {where}")
            schemas[sid] = schemas[src]
            has_prov[sid] = has_prov[src]
        elif op == "map":
            src = step["from"]
            assigns = step["assign"]
            sel: list[str] = []
            for col in schemas[src]:
                if col in assigns:
                    sel.append(f"{compile_expr(assigns[col])} AS {q(col)}")
                else:
                    sel.append(q(col))
            for alias, expr in assigns.items():
                if alias not in schemas[src]:
                    sel.append(f"{compile_expr(expr)} AS {q(alias)}")
            if has_prov[src]:
                sel.append(q("__prov"))
            add_cte(sid, f"SELECT {', '.join(sel)} FROM {q(src)}")
            cols = list(schemas[src])
            for alias in assigns:
                if alias not in cols:
                    cols.append(alias)
            schemas[sid] = tuple(cols)
            has_prov[sid] = has_prov[src]
        elif op == "select":
            src = step["from"]
            sel = [f"{q(col)} AS {q(alias)}" for alias, col in step["fields"].items()]
            if has_prov[src]:
                sel.append(q("__prov"))
            add_cte(sid, f"SELECT {', '.join(sel)} FROM {q(src)}")
            schemas[sid] = tuple(step["fields"].keys())
            has_prov[sid] = has_prov[src]
        elif op == "aggregate":
            src = step["from"]
            sel = [q(g) for g in step["group_by"]]
            for agg in step["aggs"]:
                fn = agg["fn"].upper()
                if agg["fn"] == "count":
                    expr = f"COUNT({q(agg['field'])})" if agg.get("field") else "COUNT(*)"
                elif agg["fn"] == "count_distinct":
                    expr = f"COUNT(DISTINCT {q(agg['field'])})"
                else:
                    expr = f"{fn}({q(agg['field'])})"
                sel.append(f"{expr} AS {q(agg['as'])}")
            if has_prov[src]:
                sel.append('group_concat(DISTINCT "__prov") AS "__prov"')
            group_sql = f" GROUP BY {', '.join(q(g) for g in step['group_by'])}" if step["group_by"] else ""
            add_cte(sid, f"SELECT {', '.join(sel)} FROM {q(src)}{group_sql}")
            schemas[sid] = tuple(list(step["group_by"]) + [a["as"] for a in step["aggs"]])
            has_prov[sid] = has_prov[src]
        elif op == "join":
            left, right = step["left"], step["right"]
            join_sql = "JOIN" if step["how"] == "inner" else "LEFT JOIN"
            on_sql = " AND ".join(f"l.{q(lf)} = r.{q(rf)}" for lf, rf in step["on"])
            sel = []
            for alias, ref in step["fields"].items():
                side, col = ref.split(".", 1)
                prefix = "l" if side in {"l", "left"} else "r"
                sel.append(f"{prefix}.{q(col)} AS {q(alias)}")
            if has_prov[left] or has_prov[right]:
                lp = 'l."__prov"' if has_prov[left] else "''"
                rp = 'r."__prov"' if has_prov[right] else "''"
                sel.append(f"(COALESCE({lp}, '') || ',' || COALESCE({rp}, '')) AS \"__prov\"")
            add_cte(sid, f"SELECT {', '.join(sel)} FROM {q(left)} l {join_sql} {q(right)} r ON {on_sql}")
            schemas[sid] = tuple(step["fields"].keys())
            has_prov[sid] = has_prov[left] or has_prov[right]
        elif op == "anti_join":
            left, right = step["left"], step["right"]
            on_sql = " AND ".join(f"l.{q(lf)} = r.{q(rf)}" for lf, rf in step["on"])
            sel = [f"l.{q(c)}" for c in schemas[left]]
            if has_prov[left]:
                sel.append('l."__prov"')
            add_cte(sid, f"SELECT {', '.join(sel)} FROM {q(left)} l WHERE NOT EXISTS "
                         f"(SELECT 1 FROM {q(right)} r WHERE {on_sql})")
            schemas[sid] = schemas[left]
            has_prov[sid] = has_prov[left]
        elif op == "distinct":
            src = step["from"]
            cols = schemas[src]
            if has_prov[src]:
                sel = [q(c) for c in cols] + ['group_concat(DISTINCT "__prov") AS "__prov"']
                group_sql = f" GROUP BY {', '.join(q(c) for c in cols)}"
                add_cte(sid, f"SELECT {', '.join(sel)} FROM {q(src)}{group_sql}")
            else:
                add_cte(sid, f"SELECT DISTINCT * FROM {q(src)}")
            schemas[sid] = cols
            has_prov[sid] = has_prov[src]
        elif op == "sort":
            src = step["from"]
            order_parts = [
                f"{q(key['field'])} {'DESC' if key['dir'] == 'desc' else 'ASC'}"
                for key in step["by"]
            ]
            limit = step["limit"]
            limit_value = bound["limit"] if isinstance(limit, dict) else int(limit)
            add_cte(sid, f"SELECT * FROM {q(src)} ORDER BY {', '.join(order_parts)} LIMIT {int(limit_value)}")
            schemas[sid] = schemas[src]
            has_prov[sid] = has_prov[src]
        else:
            raise ProgramValidationError(f"Unsupported op: {op}")

    out_step = program["output"]["from"]
    if out_step not in schemas:
        raise ProgramValidationError("Output step missing")
    prefix = "WITH " + ",\n".join(ctes)
    sql = prefix + f"\nSELECT * FROM {q(out_step)}"
    footer_sql = None
    footer_has_prov = False
    if program["output"].get("shape") == "records" and "footer_from" in program["output"]:
        fstep = program["output"]["footer_from"]
        if fstep not in schemas:
            raise ProgramValidationError("Footer step missing")
        footer_sql = prefix + f"\nSELECT * FROM {q(fstep)}"
        footer_has_prov = has_prov[fstep]
    return CompiledProgram(
        sql=sql,
        params=params,
        has_provenance=has_prov[out_step],
        output_step=out_step,
        footer_sql=footer_sql,
        footer_has_provenance=footer_has_prov,
    )
