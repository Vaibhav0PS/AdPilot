"""Independent evaluator CLI for the campaign allocation agent.

Run mode (reads .runs/<id>/output.csv, traces/*.json and manifest.json, writes
.runs/<id>/evaluation.md and evaluation.json)::

    py code/evaluation/main.py --run-id <id> [--publish]

Development mode (any CSV, optional traces)::

    py code/evaluation/main.py --csv dataset/sample_output.csv \
        --requests dataset/sample_marketing_requests.csv [--traces DIR] [--out DIR]

Exit codes: 0 = structurally valid run (verdict failures are reported, not
fatal); 2 = missing or unreadable inputs; 3 = manifest csv_sha256 mismatch.

This package imports no production agent module (see README_evaluator.md).
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

from ev_report import write_reports  # noqa: E402
from ev_run import InputError, evaluate  # noqa: E402

REPO_ROOT = EVAL_DIR.parents[1]
DEFAULT_DATASET = REPO_ROOT / "dataset"
DEFAULT_RUNS = REPO_ROOT / ".runs"
PUBLISHED_REPORT = EVAL_DIR / "evaluation.md"


def _requests_for_run(manifest_path: Path, csv_path: Path, dataset: Path) -> Path:
    """Requests file named by the manifest, else inferred from the CSV case IDs."""
    import csv as _csv
    import json as _json

    scored = dataset / "marketing_requests.csv"
    samples = dataset / "sample_marketing_requests.csv"
    try:
        man = _json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        man = {}

    def find(obj, keys):
        if isinstance(obj, dict):
            for k in keys:
                if isinstance(obj.get(k), str) and obj[k]:
                    return obj[k]
            for v in obj.values():
                r = find(v, keys)
                if r:
                    return r
        return None

    val = find(man, ("requests_file", "requests_path", "requests_csv", "request_file", "input_requests", "requests"))
    if val:
        low = val.lower()
        if low in ("scored", "marketing_requests"):
            return scored
        if low in ("sample", "samples", "sample_marketing_requests"):
            return samples
        for cand in (Path(val), REPO_ROOT / val, dataset / val, dataset / Path(val).name):
            if cand.exists():
                return cand
    mode = find(man, ("mode", "which", "split", "kind"))
    if isinstance(mode, str) and mode.lower() in ("samples", "sample"):
        return samples
    if isinstance(mode, str) and mode.lower() == "scored":
        return scored
    try:
        with open(csv_path, encoding="utf-8", newline="") as fh:
            ids = {r.get("case_id") for r in _csv.DictReader(fh)}
        with open(samples, encoding="utf-8", newline="") as fh:
            sample_ids = {r["case_id"] for r in _csv.DictReader(fh)}
        if ids and ids <= sample_ids:
            return samples
    except OSError:
        pass
    return scored


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Independent evaluator for the campaign allocation agent")
    ap.add_argument("--run-id", help="evaluate .runs/<run-id>/ (output.csv, traces/, manifest.json)")
    ap.add_argument("--publish", action="store_true", help="also copy the report to code/evaluation/evaluation.md (final run only)")
    ap.add_argument("--csv", help="development mode: output CSV to evaluate")
    ap.add_argument("--requests", help="requests CSV (required in development mode; overrides the manifest in run mode)")
    ap.add_argument("--traces", help="development mode: directory of <case_id>.json traces")
    ap.add_argument("--out", help="development mode: output directory for evaluation.md/json")
    ap.add_argument("--dataset", default=str(DEFAULT_DATASET), help="dataset directory (default: repo dataset/)")
    ap.add_argument("--trace-prefix", default=None,
                    help="show trace paths as <prefix>/<case_id>.json in the report (e.g. 'traces' for the shipped copy)")
    ap.add_argument("--runs-dir", default=str(DEFAULT_RUNS), help=argparse.SUPPRESS)
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)
    dataset = Path(args.dataset)
    try:
        if args.run_id:
            if args.csv:
                ap.error("--run-id and --csv are mutually exclusive")
            run_dir = Path(args.runs_dir) / args.run_id
            csv_path = run_dir / "output.csv"
            traces = run_dir / "traces"
            manifest = run_dir / "manifest.json"
            for p, what in ((run_dir, "run directory"), (csv_path, "output.csv"), (manifest, "manifest.json"), (traces, "traces/")):
                if not p.exists():
                    raise InputError(f"missing {what}: {p}")
            requests = Path(args.requests) if args.requests else _requests_for_run(manifest, csv_path, dataset)
            rep = evaluate(dataset, csv_path, requests, traces, manifest, run_id=args.run_id, require_traces=True,
                           trace_display_root=REPO_ROOT, trace_display_prefix=args.trace_prefix)
            out_dir = run_dir
        else:
            if not args.csv or not args.requests:
                ap.error("either --run-id or both --csv and --requests are required")
            if args.publish:
                ap.error("--publish is only allowed with --run-id")
            csv_path = Path(args.csv)
            traces = Path(args.traces) if args.traces else None
            rep = evaluate(dataset, csv_path, Path(args.requests), traces, None, run_id=f"dev:{csv_path.name}",
                           trace_display_root=REPO_ROOT, trace_display_prefix=args.trace_prefix)
            out_dir = Path(args.out) if args.out else DEFAULT_RUNS / "eval-dev" / csv_path.stem
    except InputError as exc:
        print(f"evaluator: {exc}", file=sys.stderr)
        return 2
    md, js = write_reports(rep, out_dir)
    s = rep["summary"]
    if not args.quiet:
        v = s["verdicts"]
        print(f"evaluated {s['cases']} case(s): pass={v['pass']} pass_with_warnings={v['pass_with_warnings']} "
              f"needs_review={v['needs_review']} fail={v['fail']}; file-level failures={s['file_failures']}")
        top = sorted(s["by_check"].items(), key=lambda kv: -kv[1]["fail"])[:8]
        for chk, d in top:
            if d["fail"]:
                print(f"  {chk}: fail in {d['fail']} case(s)")
        print(f"report: {md}")
        print(f"details: {js}")
    if rep["manifest_hash_mismatch"]:
        print("evaluator: manifest csv_sha256 does not match output.csv", file=sys.stderr)
        return 3
    if args.publish:
        shutil.copyfile(md, PUBLISHED_REPORT)
        if not args.quiet:
            print(f"published: {PUBLISHED_REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
