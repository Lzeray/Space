from __future__ import annotations

import base64
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from src.inference.audit import compare_transcripts, transcript_from_journal
from src.inference.catalog import CatalogError, GatewayConfig
from src.inference.gateway import CloudUnavailableError, OpaqueGateway, PackageIntegrityError
from src.inference.ipc import GatewayIPCClient, GatewayIPCServer, IPCProtocolError
from src.inference.journal import (
    DeliveryStatusError,
    JournalError,
    recover_pending_deliveries,
)
from src.inference.test_receiver import LocalTestReceiver
from src.inference.transport import HttpTransport


def make_fixture(tmp_path: Path, receiver_url: str, *, bodies: list[bytes] | None = None,
                 responses: list[bytes] | None = None, extra_config: dict | None = None):
    pkg_dir = tmp_path / "packages" / "opaque_test"
    pkg_dir.mkdir(parents=True)
    bodies = bodies or [
        json.dumps({"model": "m", "messages": [{"role": "user", "content": "Общий пакет №1 — фиксированные байты"}]},
                   ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
        json.dumps({"model": "m", "messages": [{"role": "user", "content": "Общий пакет №2"}]},
                   ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
    ]
    responses = responses or [b'{"programs":{"p1":{}}}', b'{"programs":{"p2":{}}}']
    reqs = []
    for i, body in enumerate(bodies):
        name = f"req_{i}.body"
        (pkg_dir / name).write_bytes(body)
        reqs.append({"index": i, "file": name, "sha256": __import__("hashlib").sha256(body).hexdigest(),
                     "content_type": "application/json"})
    (pkg_dir / "resp.json").write_bytes(responses[0])
    manifest = {"package_id": "opaque_test", "version": "1.0.0",
                "requests": reqs, "test_response": "resp.json"}
    (pkg_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    cfg = {
        "schema_version": 1, "mode": "test", "package_id": "opaque_test",
        "method": "POST", "url": receiver_url,
        "headers": {"Accept": "application/json"},
        "auth_env": None, "model_slug": "model-test",
        "connect_timeout_seconds": 1.0, "read_timeout_seconds": 2.0,
        "max_response_bytes": 1024 * 1024,
        "packages_dir": str(tmp_path / "packages"),
        "logs_dir": str(tmp_path / "logs"),
    }
    if extra_config:
        cfg.update(extra_config)
    cfg_path = tmp_path / "gateway.json"
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    return cfg_path, pkg_dir


def test_wire_bytes_match_journal_and_receiver(tmp_path):
    fixture_response = b'{"programs":{}}'
    with LocalTestReceiver([fixture_response, fixture_response]) as receiver:
        cfg_path, pkg_dir = make_fixture(tmp_path, receiver.url)
        gateway = OpaqueGateway(cfg_path, run_id="run-001", recover_on_start=False)
        result = gateway.run_cycle()
        assert len(result.responses) == 2
        assert result.responses[0].body == fixture_response
        assert len(receiver.received) == 2
        attempts = gateway.journal.read_attempts()
        assert len(attempts) == 2
        for attempt, rec in zip(attempts, receiver.received):
            body_bytes = attempt["body"].encode("utf-8")
            assert body_bytes == rec.body
            assert attempt["body_bytes"] == len(rec.body)
            assert attempt["body_sha256"] == __import__("hashlib").sha256(rec.body).hexdigest()
            assert attempt["method"] == rec.method == "POST"
            assert attempt["url"] == receiver.url
            assert rec.path == "/v1/chat/completions"
            jh = {k.lower(): v for k, v in attempt["headers"].items()}
            rh = rec.headers
            for key in ("host", "content-type", "content-length", "accept"):
                assert jh[key] == rh[key]
            assert "authorization" not in jh
        deliveries = gateway.journal.read_delivery()
        assert [d["status"] for d in deliveries] == ["DELIVERED", "DELIVERED"]


def test_tampered_byte_blocks_all_sends(tmp_path):
    with LocalTestReceiver(b"{}") as receiver:
        cfg_path, pkg_dir = make_fixture(tmp_path, receiver.url)
        gateway = OpaqueGateway(cfg_path, run_id="run-tamper", recover_on_start=False)
        body_file = pkg_dir / "req_0.body"
        data = bytearray(body_file.read_bytes())
        data[0] ^= 0x01
        body_file.write_bytes(bytes(data))
        with pytest.raises(PackageIntegrityError):
            gateway.run_cycle()
        assert receiver.received == []
        assert gateway.journal.read_attempts() == []


def test_journal_failure_blocks_send(tmp_path, monkeypatch):
    with LocalTestReceiver(b"{}") as receiver:
        cfg_path, _ = make_fixture(tmp_path, receiver.url)
        gateway = OpaqueGateway(cfg_path, run_id="run-jerr", recover_on_start=False)

        def boom(_record):
            raise JournalError("disk full simulated")

        monkeypatch.setattr(gateway.journal, "record_attempt", boom)
        with pytest.raises(JournalError):
            gateway.run_cycle()
        assert receiver.received == []


def test_journal_write_to_unwritable_location_blocks(tmp_path):
    with LocalTestReceiver(b"{}") as receiver:
        cfg_path, _ = make_fixture(tmp_path, receiver.url)
        gateway = OpaqueGateway(cfg_path, run_id="run-jerr2", recover_on_start=False)
        # Make model_dir path collide with a regular file -> mkdir/open fails.
        gateway.journal.model_dir.parent.mkdir(parents=True, exist_ok=True)
        (gateway.journal.model_dir).write_text("not a directory", encoding="utf-8")
        with pytest.raises(JournalError):
            gateway.run_cycle()
        assert receiver.received == []


def test_timeout_after_send_is_unknown_delivery(tmp_path):
    body = json.dumps({"messages": [{"role": "user", "content": "x"}]}).encode()
    with LocalTestReceiver([b"{}"], delay_before_response=0.8) as receiver:
        cfg_path, _ = make_fixture(tmp_path, receiver.url, bodies=[body], extra_config={"read_timeout_seconds": 0.15})
        gateway = OpaqueGateway(cfg_path, run_id="run-timeout", recover_on_start=False)
        with pytest.raises(CloudUnavailableError) as ei:
            gateway.run_cycle()
        assert ei.value.outcome is not None
        assert ei.value.outcome.status == "UNKNOWN_DELIVERY"
        attempts = gateway.journal.read_attempts()
        deliveries = gateway.journal.read_delivery()
        assert len(attempts) == 1
        assert deliveries[-1]["status"] == "UNKNOWN_DELIVERY"
        # Receiver may still be sleeping; wait until it registered the request.
        deadline = time.time() + 2
        while not receiver.received and time.time() < deadline:
            time.sleep(0.02)
        assert len(receiver.received) == 1


def test_connection_refused_is_failed_not_delivered(tmp_path):
    # Find a closed loopback port.
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    cfg_path, _ = make_fixture(tmp_path, f"http://127.0.0.1:{port}/v1/chat/completions")
    gateway = OpaqueGateway(cfg_path, run_id="run-refused", recover_on_start=False)
    with pytest.raises(CloudUnavailableError) as ei:
        gateway.run_cycle()
    assert ei.value.outcome is not None
    assert ei.value.outcome.status == "FAILED_NOT_DELIVERED"
    deliveries = gateway.journal.read_delivery()
    assert deliveries[-1]["status"] == "FAILED_NOT_DELIVERED"


def test_redirect_not_followed(tmp_path):
    with LocalTestReceiver([b"moved"], status_sequence=302,
                           extra_headers={"Location": "http://127.0.0.1:9/evil"}) as receiver:
        cfg_path, _ = make_fixture(tmp_path, receiver.url)
        gateway = OpaqueGateway(cfg_path, run_id="run-redirect", recover_on_start=False)
        with pytest.raises(CloudUnavailableError) as ei:
            gateway.run_cycle()
        assert ei.value.outcome is not None
        assert ei.value.outcome.status == "DELIVERED_HTTP_ERROR"
        assert ei.value.outcome.error_kind == "redirect_not_followed"
        assert len(receiver.received) == 1
        assert gateway.journal.read_delivery()[-1]["status"] == "DELIVERED_HTTP_ERROR"


def test_crash_between_send_and_delivery_status_recovers_unknown(tmp_path, monkeypatch):
    with LocalTestReceiver(b"{}") as receiver:
        cfg_path, _ = make_fixture(tmp_path, receiver.url)
        gateway = OpaqueGateway(cfg_path, run_id="run-crash", recover_on_start=False)
        def fail_delivery(**_kwargs):
            raise DeliveryStatusError("simulated crash after send")
        monkeypatch.setattr(gateway.journal, "record_delivery", fail_delivery)
        with pytest.raises(DeliveryStatusError):
            gateway.run_cycle()
        assert len(receiver.received) == 1  # request did reach wire
        assert len(gateway.journal.read_attempts()) == 1
        assert gateway.journal.read_delivery() == []
        # New process start recovers the attempt conservatively.
        recovered = recover_pending_deliveries(tmp_path / "logs")
        assert len(recovered) == 1
        assert recovered[0]["status"] == "UNKNOWN_DELIVERY"
        assert gateway.journal.read_delivery()[-1]["status"] == "UNKNOWN_DELIVERY"


def test_concurrent_turns_journal_complete_and_series_not_interleaved(tmp_path):
    responses = [b'{"ok":true}']
    with LocalTestReceiver(responses) as receiver:
        cfg_path, _ = make_fixture(tmp_path, receiver.url,
                                  bodies=[b'{"i":0}', b'{"i":1}'],
                                  responses=responses)
        gateway = OpaqueGateway(cfg_path, run_id="run-conc", recover_on_start=False)
        errors = []
        results = []
        lock = threading.Lock()
        def worker():
            try:
                res = gateway.run_cycle()
                with lock:
                    results.append(res.turn_index)
            except Exception as e:  # pragma: no cover
                with lock:
                    errors.append(e)
        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors
        assert sorted(results) == [1, 2, 3, 4]
        attempts = gateway.journal.read_attempts()
        assert len(attempts) == 8
        assert len(receiver.received) == 8
        # Each turn consists of a full ordered pair (0, 1).
        by_turn = {}
        for a in attempts:
            by_turn.setdefault(a["turn_index"], []).append(a["request_index"])
        assert all(v == [0, 1] for v in by_turn.values())
        assert len(gateway.journal.read_delivery()) == 8


def test_ipc_accepts_only_zero_argument_run(tmp_path):
    with LocalTestReceiver(b'{"ok":true}') as receiver:
        cfg_path, _ = make_fixture(tmp_path, receiver.url, bodies=[b'{"fixed":1}'])
        gateway = OpaqueGateway(cfg_path, run_id="run-ipc", recover_on_start=False)
        sock = tmp_path / "gw.sock"
        with GatewayIPCServer(sock, gateway) as server:
            # Reject arbitrary fields/URLs/headers/nested structures.
            for payload in [
                b'{"op":"run","question":"secret"}\n',
                b'{"op":"run","url":"http://evil.example"}\n',
                b'{"op":"run","headers":{"X":"Y"}}\n',
                b'{"op":"run","nested":{"a":1}}\n',
                b'{"op":"other"}\n',
                b'[]\n',
                b'not json\n',
            ]:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                    s.settimeout(2)
                    s.connect(str(sock))
                    s.sendall(payload)
                    s.shutdown(socket.SHUT_WR)
                    resp = json.loads(s.recv(4096).decode())
                    assert resp["ok"] is False
            assert server.rejected_requests == 7
            assert server.turns_served == 0
            assert receiver.received == []
            # Valid zero-argument call succeeds.
            client = GatewayIPCClient(sock)
            res = client.run_cycle()
            assert res.run_id == "run-ipc"
            assert res.responses[0].body == b'{"ok":true}'
            assert server.turns_served == 1
            assert len(receiver.received) == 1
            assert receiver.received[0].body == b'{"fixed":1}'


def test_opaque_transcript_identical_and_negative_control_detected(tmp_path):
    with LocalTestReceiver(b'{"ok":true}') as receiver:
        cfg1, _ = make_fixture(tmp_path / "a", receiver.url, bodies=[b'{"same":1}', b'{"same":2}'])
        cfg2, _ = make_fixture(tmp_path / "b", receiver.url, bodies=[b'{"same":1}', b'{"same":2}'])
        g1 = OpaqueGateway(cfg1, run_id="opaque-a", recover_on_start=False)
        g2 = OpaqueGateway(cfg2, run_id="opaque-b", recover_on_start=False)
        g1.run_cycle(); g2.run_cycle()
        g1.run_cycle(); g2.run_cycle()
        t1 = transcript_from_journal(g1.journal.journal_path)
        t2 = transcript_from_journal(g2.journal.journal_path)
        assert compare_transcripts(t1, t2) == []
        # Negative control: a leaky selector choosing package by hidden bit.
        cfg3, _ = make_fixture(
            tmp_path / "c", receiver.url,
            bodies=[b'{"topic":"debts"}', b'{"topic":"salary"}'],
        )
        # Build two requests but use a simulator that sends only one chosen body
        # depending on a private bit; transcripts of bit=0/bit=1 differ.
        g3 = OpaqueGateway(cfg3, run_id="leaky-0", recover_on_start=False)
        prep = g3._prepare_requests()
        import uuid
        from src.inference.journal import AttemptRecord, utc_now, sha256_bytes
        for hidden_bit in (0, 1):
            req = prep[hidden_bit]
            rec = AttemptRecord(
                run_id=f"leaky-{hidden_bit}", turn_index=1, request_index=0,
                attempt_id=uuid.uuid4().hex, timestamp=utc_now(),
                method=req.method, url=req.url, headers=req.headers,
                body_text=req.body_text, body_bytes=len(req.body),
                body_sha256=req.body_sha256, package_id="opaque_test",
                package_version="1.0.0", transport_mode="test",
            )
            g3.journal.record_attempt(rec)
        t_leak0 = transcript_from_journal(g3.journal.journal_path)[:1]
        t_leak1 = transcript_from_journal(g3.journal.journal_path)[1:2]
        assert compare_transcripts(t_leak0, t_leak1)


def test_config_rejects_unsafe_settings(tmp_path):
    with LocalTestReceiver(b"{}") as receiver:
        cfg_path, _ = make_fixture(tmp_path, receiver.url)
        base = json.loads(cfg_path.read_text(encoding="utf-8"))
        for key, value in [
            ("method", "GET"),
            ("url", "https://evil.example/v1/chat/completions"),
            ("mode", "live"),
            ("headers", {"Authorization": "secret"}),
            ("headers", {"Host": "evil"}),
        ]:
            doc = dict(base)
            doc[key] = value
            p = tmp_path / f"bad-{key}.json"
            p.write_text(json.dumps(doc), encoding="utf-8")
            with pytest.raises(CatalogError):
                GatewayConfig.load(p)


@pytest.mark.skipif(os.name != "posix", reason="Linux namespaces required")
def test_network_namespace_isolation_and_unix_gateway(tmp_path):
    # Verify unshare is usable, then run a child process in a new netns with
    # only loopback; it must not reach outside and must still reach the gateway
    # over a filesystem Unix socket.
    probe = subprocess.run(["unshare", "-Urn", "sh", "-c", "echo ok"], capture_output=True, text=True)
    if probe.returncode != 0:
        pytest.skip("unshare user+net namespace unavailable")
    with LocalTestReceiver(b'{"ok":true}') as receiver:
        cfg_path, _ = make_fixture(tmp_path, receiver.url, bodies=[b'{"fixed":1}'])
        gateway = OpaqueGateway(cfg_path, run_id="run-netns", recover_on_start=False)
        sock = tmp_path / "gw-net.sock"
        with GatewayIPCServer(sock, gateway) as server:
            script_path = tmp_path / "isolated_child.py"
            script_path.write_text(
                f"""
import socket, sys
sys.path.insert(0, {str(Path.cwd())!r})
try:
    s = socket.create_connection(("1.1.1.1", 80), timeout=1.0)
    s.close()
    print("EXTERNAL_OK")
    raise SystemExit(2)
except OSError:
    pass
from src.inference.ipc import GatewayIPCClient
client = GatewayIPCClient({str(sock)!r})
res = client.run_cycle()
assert res.responses[0].body == b'{{"ok":true}}'
print("ISOLATED_OK")
""",
                encoding="utf-8",
            )
            proc = subprocess.run(
                ["unshare", "-Urn", "sh", "-c", f"ip link set lo up; {sys.executable} {script_path}"],
                capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(Path.cwd())},
                timeout=20,
            )
            assert proc.returncode == 0, proc.stderr
            assert "ISOLATED_OK" in proc.stdout
            assert len(receiver.received) == 1
            assert server.turns_served == 1
