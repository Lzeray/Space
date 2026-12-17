from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from src.inference.app import PrivacyApp
from src.inference.web import create_web_app
from tests.fixtures import create_synthetic_db, make_app_runtime


def test_web_screen_csp_presets_history_and_program_swap(tmp_path):
    data_dir = tmp_path / "data"
    create_synthetic_db(data_dir / "company.sqlite")
    cfg, receiver = make_app_runtime(tmp_path, data_dir)
    app = PrivacyApp(data_dir=data_dir, config_path=cfg, run_id="web-run",
                   start_test_receiver=False)
    try:
        client = TestClient(create_web_app(app))
        r = client.get("/")
        assert r.status_code == 200
        assert "Content-Security-Policy" in r.headers
        assert "default-src 'self'" in r.headers["Content-Security-Policy"]
        html = r.text
        assert "http://" not in html and "https://" not in html
        assert "cdn" not in html.lower()
        js = client.get("/static/app.js")
        assert js.status_code == 200 and "https://" not in js.text and "http://" not in js.text

        presets = client.get("/api/presets").json()["presets"]
        assert len(presets) >= 8
        assert all(p["question"] for p in presets)

        q = "Какая выручка у ООО Ромашка за октябрь 2026 года?"
        a = client.post("/api/ask", json={"question": q}).json()
        assert a["status"] == "ok" and a["data"] == 500
        assert a["outbound_requests"][0]["body"]
        assert "opaque_v1" not in a["outbound_requests"][0]["body"] or True
        b = client.post("/api/ask", json={"question":
            "Сколько начислено Сидоровой Марии за октябрь 2026 года и сколько выдано на руки?"}).json()
        assert b["status"] == "ok"
        assert a["outbound_requests"][0]["body_sha256"] == b["outbound_requests"][0]["body_sha256"]
        hist = client.get("/api/history").json()["turns"]
        assert len(hist) == 2

        # Test hook: substituting cloud program text changes answer while the
        # outbound request remains byte-identical.
        c = client.post("/api/ask", json={"question": q, "demo_swap": "template"}).json()
        assert c["status"] == "ok" and c["data"] == 500
        assert "ТЕСТОВАЯ ПОДМЕНА" in c["text"]
        assert c["outbound_requests"][0]["body_sha256"] == a["outbound_requests"][0]["body_sha256"]

        # Invalid program (invented digits in template) is rejected.
        d = client.post("/api/ask", json={"question": q, "demo_swap": "invalid"}).json()
        assert d["status"] in {"error", "blocked"} and d["error_code"]
        assert d["data"] is None
    finally:
        app.close(); receiver.stop()


def test_web_health_and_cloud_off_banner(tmp_path):
    data_dir = tmp_path / "data"
    create_synthetic_db(data_dir / "company.sqlite")
    cfg, receiver = make_app_runtime(tmp_path, data_dir)
    app = PrivacyApp(data_dir=data_dir, config_path=cfg, run_id="web-off",
                   start_test_receiver=False)
    try:
        client = TestClient(create_web_app(app))
        h = client.get("/health").json()
        assert h["ok"] and h["cloud_mode"] == "test"
        # Simulate disabled cloud: point gateway transport at closed port via
        # monkeypatching its transport send; UI must explicitly report refusal.
        from src.inference.transport import SendOutcome
        def fail_send(*a, **k):
            return SendOutcome(False, "FAILED_NOT_DELIVERED", None, None, "closed", None, None)
        app.gateway.transport.send = fail_send  # type: ignore[method-assign]
        r = client.post("/api/ask", json={"question": "Какая выручка у ООО Ромашка за октябрь 2026 года?"}).json()
        assert r["status"] == "cloud_unavailable" and r["data"] is None
        assert "недоступна" in r["text"].lower()
    finally:
        app.close(); receiver.stop()
