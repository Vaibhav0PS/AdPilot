"""Turn a planning run's recorded (never sent) requests into a cost estimate.

Inputs are only local files: the plan run's usage.jsonl (``kind == planned``),
measured token means from earlier live runs' usage.jsonl files (NVIDIA
tokenizer, no reasoning), and config.PRICES. Three figures per task/model:

* expected: measured mean input and output tokens for the task (plus an
  assumed reasoning allowance for Ergo), times the expected repair factor;
* low: no repairs and no reasoning allowance;
* stress: two full reservations per planned item. Larger repairs, transport retries,
  and dependent work can exceed this scenario.
"""
from __future__ import annotations

import glob
import json
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

import config
from budget import price_for, upper_cost_usd

# Ergo reasoning allowance per call (output tokens), an assumption from two probes at reasoning_effort=low:
# a one-line quote task used 233 reasoning tokens; the case_82 question used 3,044 (errors_and_fixes.md #18).
# Neither is a representative mean. Interpretation-heavy tasks get the larger allowance.
ERGO_REASONING = {"low": 1000, "expected": 2000, "high": 3044}
ERGO_REASONING_SHORT = {"low": 233, "expected": 1000, "high": 2000}
_ERGO_HEAVY = ("extract.question", "write", "write.answers")


def ergo_reasoning(task: str) -> dict:
    return ERGO_REASONING if task in _ERGO_HEAVY else ERGO_REASONING_SHORT

# Repair factors (attempts per planned request). Measured on NVIDIA runs where available:
# extract.question 167/122 (samples-live-01 through samples-live-03, 122 initial + 45 repair), write 54/37 (samples-live-04: 37 drafts + 17 repairs). Others assumed.
REPAIR_FACTORS = {"extract.question": 1.37, "extract.ad_limits.reason": 1.01, "extract.ab_tests": 1.0,
                  "extract.measurement_definition": 1.0, "vision.scene": 1.2, "vision.requirement": 1.1,
                  "write.answers": 1.2, "write.copy": 1.1, "write": 1.46}

# JSON schema text sent as a prompt (Nova has no structured outputs) tokenizes densely.
SCHEMA_CHARS_PER_TOKEN = 3.0


def measured_means(runs_dir: Path = config.RUNS_DIR, model: str = config.MODEL) -> dict[str, dict]:
    by: dict[str, list[tuple[int, int]]] = defaultdict(list)
    sources: dict[str, set] = defaultdict(set)
    for p in sorted(glob.glob(str(runs_dir / "*" / "usage.jsonl"))):
        run = Path(p).parent.name
        if run.startswith("plan"):
            continue
        for line in open(p, encoding="utf-8"):
            r = json.loads(line)
            if (r.get("model") == model and r.get("kind") == "generation" and r.get("outcome") == "ok"
                    and r.get("prompt_tokens") is not None and r.get("completion_tokens") is not None):
                task = r["task"].replace(".repair", "")
                by[task].append((r["prompt_tokens"], r.get("completion_tokens") or 0))
                sources[task].add(run)
    out = {}
    for t, v in by.items():
        out[t] = {"n": len(v), "input": statistics.mean(x[0] for x in v), "output": statistics.mean(x[1] for x in v),
                  "runs": sorted(sources[t])}
    # write.answers is new: one short sentence per unanswered ask; use the old full-draft input and a short output.
    if model == config.MODEL and "write" in out and "write.answers" not in out:
        out["write.answers"] = {"n": 0, "input": out["write"]["input"], "output": 120.0, "runs": ["assumed from write"]}
    return out


def estimate(planned: list[dict], means: dict[str, dict], extra: list[dict] | None = None, *,
             nova_tier: str = "standard") -> dict[str, Any]:
    """planned: [{task, provider, model, input_bound, max_output, images}] (first occurrences only)."""
    rows: dict[tuple[str, str], dict] = {}
    for p in list(planned) + list(extra or []):
        key = (p["task"], p["model"])
        r = rows.setdefault(key, {"task": p["task"], "provider": p["provider"], "model": p["model"], "calls": 0,
                                  "input_bound": 0, "max_output": 0, "images": 0, "schema_prompt_chars": 0,
                                  "estimated": bool(p.get("estimated"))})
        n = p.get("calls", 1)
        r["calls"] += n
        r["input_bound"] += p["input_bound"] * n
        r["input_guess"] = r.get("input_guess", 0) + (p.get("input_guess") or p["input_bound"] / 2) * n
        r["max_output"] += p["max_output"] * n
        r["images"] += p.get("images", 0) * n
        r["schema_prompt_chars"] += p.get("schema_prompt_chars", 0) * n
        r["estimated"] = r["estimated"] or bool(p.get("estimated"))
    totals = {"low": 0.0, "expected": 0.0, "stress": 0.0, "calls": 0, "attempts_expected": 0.0,
              "tokens_in_expected": 0, "tokens_out_expected": 0, "reasoning_expected": 0}
    out_rows = []
    observed = {m: measured_means(model=m) for m in {model for _, model in rows} if m != config.MODEL}
    for (task, model), r in sorted(rows.items()):
        tier = nova_tier if model == config.NOVA_MODEL else "standard"
        rate = price_for(model, tier)
        r["tier"] = tier
        local_mean = observed.get(model, {}).get(task)
        m = local_mean or means.get(task)
        factor = REPAIR_FACTORS.get(task, 1.2)
        reasoning = ergo_reasoning(task) if model.endswith("ergo-1.0") and not local_mean else {"low": 0, "expected": 0, "high": 0}
        schema_tok = r["schema_prompt_chars"] / max(1, r["calls"]) / SCHEMA_CHARS_PER_TOKEN
        if m:
            # Image parts: NVIDIA's measured vision inputs already include image tokens. NVIDIA used structured
            # outputs, so a schema sent as prompt text is added on top.
            per_in = m["input"] + (0 if local_mean else schema_tok)
            per_out = m["output"]
        else:
            per_in = r["input_guess"] / max(1, r["calls"])
            per_out = min(600.0, r["max_output"] / max(1, r["calls"]) / 4)
        calls = r["calls"]
        low = calls * (per_in * rate["input"] + (per_out + reasoning["low"]) * rate["output"]) / 1e6
        exp = calls * factor * (per_in * rate["input"] + (per_out + reasoning["expected"]) * rate["output"]) / 1e6
        # Scenario only. A repair can be larger. The ledger reserves at Standard on both tiers.
        stress = 2 * upper_cost_usd(model, r["input_bound"], r["max_output"])
        r.update({"mean_input": round(per_in), "mean_output": round(per_out + reasoning["expected"]), "repair_factor": factor,
                  "tokens_in_expected": round(calls * factor * per_in),
                  "tokens_out_expected": round(calls * factor * (per_out + reasoning["expected"])),
                  "reasoning_expected": round(calls * factor * reasoning["expected"]),
                  "usd_low": round(low, 4), "usd_expected": round(exp, 4), "usd_stress": round(stress, 4),
                  "token_basis": (f"measured mean over {m['n']} {model if local_mean else config.MODEL} calls ({', '.join(m['runs'][:3])})" if m and m["n"]
                                  else (m["runs"][0] if m else "estimated input, <=600 output (no measurement)"))})
        totals["low"] += low
        totals["expected"] += exp
        totals["stress"] += stress
        totals["calls"] += r["calls"]
        totals["attempts_expected"] += r["calls"] * factor
        for k in ("tokens_in_expected", "tokens_out_expected", "reasoning_expected"):
            totals[k] += r[k]
        out_rows.append(r)
    return {"rows": out_rows, "totals": {k: round(v, 4) if isinstance(v, float) else v for k, v in totals.items()}}


def stress_case_reservation(model: str, input_bound: int, max_output: int) -> float:
    return upper_cost_usd(model, input_bound, max_output)


# ---------------------------------------------------------------------------
# Route comparison (original pipeline vs proposed selective routes)
# ---------------------------------------------------------------------------


def load_planned(run_dir: Path) -> list[dict]:
    """First-occurrence planned requests of a --plan-cost run."""
    from usage import load_records

    out = []
    for r in load_records(Path(run_dir) / "usage.jsonl"):
        if r.kind == "planned":
            info = json.loads(r.note or "{}")
            out.append({"task": r.task, "provider": r.provider, "model": r.model, "input_bound": info.get("input_bound", 0),
                        "images": info.get("images", 0), "max_output": info.get("max_output", 0),
                        "schema_prompt_chars": info.get("schema_prompt_chars", 0), "input_guess": info.get("input_guess"), "case_id": r.case_id})
    return out


def _mean_bound(planned: list[dict], task: str) -> dict:
    xs = [p for p in planned if p["task"] == task]
    if not xs:
        return {}
    n = len(xs)
    return {"input_bound": round(sum(p["input_bound"] for p in xs) / n), "max_output": round(sum(p["max_output"] for p in xs) / n),
            "schema_prompt_chars": round(sum(p.get("schema_prompt_chars", 0) for p in xs) / n),
            "images": round(sum(p.get("images", 0) for p in xs) / n)}


def all_text_counts(which: str = "scored") -> dict[str, int]:
    """Distinct (field, text) pairs over every dated text, as the original pipeline extracted them (no relevance
    filter, no local route)."""
    import terms
    from repository import Repository

    repo = Repository()
    pairs: set[tuple[str, str]] = set()
    for req in repo.load_requests(which):
        ev = repo.gather(req)
        for _sid, field, text in repo.case_texts(ev):
            if text and text.strip():
                pairs.add((field, text))
    counts: dict[str, int] = defaultdict(int)
    for field, _ in pairs:
        counts[terms.task_for(field)] += 1
    return dict(counts)


def _swap_text_provider(planned: list[dict], provider: str) -> list[dict]:
    spec = config.PROVIDERS[provider]
    caps = config.MAX_TOKENS_BY_PROVIDER.get(provider, {})
    out = []
    for p in planned:
        if p["task"].startswith("vision"):
            out.append(p)
            continue
        q = dict(p, provider=provider, model=spec["model"])
        q["max_output"] = caps.get(p["task"]) or config.MAX_TOKENS.get(p["task"], p["max_output"])
        if spec["api"] != "converse":
            # Structured outputs: no schema prompt text on top of the measured means. The bound keeps the schema
            # (it may still be billed as input), matching the live ledger.
            q["schema_prompt_chars"] = 0
        out.append(q)
    return out


def compare_routes(scored_plan: Path, samples_plan: Path, scored_cases: int = 500) -> dict[str, Any]:
    """Original vs proposed routes for the scored run, from plan runs plus labelled extrapolations.

    * Proposed: the planned requests of ``scored_plan`` (text and vision on Nova 2 Lite) plus write.answers
      extrapolated from the sample plan's rate, because no scored question has a validated result to drive it.
    * Original: every distinct dated text through the model and one full draft per request with the measured
      repair rate; the same vision work as planned.
    Each route is priced with Nova 2 Lite and with Ergo 1.0 as the text model (vision stays on Nova).
    """
    planned = load_planned(scored_plan)
    sample = load_planned(samples_plan)
    sample_cases = json.loads((Path(samples_plan) / "plan.json").read_text(encoding="utf-8"))["cases"]
    wa = [p for p in sample if p["task"] == "write.answers"]
    extra_answers = []
    if not wa:
        raise ValueError("No sample answers available for extrapolation. Use a sample plan with --shadow-namespace dev.")
    b = _mean_bound(sample, "write.answers")
    n = round(scored_cases * len(wa) / sample_cases)
    extra_answers.append({"task": "write.answers", "provider": wa[0]["provider"], "model": wa[0]["model"], "calls": n,
                              "estimated": True, **b})
    vision = [p for p in planned if p["task"].startswith("vision")]
    counts = all_text_counts("scored")
    original = []
    for task, n in sorted(counts.items()):
        b = _mean_bound(planned, task) or _mean_bound(sample, task)
        original.append({"task": task, "provider": "nova", "model": config.PROVIDERS["nova"]["model"], "calls": n,
                         "estimated": True, **b})
    wb = _mean_bound(sample, "write.answers")
    original.append({"task": "write", "provider": "nova", "model": config.PROVIDERS["nova"]["model"], "calls": scored_cases,
                     "estimated": True, **{**wb, "max_output": config.MAX_TOKENS.get("write", 2200)}})
    original += vision
    means = measured_means()
    routes = {
        "original_nova": original,
        "original_ergo": _swap_text_provider(original, "ergo"),
        "proposed_nova": planned + extra_answers,
        "proposed_ergo": _swap_text_provider(planned + extra_answers, "ergo"),
    }
    results = {k: estimate(v, means) for k, v in routes.items()}
    results["proposed_flex"] = estimate(routes["proposed_nova"], means, nova_tier="flex")
    return {"routes": results, "all_text_counts": counts, "nova_rates": config.NOVA_RATES,
            "sample_cases": sample_cases, "write_answers_rate": f"{len(wa)}/{sample_cases} sample cases",
            "scored_plan": str(scored_plan), "samples_plan": str(samples_plan)}


def _md(cmp: dict) -> str:
    names = {"original_nova": "Original, Nova text", "original_ergo": "Original, Ergo text",
             "proposed_nova": "Proposed, Nova Standard", "proposed_flex": "Proposed, Nova Flex", "proposed_ergo": "Proposed, Ergo text"}
    L = ["# Cost comparison for the 500 scored requests (planning only, nothing sent)", "",
         f"Scored plan: `{cmp['scored_plan']}`; sample plan: `{cmp['samples_plan']}`. write.answers is extrapolated at "
         f"{cmp['write_answers_rate']}. Rows marked * are extrapolated, not counted.", "",
         "Stress uses two reservations per item at Standard rates. Larger repairs, retries and additional work "
         "can exceed it. The expected cost assumes the requested tier is served. "
         "Kiro IDE credits are separate. Question-dependent vision remains uncertain.", "",
         "| Route | Calls | Expected attempts | Input tokens | Output tokens | of which reasoning | USD low | USD expected | USD stress |",
         "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for k, est in cmp["routes"].items():
        t = est["totals"]
        L.append(f"| {names[k]} | {t['calls']:,} | {t['attempts_expected']:,.0f} | {t['tokens_in_expected']:,} | "
                 f"{t['tokens_out_expected']:,} | {t['reasoning_expected']:,} | {t['low']:.2f} | {t['expected']:.2f} | {t['stress']:.2f} |")
    for k, est in cmp["routes"].items():
        L += ["", f"## {names[k]}", "", "| Task | Model | Calls | Mean in | Mean out | Repair factor | USD expected | USD stress |",
              "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for r in est["rows"]:
            L.append(f"| {r['task']}{' *' if r.get('estimated') else ''} | {r['model'].split('.', 2)[-1]} | {r['calls']:,} | "
                     f"{r.get('mean_input', '')} | {r.get('mean_output', '')} | {r.get('repair_factor', '')} | "
                     f"{r.get('usd_expected', '')} | {r.get('usd_stress', '')} |")
    return "\n".join(L) + "\n"


if __name__ == "__main__":  # pragma: no cover - CLI
    import argparse

    ap = argparse.ArgumentParser(description="Offline cost comparison from --plan-cost runs (sends nothing)")
    ap.add_argument("--scored-plan", required=True)
    ap.add_argument("--samples-plan", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    res = compare_routes(config.RUNS_DIR / a.scored_plan, config.RUNS_DIR / a.samples_plan)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    out.write_text(_md(res), encoding="utf-8", newline="\n")
    print(out)
