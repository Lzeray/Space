"""Static program analyzer used by the independent semantic and authority gates."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from src.models.dsl import validate_program_structure
from src.models.schema import RELATIONS


@dataclass
class FilterLeaf:
    step: str
    field: str
    op: str
    slot: str | None
    value: Any
    origins: frozenset[str]
    step_sources: frozenset[str]


@dataclass
class AggregateInfo:
    step: str
    fn: str
    field: str | None
    alias: str
    group_by: tuple[str, ...]
    origins: frozenset[str]
    step_sources: frozenset[str]


@dataclass
class JoinInfo:
    step: str
    how: str
    left: str
    right: str
    left_sources: frozenset[str]
    right_sources: frozenset[str]
    on: tuple[tuple[str, str], ...]
    fields: dict[str, tuple[str, str]]  # alias -> (side, source column)
    left_steps: frozenset[str] = frozenset()
    right_steps: frozenset[str] = frozenset()


@dataclass
class ProgramAnalysis:
    relations: set[str] = field(default_factory=set)
    filter_leaves: list[FilterLeaf] = field(default_factory=list)
    aggregates: list[AggregateInfo] = field(default_factory=list)
    joins: list[JoinInfo] = field(default_factory=list)
    anti_joins: list[JoinInfo] = field(default_factory=list)
    sorts: list[dict[str, Any]] = field(default_factory=list)
    maps: list[dict[str, Any]] = field(default_factory=list)
    slots: set[str] = field(default_factory=set)
    slot_occurrences: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    fields_used: set[tuple[str, str]] = field(default_factory=set)
    output_shape: str = ""
    output_aliases: dict[str, str] = field(default_factory=dict)
    output_scalar_field: str | None = None
    output_columns_origins: dict[str, frozenset[str]] = field(default_factory=dict)
    output_field_origins: dict[str, frozenset[tuple[str, str]]] = field(default_factory=dict)
    output_from: str = ""
    footer_aliases: dict[str, str] = field(default_factory=dict)
    footer_field_origins: dict[str, frozenset[tuple[str, str]]] = field(default_factory=dict)
    schemas: dict[str, tuple[str, ...]] = field(default_factory=dict)
    step_sources: dict[str, frozenset[str]] = field(default_factory=dict)
    step_origins: dict[str, dict[str, frozenset[str]]] = field(default_factory=dict)
    step_has_prov: dict[str, bool] = field(default_factory=dict)


def analyze_program(program: dict[str, Any]) -> ProgramAnalysis:
    validate_program_structure(program)
    analysis = ProgramAnalysis()
    schemas: dict[str, tuple[str, ...]] = {}
    origins: dict[str, dict[str, frozenset[str]]] = {}
    field_origins: dict[str, dict[str, frozenset[tuple[str, str]]]] = {}
    sources: dict[str, frozenset[str]] = {}
    has_prov: dict[str, bool] = {}
    lineage: dict[str, frozenset[str]] = {}

    def reg_slot(slot: str, ctx: dict[str, Any]) -> None:
        analysis.slot_occurrences.setdefault(slot, []).append(ctx)

    def add_used(pairs: frozenset[tuple[str, str]]) -> None:
        for rel, fld in pairs:
            if fld in RELATIONS.get(rel, ()):
                analysis.fields_used.add((rel, fld))

    def expr_field_origins(expr: Any, step: str) -> frozenset[tuple[str, str]]:
        if not isinstance(expr, dict):
            return frozenset()
        key, val = next(iter(expr.items()))
        if key == "ref":
            return field_origins[step].get(val, frozenset())
        if key == "const":
            return frozenset()
        out: set[tuple[str, str]] = set()
        if isinstance(val, list):
            for item in val:
                if isinstance(item, dict):
                    out.update(expr_field_origins(item, step))
        return frozenset(out)

    def flatten_condition(cond: Any, step: str) -> list[FilterLeaf]:
        leaves: list[FilterLeaf] = []
        if isinstance(cond, list):
            for c in cond:
                leaves.extend(flatten_condition(c, step))
            return leaves
        if "all" in cond or "any" in cond:
            for c in cond.get("all", cond.get("any", [])):
                leaves.extend(flatten_condition(c, step))
            return leaves
        if "not" in cond:
            return flatten_condition(cond["not"], step)
        fld = cond["field"]
        fld_origins = origins[step].get(fld, frozenset())
        add_used(field_origins[step].get(fld, frozenset()))
        leaf = FilterLeaf(
            step=step, field=fld, op=cond["op"],
            slot=cond.get("slot"), value=cond.get("value"),
            origins=fld_origins, step_sources=sources[step],
        )
        leaves.append(leaf)
        if leaf.slot:
            reg_slot(leaf.slot, {
                "step": step, "field": fld, "op": leaf.op, "sources": sorted(fld_origins),
            })
        return leaves

    for step in program["steps"]:
        sid = step["id"]
        op = step["op"]
        if op == "relation":
            rel = step["name"]
            schemas[sid] = RELATIONS[rel]
            origins[sid] = {c: frozenset({rel}) for c in RELATIONS[rel]}
            field_origins[sid] = {c: frozenset({(rel, c)}) for c in RELATIONS[rel]}
            sources[sid] = frozenset({rel})
            has_prov[sid] = rel in {"events", "invoice_items"}
            lineage[sid] = frozenset({sid})
            analysis.relations.add(rel)
        elif op in {"filter", "map", "select", "aggregate", "distinct", "sort"}:
            src = step["from"]
            schemas[sid] = schemas[src]
            sources[sid] = sources[src]
            has_prov[sid] = has_prov[src]
            lineage[sid] = lineage[src] | {sid}
            if op == "filter":
                origins[sid] = dict(origins[src])
                field_origins[sid] = dict(field_origins[src])
                analysis.filter_leaves.extend(flatten_condition(step["where"], sid))
            elif op == "map":
                new_origins = dict(origins[src])
                new_field_origins = dict(field_origins[src])
                cols = list(schemas[src])
                for alias, expr in step["assign"].items():
                    fo = expr_field_origins(expr, src)
                    add_used(fo)
                    rel_o = frozenset(rel for rel, _ in fo)
                    new_origins[alias] = rel_o
                    new_field_origins[alias] = fo
                    analysis.maps.append({
                        "step": sid, "alias": alias, "expr": expr,
                        "sources": sources[src], "origins": rel_o,
                        "field_origins": fo,
                    })
                    if alias not in cols:
                        cols.append(alias)
                schemas[sid] = tuple(cols)
                origins[sid] = new_origins
                field_origins[sid] = new_field_origins
            elif op == "select":
                new_origins = {}
                new_field_origins = {}
                out_cols = []
                for alias, col in step["fields"].items():
                    col_origins = origins[src].get(col, frozenset())
                    fo = field_origins[src].get(col, frozenset())
                    add_used(fo)
                    new_origins[alias] = col_origins
                    new_field_origins[alias] = fo
                    out_cols.append(alias)
                schemas[sid] = tuple(out_cols)
                origins[sid] = new_origins
                field_origins[sid] = new_field_origins
            elif op == "aggregate":
                new_origins = {}
                new_field_origins = {}
                out_cols = []
                for col in step["group_by"]:
                    col_origins = origins[src].get(col, frozenset())
                    fo = field_origins[src].get(col, frozenset())
                    add_used(fo)
                    new_origins[col] = col_origins
                    new_field_origins[col] = fo
                    out_cols.append(col)
                for agg in step["aggs"]:
                    fld = agg.get("field")
                    if fld:
                        col_origins = origins[src].get(fld, frozenset())
                        fo = field_origins[src].get(fld, frozenset())
                        add_used(fo)
                    else:
                        col_origins = sources[src]
                        fo = frozenset()
                    new_origins[agg["as"]] = col_origins
                    new_field_origins[agg["as"]] = fo
                    out_cols.append(agg["as"])
                    analysis.aggregates.append(AggregateInfo(
                        step=sid, fn=agg["fn"], field=fld, alias=agg["as"],
                        group_by=tuple(step["group_by"]), origins=col_origins,
                        step_sources=sources[src],
                    ))
                schemas[sid] = tuple(out_cols)
                origins[sid] = new_origins
                field_origins[sid] = new_field_origins
            elif op == "distinct":
                origins[sid] = dict(origins[src])
                field_origins[sid] = dict(field_origins[src])
            elif op == "sort":
                for key in step["by"]:
                    fld = key["field"]
                    add_used(field_origins[src].get(fld, frozenset()))
                analysis.sorts.append({
                    "step": sid, "by": step["by"], "limit": step.get("limit"),
                    "sources": sources[src],
                })
                lim = step.get("limit")
                if isinstance(lim, dict):
                    reg_slot(lim["slot"], {
                        "step": sid, "field": None, "op": "limit", "sources": sorted(sources[src]),
                    })
                origins[sid] = dict(origins[src])
                field_origins[sid] = dict(field_origins[src])
        elif op == "join":
            left, right = step["left"], step["right"]
            sources[sid] = sources[left] | sources[right]
            has_prov[sid] = has_prov[left] or has_prov[right]
            lineage[sid] = lineage[left] | lineage[right] | {sid}
            new_origins = {}
            new_field_origins = {}
            out_cols = []
            side_map = {"l": left, "left": left, "r": right, "right": right}
            for alias, ref in step["fields"].items():
                side, col = ref.split(".", 1)
                from_step = side_map[side]
                o = origins[from_step].get(col, frozenset())
                fo = field_origins[from_step].get(col, frozenset())
                add_used(fo)
                new_origins[alias] = o
                new_field_origins[alias] = fo
                out_cols.append(alias)
            for lf, rf in step["on"]:
                add_used(field_origins[left].get(lf, frozenset()))
                add_used(field_origins[right].get(rf, frozenset()))
            analysis.joins.append(JoinInfo(
                step=sid, how=step["how"], left=left, right=right,
                left_sources=sources[left], right_sources=sources[right],
                on=tuple(tuple(p) for p in step["on"]),
                fields={a: tuple(ref.split(".", 1)) for a, ref in step["fields"].items()},
                left_steps=lineage[left], right_steps=lineage[right],
            ))
            schemas[sid] = tuple(out_cols)
            origins[sid] = new_origins
            field_origins[sid] = new_field_origins
        elif op == "anti_join":
            left, right = step["left"], step["right"]
            sources[sid] = sources[left]
            has_prov[sid] = has_prov[left]
            lineage[sid] = lineage[left] | {sid}
            schemas[sid] = schemas[left]
            origins[sid] = dict(origins[left])
            field_origins[sid] = dict(field_origins[left])
            for lf, rf in step["on"]:
                add_used(field_origins[left].get(lf, frozenset()))
                add_used(field_origins[right].get(rf, frozenset()))
            analysis.anti_joins.append(JoinInfo(
                step=sid, how="anti", left=left, right=right,
                left_sources=sources[left], right_sources=sources[right],
                on=tuple(tuple(p) for p in step["on"]), fields={},
                left_steps=lineage[left], right_steps=lineage[right],
            ))

    output = program["output"]
    analysis.output_shape = output["shape"]
    analysis.output_from = output["from"]
    if output["shape"] == "scalar":
        fld = output["field"]
        analysis.output_scalar_field = fld
        o = origins[output["from"]].get(fld, frozenset())
        fo = field_origins[output["from"]].get(fld, frozenset())
        add_used(fo)
        analysis.output_columns_origins[fld] = o
        analysis.output_field_origins[fld] = fo
    elif output["shape"] in {"object", "records"}:
        for alias, col in output["fields"].items():
            analysis.output_aliases[alias] = col
            o = origins[output["from"]].get(col, frozenset())
            fo = field_origins[output["from"]].get(col, frozenset())
            add_used(fo)
            analysis.output_columns_origins[alias] = o
            analysis.output_field_origins[alias] = fo
    else:
        for col in schemas[output["from"]]:
            analysis.output_aliases[col] = col
            o = origins[output["from"]].get(col, frozenset())
            fo = field_origins[output["from"]].get(col, frozenset())
            add_used(fo)
            analysis.output_columns_origins[col] = o
            analysis.output_field_origins[col] = fo
    if output["shape"] == "records" and "footer_from" in output:
        for alias, col in output["footer_fields"].items():
            analysis.footer_aliases[alias] = col
            fo = field_origins[output["footer_from"]].get(col, frozenset())
            add_used(fo)
            analysis.footer_field_origins[alias] = fo

    analysis.slots = {
        slot for slot in program.get("slots", []) if slot in analysis.slot_occurrences
    }
    analysis.schemas = schemas
    analysis.step_sources = sources
    analysis.step_origins = origins
    analysis.step_has_prov = has_prov
    return analysis
