"""Evaluation harness.

``examples.json`` is read only by this module and by tests.  Runtime application
code never imports this module and never reads the example answers.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from src.evaluation.result import Comparison, compare_answer


@dataclass
class EvalCase:
    id: str
    group: str
    question: str
    expected: Any
    has_personal_data: bool
    mode: str


@dataclass
class EvalCaseResult:
    id: str
    ok: bool
    comparison: Comparison
    latency_ms: float
    error: str | None = None


@dataclass
class EvalReport:
    total: int
    passed: int
    by_group: dict[str, dict[str, int]] = field(default_factory=dict)
    cases: list[EvalCaseResult] = field(default_factory=list)
    errors: int = 0

    @property
    def accuracy(self) -> float:
        return self.passed / self.total if self.total else 0.0

    def metrics_only(self) -> dict[str, Any]:
        """Development log output: metrics without raw questions or answers."""
        return {
            "total": self.total,
            "passed": self.passed,
            "accuracy": round(self.accuracy, 4),
            "by_group": self.by_group,
            "errors": self.errors,
        }


def load_examples(path: Path | str) -> list[EvalCase]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    cases: list[EvalCase] = []
    for item in data:
        mode = "orders_only" if item.get("как_проверять") == "совпадение списка заказов" else "exact"
        cases.append(
            EvalCase(
                id=str(item["id"]),
                group=str(item.get("группа", "")),
                question=str(item["вопрос"]),
                expected=item["ответ"],
                has_personal_data=bool(item.get("в_ответе_есть_персональные_данные", False)),
                mode=mode,
            )
        )
    return cases


def evaluate(
    cases: list[EvalCase],
    solver: Callable[[str], Any],
    *,
    extract_data: Callable[[Any], Any] | None = None,
) -> EvalReport:
    results: list[EvalCaseResult] = []
    by_group: dict[str, dict[str, int]] = {}
    for case in cases:
        started = time.perf_counter()
        err: str | None = None
        try:
            raw = solver(case.question)
            actual = extract_data(raw) if extract_data else raw
            comparison = compare_answer(case.expected, actual, mode=case.mode)
        except Exception as exc:  # refusals count in the denominator
            err = type(exc).__name__
            comparison = Comparison(False, case.mode, f"error: {err}")
        elapsed = (time.perf_counter() - started) * 1000.0
        results.append(EvalCaseResult(case.id, comparison.ok, comparison, elapsed, err))
        bucket = by_group.setdefault(case.group, {"total": 0, "passed": 0})
        bucket["total"] += 1
        bucket["passed"] += int(comparison.ok)
    passed = sum(1 for r in results if r.ok)
    return EvalReport(
        total=len(results),
        passed=passed,
        by_group=by_group,
        cases=results,
        errors=sum(1 for r in results if r.error),
    )
