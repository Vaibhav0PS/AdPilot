"""Campaign allocation agent: public API and command-line entry point.

API
    plan_case(request, tools) -> (row: dict, trace: dict)
    run_batch(requests, tools, concurrency=...) -> list[row]

CLI (run from the repository root)
    py code/main.py --pilot
    py code/main.py --samples [--run-id ID] [--offline]
    py code/main.py --scored --run-id rehearsal
    py code/main.py --scored --run-id final --fresh-cache --publish
    py code/main.py --usage-report --run-id final

Every run writes .runs/<run-id>/{manifest.json, output.csv, usage.jsonl, traces/}.
--publish validates the CSV and atomically copies that same file to the
repository root (output.csv) and the traces to code/traces/.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

CODE_DIR = Path(__file__).resolve().parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

import config  # noqa: E402
import experiments  # noqa: E402
import media  # noqa: E402
import metrics  # noqa: E402
import solver  # noqa: E402
import terms  # noqa: E402
import writer  # noqa: E402
from cache import JsonCache  # noqa: E402
from models import Request, compact_json, to_jsonable  # noqa: E402
from repository import Repository  # noqa: E402
from usage import UsageRecorder, load_records, summarize  # noqa: E402

TRACE_VERSION = "1"


@dataclass
class Tools:
    repo: Repository
    client: Any                      # None (offline), ModelRouter of live clients, or ModelRouter of PlanningClients
    cache: Optional[JsonCache]
    recorder: UsageRecorder
    run_id: str
    run_dir: Path
    versions: dict = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)
    mode: str = "offline"            # offline | plan | live
    budget: Any = None


def versions(text_provider: str = "", vision_provider: str = "") -> dict:
    routes = {}
    for role, p in (("text", text_provider), ("vision", vision_provider)):
        if p:
            spec = config.PROVIDERS[p]
            routes[role] = {"provider": p, "model": spec["model"], "settings": spec["settings"]}
    return {"code": config.CODE_VERSION, "routes": routes, "prompts": dict(config.PROMPT_VERSIONS),
            "schemas": dict(config.SCHEMA_VERSIONS), "local_terms": __import__("local_terms").LOCAL_VERSION,
            "validator": __import__("rules").VALIDATOR_VERSION, "max_tokens": dict(config.MAX_TOKENS),
            "max_tokens_by_provider": config.MAX_TOKENS_BY_PROVIDER}


def _preflight_credentials(router: Any) -> None:
    """Load Bedrock credentials once before any reservation, so an expired sign-in stops the run cleanly."""
    from nemotron import CredentialError

    seen = set()
    for client in (getattr(router, "text", None), getattr(router, "vision", None)):
        if client is None or id(client) in seen or not hasattr(client, "profile"):
            continue
        seen.add(id(client))
        transport = client._transport()
        if hasattr(transport, "frozen_credentials"):
            try:
                transport.frozen_credentials()
            except CredentialError as exc:
                raise SystemExit(f"live dispatch refused before any request: {exc}") from None


def make_tools(run_id: str, *, mode: str = "offline", text_provider: str = config.DEFAULT_TEXT_PROVIDER,
               vision_provider: str = config.DEFAULT_VISION_PROVIDER, budget_usd: float = 0.0, max_calls: int = 0,
               fresh_cache: bool = False, cache_namespace: str = "dev", rpm: Optional[int] = None, resume: bool = False,
               shadow_namespace: Optional[str] = None, nova_tier: str = "standard", replay_provider: str = "nvidia",
               vision_thinking: str = "off", text_fallback_namespace: Optional[str] = None) -> Tools:
    """Offline by default. ``mode='live'`` needs a positive budget and call cap; ``mode='plan'`` never sends anything."""
    from budget import BudgetError, BudgetLedger, NoPaidCalls, price_for
    from cache import ReadOnlyCache
    from providers import build_live_router, build_planning_router, build_replay_router, check_routes

    if mode == "replay":
        text_provider = vision_provider = replay_provider
    if nova_tier != "standard" and (mode not in ("live", "plan", "replay") or "nova" not in (text_provider, vision_provider)):
        raise SystemExit("--nova-tier flex requires a Nova route")
    if mode == "live" and not (budget_usd and budget_usd > 0 and max_calls and max_calls > 0):
        raise SystemExit("--live needs a positive --budget-usd and --max-calls; no paid call was made")
    if mode == "replay" and fresh_cache:
        raise SystemExit("--replay reads an existing namespace; it cannot use --fresh-cache")
    if mode == "replay" and not (config.RUNS_DIR / "cache" / cache_namespace).is_dir():
        raise SystemExit(f"--replay: cache namespace {cache_namespace!r} does not exist")
    run_dir = config.RUNS_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    recorder = UsageRecorder(run_dir / "usage.jsonl", run_id=run_id)
    cache_dir = (run_dir / "cache") if fresh_cache else (config.RUNS_DIR / "cache" / cache_namespace)
    if mode == "plan":
        # A plan reads nothing from, and writes nothing to, a shared namespace: every plan is a cold-cache count.
        cache_dir = run_dir / "plan_cache"
        fresh_cache = False
    if fresh_cache and not resume and cache_dir.exists() and any(cache_dir.iterdir()):
        raise SystemExit(f"--fresh-cache requested but {cache_dir} is not empty; use a new run id (or --resume this run)")
    client: Any = None
    budget: Any = NoPaidCalls(nova_tier)
    if mode == "live":
        if not (budget_usd and budget_usd > 0 and max_calls and max_calls > 0):
            raise SystemExit("--live needs a positive --budget-usd and --max-calls; no paid call was made")
        try:
            budget = BudgetLedger(run_dir / "budget_ledger.jsonl", budget_usd, max_calls, nova_tier=nova_tier)
        except BudgetError as exc:
            raise SystemExit(f"live dispatch refused: {exc}") from exc
        if resume:
            lifted = budget.resume()
            if lifted:
                print(f"resume: lifted the '{lifted}' stop; spending limits are unchanged", file=sys.stderr)
            for r in budget.open_reservations():
                # Left open by a process that stopped mid-call: the provider may have billed it, so it is charged
                # at its full bound and flagged as unknown usage.
                budget.settle(r, http_status=None, usage=None, note="orphaned by an earlier process; charged at its bound")
        if budget.stopped_reason:
            raise SystemExit(f"live dispatch refused: run is stopped ({budget.stopped_reason})")
        client = build_live_router(text_provider, vision_provider, recorder=recorder, budget=budget, run_id=run_id, rpm=rpm,
                                   vision_thinking=vision_thinking)
    elif mode == "plan":
        check_routes(text_provider, vision_provider)
        shadow = JsonCache(config.RUNS_DIR / "cache" / shadow_namespace) if shadow_namespace else None
        client = build_planning_router(text_provider, vision_provider, recorder, shadow_cache=shadow, nova_tier=nova_tier)
    elif mode == "replay":
        client = build_replay_router(recorder, run_id, replay_provider, nova_tier)
    elif mode != "offline":
        raise SystemExit(f"unknown mode {mode}")
    v = versions(text_provider, vision_provider) if mode in ("plan", "live") else versions()
    v["mode"] = mode
    if mode in ("live", "plan"):
        v["nova_tier"] = nova_tier
        v["rates"] = {}
        for route in v["routes"].values():
            tier = nova_tier if route["provider"] == "nova" else "standard"
            route["tier"] = tier
            if route["provider"] != "nvidia":
                route["source_region"] = config.AWS_REGION
            v["rates"][route["model"]] = dict(price_for(route["model"], tier))
        if resume:
            recorder.records = load_records(run_dir / "usage.jsonl")
    if mode == "replay":
        v["routes"] = client.describe()
        v["replay_provider"] = replay_provider
        if replay_provider == "nova":
            v["nova_tier"] = nova_tier
    cache = ReadOnlyCache(cache_dir) if mode == "replay" else JsonCache(cache_dir)
    if text_fallback_namespace:
        from cache import LayeredCache
        # Genuine earlier responses are read (never written) by key; new results go to this run's namespace.
        # Comma-separated namespaces are consulted left to right.
        names = [n for n in text_fallback_namespace.split(",") if n]
        fb: Any = ReadOnlyCache(config.RUNS_DIR / "cache" / names[-1])
        for n in reversed(names[:-1]):
            fb = LayeredCache(config.RUNS_DIR / "cache" / n, fb)
            fb.put = lambda key, value, _fb=fb: None        # read only
        cache = LayeredCache(cache_dir, fb)
        v["fallback_cache"] = names
    return Tools(repo=Repository(), client=client, cache=cache, recorder=recorder, run_id=run_id,
                 run_dir=run_dir, versions=v, mode=mode, budget=budget)


# ---------------------------------------------------------------------------
# One case
# ---------------------------------------------------------------------------


def _selected(ev) -> dict:
    return {
        "scopes": [s.scope_id for s in ev.scopes],
        "deliveries": [d.delivery_id for d in ev.deliveries],
        "ads": sorted(ev.ads),
        "outcome_reports": [r.report_id for reps in ev.outcomes.values() for r in reps],
        "secondary_reports": [r.report_id for reps in ev.secondaries.values() for r in reps],
        "ad_limits": [l.limit_id for rows in ev.limits.values() for l in rows],
        "comparisons": sorted(ev.ab_rows),
        "segments": [s.segment_report_id for segs in ev.segments.values() for s in segs],
        "named_deliveries": ev.named_delivery_ids,
        "named_ads": ev.named_ad_ids,
        "extra_deliveries": ev.extra_delivery_ids,
    }


def row_sha256(row: dict) -> str:
    return hashlib.sha256(compact_json(row).encode("utf-8")).hexdigest()


class StepLog(list):
    """Trace steps that are also reported as they happen, so a UI can follow a run."""

    def __init__(self, on_step: Any = None) -> None:
        super().__init__()
        self.on_step = on_step

    def append(self, step: dict) -> None:
        super().append(step)
        if self.on_step:
            self.on_step(step)


def plan_case(request: Request, tools: Tools, on_step: Any = None) -> tuple[dict, dict]:
    """Run the evidence workflow for one request and return (row, trace)."""
    t0 = time.time()
    steps: list[dict] = StepLog(on_step)
    flags: list[str] = []
    ev = tools.repo.gather(request)
    steps.append({"step": "gather", "brief": ev.brief.path, "selected": _selected(ev),
                  "excluded": [to_jsonable(x) for x in ev.exclusions]})

    texts, skipped_texts = tools.repo.decision_texts(ev)
    case_rules, text_records = terms.extract_case(ev, tools.client, tools.cache, texts)
    routes: dict[str, int] = {}
    for t in text_records:
        routes[t.get("route") or "?"] = routes.get(t.get("route") or "?", 0) + 1
    steps.append({"step": "extract", "texts": text_records, "skipped_texts": skipped_texts, "routes": routes,
                  "required_answers": [to_jsonable(a) for a in case_rules.required_answers],
                  "unresolved": case_rules.unresolved, "inactive": [
                      {k: v for k, v in r.items() if k != "rule"} for r in case_rules.rejected if r.get("stage") == "applicability"]})
    for u in case_rules.unresolved:
        if "|offline|" not in u:
            flags.append(f"unresolved_text: {u[:200]}")
        if any(m in u for m in ("model_error:transient", "model_error:pending", "model_error:budget_stop",
                                "model_error:credentials")):
            flags.append(f"incomplete_model_work: {u[:160]}")

    dm = metrics.delivery_metrics(ev, case_rules)
    steps.append({"step": "metrics", "deliveries": [to_jsonable(m) for m in dm.values()]})

    checks, observations = media.check_requirements(ev, case_rules, tools.client, tools.cache)
    for check in checks:
        if check.satisfied is None:
            flags.append(f"incomplete_model_work: {check.rule_id} for {check.ad_id} was not verified")
    steps.append({"step": "requirements", "checks": [to_jsonable(c) for c in checks],
                  "observations": [to_jsonable(o) for o in observations]})

    candidates = metrics.build_candidates(ev, case_rules, dm, checks)
    steps.append({"step": "candidates", "candidates": [to_jsonable(c) for c in candidates]})

    alloc = solver.allocate(ev, case_rules, candidates)
    steps.append({"step": "allocate", "result": to_jsonable(alloc)})
    for n in alloc.notes:
        if n.startswith("review:"):
            flags.append(n)

    comparisons = experiments.analyze_comparisons(ev, case_rules, dm)
    comparisons += experiments.propose_test(ev, case_rules, alloc, candidates, observations)
    recs = media.creative_recommendations(ev, case_rules, alloc, candidates, observations, comparisons)
    steps.append({"step": "comparisons", "items": [to_jsonable(c) for c in comparisons],
                  "creative": [to_jsonable(r) for r in recs]})

    facts = writer.build_facts(ev, case_rules, dm, candidates, alloc, comparisons, recs, checks, observations)
    answers = [{"answer_id": a.answer_id, "ask": a.ask, "topic": a.topic, "quote": a.quote.text} for a in case_rules.required_answers]
    d = writer.draft(tools.client, ev, facts, answers, recs, tools.cache, candidates=candidates, alloc=alloc,
                     comparisons=comparisons)
    if not d["accepted"]:
        # Never silent: missing required answers or copy are listed on the case and in the run manifest.
        flags.append("draft_incomplete: " + "; ".join(d["problems"])[:300])
    final_checks = writer.claim_check(d["rationale"], facts, request.question)
    steps.append({"step": "write", "facts": facts, "required_answers": answers, "attempts": d["attempts"],
                  "source": d["source"], "accepted": d["accepted"], "problems": d["problems"],
                  "answered": d.get("answered", {}), "unanswered": d.get("unanswered", []),
                  "new_copy": {str(k): v for k, v in d["new_copy"].items()}, "claim_checks": final_checks})

    metric_items = writer.decision_metrics_json(ev, candidates, alloc)
    creative_items = writer.creative_json(recs, d["new_copy"])
    comparison_items = writer.comparisons_json(comparisons)
    refs = writer.evidence_refs(ev, case_rules, candidates, alloc, comparisons, recs, checks, facts=facts)
    row = writer.render_row(request.case_id, alloc, metric_items, creative_items, comparison_items, refs, d["rationale"])
    # ledger check: rollout cents + unallocated cents == budget cents
    alloc_cents = sum(l.amount_cents for l in alloc.lines)
    if alloc_cents + alloc.unallocated_cents != request.budget_cents:
        raise AssertionError(f"{request.case_id}: ledger does not balance")
    steps.append({"step": "row", "row": row, "row_sha256": row_sha256(row)})

    calls = [r for r in tools.recorder.records if r.case_id == request.case_id]
    trace = {
        "trace_version": TRACE_VERSION, "run_id": tools.run_id, "case_id": request.case_id, "manifest": "manifest.json",
        "versions": tools.versions, "request": dict(request.raw), "steps": steps,
        "model_calls": [{"task": c.task, "kind": c.kind, "outcome": c.outcome, "http_status": c.http_status,
                         "prompt_tokens": c.prompt_tokens, "completion_tokens": c.completion_tokens} for c in calls]
                       + [{"task": t["source_id"] + ":" + t["field"], "kind": "extraction", "cache": t["cache"], "status": t["status"]}
                          for t in text_records],
        "flags": flags, "elapsed_s": round(time.time() - t0, 3),
    }
    return row, trace


# ---------------------------------------------------------------------------
# Batch
# ---------------------------------------------------------------------------


THROTTLE_MARKERS = ("model_error:transient", "model_error:pending")
MAX_DEFERRED_PASSES = 3


def _throttled(res: dict) -> bool:
    return res["status"] == "unresolved" and any(n.startswith(THROTTLE_MARKERS) for n in res.get("notes", []))


def prepass_extract(evs: list, tools: Tools, concurrency: int) -> dict:
    """Extract every distinct dated text once, in parallel, before planning cases.

    Texts that failed only because the provider throttled or timed out are not
    cached; they are re-run in up to MAX_DEFERRED_PASSES later passes after a
    cooldown. Every attempt is a separate, recorded provider call.
    """
    pairs = sorted(terms.collect_texts(evs, tools.repo))
    stats: dict[str, Any] = {"texts": len(pairs), "ok": 0, "unresolved": 0, "offline": 0, "passes": [], "routes": {}}
    t0 = time.time()
    todo = pairs
    final: dict[tuple[str, str], dict] = {}
    passes = 1 + (MAX_DEFERRED_PASSES if tools.mode == "live" else 0)
    for p in range(passes):
        if p:
            if tools.budget is not None and getattr(tools.budget, "stopped_reason", None):
                print(f"  deferred extraction skipped: budget stopped ({tools.budget.stopped_reason})", file=sys.stderr)
                break
            print(f"  deferred extraction pass {p}: {len(todo)} texts after {config.DEFERRED_PASS_COOLDOWN_S:.0f}s cooldown", file=sys.stderr)
            time.sleep(config.DEFERRED_PASS_COOLDOWN_S)
        retry: list[tuple[str, str]] = []
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            futs = {pool.submit(terms.extract_text, text, field, tools.client, tools.cache): (field, text) for field, text in todo}
            for i, fut in enumerate(as_completed(futs), 1):
                res = fut.result()
                final[futs[fut]] = res
                if _throttled(res):
                    retry.append(futs[fut])
                if i % 100 == 0:
                    print(f"  extraction pass {p}: {i}/{len(todo)} ({time.time() - t0:.0f}s)", file=sys.stderr)
        stats["passes"].append({"pass": p, "texts": len(todo), "throttled": len(retry)})
        if not retry:
            break
        todo = sorted(retry)
    for (field, _text), res in final.items():
        stats[res["status"]] = stats.get(res["status"], 0) + 1
        key = f"{field}:{res.get('route')}:{res.get('cache')}"
        stats["routes"][key] = stats["routes"].get(key, 0) + 1
    stats["elapsed_s"] = round(time.time() - t0, 1)
    return stats


def _case_throttled(tools: Tools, case_id: str, since: int) -> bool:
    for r in tools.recorder.records[since:]:
        if r.case_id == case_id and r.outcome == "error" and (r.http_status in (429, 500, 502, 503, 504) or r.http_status is None):
            return True
    return False


def run_batch(requests: list[Request], tools: Tools, concurrency: int = config.DEFAULT_CONCURRENCY) -> list[dict]:
    traces_dir = tools.run_dir / "traces"
    traces_dir.mkdir(parents=True, exist_ok=True)
    evs = [tools.repo.gather(r) for r in requests]
    pre = prepass_extract(evs, tools, max(1, concurrency))      # --concurrency 1 is honoured here too
    print(f"extraction pre-pass: {pre}", file=sys.stderr)
    rows: dict[str, dict] = {}
    errors: dict[str, str] = {}

    def one(req: Request) -> tuple[str, dict]:
        row, trace = plan_case(req, tools)
        with open(traces_dir / f"{req.case_id}.json", "w", encoding="utf-8", newline="\n") as fh:
            json.dump(trace, fh, ensure_ascii=False, indent=1)
        return req.case_id, row

    t0 = time.time()
    todo = list(requests)
    case_passes = []
    for p in range(1 + (MAX_DEFERRED_PASSES if tools.mode == "live" else 0)):
        if p:
            if tools.budget is not None and getattr(tools.budget, "stopped_reason", None):
                print(f"  deferred planning skipped: budget stopped ({tools.budget.stopped_reason})", file=sys.stderr)
                break
            print(f"  deferred planning pass {p}: {len(todo)} cases after {config.DEFERRED_PASS_COOLDOWN_S:.0f}s cooldown", file=sys.stderr)
            time.sleep(config.DEFERRED_PASS_COOLDOWN_S)
        since = len(tools.recorder.records)
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            futs = {pool.submit(one, r): r.case_id for r in todo}
            for i, fut in enumerate(as_completed(futs), 1):
                cid = futs[fut]
                try:
                    _, row = fut.result()
                    rows[cid] = row
                    errors.pop(cid, None)
                except Exception as exc:  # a failing case must be fixed in code, never patched
                    errors[cid] = f"{type(exc).__name__}: {exc}"
                if i % 50 == 0:
                    print(f"  planning pass {p}: {i}/{len(todo)} ({time.time() - t0:.0f}s)", file=sys.stderr)
        # Re-plan only cases whose model calls (vision or writing) failed on throttling or transport errors.
        again = [r for r in todo if r.case_id not in errors and _case_throttled(tools, r.case_id, since)]
        case_passes.append({"pass": p, "cases": len(todo), "throttled": len(again)})
        if not again:
            break
        todo = again
    tools.versions["planning_passes"] = case_passes
    if errors:
        (tools.run_dir / "errors.json").write_text(json.dumps(errors, indent=1), encoding="utf-8")
        raise SystemExit(f"{len(errors)} cases failed; see {tools.run_dir / 'errors.json'}")
    tools.versions["prepass"] = pre
    return [rows[r.case_id] for r in requests]


# ---------------------------------------------------------------------------
# CSV and manifest
# ---------------------------------------------------------------------------


def write_csv(rows: list[dict], path: Path) -> None:
    buf = io.StringIO(newline="")
    w = csv.DictWriter(buf, fieldnames=config.OUTPUT_HEADER, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        fh.write(buf.getvalue())
    os.replace(tmp, path)


def validate_csv(path: Path, requests: list[Request]) -> list[str]:
    """Re-read the generated file and check the output contract."""
    problems: list[str] = []
    raw = path.read_bytes()
    if b"\r" in raw:
        problems.append("CR characters present; LF line endings required")
    if raw.startswith(b"\xef\xbb\xbf"):
        problems.append("UTF-8 BOM present")
    text = raw.decode("utf-8")
    with open(config.OUTPUT_TEMPLATE, encoding="utf-8", newline="") as fh:
        template_header = next(csv.reader(fh))
    reader = csv.reader(io.StringIO(text, newline=""))
    header = next(reader)
    if header != template_header or header != config.OUTPUT_HEADER:
        problems.append(f"header mismatch: {header}")
    recs = list(reader)
    by_id = {r.case_id: r for r in requests}
    seen = set()
    for rec in recs:
        if len(rec) != len(header):
            problems.append(f"record with {len(rec)} fields")
            continue
        row = dict(zip(header, rec))
        cid = row["case_id"]
        if cid in seen:
            problems.append(f"duplicate {cid}")
        seen.add(cid)
        if cid not in by_id:
            problems.append(f"unexpected {cid}")
            continue
        for col in header:
            if col.endswith("_json"):
                try:
                    val = json.loads(row[col])
                except ValueError:
                    problems.append(f"{cid} {col}: not JSON")
                    continue
                if not isinstance(val, list) or not all(isinstance(x, dict) for x in val):
                    problems.append(f"{cid} {col}: not an array of objects")
                if "\n" in row[col] or compact_json(val) != row[col]:
                    problems.append(f"{cid} {col}: not compact single-line JSON")
        from models import to_cents

        try:
            total = sum(to_cents(a["allocation_usd"]) for a in json.loads(row["allocations_json"])) + to_cents(row["unallocated_budget_usd"])
            if total != by_id[cid].budget_cents:
                problems.append(f"{cid}: allocations + unallocated != budget")
        except (ValueError, KeyError, TypeError):
            problems.append(f"{cid}: unparseable amounts")
    missing = set(by_id) - seen
    if missing:
        problems.append(f"missing {len(missing)} case ids")
    return problems


def sha256_path(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _ledger_events(path: Optional[Path]) -> Optional[list[dict]]:
    if not path or not Path(path).is_file():
        return None
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def check_accounting(records, ledger, rates, events: Optional[list[dict]] = None):
    """Recompute rounded charges from the run's usage log, independently of the ledger.

    A request that was sent but got no response (network error or timeout) is accepted only when the ledger
    charged it at its full reservation bound; that needs the ledger events. A provider answer without usage is
    never accepted.
    """
    from budget import actual_cost_usd, micro_usd

    attempts = [r for r in records if r.kind == "generation" and r.http_status != 202]
    not_sent = [r for r in records if r.kind == "not_sent"]      # reserved, failed before sending, settled at $0
    if len(attempts) + len(not_sent) != ledger.get("calls"):
        return "attempt_count_mismatch"
    amount = 0
    no_response = 0
    for r in attempts:
        if r.http_status is None:
            no_response += 1
            continue
        if r.http_status != 200:
            continue
        price = rates.get(r.model)
        if not price:
            return "missing_rate_snapshot"
        if r.model == config.NOVA_MODEL:
            tier = price.get("tier")
            if tier != r.requested_tier or r.served_tier != ("flex" if tier == "flex" else "default"):
                return "tier_unverified"
        if r.prompt_tokens is None or r.completion_tokens is None:
            return "usage_unknown"
        amount += micro_usd(actual_cost_usd(r.model, r.prompt_tokens, r.completion_tokens,
                                            r.cached_prompt_tokens, r.cache_write_tokens, rate=price))
    if no_response:
        if events is None:
            return "unresolved_delivery"
        reserved = {e["rid"]: e["reserved_micro"] for e in events if e.get("event") == "reserve"}
        charged = [e for e in events if e.get("event") == "settle" and e.get("http_status") is None
                   and e.get("sent", True) is not False and e.get("usage_unknown")
                   and e.get("actual_micro", 0) >= reserved.get(e["rid"], 10 ** 12)]
        if len(charged) != no_response:
            return "unresolved_delivery"
        amount += sum(e["actual_micro"] for e in charged)
    if amount != round(ledger.get("spent_usd", 0) * 1e6):
        return "cost_mismatch"
    return None


ANSWER_FLAGS = ("incomplete_model_work", "draft_incomplete")


def completeness(tools: Tools) -> dict:
    """Run-level completeness, in two independent parts.

    * billing: live ledger present, never stopped, nothing open, within budget and call cap, and every attempt
      reconciled with the usage log (requests that got no response count only if charged at their full bound);
    * answers: no case has missing model work or an incomplete draft (every required check, answer and copy line
      was produced and verified).

    A run is complete only when both parts are. CSV validity and trace coverage are checked again at publication.
    """
    answer_reasons: dict[str, int] = {}
    cases_flagged = 0
    for p in sorted((tools.run_dir / "traces").glob("*.json")):
        t = json.loads(p.read_text(encoding="utf-8"))
        hit = False
        for f in t.get("flags", []):
            for key in ANSWER_FLAGS:
                if f.startswith(key):
                    answer_reasons[key] = answer_reasons.get(key, 0) + 1
                    hit = True
        cases_flagged += hit
    budget = tools.budget.snapshot() if tools.budget is not None else {}
    billing_reasons: dict[str, int] = {}
    no_response_charged = 0
    if tools.mode == "live":
        if not budget:
            billing_reasons["missing_ledger"] = 1
        else:
            if budget["committed_usd"] > budget["budget_usd"] or budget["calls"] > budget["max_calls"]:
                billing_reasons["budget_exceeded"] = 1
            if budget.get("stopped_reason"):
                billing_reasons["stopped:" + str(budget["stopped_reason"])] = 1
            if budget.get("open_reservations"):
                billing_reasons["open_reservations"] = budget["open_reservations"]
            records = load_records(tools.recorder.path) if tools.recorder.path else tools.recorder.records
            events = _ledger_events(getattr(tools.budget, "path", None))
            error = check_accounting(records, budget, tools.versions.get("rates", {}), events)
            if error:
                billing_reasons[error] = 1
            no_response_charged = sum(1 for r in records if r.kind == "generation" and r.http_status is None)
    else:
        billing_reasons["not_live"] = 1
    billing_ok = tools.mode == "live" and not billing_reasons
    answers_ok = not answer_reasons
    reasons = {**{k: v for k, v in billing_reasons.items() if k != "not_live"}, **answer_reasons}
    return {"complete": billing_ok and answers_ok, "mode": tools.mode, "cases_flagged": cases_flagged,
            "billing": {"complete": billing_ok, "reasons": billing_reasons,
                        "no_response_attempts_charged_at_bound": no_response_charged},
            "answers": {"complete": answers_ok, "reasons": answer_reasons, "cases_flagged": cases_flagged},
            "reasons": reasons, "budget": budget}


def write_manifest(tools: Tools, mode: str, requests: list[Request], csv_path: Path, started: float, extra: dict) -> dict:
    man = {
        "run_id": tools.run_id, "mode": mode, "inference_mode": tools.mode,
        "requests_file": "marketing_requests.csv" if mode == "scored" else "sample_marketing_requests.csv",
        "case_count": len(requests), "csv": csv_path.name, "csv_sha256": sha256_path(csv_path),
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(started)),
        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "elapsed_s": round(time.time() - started, 1),
        "versions": tools.versions, "online": tools.mode == "live",
        "routes": tools.client.describe() if hasattr(tools.client, "describe") else None,
        "cache_dir": str(tools.cache.dir.relative_to(config.REPO_ROOT)) if tools.cache and tools.cache.dir else None,
        "input_sha256": tools.repo.input_hashes(), "usage": summarize(tools.recorder.records)["total"],
        "completeness": completeness(tools), **extra,
    }
    with open(tools.run_dir / "manifest.json", "w", encoding="utf-8", newline="\n") as fh:
        json.dump(man, fh, ensure_ascii=False, indent=1)
    return man


def publish(tools: Tools, csv_path: Path) -> None:
    """Copy the validated run CSV to the root (atomically) and the traces into code/traces/.

    Refused for offline, planning, incomplete or budget-stopped runs.
    """
    man = json.loads((tools.run_dir / "manifest.json").read_text(encoding="utf-8"))
    comp = man.get("completeness") or {}
    latest = completeness(tools)
    if not comp.get("complete") or not latest["complete"]:
        raise SystemExit(f"publish refused: run is not complete ({json.dumps(latest)[:400]})")
    if (man.get("mode") != "scored" or man.get("case_count") != len(tools.repo.load_requests("scored"))
            or man.get("csv_sha256") != sha256_path(csv_path) or man.get("csv_problems")):
        raise SystemExit("publish refused: full scored manifest or CSV validation failed")
    expected_ids = {r.case_id for r in tools.repo.load_requests("scored")}
    if {p.stem for p in (tools.run_dir / "traces").glob("*.json")} != expected_ids:
        raise SystemExit("publish refused: incomplete trace coverage")
    tmp = config.ROOT_OUTPUT.with_suffix(".csv.tmp")
    shutil.copyfile(csv_path, tmp)
    os.replace(tmp, config.ROOT_OUTPUT)
    if sha256_path(config.ROOT_OUTPUT) != sha256_path(csv_path):
        raise SystemExit("published output.csv hash differs from the run CSV")
    dest = CODE_DIR / "traces"
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(tools.run_dir / "traces", dest)
    shutil.copyfile(tools.run_dir / "manifest.json", dest / "manifest.json")


# ---------------------------------------------------------------------------
# Sample comparison
# ---------------------------------------------------------------------------


def compare_samples(rows: list[dict]) -> dict:
    with open(config.SAMPLE_OUTPUT, encoding="utf-8", newline="") as fh:
        ref = {r["case_id"]: r for r in csv.DictReader(fh)}
    out = {"cases": len(rows), "allocation_match": 0, "balance_match": 0, "comparison_kinds_match": 0, "differences": []}
    for row in rows:
        r = ref.get(row["case_id"])
        if not r:
            continue
        a = sorted((x["ad_variant_id"], x["scope"]["scope_id"], float(x["allocation_usd"])) for x in json.loads(row["allocations_json"]))
        b = sorted((x["ad_variant_id"], x["scope"]["scope_id"], float(x["allocation_usd"])) for x in json.loads(r["allocations_json"]))
        ok_a = a == b
        ok_b = float(row["unallocated_budget_usd"]) == float(r["unallocated_budget_usd"])
        ka = sorted((c["status"], c.get("comparison_id")) for c in json.loads(row["comparisons_json"]))
        kb = sorted((c["status"], c.get("comparison_id")) for c in json.loads(r["comparisons_json"]))
        out["allocation_match"] += ok_a
        out["balance_match"] += ok_b
        out["comparison_kinds_match"] += ka == kb
        if not (ok_a and ok_b and ka == kb):
            out["differences"].append({"case_id": row["case_id"], "ours": a, "worked": b, "our_comparisons": ka, "worked_comparisons": kb,
                                       "our_unallocated": row["unallocated_budget_usd"], "worked_unallocated": r["unallocated_budget_usd"]})
    return out


# ---------------------------------------------------------------------------
# Usage report
# ---------------------------------------------------------------------------


def usage_report(run_id: str, out_path: Optional[Path] = None) -> Path:
    """Reprice recorded usage with the rates stored when this run was created."""
    from budget import actual_cost_usd

    run_dir = config.RUNS_DIR / run_id
    man = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    recs = load_records(run_dir / "usage.jsonl")
    s = summarize(recs)
    n = man["case_count"]
    if not n:
        raise SystemExit("No cases in run. Cannot compute averages.")
    tot = s["total"]

    budget = (man.get("completeness") or {}).get("budget") or {}
    rates = (man.get("versions") or {}).get("rates", {})
    issue = (check_accounting(recs, budget, rates, _ledger_events(run_dir / "budget_ledger.jsonl"))
             if budget and man.get("inference_mode") == "live" else None)

    def model_cost(model: str) -> tuple[Optional[float], str]:
        calls = [r for r in recs if r.model == model and r.kind == "generation" and r.http_status != 202]
        if not calls:
            return (None, "Unresolved accounting") if issue else (0, "No provider attempts")
        p = rates.get(model)
        if not p:
            return None, "No rate snapshot in this historical run"
        if issue or budget.get("open_reservations"):
            return None, f"Pending reconciliation ({issue or 'open reservations'})"
        c = sum(actual_cost_usd(model, r.prompt_tokens, r.completion_tokens, r.cached_prompt_tokens,
                                r.cache_write_tokens, rate=p) for r in calls if r.http_status == 200)
        # Requests that got no response are charged at their full reservation bound (conservative).
        ev_all = _ledger_events(run_dir / "budget_ledger.jsonl") or []
        res_model = {e["rid"]: e.get("model") for e in ev_all if e.get("event") == "reserve"}
        bound = sum(e["actual_micro"] for e in ev_all if e.get("event") == "settle" and e.get("http_status") is None
                    and e.get("sent", True) is not False and e.get("usage_unknown") and res_model.get(e["rid"]) == model)
        c += bound / 1e6
        return c, (f"{p.get('region', '')} {p.get('tier', 'standard')} "
                   f"${p['input']}/M input, ${p['output']}/M output, "
                   f"${p.get('cache_read', 0)}/M cache reads, ${p.get('cache_write', 0)}/M cache writes "
                   f"({p['source']}, checked {p['checked_on']})")

    cache_dir = str(man.get("cache_dir") or "").replace(chr(92), "/")
    fresh = cache_dir.endswith(f"{run_id}/cache")
    L = ["# Token usage and cost report", "",
         f"- Run ID: `{run_id}` ({man['mode']}, {n} requests, inference mode `{man.get('inference_mode', 'live' if man.get('online') else 'offline')}`)",
         f"- Output CSV sha256: `{man['csv_sha256']}`",
         f"- Run window: {man['started_at']} to {man['finished_at']} ({man['elapsed_s']} s)",
         f"- Cache: `{man.get('cache_dir')}` ({'fresh empty namespace for this run' if fresh else 'shared development namespace'})",
         "- Counting rule: every provider POST attempt is counted, including transport retries, schema repairs and failed attempts. "
         "Reasoning tokens are part of the reported completion tokens and are counted once. Local-route extractions, local cache "
         "hits, planned (never sent) requests and budget refusals carry no tokens and are listed separately. Pilot calls and "
         "coding-assistant (Kiro IDE) credits are not included.", "",
         "## Providers and models", "",
         "| Model | Provider calls | Successful | Retries | Failed | Cache hits | Input tokens | Output tokens | of which reasoning | Total tokens | Cost USD |",
         "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    total_cost = 0.0
    unknown_price = []
    for model, b in sorted(s["by_model"].items()):
        c, basis = model_cost(model)
        if c is None:
            unknown_price.append(model)
        else:
            total_cost += c
        L.append(f"| `{model}` | {b['provider_calls']:,} | {b['generations_ok']:,} | {b['retries']:,} | {b['failed_attempts']:,} | "
                 f"{b['cache_hits']:,} | {b['prompt_tokens']:,} | {b['completion_tokens']:,} | {b['reasoning_tokens']:,} | "
                 f"{b['total_tokens']:,} | {'unknown' if c is None else f'{c:.8f}'} |")
    # Requests without a response are already included at their full bound (model_cost); only an accounting
    # mismatch or open reservations leave the total unknown.
    if (issue or budget.get("open_reservations")) and not unknown_price:
        unknown_price.append(issue or "open reservations")
    overall = "unknown" if unknown_price else f"{total_cost:.8f}"
    L.append(f"| **Overall** | **{tot['provider_calls']:,}** | **{tot['generations_ok']:,}** | {tot['retries']:,} | {tot['failed_attempts']:,} | "
             f"{tot['cache_hits']:,} | **{tot['prompt_tokens']:,}** | **{tot['completion_tokens']:,}** | {tot['reasoning_tokens']:,} | "
             f"**{tot['total_tokens']:,}** | **{overall}** |")
    L += ["", "## By task", "", "| Task | Provider calls | Successful | Failed | Cache hits | Input tokens | Output tokens | p50 ms | p95 ms |",
          "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for task, b in sorted(s["by_task"].items()):
        if not (b["provider_calls"] or b["cache_hits"]):
            continue
        L.append(f"| `{task}` | {b['provider_calls']:,} | {b['generations_ok']:,} | {b['failed_attempts']:,} | {b['cache_hits']:,} | "
                 f"{b['prompt_tokens']:,} | {b['completion_tokens']:,} | {b['latency_p50_ms'] or ''} | {b['latency_p95_ms'] or ''} |")
    pre = (man.get("versions") or {}).get("prepass") or {}
    routes = pre.get("routes") or {}
    local = sum(v for k, v in routes.items() if ":local:" in k)
    L += ["", "## Work done without a provider call", "",
          f"- Distinct decision-relevant texts: {pre.get('texts', 'n/a')}; handled by validated local templates: {local}.",
          f"- Local cache hits (no tokens): {tot['cache_hits']:,}. Budget refusals (never sent): {tot['budget_refusals']:,}."]
    if budget:
        L += ["", "## Budget ledger", "",
              f"- Budget ${budget.get('budget_usd', 0):.2f}, call cap {budget.get('max_calls', 0)}; dispatched attempts {budget.get('calls', 0)}.",
              f"- Ledger charges rounded up per attempt, including held estimates ${budget.get('spent_usd', 0):.6f}; open reservations {budget.get('open_reservations', 0)} "
              f"(${budget.get('open_reserved_usd', 0):.4f}); usage unknown on {budget.get('usage_unknown', 0)} attempts (charged at their bound).",
              f"- Served Nova tiers: {json.dumps(budget.get('served_tiers', {}), sort_keys=True)}",
              f"- Stop reason: {budget.get('stopped_reason') or 'none'}."]
    L += ["", "## Per-request averages", "",
          f"- Requests in the run: {n}",
          f"- Average tokens per request: {tot['total_tokens'] / n:,.1f} ({tot['prompt_tokens'] / n:,.1f} input, {tot['completion_tokens'] / n:,.1f} output)",
          f"- Average provider calls per request: {tot['provider_calls'] / n:.2f}",
          ("- Estimated cost unavailable until usage and prices reconcile for " + ", ".join(unknown_price)
           if unknown_price else f"- Estimated cost: ${total_cost:,.8f} in total, ${total_cost / n:,.8f} per request"),
          f"- Attempts with unreported usage: {tot['attempts_with_unknown_usage']}",
          f"- Provider-reported cached prompt tokens: {tot['cached_prompt_tokens']:,}", "",
          "## Price basis", ""]
    for model in sorted(s["by_model"]):
        _, basis = model_cost(model)
        L.append(f"- `{model}`: {basis}")
    L += ["", "## Reproducibility notes", "",
          "- Settings per route: " + json.dumps((man.get("versions") or {}).get("routes") or {}, ensure_ascii=False) + ".",
          "- Hosted models are not bit-for-bit deterministic (Ergo samples at temperature 1). Allocations, metrics, caps and test "
          "pricing are computed in Python from validated rules; text variation is caught by quote and claim checks first.",
          f"- Usage records: `.runs/{run_id}/usage.jsonl`; budget ledger: `.runs/{run_id}/budget_ledger.jsonl`."]
    out_path = out_path or (run_dir / "usage_report.md")
    out_path.write_text("\n".join(L) + "\n", encoding="utf-8", newline="\n")
    return out_path


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def write_plan(tools: Tools, which: str, requests: list[Request], started: float) -> dict:
    """Cost-planning output: planned requests, routes and an estimate. No CSV is written."""
    import costplan

    planned = []
    dup = 0
    for r in tools.recorder.records:
        if r.kind == "planned":
            info = json.loads(r.note or "{}")
            planned.append({"task": r.task, "provider": r.provider, "model": r.model, "input_bound": info.get("input_bound", 0),
                            "images": info.get("images", 0), "max_output": info.get("max_output", 0),
                            "schema_prompt_chars": info.get("schema_prompt_chars", 0), "input_guess": info.get("input_guess"),
                            "shadow": "NVIDIA-provenance" in (info.get("note") or ""), "case_id": r.case_id})
        elif r.kind == "planned_duplicate":
            dup += 1
    means = costplan.measured_means()
    est = costplan.estimate(planned, means, nova_tier=tools.versions["nova_tier"])
    routes: dict[str, int] = {}
    writer_states: dict[str, int] = {}
    for p in sorted((tools.run_dir / "traces").glob("*.json")):
        t = json.loads(p.read_text(encoding="utf-8"))
        for s in t["steps"]:
            if s["step"] == "write":
                key = "template_only" if not s.get("unanswered") and s["source"] == "template" and s["accepted"] else \
                      f"needs_model({len(s.get('unanswered', []))} asks)"
                writer_states[key] = writer_states.get(key, 0) + 1
    pre = tools.versions.get("prepass") or {}
    plan = {"run_id": tools.run_id, "which": which, "cases": len(requests), "mode": "plan", "sent_requests": 0,
            "routes": tools.client.describe() if tools.client else None, "prepass": pre, "versions": tools.versions,
            "planned_requests": len(planned), "planned_duplicates_deduplicated": dup,
            "planned_by_task": {}, "writer_states": writer_states, "estimate": est, "measured_means": means,
            "elapsed_s": round(time.time() - started, 1),
            "note": "Planning only: nothing was sent. Extraction structure may come from validated NVIDIA-provenance results "
                    "and scene catalogs are empty placeholders, solely to count dependent requests."}
    for p in planned:
        plan["planned_by_task"][f"{p['task']}|{p['model']}"] = plan["planned_by_task"].get(f"{p['task']}|{p['model']}", 0) + 1
    (tools.run_dir / "plan.json").write_text(json.dumps(plan, indent=1, ensure_ascii=False), encoding="utf-8")
    return plan


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Campaign allocation agent (offline unless --live is given)")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--pilot", action="store_true", help="live NVIDIA pilot with synthetic inputs (needs --live and caps)")
    mode.add_argument("--samples", action="store_true", help="run the 37 sample requests and compare with the worked plans")
    mode.add_argument("--scored", action="store_true", help="run the 500 scored requests")
    mode.add_argument("--usage-report", action="store_true", help="write the usage report for --run-id")
    inf = ap.add_mutually_exclusive_group()
    inf.add_argument("--offline", action="store_true", help="no model clients (default)")
    inf.add_argument("--plan-cost", action="store_true", help="record the requests a live run would send; send nothing")
    inf.add_argument("--live", action="store_true", help="allow paid inference within --budget-usd and --max-calls")
    inf.add_argument("--replay", action="store_true",
                     help="cache-only: reuse validated results in --cache-namespace with their original (NVIDIA) provenance; "
                          "never sends, never writes to that namespace")
    ap.add_argument("--budget-usd", type=float, default=0.0, help="USD reservation limit for live inference (default 0, does not guarantee the provider invoice)")
    ap.add_argument("--max-calls", type=int, default=0, help="hard cap on dispatched attempts, retries and repairs included")
    ap.add_argument("--text-provider", default=config.DEFAULT_TEXT_PROVIDER, choices=sorted(config.PROVIDERS))
    ap.add_argument("--vision-thinking", choices=("off", "low", "medium", "high"), default="off",
                    help="Nova 2 Lite extended thinking for vision judgements only")
    ap.add_argument("--direct-visual", action="store_true", help="judge visual cues from the served images (no text catalog)")
    ap.add_argument("--fallback-cache", default=None, help="read-only cache namespace consulted after --cache-namespace")
    ap.add_argument("--nova-tier", choices=("standard", "flex"), default="standard",
                    help="Nova only. Flex is opt-in. Both tiers reserve at Standard.")
    ap.add_argument("--vision-provider", default=config.DEFAULT_VISION_PROVIDER, choices=sorted(config.PROVIDERS))
    ap.add_argument("--shadow-namespace", default=None, help="plan mode: read-only cache whose validated NVIDIA results drive dependent counts")
    ap.add_argument("--run-id", default=None)
    ap.add_argument("--resume", action="store_true", help="continue an existing live run (replays its budget ledger)")
    ap.add_argument("--cases", default=None, help="comma-separated case ids (subset)")
    ap.add_argument("--fresh-cache", action="store_true", help="use a new empty cache namespace inside the run directory")
    ap.add_argument("--replay-provider", choices=("nvidia", "nova"), help="cache provenance for --replay (default nvidia)")
    ap.add_argument("--cache-namespace", default="dev")
    ap.add_argument("--concurrency", type=int, default=config.DEFAULT_CONCURRENCY)
    ap.add_argument("--rpm", type=int, default=None, help="optional request-per-minute ceiling")
    ap.add_argument("--publish", action="store_true", help="publish output.csv to the root and traces to code/traces (complete live runs only)")
    ap.add_argument("--usage-out", default=None, help="path for --usage-report output")
    args = ap.parse_args(argv)

    if args.replay_provider and not args.replay:
        ap.error("--replay-provider requires --replay")
    if args.publish and (not args.scored or args.cases or not args.live):
        ap.error("--publish requires a full scored live run")
    if args.pilot and args.nova_tier != "standard":
        ap.error("--pilot is NVIDIA only. Use --samples for a Nova pilot.")
    if args.pilot:
        if not (args.live and args.budget_usd > 0 and args.max_calls > 0):
            raise SystemExit("--pilot sends live requests; it needs --live with a positive --budget-usd and --max-calls")
        from budget import BudgetLedger
        from pilot import run_pilot

        run_id = args.run_id or time.strftime("pilot-%Y%m%d-%H%M%S")
        res = run_pilot(config.RUNS_DIR / run_id, budget=BudgetLedger(config.RUNS_DIR / run_id / "budget_ledger.jsonl",
                                                                       args.budget_usd, args.max_calls))
        print(json.dumps(res, indent=2))
        return 0 if all(c.get("ok") for c in res.get("checks", {}).values()) else 1
    if args.usage_report:
        if not args.run_id:
            ap.error("--usage-report needs --run-id")
        p = usage_report(args.run_id, Path(args.usage_out) if args.usage_out else None)
        print(f"wrote {p}")
        return 0
    if not (args.samples or args.scored):
        ap.print_help()
        return 2

    inference = "live" if args.live else ("plan" if args.plan_cost else ("replay" if args.replay else "offline"))
    if inference != "live" and (args.budget_usd or args.max_calls):
        print("note: --budget-usd/--max-calls are ignored without --live; no paid call will be made", file=sys.stderr)
    if args.resume and (inference != "live" or not args.run_id):
        ap.error("--resume requires --live and the existing --run-id")
    which = "samples" if args.samples else "scored"
    run_id = args.run_id or time.strftime(f"{'plan' if inference == 'plan' else which}-%Y%m%d-%H%M%S")
    run_dir = config.RUNS_DIR / run_id
    if args.resume and not (run_dir / "budget_ledger.jsonl").is_file():
        ap.error("--resume requires an existing live ledger")
    if (run_dir / "budget_ledger.jsonl").exists() and not args.resume:
        ap.error("ledger already exists. Resume the same run or choose a new authorized run")
    if (run_dir / "manifest.json").exists() or (run_dir / "plan.json").exists():
        if not (args.resume and inference == "live"):
            raise SystemExit(f"run id {run_id} already exists; choose a new one (or --resume a live run)")
    rpm = args.rpm if args.rpm is not None else config.DEFAULT_RPM
    tools = make_tools(run_id, mode=inference, text_provider=args.text_provider, vision_provider=args.vision_provider,
                       budget_usd=args.budget_usd, max_calls=args.max_calls, fresh_cache=args.fresh_cache,
                       cache_namespace=args.cache_namespace, rpm=rpm, resume=args.resume, shadow_namespace=args.shadow_namespace, nova_tier=args.nova_tier,
                       replay_provider=args.replay_provider or "nvidia", vision_thinking=args.vision_thinking,
                       text_fallback_namespace=args.fallback_cache)
    if args.direct_visual:
        import media
        media.DIRECT_VISUAL = True
        tools.versions["direct_visual"] = True
    tools.versions["vision_thinking"] = args.vision_thinking
    if inference == "live":
        _preflight_credentials(tools.client)        # expired sign-in: clean stop before any reservation
    tools.versions["rpm"] = rpm
    tools.versions["concurrency"] = args.concurrency
    repo = tools.repo
    requests = repo.load_requests(which)
    if args.cases:
        want = {c.strip() for c in args.cases.split(",") if c.strip()}
        requests = [r for r in requests if r.case_id in want]
        if not requests or len(requests) != len(want):
            ap.error("invalid or empty case selection for this dataset")
    started = time.time()
    rows = run_batch(requests, tools, args.concurrency)
    if inference == "plan":
        plan = write_plan(tools, which, requests, started)
        print(json.dumps({"run_id": run_id, "cases": len(rows), "sent_requests": 0, "planned_requests": plan["planned_requests"],
                          "planned_by_task": plan["planned_by_task"], "writer_states": plan["writer_states"],
                          "estimate_totals": plan["estimate"]["totals"]}, indent=1))
        return 0
    csv_path = tools.run_dir / "output.csv"
    write_csv(rows, csv_path)
    problems = validate_csv(csv_path, requests)
    extra: dict[str, Any] = {"csv_problems": problems}
    if which == "samples":
        extra["sample_comparison"] = compare_samples(rows)
    man = write_manifest(tools, which, requests, csv_path, started, extra)
    print(json.dumps({"run_id": run_id, "cases": len(rows), "inference": inference, "csv_problems": problems[:10],
                      "usage": man["usage"], "completeness": man["completeness"],
                      **({"sample_comparison": {k: v for k, v in extra["sample_comparison"].items() if k != "differences"}} if which == "samples" else {})},
                     indent=1))
    if which == "samples":
        for d in extra["sample_comparison"]["differences"]:
            print("DIFF", json.dumps(d, ensure_ascii=False))
    if problems:
        print("CSV validation failed; fix the solution and rerun.", file=sys.stderr)
        return 1
    if inference == "live" and not man["completeness"]["complete"]:
        print("Incomplete run. Inspect manifest and budget ledger before continuing.", file=sys.stderr)
        return 2
    if args.publish:
        publish(tools, csv_path)
        print(f"published {config.ROOT_OUTPUT} and code/traces/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
