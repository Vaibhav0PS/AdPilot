"""Per-attempt usage accounting for model calls.

Every provider attempt (including failures, retries and 202 polls) and every
local cache hit is recorded as one JSON line. Unknown token counts stay
``None``; they are never recorded as zero.
"""
from __future__ import annotations

import json
import threading
import time
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional


@dataclass
class CallRecord:
    task: str                         # extract.question | extract.ad_limits.reason | vision | write | pilot ...
    kind: str                         # generation | poll | cache_hit
    outcome: str                      # ok | retry | error | pending | truncated | schema_error | auth_error | payload_error
    model: str
    http_status: Optional[int] = None
    attempt: int = 1                  # 1 = first POST, 2-3 = transport retries, repair attempts are separate calls
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    cached_prompt_tokens: Optional[int] = None   # provider-side discount, if reported
    reasoning_tokens: Optional[int] = None       # part of completion_tokens, if reported
    provider: str = ""
    cache_write_tokens: Optional[int] = None
    requested_tier: Optional[str] = None
    served_tier: Optional[str] = None
    latency_ms: Optional[int] = None
    run_id: str = ""
    case_id: Optional[str] = None
    cache_key: Optional[str] = None
    note: str = ""
    ts: float = field(default_factory=time.time)


class UsageRecorder:
    """Thread-safe JSONL recorder with in-memory summary."""

    def __init__(self, path: Optional[Path] = None, run_id: str = "") -> None:
        self.path = Path(path) if path else None
        self.run_id = run_id
        self._lock = threading.Lock()
        self.records: list[CallRecord] = []
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, rec: CallRecord) -> None:
        if not rec.run_id:
            rec.run_id = self.run_id
        with self._lock:
            self.records.append(rec)
            if self.path:
                with open(self.path, "a", encoding="utf-8", newline="\n") as fh:
                    fh.write(json.dumps(asdict(rec), ensure_ascii=False) + "\n")

    # -- summaries ---------------------------------------------------------
    def summary(self) -> dict[str, Any]:
        with self._lock:
            recs = list(self.records)
        return summarize(recs)


def load_records(path: Path) -> list[CallRecord]:
    out = []
    if not path.exists():
        return out
    known = set(CallRecord.__dataclass_fields__)
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                d = json.loads(line)
                out.append(CallRecord(**{k: v for k, v in d.items() if k in known}))
    return out


def _bucket() -> dict[str, Any]:
    return {
        "provider_calls": 0,          # POST attempts that reached the provider (any HTTP status)
        "generations_ok": 0,
        "failed_attempts": 0,
        "retries": 0,
        "polls": 0,
        "cache_hits": 0,
        "planned": 0,                 # cost-planning mode: requests that would have been sent (never sent)
        "planned_duplicates": 0,
        "budget_refusals": 0,         # attempts the ledger refused (never sent)
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "cached_prompt_tokens": 0,
        "reasoning_tokens": 0,
        "attempts_with_unknown_usage": 0,
        "latencies_ms": [],
    }


def summarize(records: list[CallRecord]) -> dict[str, Any]:
    by_model: dict[str, dict] = defaultdict(_bucket)
    by_task: dict[str, dict] = defaultdict(_bucket)
    total = _bucket()
    for r in records:
        for b in (by_model[r.model], by_task[r.task], total):
            if r.kind == "cache_hit":
                b["cache_hits"] += 1
                continue
            if r.kind in ("planned", "planned_duplicate"):
                b["planned" if r.kind == "planned" else "planned_duplicates"] += 1
                continue
            if r.kind == "not_sent":
                b["not_sent"] = b.get("not_sent", 0) + 1     # reserved but failed before sending (credentials)
                continue
            if r.kind == "refused":
                b["budget_refusals"] += 1
                continue
            if r.kind == "poll":
                b["polls"] += 1
            else:
                # A completed asynchronous job has two generation records for one POST.
                if r.note != "result via poll":
                    b["provider_calls"] += 1
                    if r.attempt > 1:
                        b["retries"] += 1
                if r.http_status == 202:
                    continue
                if r.outcome == "ok":
                    b["generations_ok"] += 1
                else:
                    b["failed_attempts"] += 1
                if r.latency_ms is not None and r.outcome == "ok":
                    b["latencies_ms"].append(r.latency_ms)
            if r.prompt_tokens is None or r.completion_tokens is None:
                if r.kind == "generation" and r.http_status in (200, None):
                    b["attempts_with_unknown_usage"] += 1
            else:
                b["prompt_tokens"] += r.prompt_tokens or 0
                b["completion_tokens"] += r.completion_tokens or 0
            b["cached_prompt_tokens"] += r.cached_prompt_tokens or 0
            b["reasoning_tokens"] += r.reasoning_tokens or 0

    def finish(b: dict) -> dict:
        lat = sorted(b.pop("latencies_ms"))
        b["total_tokens"] = b["prompt_tokens"] + b["completion_tokens"]
        b["latency_p50_ms"] = lat[len(lat) // 2] if lat else None
        b["latency_p95_ms"] = lat[min(len(lat) - 1, int(round(0.95 * (len(lat) - 1))))] if lat else None
        return b

    return {
        "by_model": {k: finish(v) for k, v in by_model.items()},
        "by_task": {k: finish(v) for k, v in by_task.items()},
        "total": finish(total),
        "records": len(records),
    }
