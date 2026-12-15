"""Independent loopback HTTP receiver used as a test/audit stand-in for cloud.

It records exact bytes received and returns configured fixture responses.  It
does not import the gateway or journal modules, so journal-to-wire comparison
is genuinely independent.
"""
from __future__ import annotations

import base64
import json
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


@dataclass
class ReceivedRequest:
    method: str
    path: str
    headers: dict[str, str]
    body: bytes
    received_at: float


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:  # silence
        return

    def _record_and_respond(self) -> None:
        srv: "LocalTestReceiver" = self.server.receiver  # type: ignore[attr-defined]
        length = int(self.headers.get("Content-Length", "0") or "0")
        body = self.rfile.read(length) if length > 0 else b""
        with srv._lock:
            index = len(srv.received)
            srv.received.append(
                ReceivedRequest(
                    method=self.command,
                    path=self.path,
                    headers={k.lower(): v for k, v in self.headers.items()},
                    body=body,
                    received_at=time.time(),
                )
            )
            status = srv.status_sequence[min(index, len(srv.status_sequence) - 1)]
            response = srv.response_sequence[min(index, len(srv.response_sequence) - 1)]
        if srv.delay_before_response > 0:
            time.sleep(srv.delay_before_response)
        if srv.drop_connection:
            try:
                self.connection.close()
            except Exception:
                pass
            return
        self.send_response(status)
        for key, value in srv.extra_headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        if response:
            try:
                self.wfile.write(response)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def do_POST(self) -> None:  # noqa: N802
        self._record_and_respond()

    def do_GET(self) -> None:  # noqa: N802
        self._record_and_respond()


class LocalTestReceiver:
    def __init__(
        self,
        responses: list[bytes] | bytes,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        status_sequence: list[int] | int = 200,
        delay_before_response: float = 0.0,
        extra_headers: dict[str, str] | None = None,
        drop_connection: bool = False,
    ):
        self.host = host
        self.requested_port = port
        self.response_sequence = [responses] if isinstance(responses, bytes) else list(responses)
        if isinstance(status_sequence, int):
            self.status_sequence = [status_sequence]
        else:
            self.status_sequence = list(status_sequence) or [200]
        self.delay_before_response = delay_before_response
        self.extra_headers = extra_headers or {}
        self.drop_connection = drop_connection
        self.received: list[ReceivedRequest] = []
        self._lock = threading.Lock()
        self.httpd: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        if self.httpd is None:
            raise RuntimeError("receiver not started")
        return int(self.httpd.server_address[1])

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1/chat/completions"

    def start(self) -> "LocalTestReceiver":
        receiver = self

        class Server(ThreadingHTTPServer):
            allow_reuse_address = True
            daemon_threads = True

            def __init__(self, addr, handler):
                super().__init__(addr, handler)
                self.receiver = receiver

        self.httpd = Server((self.host, self.requested_port), _Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return self

    def stop(self) -> None:
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        if self.thread is not None:
            self.thread.join(timeout=3)
            self.thread = None

    def __enter__(self) -> "LocalTestReceiver":
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    def dump_jsonl(self, path: Path | str) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            for req in self.received:
                f.write(json.dumps({
                    "method": req.method,
                    "path": req.path,
                    "headers": req.headers,
                    "body_b64": base64.b64encode(req.body).decode("ascii"),
                    "body_sha256": __import__("hashlib").sha256(req.body).hexdigest(),
                    "received_at": req.received_at,
                }, ensure_ascii=False) + "\n")
