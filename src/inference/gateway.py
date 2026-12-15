"""Opaque egress gateway.

Public API has a single operation: ``run_cycle()`` with no arguments.  The
gateway itself decides which immutable approved request bytes to send and in
what order, based solely on startup configuration.  Neither the question nor
any database content can enter this component.
"""
from __future__ import annotations

import os
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from src.inference.catalog import ApprovedPackage, CatalogError, GatewayConfig, PackageCatalog
from src.inference.journal import (
    AttemptRecord,
    DeliveryStatusError,
    Journal,
    JournalError,
    recover_pending_deliveries,
    journal_activity,
    sha256_bytes,
    utc_now,
)
from src.inference.transport import HttpTransport, SendOutcome


class GatewayError(RuntimeError):
    pass


class PackageIntegrityError(GatewayError):
    pass


class GatewayAuthError(GatewayError):
    pass


class CloudUnavailableError(GatewayError):
    def __init__(self, message: str, *, outcome: SendOutcome | None = None,
                 attempt_id: str | None = None, run_id: str | None = None):
        super().__init__(message)
        self.outcome = outcome
        self.attempt_id = attempt_id
        self.run_id = run_id


@dataclass(frozen=True)
class CloudResponse:
    request_index: int
    body: bytes
    http_status: int
    sha256: str


@dataclass(frozen=True)
class CycleResult:
    run_id: str
    turn_index: int
    package_id: str
    package_version: str
    mode: str
    responses: tuple[CloudResponse, ...]
    attempt_ids: tuple[str, ...]


@dataclass(frozen=True)
class PreparedRequest:
    index: int
    body: bytes
    body_text: str
    body_sha256: str
    method: str
    url: str
    headers: dict[str, str]


class OpaqueGateway:
    def __init__(
        self,
        config_path: Path | str,
        *,
        run_id: str,
        transport: HttpTransport | None = None,
        recover_on_start: bool = True,
    ):
        self.config: GatewayConfig = GatewayConfig.load(config_path)
        self.catalog = PackageCatalog(self.config.packages_dir)
        self.package: ApprovedPackage = self.catalog.load(self.config.package_id)
        self.journal = Journal(self.config.logs_dir, self.config.model_slug, run_id)
        self.run_id = run_id
        self.transport = transport or HttpTransport(
            connect_timeout=self.config.connect_timeout_seconds,
            read_timeout=self.config.read_timeout_seconds,
            max_response_bytes=self.config.max_response_bytes,
        )
        self._lock = threading.Lock()
        self._turn_index = 0
        self.recovered = recover_pending_deliveries(self.config.logs_dir) if recover_on_start else []

    def _prepare_requests(self) -> list[PreparedRequest]:
        """Verify every byte of the fixed series before sending anything."""
        parsed = urlsplit(self.config.url)
        host_header = parsed.netloc
        prepared: list[PreparedRequest] = []
        for req in self.package.requests:
            try:
                body = self.package.load_request_bytes(req)
            except CatalogError as exc:
                raise PackageIntegrityError(str(exc)) from exc
            try:
                body_text = body.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise PackageIntegrityError("Approved body is not valid UTF-8") from exc
            headers = dict(sorted(self.config.headers.items(), key=lambda kv: kv[0].lower()))
            headers["Content-Type"] = req.content_type
            headers["Host"] = host_header
            headers["Content-Length"] = str(len(body))
            headers = dict(sorted(headers.items(), key=lambda kv: kv[0].lower()))
            prepared.append(
                PreparedRequest(
                    index=req.index,
                    body=body,
                    body_text=body_text,
                    body_sha256=sha256_bytes(body),
                    method=self.config.method,
                    url=self.config.url,
                    headers=headers,
                )
            )
        return prepared

    def _authorization_header(self) -> str | None:
        if self.config.auth_env is None:
            return None
        value = os.environ.get(self.config.auth_env)
        if not value:
            if self.config.mode == "live":
                raise GatewayAuthError(
                    f"Cloud credential env {self.config.auth_env} is not configured"
                )
            return None
        return f"Bearer {value}"

    def run_cycle(self) -> CycleResult:
        """Run one fixed opaque cloud cycle. Takes no parameters by design."""
        with self._lock, journal_activity(self.config.logs_dir):
            prepared = self._prepare_requests()
            authorization = self._authorization_header()
            self._turn_index += 1
            turn_index = self._turn_index
            responses: list[CloudResponse] = []
            attempt_ids: list[str] = []
            for req in prepared:
                attempt_id = uuid.uuid4().hex
                record = AttemptRecord(
                    run_id=self.run_id,
                    turn_index=turn_index,
                    request_index=req.index,
                    attempt_id=attempt_id,
                    timestamp=utc_now(),
                    method=req.method,
                    url=req.url,
                    headers=req.headers,
                    body_text=req.body_text,
                    body_bytes=len(req.body),
                    body_sha256=req.body_sha256,
                    package_id=self.package.package_id,
                    package_version=self.package.version,
                    transport_mode=self.config.mode,
                )
                # Journal is written and fsynced BEFORE any network I/O.
                self.journal.record_attempt(record)
                attempt_ids.append(attempt_id)
                outcome = self.transport.send(
                    req.method, req.url, req.headers, req.body,
                    authorization=authorization,
                )
                delivery_record = dict(
                    attempt_id=attempt_id,
                    status=outcome.status,
                    http_status=outcome.http_status,
                    error_kind=outcome.error_kind,
                    response_bytes=outcome.response_bytes,
                    response_sha256=outcome.response_sha256,
                )
                try:
                    self.journal.record_delivery(**delivery_record)
                except DeliveryStatusError as exc:
                    raise DeliveryStatusError(
                        f"Delivery status lost for attempt {attempt_id}; treat as UNKNOWN_DELIVERY"
                    ) from exc
                if outcome.status != "DELIVERED" or outcome.body is None:
                    raise CloudUnavailableError(
                        f"Cloud request failed: {outcome.status} ({outcome.error_kind})",
                        outcome=outcome, attempt_id=attempt_id, run_id=self.run_id,
                    )
                responses.append(
                    CloudResponse(
                        request_index=req.index,
                        body=outcome.body,
                        http_status=int(outcome.http_status or 200),
                        sha256=outcome.response_sha256 or sha256_bytes(outcome.body),
                    )
                )
            return CycleResult(
                run_id=self.run_id,
                turn_index=turn_index,
                package_id=self.package.package_id,
                package_version=self.package.version,
                mode=self.config.mode,
                responses=tuple(responses),
                attempt_ids=tuple(attempt_ids),
            )


def run_cycle_from_socket(socket_path: Path | str) -> CycleResult:
    """Helper used by isolated local processes to talk to a gateway daemon."""
    from src.inference.ipc import GatewayIPCClient
    client = GatewayIPCClient(socket_path)
    return client.run_cycle()
