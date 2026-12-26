"""Run the evaluator over one output CSV (with optional traces and manifest)."""
from __future__ import annotations

import csv
import io
import json
import time
import traceback
from pathlib import Path
from typing import Any, Optional

import ev_checks as C
from ev_common import (
    EVALUATOR_VERSION, FAIL, INFO, OUTPUT_HEADER, PASS, REVIEW, SKIP, WARN, result, sha256_bytes, sha256_file,
)
from ev_data import Dataset, build_case, case_texts, load_requests
from ev_scan import scan_case
from ev_trace import load_trace


class InputError(Exception):
    """Missing or unreadable inputs (nonzero exit)."""


def verdict_of(checks: list[dict]) -> str:
    sts = {c["status"] for c in checks}
    if FAIL in sts:
        return "fail"
    if REVIEW in sts:
        return "needs_review"
    if WARN in sts:
        return "pass_with_warnings"
    return "pass"


def _find_key(obj: Any, keys: tuple[str, ...]) -> Any:
    if isinstance(obj, dict):
        for k in keys:
            if k in obj and obj[k] not in (None, ""):
                return obj[k]
        for v in obj.values():
            r = _find_key(v, keys)
            if r not in (None, ""):
                return r
    return None


def read_csv_file(path: Path) -> tuple[list[dict], list[list[str]], list[dict], str]:
    """(file-level check results, records, header-mapped rows, sha256)."""
    data = path.read_bytes()
    sha = sha256_bytes(data)
    checks = []
    if data.startswith(b"\xef\xbb\xbf"):
        checks.append(result("file.encoding", "format", FAIL, "file starts with a UTF-8 BOM; the header must match exactly"))
        data_nobom = data[3:]
    else:
        data_nobom = data
    try:
        text = data_nobom.decode("utf-8")
        if not data.startswith(b"\xef\xbb\xbf"):
            checks.append(result("file.encoding", "format", PASS, "valid UTF-8 without BOM"))
    except UnicodeDecodeError as exc:
        checks.append(result("file.encoding", "format", FAIL, f"not valid UTF-8 ({exc})"))
        text = data_nobom.decode("utf-8", errors="replace")
    n_cr = data.count(b"\r")
    if n_cr:
        checks.append(result("file.line_endings", "format", FAIL, f"{n_cr} carriage return(s) found; LF line endings required"))
    else:
        checks.append(result("file.line_endings", "format", PASS, "LF line endings only"))
    if data and not data.endswith(b"\n"):
        checks.append(result("file.final_newline", "format", WARN, "file does not end with a newline"))
    records = list(csv.reader(io.StringIO(text, newline="")))
    if not records:
        checks.append(result("file.header", "format", FAIL, "empty CSV"))
        return checks, [], [], sha
    header = records[0]
    if header != OUTPUT_HEADER:
        checks.append(result("file.header", "format", FAIL, f"header {header} != {OUTPUT_HEADER}"))
    else:
        checks.append(result("file.header", "format", PASS, "exact eight-column header"))
    rows = []
    bad_width = []
    for i, rec in enumerate(records[1:], start=2):
        if len(rec) != len(OUTPUT_HEADER):
            bad_width.append(f"record {i} has {len(rec)} fields")
        rows.append({h: (rec[j] if j < len(rec) else None) for j, h in enumerate(OUTPUT_HEADER)} | {"_record": i, "_width": len(rec)})
    checks.append(result("file.record_width", "format", FAIL if bad_width else PASS,
                         "; ".join(bad_width[:10]) if bad_width else f"{len(rows)} records with eight fields"))
    return checks, records, rows, sha


def evaluate(dataset_dir: Path, csv_path: Path, requests_path: Path, traces_dir: Optional[Path] = None,
             manifest_path: Optional[Path] = None, run_id: str = "dev", require_traces: bool = False,
             trace_display_root: Optional[Path] = None, trace_display_prefix: Optional[str] = None) -> dict:
    if not csv_path.exists():
        raise InputError(f"output CSV not found: {csv_path}")
    if not requests_path.exists():
        raise InputError(f"requests CSV not found: {requests_path}")
    if traces_dir is not None and not traces_dir.is_dir():
        raise InputError(f"traces directory not found: {traces_dir}")
    ds = Dataset(dataset_dir)
    requests = load_requests(requests_path)
    file_checks, records, rows, sha = read_csv_file(csv_path)
    manifest = None
    hash_mismatch = False
    if manifest_path is not None:
        if not manifest_path.exists():
            raise InputError(f"manifest not found: {manifest_path}")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        except ValueError as exc:
            raise InputError(f"manifest is not valid JSON: {exc}")
        msha = _find_key(manifest, ("csv_sha256", "output_csv_sha256", "output_sha256"))
        if msha is None:
            file_checks.append(result("file.manifest_hash", "format", FAIL, "manifest has no csv_sha256"))
            hash_mismatch = True
        elif str(msha).lower() != sha:
            file_checks.append(result("file.manifest_hash", "format", FAIL, f"manifest csv_sha256 {msha} != file {sha}"))
            hash_mismatch = True
        else:
            file_checks.append(result("file.manifest_hash", "format", PASS, "manifest csv_sha256 matches the CSV"))
        mcount = _find_key(manifest, ("case_count", "cases", "n_cases"))
        if isinstance(mcount, int) and mcount != len(rows):
            file_checks.append(result("file.manifest_count", "format", FAIL, f"manifest case_count {mcount} != {len(rows)} records"))
    # coverage
    seen: dict[str, dict] = {}
    dups, extras = [], []
    for r in rows:
        cid = (r.get("case_id") or "").strip()
        if cid in seen:
            dups.append(cid)
            continue
        seen[cid] = r
        if cid not in requests:
            extras.append(cid)
    missing = [c for c in requests if c not in seen]
    cov = []
    if dups:
        cov.append(f"duplicate case_id(s): {', '.join(dups[:10])}")
    if missing:
        cov.append(f"{len(missing)} requested case_id(s) missing: {', '.join(missing[:10])}")
    if extras:
        cov.append(f"{len(extras)} unrequested case_id(s): {', '.join(extras[:10])}")
    file_checks.append(result("file.case_coverage", "format", FAIL if cov else PASS,
                              "; ".join(cov) if cov else f"exactly one record for each of the {len(requests)} requested case_ids"))
    trace_files = sorted(p.name for p in traces_dir.glob("*.json")) if traces_dir else []
    if traces_dir is not None:
        extra_traces = [n for n in trace_files if n[:-5] not in requests]
        if extra_traces:
            file_checks.append(result("file.extra_traces", "trace", WARN, f"{len(extra_traces)} trace file(s) for unrequested cases: {', '.join(extra_traces[:5])}"))
    cases_out = []
    started = time.time()
    for cid, req in requests.items():
        row = seen.get(cid)
        tpath = (traces_dir / f"{cid}.json") if traces_dir else None
        display = None
        if tpath is not None and trace_display_prefix is not None:
            display = trace_display_prefix.rstrip("/") + "/" + tpath.name if trace_display_prefix else tpath.name
        elif tpath is not None:
            try:
                display = tpath.resolve().relative_to((trace_display_root or Path.cwd()).resolve()).as_posix()
            except ValueError:
                display = f"{traces_dir.name}/{tpath.name}"
        entry = {"case_id": cid, "trace": display, "checks": []}
        if row is None:
            entry["checks"].append(result("format.row_present", "format", FAIL, "no output record for this requested case_id"))
            entry["verdict"] = verdict_of(entry["checks"])
            cases_out.append(entry)
            continue
        try:
            entry.update(evaluate_case(ds, req, row, tpath, require_traces or traces_dir is not None, cid in dups))
        except Exception as exc:  # keep one bad case from hiding the rest; reported as needs_review
            entry["checks"].append(result("evaluator.error", "format", REVIEW,
                                          f"evaluator error {type(exc).__name__}: {exc}",
                                          recomputed=traceback.format_exc(limit=3)))
        entry["verdict"] = verdict_of(entry["checks"])
        cases_out.append(entry)
    root = (trace_display_root or Path.cwd()).resolve()

    def disp(p: Optional[Path]) -> Optional[str]:
        if p is None:
            return None
        try:
            return Path(p).resolve().relative_to(root).as_posix()
        except ValueError:
            return Path(p).name if Path(p).is_absolute() else Path(p).as_posix()

    counts = {v: 0 for v in ("pass", "pass_with_warnings", "needs_review", "fail")}
    by_check: dict[str, dict[str, int]] = {}
    for e in cases_out:
        counts[e["verdict"]] += 1
        for c in e["checks"]:
            if c["status"] in (FAIL, WARN, REVIEW):
                by_check.setdefault(c["check"], {FAIL: 0, REVIEW: 0, WARN: 0})[c["status"]] += 1
    return {
        "evaluator_version": EVALUATOR_VERSION,
        "run_id": run_id,
        "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "elapsed_s": round(time.time() - started, 2),
        "csv": disp(csv_path),
        "csv_sha256": sha,
        "requests": disp(requests_path),
        "dataset": disp(Path(dataset_dir)),
        "traces_dir": disp(traces_dir),
        "trace_files": len(trace_files),
        "manifest": disp(manifest_path),
        "manifest_hash_mismatch": hash_mismatch,
        "file_checks": file_checks,
        "summary": {"cases": len(cases_out), "verdicts": counts, "by_check": by_check,
                    "file_failures": sum(1 for c in file_checks if c["status"] == FAIL)},
        "cases": cases_out,
    }


def evaluate_case(ds: Dataset, req: dict, row: dict, trace_path: Optional[Path], traces_expected: bool,
                  duplicate: bool) -> dict:
    case = build_case(ds, req)
    cells = {h: (row.get(h) if row.get(h) is not None else "") for h in OUTPUT_HEADER}
    checks: list[dict] = []
    if row.get("_width") != len(OUTPUT_HEADER):
        checks.append(result("format.fields", "format", FAIL, f"record has {row.get('_width')} fields, expected 8"))
    if duplicate:
        checks.append(result("format.duplicate_row", "format", FAIL, "case_id appears more than once; the first record was evaluated"))
    fchecks, parsed = C.parse_cells(cells)
    checks += fchecks
    parsed = {k: (v if isinstance(v, list) else []) for k, v in parsed.items()}
    if not case.scopes:
        checks.append(result("evidence.case_scopes", "evidence", FAIL, f"no case_scopes rows for {case.case_id}"))
    if case.brief is None:
        checks.append(result("evidence.brief", "evidence", FAIL, f"no campaign brief for {case.campaign_id}"))
    checks += C.check_budget(case, cells, parsed)
    checks += C.check_eligibility(ds, case, parsed)
    checks += C.check_caps(ds, case, parsed)
    checks += C.check_funded_evidence(case, parsed)
    checks += C.check_citations(ds, case, parsed, cells)
    trace = None
    if trace_path is not None:
        trace, err = load_trace(trace_path)
        if trace is None:
            checks.append(result("trace.present", "trace", FAIL, f"trace {trace_path.name}: {err}"))
    elif traces_expected:
        checks.append(result("trace.present", "trace", FAIL, "no trace provided"))
    checks += C.check_creative_requirements(ds, case, parsed, trace)
    checks += C.check_metrics(ds, case, parsed)
    checks += C.check_comparisons(ds, case, parsed, cells, trace)
    checks += C.check_creative(ds, case, parsed)
    checks += C.check_independent(case, parsed)
    scan = None
    if trace is not None:
        checks.append(result("trace.present", "trace", PASS, f"trace {trace_path.name} loaded"))
        checks += C.check_trace(ds, case, cells, parsed, trace, str(trace_path))
        scan = scan_case(ds, case, trace, cells, parsed, case_texts(ds, case))
        checks += C.check_quotes(scan)
        checks += C.check_scan(scan)
    else:
        checks.append(result("trace.omission_scan", "evidence", SKIP, "no trace: omission scan not run"))
    return {"checks": checks,
            "scan": ({"occurrences": len(scan["occurrences"]), "unaccounted": scan["unaccounted"],
                      "quote_issues": scan["quote_issues"]} if scan else None),
            "facts": _facts(case, cells, parsed)}


def _facts(case, cells: dict, parsed: dict) -> dict:
    """Short reconstructed context used in the Evidence/Reasoning/Decision lines."""
    from ev_common import usd as _usd, fmt_frac
    pairs = []
    for p in case.pairs.values():
        pairs.append({"ad": p.ad_id, "scope": p.scope_id, "fundable": p.fundable, "blockers": p.blockers,
                      "outcome": f"{p.outcome_status}:{p.count}", "secondary": f"{p.sec_status}:{p.sec_num}/{p.sec_den}",
                      "limit": p.limit["limit_id"] if p.limit else None})
    return {"as_of": case.as_of, "budget": _usd(case.budget_cents), "objective": case.objective,
            "secondary": f"{case.sec_metric} {case.sec_op} {fmt_frac(case.sec_limit)}%", "pairs": pairs,
            "shared_caps": [{"members": c.members, "active": _usd(c.active.amount_cents) if c.active else None} for c in case.terms.shared_caps]}
