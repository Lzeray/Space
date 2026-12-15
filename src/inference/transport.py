"""Single fixed HTTP transport for the gateway.

Uses ``http.client`` directly to avoid hidden retries, redirects, proxies,
telemetry or automatic request modifications.  The gateway constructs the
exact header set; Authorization is added here and never returned for logging.
"""
from __future__ import annotations

import http.client
import socket
import ssl
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class SendOutcome:
    delivered: bool
    status: str  # DELIVERED, DELIVERED_HTTP_ERROR, FAILED_NOT_DELIVERED, UNKNOWN_DELIVERY
    http_status: int | None
    body: bytes | None
    error_kind: str | None
    response_bytes: int | None
    response_sha256: str | None


def _sha(data: bytes) -> str:
    import hashlib
    return hashlib.sha256(data).hexdigest()


class HttpTransport:
    """One-shot HTTP transport without redirects, retries or proxy discovery."""

    def __init__(self, *, connect_timeout: float = 5.0, read_timeout: float = 60.0,
                 max_response_bytes: int = 4 * 1024 * 1024):
        self.connect_timeout = connect_timeout
        self.read_timeout = read_timeout
        self.max_response_bytes = max_response_bytes

    def https_connection(self, host, port):
        return http.client.HTTPSConnection(
            host, port, timeout=self.connect_timeout, context=ssl.create_default_context()
        )

    def send(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        body: bytes,
        *,
        authorization: str | None = None,
    ) -> SendOutcome:
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            return SendOutcome(False, "FAILED_NOT_DELIVERED", None, None, "invalid_url", None, None)
        host = parts.hostname
        port = parts.port or (443 if parts.scheme == "https" else 80)
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        out_headers = dict(headers)
        if authorization is not None:
            out_headers["Authorization"] = authorization

        if parts.scheme == "https":
            conn: http.client.HTTPConnection = self.https_connection(host, port)
        else:
            conn = http.client.HTTPConnection(host, port, timeout=self.connect_timeout)

        # Phase 1: establish connection.  Failure here is definitely not sent.
        try:
            conn.connect()
        except (OSError, socket.timeout) as exc:
            try:
                conn.close()
            except Exception:
                pass
            kind = "connect_timeout" if isinstance(exc, (socket.timeout, TimeoutError)) else "connect_error"
            return SendOutcome(False, "FAILED_NOT_DELIVERED", None, None, kind, None, None)

        # Phase 2: send request.  From here on an error is conservatively UNKNOWN.
        sent_started = False
        try:
            conn.sock.settimeout(self.read_timeout)
            conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for key, value in out_headers.items():
                conn.putheader(key, value)
            conn.endheaders()
            sent_started = True
            conn.send(body)
        except (OSError, socket.timeout) as exc:
            try:
                conn.close()
            except Exception:
                pass
            return SendOutcome(
                True, "UNKNOWN_DELIVERY", None, None,
                "send_timeout" if isinstance(exc, (socket.timeout, TimeoutError)) else "send_error",
                None, None,
            )

        # Phase 3: read response.
        try:
            resp = conn.getresponse()
            status = resp.status
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > self.max_response_bytes:
                    raise ValueError("response_too_large")
                chunks.append(chunk)
            data = b"".join(chunks)
        except (OSError, socket.timeout, http.client.HTTPException, ValueError) as exc:
            try:
                conn.close()
            except Exception:
                pass
            kind = "response_timeout" if isinstance(exc, (socket.timeout, TimeoutError)) else "response_error"
            return SendOutcome(True, "UNKNOWN_DELIVERY", None, None, kind, None, None)
        finally:
            try:
                conn.close()
            except Exception:
                pass

        if 300 <= status < 400:
            return SendOutcome(
                True, "DELIVERED_HTTP_ERROR", status, data, "redirect_not_followed",
                len(data), _sha(data),
            )
        if status < 200 or status >= 300:
            return SendOutcome(
                True, "DELIVERED_HTTP_ERROR", status, data, f"http_{status}",
                len(data), _sha(data),
            )
        return SendOutcome(True, "DELIVERED", status, data, None, len(data), _sha(data))
