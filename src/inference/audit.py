"""Transcript comparison for opaque non-interference audits."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.inference.journal import _read_jsonl


@dataclass(frozen=True)
class TranscriptEntry:
    method: str
    url: str
    headers: tuple[tuple[str, str], ...]
    body: bytes


def transcript_from_journal(path: Path | str) -> list[TranscriptEntry]:
    entries: list[TranscriptEntry] = []
    for row in _read_jsonl(Path(path)):
        headers = tuple(sorted((str(k).lower(), str(v)) for k, v in (row.get("headers") or {}).items()))
        entries.append(
            TranscriptEntry(
                method=str(row.get("method", "")),
                url=str(row.get("url", "")),
                headers=headers,
                body=str(row.get("body", "")).encode("utf-8"),
            )
        )
    # Order is part of the opaque transcript.
    rows = _read_jsonl(Path(path))
    if rows:
        entries.sort(key=lambda _: 0)  # preserve file order explicitly
    return entries


def transcript_from_journals(paths: list[Path | str]) -> list[TranscriptEntry]:
    out: list[TranscriptEntry] = []
    for path in paths:
        out.extend(transcript_from_journal(path))
    return out


def compare_transcripts(
    baseline: list[TranscriptEntry],
    candidate: list[TranscriptEntry],
) -> list[str]:
    diffs: list[str] = []
    if len(baseline) != len(candidate):
        diffs.append(f"request count differs: {len(baseline)} != {len(candidate)}")
    for i, (a, b) in enumerate(zip(baseline, candidate)):
        if a.method != b.method:
            diffs.append(f"request {i}: method differs")
        if a.url != b.url:
            diffs.append(f"request {i}: url differs")
        if a.headers != b.headers:
            diffs.append(f"request {i}: headers differ")
        if a.body != b.body:
            diffs.append(f"request {i}: body bytes differ")
    return diffs
