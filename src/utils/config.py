"""Project paths and runtime settings.

The dataset is never copied into the repository.  All runtime code opens it
read-only from ``--data-dir`` (or the default learning-set path).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = Path(
    os.environ.get(
        "PRIVACY_DATA_DIR",
        str(Path.home() / "Загрузки" / "uchebnye-dannye-v2" / "uchebnye-dannye"),
    )
)
TODAY = date(2026, 12, 1)
DEFAULT_QUERY_ONLY = True


@dataclass(frozen=True)
class Paths:
    data_dir: Path
    logs_dir: Path
    benchmarks_dir: Path
    artifacts_dir: Path

    @classmethod
    def create(cls, data_dir: Path | str | None = None) -> "Paths":
        root = PROJECT_ROOT
        return cls(
            data_dir=Path(data_dir) if data_dir else DEFAULT_DATA_DIR,
            logs_dir=Path(os.environ.get("PRIVACY_LOGS_DIR", root / "logs")),
            benchmarks_dir=Path(os.environ.get("PRIVACY_BENCHMARKS_DIR", root / "benchmarks")),
            artifacts_dir=Path(os.environ.get("PRIVACY_ARTIFACTS_DIR", root / "artifacts")),
        )
