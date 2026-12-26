"""Reading the agent's observable trace (format: code/CONTRACTS.md "Trace format").

The evaluator only reads traces; it never trusts them. Helpers here locate
steps, rules, quotes and source texts so the checks can verify each claim
against the raw dataset.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Optional

from ev_common import OUTPUT_HEADER, compact_dumps, sha256_bytes


def load_trace(path: Path) -> tuple[Optional[dict], str]:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return None, "missing"
    except (OSError, ValueError) as exc:
        return None, f"unreadable trace ({type(exc).__name__})"
    if not isinstance(data, dict):
        return None, "trace is not a JSON object"
    return data, ""


def steps(trace: Optional[dict], name: str) -> list[dict]:
    if not trace:
        return []
    return [s for s in trace.get("steps") or [] if isinstance(s, dict) and s.get("step") == name]


def step(trace: Optional[dict], name: str) -> Optional[dict]:
    found = steps(trace, name)
    return found[-1] if found else None


def selected_ids(trace: Optional[dict]) -> dict[str, list[str]]:
    g = step(trace, "gather") or {}
    sel = g.get("selected") or {}
    out: dict[str, list[str]] = {}
    if isinstance(sel, dict):
        for k, v in sel.items():
            if isinstance(v, list):
                out[k] = [str(x) for x in v if isinstance(x, (str, int))]
    return out


def exclusions(trace: Optional[dict]) -> list[dict]:
    g = step(trace, "gather") or {}
    return [e for e in g.get("excluded") or [] if isinstance(e, dict)]


def text_items(trace: Optional[dict]) -> list[dict]:
    e = step(trace, "extract") or {}
    return [t for t in e.get("texts") or [] if isinstance(t, dict)]


def iter_rules(trace: Optional[dict]) -> Iterable[tuple[dict, dict]]:
    """(rule, owning text item) for every rule recorded in the extract step."""
    e = step(trace, "extract") or {}
    for t in text_items(trace):
        for r in t.get("rules") or []:
            if isinstance(r, dict):
                yield r, t
    for r in e.get("rules") or []:
        if isinstance(r, dict):
            yield r, {}


def rule_source(rule: dict, item: dict) -> tuple[str, str]:
    return str(rule.get("source_id") or item.get("source_id") or ""), str(rule.get("field") or item.get("field") or "")


def iter_quotes(obj: Any) -> Iterable[dict]:
    """Quote-like dicts ({text,start,end}) nested in a rule (quotes, legs, values excluded)."""
    if isinstance(obj, dict):
        for q in obj.get("quotes") or []:
            if isinstance(q, dict) and isinstance(q.get("text"), str):
                yield q
        q = obj.get("quote")
        if isinstance(q, dict) and isinstance(q.get("text"), str):
            yield q
        elif isinstance(q, str):
            yield {"text": q}
        for leg in obj.get("legs") or []:
            yield from iter_quotes(leg)


def ignored_entries(item: dict) -> list[dict]:
    out = []
    for key in ("ignored", "exclusions", "excluded", "not_rules"):
        for x in item.get(key) or []:
            if isinstance(x, dict):
                out.append(x)
            elif isinstance(x, str):
                out.append({"text": x})
    return out


def trace_row(trace: Optional[dict]) -> tuple[Optional[dict], Optional[str]]:
    s = step(trace, "row") or {}
    row = s.get("row")
    return (row if isinstance(row, dict) else None), s.get("row_sha256")


def row_hash_candidates(row: dict) -> list[str]:
    """Hashes of plausible compact encodings of the CSV row dict."""
    ordered = {k: row.get(k, "") for k in OUTPUT_HEADER}
    encs = {
        compact_dumps(row),
        compact_dumps(row, sort_keys=True),
        compact_dumps(ordered),
        compact_dumps(row, ensure_ascii=True),
        compact_dumps(row, ensure_ascii=True, sort_keys=True),
        compact_dumps([ordered[k] for k in OUTPUT_HEADER]),
    }
    return sorted(sha256_bytes(e.encode("utf-8")) for e in encs)


def source_texts(ds, case, source_id: str, field: str) -> list[str]:
    """Raw text(s) a trace source id + field refers to ([] when unknown)."""
    sid = (source_id or "").strip()
    fld = (field or "").strip()
    if fld == "question" or sid == case.case_id:
        return [case.question] if sid in (case.case_id, "") else []
    if fld.endswith("reason") or sid.startswith("ad-limit_"):
        r = ds.limits.get(sid)
        return [r["reason"]] if r and r["reason"] else []
    if "measurement_definition" in fld or sid.startswith("outcome-report_"):
        r = ds.outcomes.get(sid)
        return [r["measurement_definition"]] if r and r["measurement_definition"] else []
    if fld.startswith("ab_tests.") or sid.startswith("ab-test_"):
        parts = sid.split("/")
        rows = ds.ab_by_comparison.get(parts[0], [])
        if len(parts) > 1:
            rows = [r for r in rows if r["arm_id"] == parts[1]]
        if len(parts) > 2:
            rows = [r for r in rows if r["delivery_id"] == parts[2]]
        col = fld.split(".", 1)[1] if "." in fld else ""
        cols = [col] if col in ("assignment_method", "changed_element", "held_fixed") else ["assignment_method", "changed_element", "held_fixed"]
        out = []
        for r in rows:
            for c in cols:
                if r[c] and r[c] not in out:
                    out.append(r[c])
        return out
    return []
