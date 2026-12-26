"""Render the evaluator result as evaluation.md and evaluation.json."""
from __future__ import annotations

import json
from pathlib import Path

from ev_common import FAIL, PASS, REVIEW, SKIP, WARN, jsonable

AREAS = (("evidence", "Evidence"), ("reasoning", "Reasoning"), ("decision", "Decision"))
STATUS_ORDER = {FAIL: 0, REVIEW: 1, WARN: 2, PASS: 3, SKIP: 4, "info": 5}
AREA_OF = {"format": "decision", "trace": "evidence"}
HEADLINE = {
    "evidence": ("evidence.funded", "eligibility.scope", "eligibility.ad", "evidence.citations", "trace.omission_scan"),
    "reasoning": ("metrics.values", "comparisons.analyzed", "comparisons.proposed", "creative.references"),
    "decision": ("budget.sum", "caps.scope", "caps.ad_limit", "caps.shared", "decision.independent"),
}


def _clip(s: str, n: int) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _md(s: str) -> str:
    return str(s).replace("|", "\\|")


def area_line(checks: list[dict], area: str) -> tuple[str, str]:
    mine = [c for c in checks if (c["area"] if c["area"] in ("evidence", "reasoning", "decision") else AREA_OF.get(c["area"], "evidence")) == area]
    active = [c for c in mine if c["status"] != SKIP]
    if not active:
        return "skip", "no applicable checks"
    worst = min(active, key=lambda c: STATUS_ORDER.get(c["status"], 9))["status"]
    n_pass = sum(1 for c in active if c["status"] == PASS)
    bad = [c for c in active if c["status"] in (FAIL, REVIEW, WARN)]
    if bad:
        bad.sort(key=lambda c: STATUS_ORDER[c["status"]])
        text = "; ".join(f"{c['check']} {c['status']}: {_clip(c['reason'], 180)}" for c in bad[:3])
        if len(bad) > 3:
            text += f"; +{len(bad) - 3} more"
        text += f" ({n_pass}/{len(active)} checks pass)"
    else:
        heads = [c for h in HEADLINE[area] for c in active if c["check"] == h]
        text = "; ".join(_clip(c["reason"], 160) for c in heads[:3]) or "all checks pass"
        text += f" ({n_pass}/{len(active)} checks pass)"
    return worst, text


def render_md(rep: dict) -> str:
    s = rep["summary"]
    v = s["verdicts"]
    L = []
    L.append("# Evaluation report")
    L.append("")
    L.append(f"- Run id: `{rep['run_id']}`")
    L.append(f"- Output CSV: `{rep['csv']}`")
    L.append(f"- CSV sha256: `{rep['csv_sha256']}`")
    if rep.get("manifest"):
        L.append(f"- Manifest: `{rep['manifest']}` (csv_sha256 {'MISMATCH' if rep['manifest_hash_mismatch'] else 'matches'})")
    else:
        L.append("- Manifest: not provided (development mode)")
    L.append(f"- Requests: `{rep['requests']}` ({s['cases']} cases)")
    L.append(f"- Traces: `{rep['traces_dir']}` ({rep['trace_files']} files)" if rep.get("traces_dir") else "- Traces: not provided (trace checks and omission scan skipped)")
    L.append(f"- Dataset: `{rep['dataset']}`")
    L.append(f"- Evaluator: `{rep['evaluator_version']}` (independent: own SQL, cutoff, limit selection, cap and rate arithmetic; imports no agent module)")
    L.append(f"- Generated (UTC): {rep['generated_utc']}")
    L.append("")
    L.append("## Summary")
    L.append("")
    L.append("| Verdict | Cases |")
    L.append("| --- | ---: |")
    for k in ("pass", "pass_with_warnings", "needs_review", "fail"):
        L.append(f"| {k} | {v[k]} |")
    L.append(f"| **total** | **{s['cases']}** |")
    L.append("")
    if s["by_check"]:
        L.append("### Cases by check outcome")
        L.append("")
        L.append("| Check | fail | needs review | warn |")
        L.append("| --- | ---: | ---: | ---: |")
        for chk, d in sorted(s["by_check"].items(), key=lambda kv: (-kv[1][FAIL], -kv[1][REVIEW], -kv[1][WARN], kv[0])):
            L.append(f"| `{chk}` | {d[FAIL]} | {d[REVIEW]} | {d[WARN]} |")
        L.append("")
    L.append("Verdict rule: any failed check gives `fail`; otherwise any check needing review (unaccounted literal, unverifiable"
             " requirement, agent-flagged item) gives `needs_review`; otherwise any warning gives `pass_with_warnings`;"
             " otherwise `pass`. The independent allocation is advisory and can only warn.")
    L.append("")
    L.append("## File-level checks")
    L.append("")
    for c in rep["file_checks"]:
        L.append(f"- `{c['check']}` **{c['status']}**: {_md(_clip(c['reason'], 400))}")
    L.append("")
    L.append("## Cases")
    L.append("")
    for e in rep["cases"]:
        L.append(f"### {e['case_id']} — {e['verdict']}")
        L.append("")
        for key, label in AREAS:
            st, text = area_line(e["checks"], key)
            L.append(f"- **{label}** ({st}): {_md(text)}")
        bad = [c for c in e["checks"] if c["status"] in (FAIL, REVIEW, WARN)]
        if bad:
            L.append("- **Checks needing attention:**")
            bad.sort(key=lambda c: STATUS_ORDER[c["status"]])
            for c in bad:
                rec = ""
                if "recomputed" in c and c["recomputed"] not in (None, [], {}):
                    rec = " Recomputed: `" + _clip(json.dumps(c["recomputed"], ensure_ascii=False, separators=(",", ":")), 300).replace("`", "'") + "`"
                L.append(f"  - `{c['check']}` ({c['status']}): {_md(_clip(c['reason'], 600))}{_md(rec)}")
        L.append(f"- **Trace:** `{e['trace']}`" if e.get("trace") else "- **Trace:** not provided")
        L.append("")
    return "\n".join(L) + "\n"


def write_reports(rep: dict, out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    md = out_dir / "evaluation.md"
    js = out_dir / "evaluation.json"
    with open(md, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render_md(rep))
    with open(js, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(jsonable(rep), fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    return md, js
