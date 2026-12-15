"""Strict JSON DSL for cloud-generated answer programs.

The language is a finite JSON AST over typed relations.  No SQL, Python, eval,
arbitrary strings, paths, network operations or arbitrary constants are
accepted.  Parsing rejects duplicate object keys, NaN/Infinity, excessive
depth/size and unknown fields before any data is read.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from src.models.errors import DuplicateKeyError, ProgramValidationError


MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_PROGRAM_JSON_BYTES = 64 * 1024
MAX_JSON_DEPTH = 16
MAX_STEPS = 40
MAX_CONDITIONS = 80
MAX_TEMPLATE_LEN = 1200
MAX_ROW_TEMPLATE_LEN = 600
MAX_DESCRIPTION_LEN = 400
MAX_STEP_ID_LEN = 32

IDENT_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
# Output aliases / map aliases may be Russian field names; identifiers are
# always quoted in generated SQL and never contain quotes/spaces.
ALIAS_RE = re.compile(r"^[A-Za-zА-Яа-яЁё_][A-Za-zА-Яа-яЁё0-9_]{0,39}$")
PLACEHOLDER_RE = re.compile(
    r"\{([A-Za-zА-Яа-яЁё_][A-Za-zА-Яа-яЁё0-9_]*)(?::(money|date|percent|phone))?\}"
)
SLOT_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
PROGRAM_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class DuplicateKeyTracker:
    pass


def strict_json_loads(data: bytes | str) -> Any:
    if isinstance(data, bytes):
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ProgramValidationError("JSON is not valid UTF-8") from exc
    else:
        text = data
    if len(text.encode("utf-8")) > MAX_RESPONSE_BYTES:
        raise ProgramValidationError("Cloud response exceeds size limit")

    def pairs_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                raise DuplicateKeyError(f"Duplicate JSON key: {k!r}")
            out[k] = v
        return out

    def bad_const(value: str) -> Any:
        raise ProgramValidationError(f"Non-finite JSON constant: {value}")

    try:
        obj = json.loads(
            text,
            object_pairs_hook=pairs_hook,
            parse_constant=bad_const,
        )
    except DuplicateKeyError:
        raise
    except ProgramValidationError:
        raise
    except json.JSONDecodeError as exc:
        raise ProgramValidationError(f"Invalid JSON: {exc.msg}") from exc
    check_depth(obj, MAX_JSON_DEPTH)
    return obj


def check_depth(value: Any, max_depth: int, _depth: int = 0) -> None:
    if _depth > max_depth:
        raise ProgramValidationError("JSON nesting is too deep")
    if isinstance(value, dict):
        for v in value.values():
            check_depth(v, max_depth, _depth + 1)
    elif isinstance(value, list):
        for v in value:
            check_depth(v, max_depth, _depth + 1)


@dataclass(frozen=True)
class CloudPrograms:
    """Validated container of programs returned by one cloud cycle."""

    programs: dict[str, Any]
    raw_by_name: dict[str, bytes] = field(default_factory=dict)


def parse_cloud_programs(payload: bytes) -> CloudPrograms:
    obj = strict_json_loads(payload)
    if not isinstance(obj, dict):
        raise ProgramValidationError("Cloud response must be a JSON object")
    if set(obj) != {"programs"}:
        raise ProgramValidationError("Cloud response must contain only 'programs'")
    programs = obj["programs"]
    if not isinstance(programs, dict) or not programs:
        raise ProgramValidationError("'programs' must be a non-empty object")
    if len(programs) > 80:
        raise ProgramValidationError("Too many programs in one cloud response")
    checked: dict[str, Any] = {}
    raw_by_name: dict[str, bytes] = {}
    for name, prog in programs.items():
        if not isinstance(name, str) or not PROGRAM_NAME_RE.match(name):
            raise ProgramValidationError(f"Invalid program name: {name!r}")
        encoded = json.dumps(prog, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(encoded) > MAX_PROGRAM_JSON_BYTES:
            raise ProgramValidationError(f"Program {name} exceeds JSON size limit")
        validate_program_structure(prog, expected_name=name)
        checked[name] = prog
        raw_by_name[name] = encoded
    return CloudPrograms(checked, raw_by_name)


# ---------------------------------------------------------------------------
# Program structural validation (semantics/authority are separate gates)


ALLOWED_PROGRAM_KEYS = {"name", "description", "slots", "steps", "output"}
STEP_KEYS: dict[str, set[str]] = {
    "relation": {"id", "op", "name"},
    "filter": {"id", "op", "from", "where"},
    "map": {"id", "op", "from", "assign"},
    "select": {"id", "op", "from", "fields"},
    "aggregate": {"id", "op", "from", "group_by", "aggs"},
    "join": {"id", "op", "left", "right", "how", "on", "fields"},
    "anti_join": {"id", "op", "left", "right", "on"},
    "distinct": {"id", "op", "from"},
    "sort": {"id", "op", "from", "by", "limit"},
}
MAX_EXPR_DEPTH = 10


def validate_program_structure(prog: Any, *, expected_name: str | None = None) -> None:
    from src.models.schema import ALLOWED_SLOTS, RELATIONS, allowed_literal, field_exists

    if not isinstance(prog, dict):
        raise ProgramValidationError("Program must be a JSON object")
    extra = set(prog) - ALLOWED_PROGRAM_KEYS
    if extra:
        raise ProgramValidationError(f"Unknown program keys: {sorted(extra)}")
    name = prog.get("name")
    if name is not None:
        if not isinstance(name, str) or not PROGRAM_NAME_RE.match(name):
            raise ProgramValidationError("Invalid program name")
        if expected_name is not None and name != expected_name:
            raise ProgramValidationError("Program name does not match its key")
    if "description" in prog:
        d = prog["description"]
        if not isinstance(d, str) or len(d) > MAX_DESCRIPTION_LEN or any(c in d for c in "<>"):
            raise ProgramValidationError("Invalid program description")
    slots = prog.get("slots", [])
    if not isinstance(slots, list):
        raise ProgramValidationError("slots must be a list")
    if len(slots) != len(set(slots)):
        raise ProgramValidationError("Duplicate slot declaration")
    for slot in slots:
        if not isinstance(slot, str) or slot not in ALLOWED_SLOTS:
            raise ProgramValidationError(f"Unknown slot: {slot!r}")
    steps = prog.get("steps")
    if not isinstance(steps, list) or not (1 <= len(steps) <= MAX_STEPS):
        raise ProgramValidationError("Program steps must be a non-empty list within limits")
    seen_ids: set[str] = set()
    schemas: dict[str, tuple[str, ...]] = {}
    used_slots: set[str] = set()
    relation_columns: dict[str, tuple[str, ...]] = {}
    for step in steps:
        if not isinstance(step, dict):
            raise ProgramValidationError("Step must be an object")
        op = step.get("op")
        if op not in STEP_KEYS:
            raise ProgramValidationError(f"Unsupported operator: {op!r}")
        extra = set(step) - STEP_KEYS[op]
        if extra:
            raise ProgramValidationError(f"Unknown keys in {op}: {sorted(extra)}")
        missing = STEP_KEYS[op] - set(step) - ({"limit"} if op == "sort" else set())
        if missing:
            raise ProgramValidationError(f"Missing keys in {op}: {sorted(missing)}")
        sid = step.get("id")
        if not isinstance(sid, str) or not IDENT_RE.match(sid):
            raise ProgramValidationError(f"Invalid step id: {sid!r}")
        if sid in seen_ids:
            raise ProgramValidationError(f"Duplicate step id: {sid}")
        if op == "relation":
            rel = step.get("name")
            if not isinstance(rel, str) or rel not in RELATIONS:
                raise ProgramValidationError(f"Unknown relation: {rel!r}")
            schemas[sid] = RELATIONS[rel]
            relation_columns[sid] = RELATIONS[rel]
        elif op in {"filter", "map", "select", "aggregate", "distinct", "sort"}:
            src = step.get("from")
            if not isinstance(src, str) or src not in schemas:
                raise ProgramValidationError(f"Unknown input step: {src!r}")
            if op == "filter":
                _validate_where(step["where"], schemas[src], used_slots)
                schemas[sid] = schemas[src]
            elif op == "map":
                assign = step["assign"]
                if not isinstance(assign, dict) or not assign or len(assign) > 20:
                    raise ProgramValidationError("map.assign must be a small object")
                for alias, expr in assign.items():
                    if not isinstance(alias, str) or not ALIAS_RE.match(alias):
                        raise ProgramValidationError(f"Invalid map alias: {alias!r}")
                    _validate_expr(expr, schemas[src], used_slots)
                cols = list(schemas[src])
                for alias in assign:
                    if alias not in cols:
                        cols.append(alias)
                schemas[sid] = tuple(cols)
            elif op == "select":
                fields = step["fields"]
                if not isinstance(fields, dict) or not fields:
                    raise ProgramValidationError("select.fields must be non-empty")
                out: list[str] = []
                for alias, col in fields.items():
                    if not isinstance(alias, str) or not ALIAS_RE.match(alias):
                        raise ProgramValidationError(f"Invalid select alias: {alias!r}")
                    if not isinstance(col, str) or col not in schemas[src]:
                        raise ProgramValidationError(f"Unknown field in select: {col!r}")
                    out.append(alias)
                schemas[sid] = tuple(out)
            elif op == "aggregate":
                group_by = step["group_by"]
                if not isinstance(group_by, list) or len(group_by) > 8:
                    raise ProgramValidationError("aggregate.group_by must be a short list")
                for f in group_by:
                    if not isinstance(f, str) or f not in schemas[src]:
                        raise ProgramValidationError(f"Unknown group field: {f!r}")
                aggs = step["aggs"]
                if not isinstance(aggs, list) or not (1 <= len(aggs) <= 12):
                    raise ProgramValidationError("aggregate.aggs must be non-empty and bounded")
                out = list(group_by)
                for agg in aggs:
                    if not isinstance(agg, dict):
                        raise ProgramValidationError("aggregate item must be object")
                    if set(agg) - {"as", "fn", "field"} or not {"as", "fn"} <= set(agg):
                        raise ProgramValidationError("invalid aggregate descriptor")
                    alias = agg["as"]
                    if not isinstance(alias, str) or not ALIAS_RE.match(alias) or alias in out:
                        raise ProgramValidationError(f"Invalid aggregate alias: {alias!r}")
                    fn = agg["fn"]
                    if fn not in {"sum", "count", "min", "max", "avg", "count_distinct"}:
                        raise ProgramValidationError(f"Unknown aggregate function: {fn!r}")
                    if fn == "count" and "field" not in agg:
                        pass
                    elif "field" not in agg or not isinstance(agg["field"], str) or agg["field"] not in schemas[src]:
                        raise ProgramValidationError("Unknown field in aggregate")
                    out.append(alias)
                schemas[sid] = tuple(out)
            elif op == "distinct":
                schemas[sid] = schemas[src]
            elif op == "sort":
                by = step["by"]
                if not isinstance(by, list) or len(by) > 5:
                    raise ProgramValidationError("sort.by must be a short list")
                for key in by:
                    if not isinstance(key, dict) or set(key) != {"field", "dir"}:
                        raise ProgramValidationError("invalid sort key")
                    if key["field"] not in schemas[src] or key["dir"] not in {"asc", "desc"}:
                        raise ProgramValidationError("invalid sort field/direction")
                if "limit" not in step:
                    raise ProgramValidationError("sort requires a row limit")
                lim = step["limit"]
                if isinstance(lim, dict):
                    if set(lim) != {"slot"} or lim["slot"] != "limit":
                        raise ProgramValidationError("invalid limit slot")
                    used_slots.add("limit")
                elif isinstance(lim, int) and not isinstance(lim, bool) and 1 <= lim <= 200:
                    pass
                else:
                    raise ProgramValidationError("limit must be 1..200 or limit slot")
                schemas[sid] = schemas[src]
        elif op == "join":
            left, right = step.get("left"), step.get("right")
            if left not in schemas or right not in schemas:
                raise ProgramValidationError("Unknown join input")
            how = step.get("how")
            if how not in {"inner", "left"}:
                raise ProgramValidationError("join.how must be inner or left")
            on = step.get("on")
            if not isinstance(on, list) or not (1 <= len(on) <= 4):
                raise ProgramValidationError("join.on must be a short list")
            for pair in on:
                if (not isinstance(pair, list) or len(pair) != 2
                        or pair[0] not in schemas[left] or pair[1] not in schemas[right]):
                    raise ProgramValidationError("invalid join key pair")
            fields = step["fields"]
            if not isinstance(fields, dict) or not fields or len(fields) > 30:
                raise ProgramValidationError("join.fields must be a bounded object")
            out = []
            for alias, ref in fields.items():
                if not isinstance(alias, str) or not ALIAS_RE.match(alias):
                    raise ProgramValidationError(f"Invalid join alias: {alias!r}")
                if not isinstance(ref, str) or "." not in ref:
                    raise ProgramValidationError("join field ref must be left.field/right.field")
                side, col = ref.split(".", 1)
                if side == "left" and col in schemas[left]:
                    pass
                elif side == "right" and col in schemas[right]:
                    pass
                elif side == "l" and col in schemas[left]:
                    pass
                elif side == "r" and col in schemas[right]:
                    pass
                else:
                    raise ProgramValidationError(f"Unknown join field ref: {ref!r}")
                out.append(alias)
            schemas[sid] = tuple(out)
        elif op == "anti_join":
            left, right = step.get("left"), step.get("right")
            if left not in schemas or right not in schemas:
                raise ProgramValidationError("Unknown anti_join input")
            on = step.get("on")
            if not isinstance(on, list) or not (1 <= len(on) <= 4):
                raise ProgramValidationError("anti_join.on must be a short list")
            for pair in on:
                if (not isinstance(pair, list) or len(pair) != 2
                        or pair[0] not in schemas[left] or pair[1] not in schemas[right]):
                    raise ProgramValidationError("invalid anti_join key pair")
            schemas[sid] = schemas[left]
        seen_ids.add(sid)

    declared_slots = set(slots)
    if used_slots - declared_slots:
        raise ProgramValidationError(
            f"Slots used but not declared: {sorted(used_slots - declared_slots)}"
        )
    unused = declared_slots - used_slots
    # Declared slots must be used by the program body or output limits.
    if unused:
        raise ProgramValidationError(f"Declared slots not used: {sorted(unused)}")
    output = prog.get("output")
    if not isinstance(output, dict):
        raise ProgramValidationError("output must be an object")
    _validate_output(output, schemas, declared_slots)


def _validate_where(where: Any, columns: tuple[str, ...], used_slots: set[str]) -> None:
    from src.models.schema import ALLOWED_SLOTS, allowed_literal

    if isinstance(where, list):
        if not (1 <= len(where) <= MAX_CONDITIONS):
            raise ProgramValidationError("where list must be non-empty and bounded")
        for cond in where:
            _validate_where(cond, columns, used_slots)
        return
    if not isinstance(where, dict):
        raise ProgramValidationError("where condition must be object or list")
    if set(where) == {"all"} or set(where) == {"any"}:
        key = next(iter(where))
        items = where[key]
        if not isinstance(items, list) or not (1 <= len(items) <= MAX_CONDITIONS):
            raise ProgramValidationError("logical group must be bounded non-empty list")
        for c in items:
            _validate_where(c, columns, used_slots)
        return
    if set(where) == {"not"}:
        _validate_where(where["not"], columns, used_slots)
        return
    op = where.get("op")
    field_name = where.get("field")
    if not isinstance(field_name, str) or field_name not in columns:
        raise ProgramValidationError(f"Unknown field in condition: {field_name!r}")
    if op in {"eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in"}:
        if set(where) != {"field", "op", "value"}:
            raise ProgramValidationError("Comparison condition has invalid keys")
        val = where["value"]
        if op in {"in", "not_in"}:
            if not isinstance(val, list) or not (1 <= len(val) <= 20):
                raise ProgramValidationError("in value must be a short list")
            for item in val:
                if not allowed_literal("", field_name, item):
                    raise ProgramValidationError("Unapproved literal in condition")
        else:
            if not allowed_literal("", field_name, val):
                raise ProgramValidationError("Unapproved literal in condition")
    elif op in {"eq_slot", "ne_slot", "in_slot", "not_in_slot"}:
        if set(where) != {"field", "op", "slot"}:
            raise ProgramValidationError("Slot condition has invalid keys")
        slot = where["slot"]
        if not isinstance(slot, str) or slot not in ALLOWED_SLOTS:
            raise ProgramValidationError(f"Unknown slot in condition: {slot!r}")
        if ALLOWED_SLOTS[slot] not in {"id_list", "text_list", "limit_int", "month_int"}:
            raise ProgramValidationError("Slot type not comparable to field")
        used_slots.add(slot)
    elif op in {"in_period", "before_period_start", "before_period_end", "on_or_after_period_start"}:
        if set(where) != {"field", "op", "slot"}:
            raise ProgramValidationError("Period condition has invalid keys")
        slot = where["slot"]
        if not isinstance(slot, str) or slot not in ALLOWED_SLOTS or ALLOWED_SLOTS[slot] != "period":
            raise ProgramValidationError("Period condition requires a period slot")
        used_slots.add(slot)
    elif op in {"is_null", "not_null"}:
        if set(where) != {"field", "op"}:
            raise ProgramValidationError("Null condition has invalid keys")
    else:
        raise ProgramValidationError(f"Unsupported condition operator: {op!r}")


def _validate_expr(expr: Any, columns: tuple[str, ...], used_slots: set[str], depth: int = 0) -> None:
    from src.models.schema import ALLOWED_SEPARATORS, NUMERIC_CONST_WHITELIST

    if depth > MAX_EXPR_DEPTH:
        raise ProgramValidationError("Expression nesting too deep")
    if not isinstance(expr, dict) or len(expr) != 1:
        raise ProgramValidationError("Expression must be a single-key object")
    key, val = next(iter(expr.items()))
    if key == "ref":
        if not isinstance(val, str) or val not in columns:
            raise ProgramValidationError(f"Unknown expression field: {val!r}")
    elif key == "const":
        if isinstance(val, bool) or val is None:
            return
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            if val in NUMERIC_CONST_WHITELIST:
                return
            raise ProgramValidationError("Numeric constant is not in the approved set")
        raise ProgramValidationError("Unsupported constant in expression")
    elif key in {"add", "mul"}:
        if not isinstance(val, list) or not (2 <= len(val) <= 5):
            raise ProgramValidationError(f"{key} expects 2..5 args")
        for x in val:
            _validate_expr(x, columns, used_slots, depth + 1)
    elif key in {"sub", "div", "nullif", "max", "min"}:
        if not isinstance(val, list) or len(val) != 2:
            raise ProgramValidationError(f"{key} expects 2 args")
        for x in val:
            _validate_expr(x, columns, used_slots, depth + 1)
    elif key in {"coalesce", "concat"}:
        if not isinstance(val, list) or not (2 <= len(val) <= 6):
            raise ProgramValidationError(f"{key} expects 2..6 args")
        for x in val:
            _validate_expr(x, columns, used_slots, depth + 1)
    elif key == "round":
        if not isinstance(val, list) or len(val) != 2:
            raise ProgramValidationError("round expects [expr, digits]")
        _validate_expr(val[0], columns, used_slots, depth + 1)
        if not isinstance(val[1], int) or isinstance(val[1], bool) or not (0 <= val[1] <= 6):
            raise ProgramValidationError("round digits must be 0..6")
    elif key == "substr_before":
        if not isinstance(val, list) or len(val) != 2 or not isinstance(val[1], str) or val[1] not in {",", ";", ":"}:
            raise ProgramValidationError("substr_before expects [expr, allowed separator]")
        _validate_expr(val[0], columns, used_slots, depth + 1)
    elif key in {"trim", "neg", "phone_norm"}:
        _validate_expr(val, columns, used_slots, depth + 1)
    else:
        raise ProgramValidationError(f"Unsupported expression operator: {key!r}")


def _validate_template(template: Any, allowed_fields: set[str], *, max_len: int, label: str) -> None:
    if not isinstance(template, str) or not template or len(template) > max_len:
        raise ProgramValidationError(f"{label} must be a non-empty bounded string")
    if any(ord(c) < 32 and c not in "\n\t" for c in template):
        raise ProgramValidationError(f"{label} contains control characters")
    if "<" in template or ">" in template:
        raise ProgramValidationError(f"{label} must not contain markup")
    matches = list(PLACEHOLDER_RE.finditer(template))
    # Check placeholder syntax / stray braces.
    stripped = PLACEHOLDER_RE.sub("", template)
    if "{" in stripped or "}" in stripped:
        raise ProgramValidationError(f"{label} has malformed placeholder braces")
    for m in matches:
        if m.group(1) not in allowed_fields:
            raise ProgramValidationError(f"{label} references unknown field: {m.group(1)!r}")
    # Literal text must not invent digits or claims with numeric content.
    if any(ch.isdigit() for ch in stripped):
        raise ProgramValidationError(f"{label} contains literal digits outside placeholders")


def _validate_output(output: dict[str, Any], schemas: dict[str, tuple[str, ...]], declared_slots: set[str]) -> None:
    allowed = {
        "shape", "from", "field", "fields", "template", "row_template",
        "empty_template", "footer_from", "footer_fields", "footer_template",
    }
    extra = set(output) - allowed
    if extra:
        raise ProgramValidationError(f"Unknown output keys: {sorted(extra)}")
    shape = output.get("shape")
    if shape not in {"scalar", "object", "records", "text"}:
        raise ProgramValidationError(f"Unsupported output shape: {shape!r}")
    src = output.get("from")
    if not isinstance(src, str) or src not in schemas:
        raise ProgramValidationError("output.from references unknown step")
    cols = schemas[src]
    if shape == "scalar":
        fld = output.get("field")
        if not isinstance(fld, str) or fld not in cols:
            raise ProgramValidationError("scalar output.field invalid")
        if "fields" in output:
            raise ProgramValidationError("scalar output must not have fields")
        if any(k in output for k in ("footer_from", "footer_fields", "footer_template")):
            raise ProgramValidationError("scalar output does not support footer")
        fields_for_template = {fld}
        if "template" not in output:
            raise ProgramValidationError("scalar output requires template")
        _validate_template(output["template"], fields_for_template,
                          max_len=MAX_TEMPLATE_LEN, label="output.template")
    elif shape in {"object", "records"}:
        fields = output.get("fields")
        if not isinstance(fields, dict) or not (1 <= len(fields) <= 20):
            raise ProgramValidationError(f"{shape} output.fields must be bounded object")
        for alias, col in fields.items():
            if not isinstance(alias, str) or not ALIAS_RE.match(alias):
                raise ProgramValidationError(f"Invalid output alias: {alias!r}")
            if not isinstance(col, str) or col not in cols:
                raise ProgramValidationError(f"Unknown output column: {col!r}")
        allowed_fields = set(fields)
        if shape == "object":
            if any(k in output for k in ("footer_from", "footer_fields", "footer_template")):
                raise ProgramValidationError("object output does not support footer")
            if "row_template" in output:
                raise ProgramValidationError("object output uses template, not row_template")
            if "template" not in output:
                raise ProgramValidationError("object output requires template")
            _validate_template(output["template"], allowed_fields,
                              max_len=MAX_TEMPLATE_LEN, label="output.template")
        else:
            if "template" in output:
                raise ProgramValidationError("records output uses row_template, not template")
            if "row_template" not in output:
                raise ProgramValidationError("records output requires row_template")
            _validate_template(output["row_template"], allowed_fields,
                              max_len=MAX_ROW_TEMPLATE_LEN, label="output.row_template")
            if "empty_template" in output:
                _validate_template(output["empty_template"], set(),
                                  max_len=200, label="output.empty_template")
            footer_keys = {"footer_from", "footer_fields", "footer_template"}
            present_footer = footer_keys & set(output)
            if present_footer:
                if present_footer != footer_keys:
                    raise ProgramValidationError("incomplete footer specification")
                f_from = output["footer_from"]
                if not isinstance(f_from, str) or f_from not in schemas:
                    raise ProgramValidationError("footer_from references unknown step")
                f_fields = output["footer_fields"]
                if not isinstance(f_fields, dict) or not (1 <= len(f_fields) <= 8):
                    raise ProgramValidationError("footer_fields must be bounded object")
                f_cols = schemas[f_from]
                for f_alias, f_col in f_fields.items():
                    if not isinstance(f_alias, str) or not ALIAS_RE.match(f_alias):
                        raise ProgramValidationError(f"Invalid footer alias: {f_alias!r}")
                    if not isinstance(f_col, str) or f_col not in f_cols:
                        raise ProgramValidationError(f"Unknown footer column: {f_col!r}")
                _validate_template(output["footer_template"], set(f_fields),
                                  max_len=300, label="output.footer_template")
    else:  # text
        if any(k in output for k in ("fields", "field", "row_template", "footer_from",
                                     "footer_fields", "footer_template")):
            raise ProgramValidationError("text output only uses template")
        if "template" not in output:
            raise ProgramValidationError("text output requires template")
        _validate_template(output["template"], set(cols),
                          max_len=MAX_TEMPLATE_LEN, label="output.template")
