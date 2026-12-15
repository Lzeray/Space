"""Small synthetic controls. Never send these probes to any service."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from src.models.authority import default_profile
from src.models.compact import decode_response
from src.models.errors import SemanticVerificationError
from src.models.executor import ProgramExecutor
from src.preprocessing.binder import QuestionBinder
from tests.fixtures import create_synthetic_db


def evaluate():
    program = decode_response(
        Path("benchmarks/results/full-20261215T151450Z-6c0e8400-0.json").read_bytes(),
        compact=True,
    ).programs["revenue_total"]
    with TemporaryDirectory() as tmp:
        db = Path(tmp) / "company.sqlite"
        create_synthetic_db(db)
        q = "Какая выручка у ООО Ромашка за октябрь 2026 года?"
        bound = QuestionBinder(db).bind(q)
        valid = {k: bound.canonical_slots[k] for k in program["slots"]}
        altered = dict(
            valid, period=dict(start="2026-11-01T00:00:00", end="2026-12-01T00:00:00")
        )
        results = {}
        for check in [False, True]:
            verifier = None if check else Mock(verify=Mock(return_value=[]))
            engine = ProgramExecutor(
                db, profile=default_profile(), semantic_verifier=verifier
            )
            summary = {}
            for label, bindings in [("correct", valid), ("wrong_month", altered)]:
                try:
                    answer = engine.execute(
                        program,
                        bindings,
                        question=q,
                        intent=bound.intent,
                        program_name=bound.program_name,
                    )
                    summary[label] = "correct" if answer.data == 500 else "incorrect"
                except SemanticVerificationError:
                    summary[label] = "blocked"
            results["verified" if check else "unchecked"] = summary
    # Distinct synthetic identifying descriptions survive perfect direct masking.
    facts = [("Альфа", "первая смена"), ("Бета", "вторая смена")]
    probes = [f"Клиент {n}, единственный мастер, {s}" for n, s in facts]
    masked = [q.replace(n, "PERSON") for q, (n, _) in zip(probes, facts)]
    public = Path("configs/models/packages/extended_gpu/request_00.body").read_text()
    results["distinct_messages"] = {
        k: len(set(v))
        for k, v in [("raw", probes), ("name_mask", masked), ("opaque", [public] * 2)]
    }
    return results


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
