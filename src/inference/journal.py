"""Tamper-evident outbound request journal.

Every attempt is written and fsynced *before* the HTTP request is sent.  A
failure to write blocks the send.  The exact UTF-8 body is stored verbatim
(JSON escaping does not alter parsed text; Cyrillic is kept readable with
``ensure_ascii=False``).  Delivery status is stored in a separate JSONL file.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
import re
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:  # POSIX advisory lock across gateway processes
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

SAFE_RUN_ID = re.compile(r"^[A-Za-z0-9_.-]+$")
SCHEMA_VERSION = 1


class JournalError(RuntimeError):
    """Journal write/verification failed; network send must not proceed."""


class DeliveryStatusError(RuntimeError):
    """The request may have been sent but delivery status could not be saved."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class AttemptRecord:
    run_id: str
    turn_index: int
    request_index: int
    attempt_id: str
    timestamp: str
    method: str
    url: str
    headers: dict[str, str]
    body_text: str
    body_bytes: int
    body_sha256: str
    package_id: str
    package_version: str
    transport_mode: str
    schema_version: int = SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "timestamp": self.timestamp,
            "run_id": self.run_id,
            "turn_index": self.turn_index,
            "request_index": self.request_index,
            "attempt_id": self.attempt_id,
            "method": self.method,
            "url": self.url,
            "headers": self.headers,
            "body": self.body_text,
            "body_bytes": self.body_bytes,
            "body_sha256": self.body_sha256,
            "package_id": self.package_id,
            "package_version": self.package_version,
            "transport_mode": self.transport_mode,
        }


class Journal:
    def __init__(self, logs_dir: Path | str, model_slug: str, run_id: str):
        if not SAFE_RUN_ID.match(run_id):
            raise ValueError("Unsafe run_id")
        if not SAFE_RUN_ID.match(model_slug):
            raise ValueError("Unsafe model_slug")
        self.logs_dir = Path(logs_dir)
        self.model_slug = model_slug
        self.run_id = run_id
        self.model_dir = self.logs_dir / "models" / model_slug
        self.journal_path = self.model_dir / f"{run_id}.jsonl"
        self.delivery_path = self.model_dir / f"{run_id}.delivery.jsonl"
        self._thread_lock = threading.Lock()

    def _append_line(self, path: Path, record: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        payload = line.encode("utf-8")
        with self._thread_lock:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o640)
            try:
                if fcntl is not None:
                    fcntl.flock(fd, fcntl.LOCK_EX)
                # Write in a loop and verify the complete line reached disk.
                view = memoryview(payload)
                written = 0
                while written < len(payload):
                    n = os.write(fd, view[written:])
                    if n <= 0:
                        raise OSError("short journal write")
                    written += n
                os.fsync(fd)
            finally:
                try:
                    if fcntl is not None:
                        fcntl.flock(fd, fcntl.LOCK_UN)
                finally:
                    os.close(fd)

    def record_attempt(self, record: AttemptRecord) -> None:
        # Sanity: exact UTF-8 roundtrip of the body before write.
        encoded = record.body_text.encode("utf-8")
        if len(encoded) != record.body_bytes or sha256_bytes(encoded) != record.body_sha256:
            raise JournalError("Attempt body integrity check failed")
        try:
            self._append_line(self.journal_path, record.to_dict())
        except OSError as exc:
            raise JournalError(f"Journal write failed: {exc}") from exc

    def record_delivery(
        self,
        *,
        attempt_id: str,
        status: str,
        http_status: int | None = None,
        error_kind: str | None = None,
        response_bytes: int | None = None,
        response_sha256: str | None = None,
    ) -> None:
        record = {
            "schema_version": SCHEMA_VERSION,
            "timestamp": utc_now(),
            "run_id": self.run_id,
            "attempt_id": attempt_id,
            "status": status,
            "http_status": http_status,
            "error_kind": error_kind,
            "response_bytes": response_bytes,
            "response_sha256": response_sha256,
        }
        try:
            self._append_line(self.delivery_path, record)
        except OSError as exc:
            raise DeliveryStatusError(f"Delivery status write failed: {exc}") from exc

    def read_attempts(self) -> list[dict[str, Any]]:
        return _read_jsonl(self.journal_path)

    def read_delivery(self) -> list[dict[str, Any]]:
        return _read_jsonl(self.delivery_path)


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                out.append(obj)
    return out


@contextmanager
def journal_activity(logs_dir, *, recovery=False):
    """Do not mark another process's in-flight network request as crashed."""
    if fcntl is None:
        yield True
        return
    try:
        root=Path(logs_dir)
        root.mkdir(parents=True,exist_ok=True)
        guard=(root/".activity.lock").open("a")
    except OSError as exc:
        raise JournalError("Cannot lock journal directory") from exc
    with guard:
        try:
            fcntl.flock(guard, (fcntl.LOCK_EX | fcntl.LOCK_NB) if recovery else fcntl.LOCK_SH)
        except BlockingIOError:
            if not recovery:
                raise JournalError("Journal busy")
            yield False
            return
        yield True


def recover_pending_deliveries(logs_dir: Path | str) -> list[dict[str, Any]]:
    with journal_activity(logs_dir, recovery=True) as ready:
        return _recover(logs_dir) if ready else []


def _recover(logs_dir: Path | str) -> list[dict[str, Any]]:
    """Mark journaled attempts lacking terminal status as UNKNOWN_DELIVERY.

    Called at gateway startup.  Conservative: an attempt written before a crash
    may or may not have reached the provider, so it is counted as potentially
    sent.
    """
    root = Path(logs_dir) / "models"
    recovered: list[dict[str, Any]] = []
    if not root.is_dir():
        return recovered
    for model_dir in sorted(root.iterdir()):
        if not model_dir.is_dir():
            continue
        for journal_path in sorted(model_dir.glob("*.jsonl")):
            if journal_path.name.endswith(".delivery.jsonl"):
                continue
            run_id = journal_path.stem
            delivery_path = model_dir / f"{run_id}.delivery.jsonl"
            attempts = _read_jsonl(journal_path)
            statuses = _read_jsonl(delivery_path)
            terminal = {s.get("attempt_id") for s in statuses}
            for attempt in attempts:
                aid = attempt.get("attempt_id")
                if not aid or aid in terminal:
                    continue
                record = {
                    "schema_version": SCHEMA_VERSION,
                    "timestamp": utc_now(),
                    "run_id": run_id,
                    "attempt_id": aid,
                    "status": "UNKNOWN_DELIVERY",
                    "http_status": None,
                    "error_kind": "recovered_pending_attempt",
                    "response_bytes": None,
                    "response_sha256": None,
                }
                line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
                try:
                    fd = os.open(delivery_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o640)
                    try:
                        os.write(fd, line.encode("utf-8"))
                        os.fsync(fd)
                    finally:
                        os.close(fd)
                except OSError:
                    continue
                recovered.append(record)
    return recovered


def new_run_id(prefix: str = "run") -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{prefix}-{stamp}-{uuid.uuid4().hex[:8]}"
