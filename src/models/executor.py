"""Local execution of validated and authorised cloud programs."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.models.analyzer import ProgramAnalysis, analyze_program
from src.models.authority import (
    ExecutionSeal,
    SecurityProfile,
    compute_result_seal,
    install_read_only_authorizer,
)
from src.models.compiler import CompiledProgram, compile_program, validate_bindings
from src.models.dsl import PLACEHOLDER_RE, validate_program_structure
from src.models.errors import (
    ProgramExecutionError,
    ProgramValidationError,
    SemanticVerificationError,
)
from src.models.schema import EVIDENCE_RELATIONS, RELATIONS, VIRTUAL_RELATIONS
from src.models.semantic import SemanticIntent, SemanticVerifier
from src.preprocessing.db import open_readonly


class VirtualDataProvider:
    """Provides locally verified rows for virtual relations."""

    def validate_for(self, relation: str) -> None:  # pragma: no cover - interface
        return None

    def rows_for(self, relation: str) -> list[dict[str, Any]]:  # pragma: no cover
        return []


@dataclass
class AnswerResult:
    data: Any
    text: str
    shape: str
    provenance: list[list[str]] = field(default_factory=list)
    output_columns: dict[str, str] = field(default_factory=dict)
    relations: tuple[str, ...] = ()
    used_fields: tuple[tuple[str, str], ...] = ()
    program_name: str = ""
    status: str = "ok"
    incomplete: bool = False
    warnings: list[str] = field(default_factory=list)
    seal: ExecutionSeal | None = None
    audit_notes: list[str] = field(default_factory=list)


def sql_phone_norm(value: Any) -> str | None:
    if value is None:
        return None
    digits = re.sub(r"\D", "", str(value))
    return digits[-10:] if len(digits) >= 10 else digits


def _fmt_value(value: Any, fmt: str | None) -> str:
    if value is None:
        return ""
    if fmt is None:
        return str(value)
    if fmt == "phone":
        return sql_phone_norm(value) or ""
    if fmt == "money":
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if float(value).is_integer():
                return f"{int(value):,}".replace(",", " ")
            return f"{value:,.2f}".replace(",", " ")
        return str(value)
    if fmt == "date":
        s = str(value)
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
        if m:
            return f"{m.group(3)}.{m.group(2)}.{m.group(1)}"
        return s
    if fmt == "percent":
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return f"{float(value):.2f}".rstrip("0").rstrip(".")
        return str(value)
    return str(value)


def render_template(template: str, values: dict[str, Any]) -> str:
    def repl(m: re.Match[str]) -> str:
        key = m.group(1)
        fmt = m.group(2)
        if key not in values:
            raise ProgramExecutionError(f"Template field missing: {key}")
        return _fmt_value(values[key], fmt)

    return PLACEHOLDER_RE.sub(repl, template)


class ProgramExecutor:
    def __init__(
        self,
        db_path: Path | str,
        *,
        profile: SecurityProfile,
        virtual_provider: VirtualDataProvider | None = None,
        semantic_verifier: SemanticVerifier | None = None,
    ):
        self.db_path = Path(db_path)
        self.profile = profile
        self.virtual_provider = virtual_provider or VirtualDataProvider()
        self.semantic_verifier = semantic_verifier or SemanticVerifier()

    def execute(
        self,
        program: dict[str, Any],
        bindings: dict[str, Any],
        *,
        question: str,
        intent: SemanticIntent,
        program_name: str = "",
    ) -> AnswerResult:
        # 1. Structure + analysis (no data access).
        validate_program_structure(program)
        analysis = analyze_program(program)
        bound = validate_bindings(list(program.get("slots", [])), bindings)

        # 2. Authority before reading any data.
        self.profile.check(analysis.relations, analysis.fields_used)

        # 3. Independent semantic verification before reading any data.
        audit_notes = self.semantic_verifier.verify(
            question, intent, bound, program, analysis
        )

        # 4. Local virtual data (evidence index health can block here).
        virtual_rows: dict[str, list[dict[str, Any]]] = {}
        for rel in analysis.relations:
            if rel in VIRTUAL_RELATIONS:
                self.virtual_provider.validate_for(rel)
                virtual_rows[rel] = self.virtual_provider.rows_for(rel)

        # 5. Compile strict AST to parameterized SELECT.
        compiled = compile_program(program, bound, virtual_rows)
        if not re.match(r"^WITH\s", compiled.sql):
            raise ProgramExecutionError("Compiled SQL is not a read-only CTE query")

        # 6. Execute on read-only SQLite with authorizer.
        rows, row_provenance = self._execute_sql(compiled)
        footer_rows: list[dict[str, Any]] = []
        if compiled.footer_sql:
            footer_rows, _ = self._execute_sql_sql(compiled.footer_sql, compiled.params,
                                                   compiled.footer_has_provenance)

        # 7. Build canonical data + text.
        result = self._build_result(
            program, analysis, rows, row_provenance, program_name, intent, bound,
            footer_rows=footer_rows,
        )
        result.audit_notes = audit_notes
        result.seal = ExecutionSeal(
            result_sha256="",
            profile_name=self.profile.name,
            profile_revision=self.profile.revision,
            output_fields=tuple(sorted(self._output_fields(program, analysis))),
        )
        result.seal = ExecutionSeal(
            result_sha256=compute_result_seal(result),
            profile_name=self.profile.name,
            profile_revision=self.profile.revision,
            output_fields=result.seal.output_fields,
        )
        return result

    def _execute_sql(self, compiled: CompiledProgram) -> tuple[list[dict[str, Any]], list[list[str]]]:
        return self._execute_sql_sql(compiled.sql, compiled.params, compiled.has_provenance)

    def _execute_sql_sql(
        self, sql: str, params: list[Any], has_provenance: bool
    ) -> tuple[list[dict[str, Any]], list[list[str]]]:
        con = open_readonly(self.db_path)
        try:
            con.create_function("phone_norm", 1, sql_phone_norm)
            install_read_only_authorizer(con)
            try:
                cur = con.execute(sql, params)
                fetched = cur.fetchall()
            except sqlite3.Error as exc:
                # Never include bound parameters or rows in local error messages.
                raise ProgramExecutionError(f"SQL execution failed: {type(exc).__name__}") from exc
            if len(fetched) > 500:
                raise ProgramExecutionError("Program returned too many rows")
            rows: list[dict[str, Any]] = []
            provenance: list[list[str]] = []
            for r in fetched:
                d = {k: r[k] for k in r.keys() if k != "__prov"}
                prov_tokens: list[str] = []
                if has_provenance and "__prov" in r.keys():
                    raw = r["__prov"] or ""
                    for token in str(raw).split(","):
                        token = token.strip()
                        if token and token not in prov_tokens:
                            prov_tokens.append(token)
                rows.append(d)
                provenance.append(prov_tokens)
            return rows, provenance
        finally:
            con.close()

    def _output_fields(
        self, program: dict[str, Any], analysis: ProgramAnalysis
    ) -> set[tuple[str, str]]:
        out = program["output"]
        shape = out["shape"]
        if shape == "scalar":
            aliases = [out["field"]]
        elif shape in {"object", "records"}:
            aliases = list(out["fields"].keys())
        else:
            aliases = list(analysis.output_aliases.keys())
        pairs: set[tuple[str, str]] = set()
        for alias in aliases:
            pairs.update(analysis.output_field_origins.get(alias, frozenset()))
        for alias in analysis.footer_aliases:
            pairs.update(analysis.footer_field_origins.get(alias, frozenset()))
        return pairs

    def _build_result(
        self,
        program: dict[str, Any],
        analysis: ProgramAnalysis,
        rows: list[dict[str, Any]],
        row_prov: list[list[str]],
        program_name: str,
        intent: SemanticIntent,
        bound: dict[str, Any],
        footer_rows: list[dict[str, Any]] | None = None,
    ) -> AnswerResult:
        out = program["output"]
        shape = out["shape"]
        output_columns: dict[str, str] = {}
        if shape == "scalar":
            fld = out["field"]
            output_columns[fld] = fld
            if len(rows) == 0:
                data = None
                text = "Нет данных."
                prov: list[list[str]] = []
            elif len(rows) > 1:
                raise ProgramExecutionError("Scalar program returned multiple rows")
            else:
                data = rows[0][fld]
                text = render_template(out["template"], {fld: data})
                prov = [row_prov[0] if row_prov else []]
        elif shape == "object":
            fields = out["fields"]
            output_columns = dict(fields)
            if len(rows) == 0:
                data = None
                text = "Нет данных."
                prov = []
            elif len(rows) > 1:
                raise ProgramExecutionError("Object program returned multiple rows")
            else:
                mapping = {alias: rows[0][col] for alias, col in fields.items()}
                data = mapping
                text = render_template(out["template"], mapping)
                prov = [row_prov[0] if row_prov else []]
        elif shape == "records":
            fields = out["fields"]
            output_columns = dict(fields)
            data = []
            prov = []
            for i, row in enumerate(rows):
                mapping = {alias: row[col] for alias, col in fields.items()}
                data.append(mapping)
                prov.append(row_prov[i] if i < len(row_prov) else [])
            if not rows:
                text = out.get("empty_template") or "Нет данных."
            else:
                lines = [render_template(out["row_template"], item) for item in data]
                text = "\n".join(lines)
            if "footer_from" in out and footer_rows:
                fmap = {a: footer_rows[0].get(col) for a, col in out["footer_fields"].items()}
                text = (text + "\n" + render_template(out["footer_template"], fmap)) if text else render_template(
                    out["footer_template"], fmap
                )
        else:  # text
            if len(rows) == 0:
                data = ""
                text = ""
                prov = []
            elif len(rows) > 1:
                raise ProgramExecutionError("Text program returned multiple rows")
            else:
                text = render_template(out["template"], rows[0])
                data = text
                prov = [row_prov[0] if row_prov else []]
            output_columns = {c: c for c in analysis.schemas.get(out["from"], ())}
        return AnswerResult(
            data=data,
            text=text,
            shape=shape,
            provenance=prov,
            output_columns=output_columns,
            relations=tuple(sorted(analysis.relations)),
            used_fields=tuple(sorted(analysis.fields_used)),
            program_name=program_name,
            status="ok",
            incomplete=False,
        )
