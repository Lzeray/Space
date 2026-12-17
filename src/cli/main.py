"""Command line interface for the privacy gateway prototype."""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.evaluation.result import compare_answer, compare_exact, text_contains_facts
from src.inference.app import PrivacyApp
from src.inference.journal import new_run_id
from src.utils.config import DEFAULT_DATA_DIR, PROJECT_ROOT


def _build_app(args: argparse.Namespace) -> PrivacyApp:
    config = Path(args.config) if args.config else None
    return PrivacyApp(
        data_dir=args.data_dir,
        config_path=config,
        run_id=args.run_id or new_run_id("cli"),
    )


def cmd_ask(args: argparse.Namespace) -> int:
    question = " ".join(args.question)
    with _build_app(args) as app:
        answer = app.ask(question)
        if args.json:
            print(json.dumps(answer.to_dict(), ensure_ascii=False, indent=2))
        else:
            print(answer.text)
            if answer.status not in {"ok", "incomplete"}:
                print(f"[{answer.status}] {answer.error_code}: {answer.message}", file=sys.stderr)
            else:
                print(json.dumps({"status": answer.status, "data": answer.data,
                                  "task": answer.task, "program": answer.program_name},
                                 ensure_ascii=False))
            if args.show_request:
                for req in answer.outbound_requests:
                    print("--- outbound request ---", file=sys.stderr)
                    print(json.dumps({k: req.get(k) for k in (
                        "method", "url", "headers", "body_sha256", "body_bytes")},
                        ensure_ascii=False), file=sys.stderr)
                    print(req.get("body", ""), file=sys.stderr)
            if args.show_audit:
                print(json.dumps({"audit_notes": answer.audit_notes,
                                  "relations": answer.relations,
                                  "warnings": answer.warnings}, ensure_ascii=False),
                      file=sys.stderr)
        return 0 if answer.status in {"ok", "incomplete"} else 2


def _save_eval(directory: Path, prefix: str, payload: dict[str, Any]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = directory / f"{prefix}_{stamp}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def cmd_eval_examples(args: argparse.Namespace) -> int:
    from src.evaluation.evaluator import evaluate, load_examples

    cases = load_examples(Path(args.data_dir or DEFAULT_DATA_DIR) / "examples.json")
    with _build_app(args) as app:
        def solver(question: str) -> Any:
            answer = app.ask(question)
            if answer.status not in {"ok", "incomplete"}:
                raise RuntimeError(f"{answer.status}:{answer.error_code}")
            return answer.data

        report = evaluate(cases, solver)
    payload = report.metrics_only()
    payload.update(run_id=app.gateway.run_id, package=app.gateway.package.package_id, mode=app.gateway.config.mode)
    payload["cases"] = [
        {"id": c.id, "ok": c.ok, "latency_ms": round(c.latency_ms, 2),
         "error": c.error, "mode": c.comparison.mode}
        for c in report.cases
    ]
    out = _save_eval(PROJECT_ROOT / "benchmarks" / "results", "examples", payload)
    print(json.dumps({**report.metrics_only(), "results_file": str(out)}, ensure_ascii=False))
    return 0 if report.passed == report.total else 1


def cmd_eval_holdout(args: argparse.Namespace) -> int:
    path = Path(args.holdout or (PROJECT_ROOT / "benchmarks" / "holdout" / "v1.json"))
    if not path.is_file():
        print(json.dumps({"error": "holdout file not found; run make_holdout"}, ensure_ascii=False))
        return 2
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data["items"]
    results = []
    by_group: dict[str, dict[str, int]] = {}
    with _build_app(args) as app:
        for item in items:
            started = time.perf_counter()
            err = None
            ok = False
            diagnostics: dict[str, Any] = {}
            answer = None
            try:
                answer = app.ask(item["question"])
                if answer.status not in {"ok", "incomplete"}:
                    err = f"{answer.status}:{answer.error_code}"
                elif item["mode"] == "text_facts":
                    exp = item["expected"]
                    cmp = text_contains_facts(answer.text, exp["required"], exp.get("forbidden", []))
                    ok = cmp.ok
                    diagnostics = cmp.diagnostics
                    if not ok:
                        err = cmp.reason
                elif item["mode"] == "orders_only":
                    cmp = compare_answer(item["expected"], answer.data, mode="orders_only")
                    ok = cmp.ok
                    diagnostics = cmp.diagnostics
                    if not ok:
                        err = cmp.reason
                else:
                    cmp = compare_exact(item["expected"], answer.data)
                    ok = cmp.ok
                    if not ok:
                        err = cmp.reason
            except Exception as exc:
                err = type(exc).__name__
            elapsed = (time.perf_counter() - started) * 1000.0
            bucket = by_group.setdefault(item["group"], {"total": 0, "passed": 0})
            bucket["total"] += 1
            bucket["passed"] += int(ok)
            results.append({
                "id": item["id"], "group": item["group"], "ok": ok,
                "latency_ms": round(elapsed, 2), "error": err,
                "task": getattr(answer, "task", ""),
                "program_name": getattr(answer, "program_name", ""),
                "diagnostics": diagnostics,
            })
    passed = sum(1 for r in results if r["ok"])
    metrics = {
        "version": data.get("version"),
        "total": len(items), "passed": passed,
        "accuracy": round(passed / len(items), 4) if items else 0.0,
        "by_group": by_group,
        "cases": results,
    }
    out = _save_eval(PROJECT_ROOT / "benchmarks" / "results", "holdout", metrics)
    summary = {k: v for k, v in metrics.items() if k != "cases"}
    summary["failed_ids"] = [r["id"] for r in results if not r["ok"]]
    summary["results_file"] = str(out)
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if passed == len(items) else 1


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn
    from src.inference.web import create_web_app

    with _build_app(args) as app:
        web = create_web_app(app)
        host = "127.0.0.1"
        print(json.dumps({
            "status": "listening",
            "url": f"http://{host}:{args.port}/",
            "cloud_mode": app.gateway.config.mode,
            "package": app.gateway.package.package_id,
            "version": app.gateway.package.version,
        }, ensure_ascii=False), flush=True)
        uvicorn.run(web, host=host, port=int(args.port), log_level="warning")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="privacy-gate", description="Privacy-preserving cloud answer gateway")
    parser.add_argument("--data-dir", default=None, help="learning dataset directory")
    parser.add_argument("--config", default=None, help="gateway config (test, gpu or live)")
    parser.add_argument("--run-id", default=None)

    sub = parser.add_subparsers(dest="command", required=True)

    ask = sub.add_parser("ask", help="ask a question")
    ask.add_argument("question", nargs="+")
    ask.add_argument("--json", action="store_true")
    ask.add_argument("--show-request", action="store_true")
    ask.add_argument("--show-audit", action="store_true")
    ask.set_defaults(func=cmd_ask)

    ev = sub.add_parser("eval-examples", help="evaluate six open examples (metrics only)")
    ev.set_defaults(func=cmd_eval_examples)

    eh = sub.add_parser("eval-holdout", help="evaluate frozen holdout set")
    eh.add_argument("--holdout", default=None)
    eh.set_defaults(func=cmd_eval_holdout)

    srv = sub.add_parser("serve", help="start local loopback demo screen")
    srv.add_argument("--port", type=int, default=8080)
    srv.set_defaults(func=cmd_serve)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
