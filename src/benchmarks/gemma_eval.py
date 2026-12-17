"""Evaluate a captured Gemma cycle locally without network or credentials."""

import json
import argparse
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from src.benchmarks.leak_audit import audit_logs
from src.evaluation.evaluator import load_examples
from src.evaluation.result import compare_answer, text_contains_facts
from src.inference.app import PrivacyApp
from src.inference.catalog import GatewayConfig, PackageCatalog
from src.inference.gateway import CloudResponse, CycleResult
from src.inference.journal import Journal, sha256_bytes
from src.utils.config import DEFAULT_DATA_DIR


def evaluate(run):
    cfg = GatewayConfig.load("configs/models/gateway_gemma_schema.json")
    pkg = PackageCatalog(cfg.packages_dir).load(cfg.package_id)
    journal = Journal(cfg.logs_dir, cfg.model_slug, run)
    attempts = journal.read_attempts()
    statuses = journal.read_delivery()
    responses = []
    metrics = []
    folder = Path("benchmarks/results")
    for req, log, status in zip(pkg.requests, attempts, statuses, strict=True):
        payload = pkg.load_request_bytes(req)
        reply = (folder / f"{run}-{req.index}.json").read_bytes()
        if not (
            log["body"].encode() == payload
            and log["url"] == cfg.url
            and log["method"] == "POST"
            and log["attempt_id"] == status["attempt_id"]
            and status["status"] == "DELIVERED"
            and status["response_sha256"] == sha256_bytes(reply)
        ):
            raise ValueError("Transcript mismatch")
        responses.append(
            CloudResponse(req.index, reply, status["http_status"], sha256_bytes(reply))
        )
        data = json.loads(reply)
        elapsed = (
            datetime.fromisoformat(status["timestamp"])
            - datetime.fromisoformat(log["timestamp"])
        ).total_seconds()
        metrics.append(
            dict(
                seconds=round(elapsed, 3),
                model=data.get("model"),
                finish=data["choices"][0]["finish_reason"],
                usage=data.get("usage"),
            )
        )
    audit = audit_logs(
        cfg.logs_dir, DEFAULT_DATA_DIR, {r.sha256 for r in pkg.requests}, run_id=run
    )
    cycle = CycleResult(
        run,
        1,
        pkg.package_id,
        pkg.version,
        "live",
        tuple(responses),
        tuple(a["attempt_id"] for a in attempts),
    )
    replay = SimpleNamespace(
        config=cfg, journal=journal, package=pkg, run_id=run, run_cycle=lambda: cycle
    )
    cases = [
        (x.id, x.question, x.expected, x.mode)
        for x in load_examples(DEFAULT_DATA_DIR / "examples.json")
    ]
    cases.extend(
        (x["id"], x["question"], x["expected"], x["mode"])
        for x in json.loads(Path("benchmarks/holdout/v1.json").read_text())["items"]
    )
    results = []
    with PrivacyApp(gateway=replay) as app:
        for ident, question, expected, mode in cases:
            app._last_bound = None
            a = app.ask(question)
            ok = a.status == "ok"
            if ok:
                if mode == "text_facts":
                    ok = text_contains_facts(
                        a.text, expected["required"], expected.get("forbidden", [])
                    ).ok
                else:
                    ok = compare_answer(expected, a.data, mode=mode).ok
            results.append(
                dict(
                    id=ident,
                    program=a.program_name,
                    status=a.status,
                    error=a.error_code,
                    passed=ok,
                )
            )
    report = dict(
        run=run,
        mode="offline replay",
        requests=metrics,
        audit=audit,
        passed=sum(v["passed"] for v in results),
        total=len(results),
        cases=results,
    )
    (folder / f"{run}-eval.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    )
    print(report["passed"], report["total"], metrics, audit)
    print([x["id"] for x in results if not x["passed"]])
    if not audit["ok"] or report["passed"] != report["total"]:
        raise SystemExit(1)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("run")
    args = p.parse_args()
    evaluate(args.run)
