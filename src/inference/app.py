"""Application controller: opaque cloud cycle first, then local binding/execution."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.inference.catalog import GatewayConfig
from src.inference.gateway import (
    CloudUnavailableError,
    CycleResult,
    OpaqueGateway,
    PackageIntegrityError,
)
from src.inference.journal import DeliveryStatusError, Journal, JournalError
from src.inference.test_receiver import LocalTestReceiver
from src.models.authority import ExecutionSeal, OutputGate, SecurityProfile, compute_result_seal, default_profile
from src.models.dsl import parse_cloud_programs
from src.models.compact import decode_response
from src.models.errors import PrivacyError
from src.models.executor import AnswerResult, ProgramExecutor
from src.preprocessing.binder import QuestionBinder
from src.preprocessing.events import LocalVirtualProvider
from src.utils.config import DEFAULT_DATA_DIR, PROJECT_ROOT


@dataclass
class PrivacyAnswer:
    question: str
    status: str
    data: Any = None
    text: str = ""
    task: str = ""
    program_name: str = ""
    message: str = ""
    warnings: list[str] = field(default_factory=list)
    audit_notes: list[str] = field(default_factory=list)
    program: dict[str, Any] | None = None
    cloud_mode: str = ""
    run_id: str = ""
    turn_index: int | None = None
    journal_path: str = ""
    outbound_requests: list[dict[str, Any]] = field(default_factory=list)
    relations: list[str] = field(default_factory=list)
    used_fields: list[list[str]] = field(default_factory=list)
    provenance: list[list[str]] = field(default_factory=list)
    evidence_quotes: list[dict[str, Any]] = field(default_factory=list)
    error_code: str = ""

    def to_dict(self, *, include_private: bool = True) -> dict[str, Any]:
        d: dict[str, Any] = {
            "status": self.status,
            "data": self.data,
            "text": self.text,
            "task": self.task,
            "program_name": self.program_name,
            "message": self.message,
            "warnings": self.warnings,
            "audit_notes": self.audit_notes,
            "cloud_mode": self.cloud_mode,
            "run_id": self.run_id,
            "turn_index": self.turn_index,
            "journal_path": self.journal_path,
            "relations": self.relations,
            "provenance": self.provenance,
            "evidence_quotes": self.evidence_quotes,
            "program": self.program,
            "outbound_requests": self.outbound_requests,
            "error_code": self.error_code,
        }
        if include_private:
            d["question"] = self.question
            d["used_fields"] = self.used_fields
        return d


def _redact_outbound_attempts(attempts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Outbound attempts contain only public approved package bytes and
    # non-secret headers; still avoid exposing auth (never journaled).
    return attempts


class IPCBackend:
    """Local-side façade for a gateway daemon reached over a Unix socket.

    The local process in an isolated network namespace has no route to the
    internet; the only cloud path is the daemon outside the namespace.
    """

    def __init__(self, config_path: Path | str, socket_path: Path | str):
        from src.inference.catalog import PackageCatalog
        from src.inference.ipc import GatewayIPCClient
        from src.inference.journal import Journal

        self.config = GatewayConfig.load(config_path)
        self.package = PackageCatalog(self.config.packages_dir).load(self.config.package_id)
        self.client = GatewayIPCClient(socket_path)
        self.run_id = "ipc"
        self.journal = Journal(self.config.logs_dir, self.config.model_slug, self.run_id)
        self._last_cycle_result = None

    def run_cycle(self):
        from src.inference.gateway import CloudResponse, CycleResult
        res = self.client.run_cycle()
        self.run_id = res.run_id
        self.journal = Journal(self.config.logs_dir, self.config.model_slug, res.run_id)
        responses = tuple(
            CloudResponse(r.request_index, r.body, r.http_status, r.sha256)
            for r in res.responses
        )
        cycle = CycleResult(
            run_id=res.run_id, turn_index=res.turn_index,
            package_id=res.package_id, package_version=res.package_version,
            mode=res.mode, responses=responses, attempt_ids=res.attempt_ids,
        )
        self._last_cycle_result = cycle
        return cycle

    def close(self) -> None:
        return None


class PrivacyApp:
    def __init__(
        self,
        *,
        data_dir: Path | str | None = None,
        config_path: Path | str | None = None,
        run_id: str = "session",
        profile: SecurityProfile | None = None,
        start_test_receiver: bool = True,
        gateway: OpaqueGateway | None = None,
    ):
        self.data_dir = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
        self.db_path = self.data_dir / "company.sqlite"
        if not self.db_path.is_file():
            raise FileNotFoundError(f"Database not found: {self.db_path}")
        self.config_path = Path(config_path) if config_path else (
            PROJECT_ROOT / "configs" / "models" / "gateway_test.json"
        )
        self.profile = profile or default_profile()
        self.output_gate = OutputGate(self.profile)
        self._test_receiver: LocalTestReceiver | None = None
        self._owns_receiver = False
        import os
        ipc_socket = os.environ.get("PRIVACY_GATEWAY_SOCKET")
        if gateway is not None:
            self.gateway = gateway
        elif ipc_socket:
            self.gateway = IPCBackend(self.config_path, ipc_socket)
        else:
            cfg = GatewayConfig.load(self.config_path)
            if cfg.mode == "test" and start_test_receiver:
                self._ensure_test_receiver(cfg)
            self.gateway = OpaqueGateway(self.config_path, run_id=run_id)
        self.provider = LocalVirtualProvider(self.db_path)
        self.binder = QuestionBinder(self.db_path, event_provider=self.provider)
        self.executor = ProgramExecutor(
            self.db_path,
            profile=self.profile,
            virtual_provider=self.provider,
        )
        self._last_bound: Any = None

    def _ensure_test_receiver(self, cfg: GatewayConfig) -> None:
        from urllib.parse import urlsplit
        parts = urlsplit(cfg.url)
        port = parts.port or 8765
        fixture = self.gateway.package.load_test_response() if hasattr(self, "gateway") else None
        if fixture is None:
            from src.inference.catalog import PackageCatalog
            pkg = PackageCatalog(cfg.packages_dir).load(cfg.package_id)
            fixture = pkg.load_test_response()
        try:
            receiver = LocalTestReceiver([fixture], host="127.0.0.1", port=port)
            receiver.start()
            self._test_receiver = receiver
            self._owns_receiver = True
        except OSError:
            # A fixed-port receiver may already be running (e.g. demo stand).
            self._test_receiver = None
            self._owns_receiver = False

    def close(self) -> None:
        if self._owns_receiver and self._test_receiver is not None:
            self._test_receiver.stop()
            self._test_receiver = None

    def __enter__(self) -> "PrivacyApp":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ------------------------------------------------------------------
    def ask(self, question: str, *, program_mutator: Any = None) -> PrivacyAnswer:
        # Opaque mode: cloud cycle runs exactly once before question parsing.
        try:
            cycle = self.gateway.run_cycle()
        except CloudUnavailableError as exc:
            return PrivacyAnswer(
                question=question,
                status="cloud_unavailable",
                text="Облачная программа недоступна; новый ответ получить нельзя.",
                message=str(exc),
                cloud_mode=self.gateway.config.mode,
                run_id=self.gateway.run_id,
                journal_path=str(self.gateway.journal.journal_path),
                error_code="CLOUD_UNAVAILABLE",
            )
        except JournalError as exc:
            return PrivacyAnswer(
                question=question, status="blocked",
                text="Журнал исходящих запросов недоступен; отправка заблокирована.",
                message=str(exc), error_code="JOURNAL_UNAVAILABLE",
                cloud_mode=self.gateway.config.mode, run_id=self.gateway.run_id,
                journal_path=str(self.gateway.journal.journal_path),
            )
        except DeliveryStatusError as exc:
            return PrivacyAnswer(
                question=question, status="blocked",
                text="Статус доставки не сохранён; запрос считается потенциально отправленным.",
                message=str(exc), error_code="UNKNOWN_DELIVERY",
                cloud_mode=self.gateway.config.mode, run_id=self.gateway.run_id,
                journal_path=str(self.gateway.journal.journal_path),
            )
        except PackageIntegrityError as exc:
            return PrivacyAnswer(
                question=question, status="blocked",
                text="Целостность утверждённого пакета нарушена; отправка заблокирована.",
                message=str(exc), error_code="PACKAGE_INTEGRITY",
                cloud_mode=self.gateway.config.mode, run_id=self.gateway.run_id,
                journal_path=str(self.gateway.journal.journal_path),
            )
        except PrivacyError as exc:
            return PrivacyAnswer(
                question=question, status="error", text="Ошибка шлюза.",
                message=str(exc), error_code=exc.code,
                cloud_mode=self.gateway.config.mode, run_id=self.gateway.run_id,
                journal_path=str(self.gateway.journal.journal_path),
            )
        except Exception as exc:
            return PrivacyAnswer(
                question=question, status="error", text="Ошибка шлюза.",
                message=type(exc).__name__, error_code="GATEWAY_ERROR",
                cloud_mode=self.gateway.config.mode, run_id=self.gateway.run_id,
                journal_path=str(self.gateway.journal.journal_path),
            )

        attempts = [
            a for a in self.gateway.journal.read_attempts()
            if a.get("attempt_id") in cycle.attempt_ids
        ]
        base = dict(
            question=question, cloud_mode=cycle.mode, run_id=cycle.run_id,
            turn_index=cycle.turn_index, journal_path=str(self.gateway.journal.journal_path),
            outbound_requests=_redact_outbound_attempts(attempts),
        )

        # Parse cloud response(s) strictly; multiple fixed parts merge programs.
        try:
            programs: dict[str, dict[str, Any]] = {}
            for resp in cycle.responses:
                parsed = decode_response(resp.body, compact=cycle.mode == "gpu" or cycle.package_id in {"extended_chat", "gemma_schema"},
                                         extended=resp.request_index==1,
                                         chat=cycle.mode == "live")
                for name, prog in parsed.programs.items():
                    if name in programs:
                        raise PrivacyError(f"Cloud response repeats program {name}")
                    programs[name] = prog
        except PrivacyError as exc:
            return PrivacyAnswer(
                **base, status="error", text="Облачный ответ не прошёл проверку.",
                message=str(exc), error_code=exc.code,
            )
        except Exception as exc:
            return PrivacyAnswer(
                **base, status="error", text="Облачный ответ не прошёл проверку.",
                message=type(exc).__name__, error_code="CLOUD_RESPONSE_INVALID",
            )

        from src.preprocessing.nlp import is_context_refinement
        if is_context_refinement(question):
            if self._last_bound is None:
                bound = self.binder.rebind(
                    type("NoPrev", (), {"status": "none", "intent": None})(), question
                )
            else:
                bound = self.binder.rebind(self._last_bound, question)
        else:
            bound = self.binder.bind(question)
        base["task"] = bound.task
        base["program_name"] = bound.program_name
        if bound.status != "ok":
            return PrivacyAnswer(
                **base, status=bound.status, text=bound.message, message=bound.message,
                data=None,
            )
        program = programs.get(bound.program_name)
        if program is None:
            return PrivacyAnswer(
                **base, status="unsupported",
                text="Облачная программа не содержит нужной ветви для этого вопроса.",
                message=f"program branch missing: {bound.program_name}",
                error_code="BRANCH_MISSING",
            )
        try:
            if program_mutator is not None:
                # Test-only hook for the local demonstration of the cloud
                # program's role. It never changes the outbound request.
                program = program_mutator(bound.program_name, json.loads(json.dumps(program)))
                parse_cloud_programs(json.dumps(
                    {"programs": {bound.program_name: program}}, ensure_ascii=False
                ).encode("utf-8"))
            declared = list(program.get("slots", []))
            missing_slots = [s for s in declared if s not in bound.canonical_slots]
            if missing_slots:
                raise PrivacyError(f"Unknown required slots: {missing_slots}")
            bindings = {s: bound.canonical_slots[s] for s in declared}
            if bound.intent is None:
                raise PrivacyError("Semantic intent missing")
            result = self.executor.execute(
                program, bindings,
                question=bound.question, intent=bound.intent,
                program_name=bound.program_name,
            )
            result = self.provider.verify_result_evidence(result)
            # Refresh seal after evidence gate may mark partial incompleteness.
            result.seal = ExecutionSeal(
                result_sha256=compute_result_seal(result),
                profile_name=self.profile.name,
                profile_revision=self.profile.revision,
                output_fields=result.seal.output_fields if result.seal else (),
            )
            self.output_gate.reveal(result)
        except PrivacyError as exc:
            status = "denied" if exc.code in {"ACCESS_DENIED", "ACCESS_REVOKED"} else (
                "blocked" if exc.code in {"SEMANTIC_MISMATCH", "EVIDENCE_BLOCKED"} else (
                    "index_unavailable" if exc.code == "INDEX_UNAVAILABLE" else "error"
                )
            )
            text = {
                "SEMANTIC_MISMATCH": "Программа не прошла независимую семантическую проверку.",
                "EVIDENCE_BLOCKED": "Ответ заблокирован: свидетельства не подтверждены.",
                "INDEX_UNAVAILABLE": "Локальный индекс недоступен; ответ по текстам невозможен.",
                "ACCESS_DENIED": "Доступ к запрошенным данным запрещён.",
                "ACCESS_REVOKED": "Доступ отозван; показ ответа заблокирован.",
            }.get(exc.code, "Не удалось выполнить проверенную программу.")
            return PrivacyAnswer(
                **base, status=status, text=text, message=str(exc),
                error_code=exc.code, program=program,
            )
        except Exception as exc:
            return PrivacyAnswer(
                **base, status="error", text="Локальная ошибка исполнения.",
                message=type(exc).__name__, error_code="EXECUTION_ERROR",
                program=program,
            )

        self._last_bound = bound
        quotes = self._collect_evidence_quotes(result)
        return PrivacyAnswer(
            **base,
            status=result.status,
            data=result.data,
            text=result.text,
            warnings=list(result.warnings),
            audit_notes=list(result.audit_notes),
            program=program,
            relations=list(result.relations),
            used_fields=[list(x) for x in result.used_fields],
            provenance=[list(x) for x in result.provenance],
            evidence_quotes=quotes,
        )

    def _collect_evidence_quotes(self, result: AnswerResult) -> list[dict[str, Any]]:
        quotes: list[dict[str, Any]] = []
        seen: set[str] = set()
        for prov in result.provenance:
            for token in prov:
                if token in seen:
                    continue
                seen.add(token)
                if token.startswith("events:"):
                    eid = token.split(":", 1)[1]
                    meta = self.provider._evidence.get(eid)
                    if meta:
                        quotes.append({
                            "relation": "events", "evidence_id": eid,
                            "source_id": meta.source_id,
                            "quote": meta.source_text[meta.quote_start:meta.quote_end],
                            "quote_start": meta.quote_start, "quote_end": meta.quote_end,
                        })
                elif token.startswith("invoice_items:"):
                    eid = token.split(":", 1)[1]
                    meta = self.provider._evidence.get(eid)
                    if meta:
                        quotes.append({
                            "relation": "invoice_items", "evidence_id": eid,
                            "source_id": meta.source_id,
                            "quote": meta.source_text[meta.quote_start:meta.quote_end],
                            "quote_start": meta.quote_start, "quote_end": meta.quote_end,
                        })
        return quotes
