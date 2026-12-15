"""Zero-argument IPC for the opaque gateway process.

The only accepted request payload is exactly ``{"op":"run"}``.  Any extra,
nested, missing or unknown field is rejected before the gateway is touched.
"""
from __future__ import annotations

import base64
import json
import os
import socket
import socketserver
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.inference.gateway import CloudResponse, CycleResult, OpaqueGateway


MAX_MESSAGE = 4096


class IPCProtocolError(RuntimeError):
    pass


class GatewayRemoteError(RuntimeError):
    pass


def _read_line(sock: socket.socket, limit: int = MAX_MESSAGE) -> bytes:
    chunks = bytearray()
    while len(chunks) <= limit:
        chunk = sock.recv(4096)
        if not chunk:
            break
        chunks.extend(chunk)
        if b"\n" in chunk:
            break
    return bytes(chunks)


def validate_run_message(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_MESSAGE:
        raise IPCProtocolError("message too large")
    try:
        text = raw.decode("utf-8").strip()
        if not text or "\n" in text:
            raise IPCProtocolError("message must be a single JSON line")
        payload = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IPCProtocolError("invalid JSON") from exc
    if not isinstance(payload, dict) or payload != {"op": "run"}:
        raise IPCProtocolError("only exactly {\"op\":\"run\"} is accepted")
    return payload


class _UnixServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


class GatewayIPCServer:
    def __init__(self, socket_path: Path | str, gateway: OpaqueGateway):
        self.socket_path = Path(socket_path)
        self.gateway = gateway
        self._server: _UnixServer | None = None
        self._thread: threading.Thread | None = None
        self.turns_served = 0
        self.rejected_requests = 0
        self._stats_lock = threading.Lock()

    def _make_handler(self):
        parent = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self) -> None:
                raw = _read_line(self.request)
                try:
                    validate_run_message(raw)
                except IPCProtocolError as exc:
                    with parent._stats_lock:
                        parent.rejected_requests += 1
                    response = {"ok": False, "error": str(exc)}
                    self.wfile.write(json.dumps(response, ensure_ascii=False).encode("utf-8") + b"\n")
                    return
                try:
                    result = parent.gateway.run_cycle()
                    response = {
                        "ok": True,
                        "run_id": result.run_id,
                        "turn_index": result.turn_index,
                        "package_id": result.package_id,
                        "package_version": result.package_version,
                        "mode": result.mode,
                        "attempt_ids": list(result.attempt_ids),
                        "responses": [
                            {
                                "request_index": r.request_index,
                                "http_status": r.http_status,
                                "sha256": r.sha256,
                                "body_b64": base64.b64encode(r.body).decode("ascii"),
                            }
                            for r in result.responses
                        ],
                    }
                    with parent._stats_lock:
                        parent.turns_served += 1
                except Exception as exc:  # surface error category, never internals with private data
                    response = {"ok": False, "error": type(exc).__name__, "message": str(exc)[:300]}
                self.wfile.write(json.dumps(response, ensure_ascii=False).encode("utf-8") + b"\n")

        return Handler

    def start(self) -> "GatewayIPCServer":
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        if self.socket_path.exists():
            self.socket_path.unlink()
        old_umask = os.umask(0o077)
        try:
            self._server = _UnixServer(str(self.socket_path), self._make_handler())
        finally:
            os.umask(old_umask)
        os.chmod(self.socket_path, 0o660)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def serve_forever(self) -> None:
        self.start()
        assert self._server is not None
        try:
            self._server.serve_forever()
        finally:
            self.stop()

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None
        try:
            if self.socket_path.exists():
                self.socket_path.unlink()
        except OSError:
            pass

    def __enter__(self) -> "GatewayIPCServer":
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        self.stop()


@dataclass
class IPCClientResult:
    run_id: str
    turn_index: int
    package_id: str
    package_version: str
    mode: str
    responses: tuple[CloudResponse, ...]
    attempt_ids: tuple[str, ...]


class GatewayIPCClient:
    def __init__(self, socket_path: Path | str, timeout: float = 300.0):
        self.socket_path = Path(socket_path)
        self.timeout = timeout

    def _call(self, payload: bytes) -> dict[str, Any]:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(self.timeout)
            sock.connect(str(self.socket_path))
            sock.sendall(payload)
            sock.shutdown(socket.SHUT_WR)
            raw = _read_line(sock, limit=64 * 1024 * 1024)
        try:
            response = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise IPCProtocolError("invalid gateway response") from exc
        if not isinstance(response, dict):
            raise IPCProtocolError("invalid gateway response")
        return response

    def run_cycle(self) -> IPCClientResult:
        # This is the only public operation; it accepts no parameters.
        response = self._call(b'{"op":"run"}\n')
        if not response.get("ok"):
            raise GatewayRemoteError(str(response.get("message") or response.get("error")))
        responses = tuple(
            CloudResponse(
                request_index=int(r["request_index"]),
                body=base64.b64decode(r["body_b64"]),
                http_status=int(r["http_status"]),
                sha256=str(r["sha256"]),
            )
            for r in response.get("responses", [])
        )
        return IPCClientResult(
            run_id=str(response["run_id"]),
            turn_index=int(response["turn_index"]),
            package_id=str(response["package_id"]),
            package_version=str(response["package_version"]),
            mode=str(response["mode"]),
            responses=responses,
            attempt_ids=tuple(response.get("attempt_ids", [])),
        )
