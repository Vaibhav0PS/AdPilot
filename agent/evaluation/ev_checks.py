"""Per-row checks. Every check returns ``ev_common.result`` dicts with the
recomputed value and the reason, grouped into evidence / reasoning / decision /
format / trace areas. Nothing here trusts the agent: values are recomputed from
``ev_data.Case`` (raw records at the cutoff) and only compared afterwards.
"""
from __future__ import annotations

import itertools
import re
from fractions import Fraction
from typing import Any, Optional

from ev_common import (
    FAIL, INFO, JSON_COLUMNS, PASS, REVIEW, SKIP, WARN, ID_RE, cents_of, close_to, compact_dumps,
    decimal_of, fmt_frac, fraction_of, id_prefix, is_two_dp, iter_strings, meets_limit, num_key, pct,
    result, strict_json_loads, time_ranges, usd,
)
from ev_data import (
    Case, Dataset, block_price, current_limit, select_outcome, select_secondary, served_window, to_int_or_none,
)
from ev_trace import exclusions, row_hash_candidates, selected_ids, source_texts, step, steps, trace_row, iter_rules, iter_quotes, rule_source, text_items

LATE_OK_WORDS = ("after the cutoff", "after cutoff", "post-cutoff", "after as_of", "not visible", "not yet", "arrives",
                 "arrive", "late", "future", "excluded", "not used", "ignored", "will ", "due ", "lands", "published after",
                 "after the decision", "too late", "next window", "pending")
_MONTHS = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
TEST_DEADLINE_RE = re.compile(
    r"\b(?:report|settle|settled result|result)\w*\b[^.?!]{0,40}?\bby (?:" + _MONTHS + r"\.?\s+\d{1,2}|\d{4}-\d{2}-\d{2})"
    r"|\b" + _MONTHS + r"\.?\s+\d{1,2} result deadline\b", re.I)
REQUIREMENT_RE = re.compile(
    r"\b(requires?|required|must|needs?|cleared only|only cleared|cleared for|not approved|is excluded|are excluded|excluded from|"
    r"do not ship|accepts exactly|not the accepted|does not satisfy|caption-only|text only|no attached|only for)\b", re.I)


# ---------------------------------------------------------------------------
# Format
# ---------------------------------------------------------------------------

def parse_cells(cells: dict) -> tuple[list[dict], dict]:
    out: list[dict] = []
    parsed: dict[str, Any] = {}
    problems: list[str] = []
    for col in JSON_COLUMNS:
        raw = cells.get(col)
        if raw is None:
            problems.append(f"{col}: missing")
            parsed[col] = None
            continue
        if "\n" in raw or "\r" in raw:
            problems.append(f"{col}: JSON spans several lines")
        try:
            val = strict_json_loads(raw)
        except ValueError as exc:
            problems.append(f"{col}: invalid JSON ({str(exc)[:80]})")
            parsed[col] = None
            continue
        if not isinstance(val, list):
            problems.append(f"{col}: not a JSON array")
            parsed[col] = None
            continue
        bad = [i for i, x in enumerate(val) if not isinstance(x, dict)]
        if bad:
            problems.append(f"{col}: items {bad[:5]} are not objects")
        compacts = {compact_dumps(val), compact_dumps(val, ensure_ascii=True)}
        if raw not in compacts:
            problems.append(f"{col}: not compact single-line JSON")
        parsed[col] = val
    out.append(result("format.json_cells", "format", FAIL if problems else PASS,
                      "; ".join(problems) if problems else "all five *_json cells parse as compact arrays of objects",
                      recomputed={c: (len(parsed[c]) if isinstance(parsed[c], list) else None) for c in JSON_COLUMNS}))
    un = cells.get("unallocated_budget_usd")
    d = decimal_of(un) if isinstance(un, str) and un.strip() and not un.strip().startswith("$") else None
    if d is None:
        out.append(result("format.unallocated", "format", FAIL, f"unallocated_budget_usd {un!r} is not a plain number"))
    else:
        out.append(result("format.unallocated", "format", PASS, f"unallocated_budget_usd {un!r} is numeric"))
    rat = (cells.get("rationale") or "").strip()
    out.append(result("format.rationale", "format", PASS if rat else WARN,
                      "rationale present" if rat else "rationale is empty"))
    return out, parsed


# ---------------------------------------------------------------------------
# Budget, eligibility and caps
# ---------------------------------------------------------------------------

def allocation_lines(parsed: dict) -> tuple[list[dict], list[str]]:
    """[{ad, scope, cents, raw}] and structural problems."""
    lines, problems = [], []
    for i, a in enumerate(parsed.get("allocations_json") or []):
        if not isinstance(a, dict):
            continue
        ad = a.get("ad_variant_id")
        scope = a.get("scope")
        sid = scope.get("scope_id") if isinstance(scope, dict) else None
        amt = a.get("allocation_usd")
        if not isinstance(ad, str) or not ad:
            problems.append(f"line {i}: ad_variant_id missing")
        if not isinstance(sid, str) or not sid:
            problems.append(f"line {i}: scope.scope_id missing")
        if isinstance(amt, bool) or not isinstance(amt, (int, float)):
            problems.append(f"line {i}: allocation_usd {amt!r} is not a JSON number")
            cents = None
        else:
            cents, why = cents_of(amt)
            if why:
                problems.append(f"line {i}: allocation_usd {amt!r} {why}")
            if cents is not None and cents <= 0:
                problems.append(f"line {i}: allocation_usd {amt!r} is not positive")
        lines.append({"i": i, "ad": ad, "scope": sid, "cents": cents, "raw": amt})
    return lines, problems


def check_budget(case: Case, cells: dict, parsed: dict) -> list[dict]:
    out = []
    lines, problems = allocation_lines(parsed)
    seen: dict[tuple, int] = {}
    for ln in lines:
        k = (ln["ad"], ln["scope"])
        if k in seen:
            problems.append(f"duplicate line for {ln['ad']} in {ln['scope']}")
        seen[k] = 1
    out.append(result("budget.lines", "decision", FAIL if problems else PASS,
                      "; ".join(problems) if problems else f"{len(lines)} allocation line(s), positive cent amounts, no duplicates",
                      recomputed=[{"ad": l["ad"], "scope": l["scope"], "cents": l["cents"]} for l in lines]))
    un_cents, why = cents_of(cells.get("unallocated_budget_usd"))
    alloc = sum(l["cents"] or 0 for l in lines)
    if case.budget_cents is None:
        out.append(result("budget.sum", "decision", FAIL, "request budget_usd is not numeric"))
        return out
    if un_cents is None or why:
        out.append(result("budget.sum", "decision", FAIL,
                          f"unallocated {cells.get('unallocated_budget_usd')!r} is not an exact cent amount ({why})",
                          recomputed={"budget_cents": case.budget_cents, "allocated_cents": alloc}))
        return out
    issues = []
    if un_cents < 0:
        issues.append(f"unallocated {usd(un_cents)} is negative")
    if alloc + un_cents != case.budget_cents:
        issues.append(f"allocated {usd(alloc)} + unallocated {usd(un_cents)} = {usd(alloc + un_cents)} != budget {usd(case.budget_cents)}")
    out.append(result("budget.sum", "decision", FAIL if issues else PASS,
                      "; ".join(issues) if issues else f"{usd(alloc)} allocated + {usd(un_cents)} unallocated = budget {usd(case.budget_cents)}",
                      recomputed={"budget_cents": case.budget_cents, "allocated_cents": alloc, "unallocated_cents": un_cents,
                                  "expected_unallocated_cents": case.budget_cents - alloc}))
    return out


def check_eligibility(ds: Dataset, case: Case, parsed: dict) -> list[dict]:
    lines, _ = allocation_lines(parsed)
    scope_p, ad_p, del_p = [], [], []
    for ln in lines:
        ad, sid = ln["ad"], ln["scope"]
        srow = ds.scopes.get(sid)
        if srow is None:
            scope_p.append(f"{sid}: unknown scope")
        elif srow["case_id"] != case.case_id:
            scope_p.append(f"{sid}: belongs to {srow['case_id'] or 'peer/no case'}, not {case.case_id}")
        elif srow["eligible"] != 1:
            scope_p.append(f"{sid}: eligible={srow['eligible']}")
        arow = ds.ads.get(ad)
        if arow is None:
            ad_p.append(f"{ad}: unknown ad")
        elif arow["ad_source"] != "campaign":
            ad_p.append(f"{ad}: ad_source={arow['ad_source']} ({arow['brand']}) is never fundable")
        elif arow["campaign_id"] != case.campaign_id:
            ad_p.append(f"{ad}: campaign {arow['campaign_id']} != {case.campaign_id}")
        dels = [d for d in ds.deliveries_by_scope.get(sid, []) if d["ad_id"] == ad]
        ok = [d for d in dels if d["delivery_date"] <= case.as_of]
        if not ok:
            del_p.append(f"{ad} in {sid}: no delivery on or before {case.as_of}" + (f" (only {', '.join(d['delivery_id'] + ' ' + d['delivery_date'] for d in dels)})" if dels else ""))
    n = len(lines)
    return [
        result("eligibility.scope", "evidence", FAIL if scope_p else PASS,
               "; ".join(scope_p) if scope_p else f"{n} funded scope(s) belong to {case.case_id} and are eligible"),
        result("eligibility.ad", "evidence", FAIL if ad_p else PASS,
               "; ".join(ad_p) if ad_p else f"funded ads are {case.campaign_id} campaign ads (no peers)"),
        result("eligibility.delivery", "evidence", FAIL if del_p else PASS,
               "; ".join(del_p) if del_p else "each funded (ad, scope) has its own delivery by the cutoff"),
    ]


def check_caps(ds: Dataset, case: Case, parsed: dict) -> list[dict]:
    lines, _ = allocation_lines(parsed)
    out = []
    by_scope: dict[str, int] = {}
    for ln in lines:
        if ln["cents"] is None:
            continue
        by_scope[ln["scope"]] = by_scope.get(ln["scope"], 0) + ln["cents"]
    sp, srec = [], {}
    for sid, tot in by_scope.items():
        srow = ds.scopes.get(sid)
        if srow is None or srow["max_spend_usd"] is None:
            srec[sid] = {"total_cents": tot, "max_cents": None}
            continue
        mx = cents_of(srow["max_spend_usd"])[0]
        srec[sid] = {"total_cents": tot, "max_cents": mx}
        if tot > mx:
            sp.append(f"{sid}: {usd(tot)} > scope max_spend {usd(mx)} (over by {usd(tot - mx)})")
    out.append(result("caps.scope", "decision", FAIL if sp else PASS,
                      "; ".join(sp) if sp else "per-scope totals within scope max_spend_usd", recomputed=srec))
    ap, closed, blocks, arec = [], [], [], {}
    for ln in lines:
        if ln["cents"] is None:
            continue
        lim, hist = current_limit(ds.limits_by_pair.get((ln["scope"], ln["ad"]), []), case.as_of)
        if lim is None:
            arec[f"{ln['ad']}|{ln['scope']}"] = {"limit": None}
            continue
        mx = None if lim["max_spend_usd"] is None else cents_of(lim["max_spend_usd"])[0]
        cap = lim["remaining_capacity"]
        arec[f"{ln['ad']}|{ln['scope']}"] = {"limit": lim["limit_id"], "max_cents": mx, "remaining_capacity": cap,
                                             "effective_on": lim["effective_on"], "reported_on": lim["reported_on"],
                                             "older_visible": [h["limit_id"] for h in hist[:-1]]}
        if mx == 0:
            closed.append(f"{ln['ad']} in {ln['scope']}: current {lim['limit_id']} max_spend $0")
        elif cap == 0:
            closed.append(f"{ln['ad']} in {ln['scope']}: current {lim['limit_id']} remaining_capacity 0")
        elif mx is not None and ln["cents"] > mx:
            ap.append(f"{ln['ad']} in {ln['scope']}: {usd(ln['cents'])} > {lim['limit_id']} max_spend {usd(mx)} (over by {usd(ln['cents'] - mx)})")
        bp = block_price(lim)
        if bp is not None and ln["cents"] != bp:
            blocks.append(f"{ln['ad']} in {ln['scope']}: {usd(ln['cents'])} but {lim['limit_id']} is an indivisible block of {usd(bp)}")
    out.append(result("caps.ad_limit", "decision", FAIL if ap else PASS,
                      "; ".join(ap) if ap else "each (scope, ad) within its current ad limit (capacity is a quantity, never USD)",
                      recomputed=arec))
    out.append(result("caps.closed", "decision", FAIL if closed else PASS,
                      "; ".join(closed) if closed else "no spend on closed placements (max_spend 0 / remaining_capacity 0)"))
    out.append(result("caps.block", "decision", FAIL if blocks else PASS,
                      "; ".join(blocks) if blocks else "indivisible blocks funded at exactly their price or not at all"))
    shp, shrec = [], []
    for cap in case.terms.shared_caps:
        if cap.active is None:
            shrec.append({"members": cap.members, "active": None, "versions": [v.text for v in cap.versions]})
            continue
        members = set(cap.members)
        tot = sum(l["cents"] or 0 for l in lines if (not members or l["ad"] in members)
                  and (not cap.scope_ids or l["scope"] in cap.scope_ids))
        shrec.append({"members": cap.members, "scopes": cap.scope_ids, "active_cents": cap.active.amount_cents,
                      "active_quote": cap.active.text, "active_span": [cap.active.start, cap.active.end],
                      "superseded": [v.text for v in cap.versions if v is not cap.active], "total_cents": tot})
        if tot > cap.active.amount_cents:
            shp.append(f"shared cap on {', '.join(cap.members) or 'all ads'}: {usd(tot)} > {usd(cap.active.amount_cents)} "
                       f"(“{cap.active.text}”; over by {usd(tot - cap.active.amount_cents)})")
    if case.terms.shared_caps:
        out.append(result("caps.shared", "decision", FAIL if shp else PASS,
                          "; ".join(shp) if shp else "allocations within the current shared cap stated in the question",
                          recomputed=shrec))
    else:
        out.append(result("caps.shared", "decision", SKIP, "no shared cap stated in the question"))
    tp = []
    funded_blocks = [l for l in lines if l["cents"] and case.pairs.get((l["ad"], l["scope"])) and case.pairs[(l["ad"], l["scope"])].block_price_cents is not None]
    if case.terms.max_blocks is not None and len(funded_blocks) > case.terms.max_blocks:
        tp.append(f"{len(funded_blocks)} blocks funded but the question allows {case.terms.max_blocks} (“{case.terms.max_blocks_text}”)")
    if case.terms.max_lines is not None and len([l for l in lines if l["cents"]]) > case.terms.max_lines:
        tp.append(f"{len(lines)} lines funded but the question allows {case.terms.max_lines} (“{case.terms.max_lines_text}”)")
    if case.terms.max_blocks is not None or case.terms.max_lines is not None:
        out.append(result("caps.booking_terms", "decision", FAIL if tp else PASS,
                          "; ".join(tp) if tp else "booking-count terms in the question respected"))
    return out


# ---------------------------------------------------------------------------
# Evidence at the cutoff
# ---------------------------------------------------------------------------

def check_funded_evidence(case: Case, parsed: dict) -> list[dict]:
    lines, _ = allocation_lines(parsed)
    probs, warns, rec = [], [], {}
    for ln in lines:
        p = case.pairs.get((ln["ad"], ln["scope"]))
        if p is None:
            continue
        info = {"deliveries": [d.delivery_id for d in p.deliveries], "outcome_status": p.outcome_status, "count": p.count,
                "outcome_reports": [d.outcome.report_id for d in p.deliveries], "secondary_status": p.sec_status,
                "secondary": f"{p.sec_num}/{p.sec_den}" if p.sec_status == "confirmed" else None,
                "secondary_reports": [d.secondary.report_id for d in p.deliveries], "meets_limit": p.meets}
        if p.authorization:
            info["authorization_bound"] = p.authorization
        for blocker in p.blockers:
            if blocker.startswith("placement_conflict:"):
                probs.append(f"{p.ad_id}/{p.scope_id} {blocker}")
        if "played_window_exceeds_slot" in p.blockers:
            probs.append(f"{p.ad_id} exceeds the currently signed video slot")
        rec[f"{p.ad_id}|{p.scope_id}"] = info
        ev_block = [b for b in p.blockers if b.startswith(("outcome_", "secondary_", "zero_outcomes", "below_min"))]
        if ev_block and len(p.deliveries) > 1:
            singles = [d for d in p.deliveries if d.outcome.status == "confirmed" and d.outcome.count
                       and (case.terms.min_outcomes is None or d.outcome.count >= case.terms.min_outcomes)
                       and d.secondary.status == "confirmed" and case.sec_limit is not None
                       and meets_limit(d.secondary.numerator, d.secondary.denominator, case.sec_op, case.sec_limit)]
            if singles:
                warns.append(f"{p.ad_id}/{p.scope_id}: pooled deliveries are {', '.join(ev_block)}, but "
                             f"{', '.join(d.delivery_id for d in singles)} alone is settled and passes; check the pooling rule")
                continue
        for b in ev_block:
            if b == "secondary_live_audit":
                probs.append(f"{p.ad_id} lacks an independently verified zero live-mode count")
            elif b == "secondary_worst_case":
                probs.append(f"{p.ad_id} exceeds the routing ceiling in the worst case")
            elif b == "outcome_pending":
                probs.append(f"{p.ad_id}/{p.scope_id}: qualifying outcome pending at {case.as_of} ({', '.join(str(d.outcome.report_id) for d in p.deliveries)}) — pending is not zero")
            elif b == "outcome_unavailable":
                probs.append(f"{p.ad_id}/{p.scope_id}: no qualifying {case.success_event} report by {case.as_of}")
            elif b == "zero_outcomes":
                probs.append(f"{p.ad_id}/{p.scope_id}: confirmed qualifying count is 0")
            elif b == "below_min_outcomes":
                probs.append(f"{p.ad_id}/{p.scope_id}: {p.count} confirmed outcomes < required {case.terms.min_outcomes} (“{case.terms.min_outcomes_text}”)")
            elif b == "secondary_pending":
                probs.append(f"{p.ad_id}/{p.scope_id}: {case.sec_metric} pending at {case.as_of}")
            elif b == "secondary_unavailable":
                probs.append(f"{p.ad_id}/{p.scope_id}: no usable {case.sec_metric} report by {case.as_of}")
            elif b == "secondary_fail":
                probs.append(f"{p.ad_id}/{p.scope_id}: {case.sec_metric} {p.sec_num}/{p.sec_den} = {float(pct(p.sec_num, p.sec_den)):.2f}% fails {case.sec_op} {fmt_frac(case.sec_limit)}%")
            elif b == "secondary_unchecked":
                probs.append(f"{p.ad_id}/{p.scope_id}: secondary limit could not be evaluated")
    return [result("evidence.funded", "evidence", FAIL if probs else (WARN if warns else PASS),
                   "; ".join(probs + warns) if (probs or warns) else "every funded placement has a confirmed positive qualifying count and a confirmed secondary that meets the limit at the cutoff",
                   recomputed=rec)]


def _cited(parsed: dict) -> list[tuple[str, str, str]]:
    """(source_id, detail, where) for explicit source citations."""
    out = []
    for e in parsed.get("evidence_refs_json") or []:
        if isinstance(e, dict):
            out.append((str(e.get("source_id") or ""), str(e.get("detail") or ""), "evidence_refs_json"))
    for col in ("decision_metrics_json", "creative_recommendations_json", "comparisons_json"):
        for item in parsed.get(col) or []:
            if not isinstance(item, dict):
                continue
            for key in ("source_id", "report_id"):
                if isinstance(item.get(key), str) and item.get(key):
                    out.append((item[key], "", col))
            for key in ("source_ids", "evidence", "report_ids"):
                for v in item.get(key) or [] if isinstance(item.get(key), list) else []:
                    if isinstance(v, str):
                        out.append((v, "", col))
    return out


def _is_peer_record(ds: Dataset, kind: Optional[str], row: Optional[dict]) -> bool:
    """True for peer ads and records hanging off a peer ad's delivery (benchmark context only)."""
    if not row:
        return False
    if kind == "ad":
        return row["ad_source"] == "peer"
    did = row.get("delivery_id") if kind in ("outcome_report", "secondary_report", "video_segment", "delivery") else None
    if did:
        d = ds.deliveries.get(did)
        a = ds.ads.get(d["ad_id"]) if d else None
        return bool(a and a["ad_source"] == "peer")
    return False


def check_citations(ds: Dataset, case: Case, parsed: dict, cells: dict) -> list[dict]:
    fails, warns, rec = [], [], []
    for sid, detail, where in _cited(parsed):
        kind, row = ds.record(sid)
        if kind is None:
            fails.append(f"{where}: cited source {sid!r} does not exist")
            continue
        date = ds.record_date(kind, row)
        entry = {"source_id": sid, "kind": kind, "date": date}
        if date and date > case.as_of:
            dlow = detail.lower()
            if any(w in dlow for w in LATE_OK_WORDS) or date in detail:
                entry["late_acknowledged"] = True
            else:
                fails.append(f"{where}: {sid} ({kind}) is dated {date}, after as_of {case.as_of}, and the detail does not say so")
        if sid.split("/")[0] not in case.linked_ids and kind not in ("case", "campaign", "brief", "arm"):
            if _is_peer_record(ds, kind, row):
                entry["peer_context"] = True
            else:
                warns.append(f"{sid} is not linked to {case.case_id}'s scopes, deliveries, named records or comparisons")
        if kind == "case" and sid != case.case_id:
            warns.append(f"cites another request {sid}")
        rec.append(entry)
    # IDs mentioned in prose and JSON strings must exist.
    prose_bad = set()
    for col, val in parsed.items():
        for s in iter_strings(val or []):
            for m in ID_RE.findall(s):
                if ds.record(m)[0] is None:
                    prose_bad.add(m)
    for m in ID_RE.findall(cells.get("rationale") or ""):
        if ds.record(m)[0] is None:
            prose_bad.add(m)
    if prose_bad:
        fails.append(f"IDs mentioned in the row do not exist: {', '.join(sorted(prose_bad, key=num_key))}")
    status = FAIL if fails else (WARN if warns else PASS)
    return [result("evidence.citations", "evidence", status,
                   "; ".join(fails + warns) if (fails or warns) else f"{len(rec)} cited source(s) exist and are visible by {case.as_of}",
                   recomputed=rec)]


def check_creative_requirements(ds: Dataset, case: Case, parsed: dict, trace: Optional[dict]) -> list[dict]:
    lines, _ = allocation_lines(parsed)
    reqs = []
    for ln in lines:
        p = case.pairs.get((ln["ad"], ln["scope"]))
        if not p or not p.limit or not p.limit["reason"]:
            continue
        # Quoted test setup, capacity and timing belong to feasibility, not artwork.
        visual_terms = re.sub(r"[^.]*\b(?:each arm|per arm|report days|test slot|experiment readout)\b[^.]*\.", "",
                              p.limit["reason"], flags=re.I)
        if REQUIREMENT_RE.search(visual_terms) and p.block_price_cents is None:
            reqs.append(p)
    if not reqs:
        return [result("evidence.creative_requirements", "evidence", SKIP, "no creative requirement on the current limits of funded placements")]
    if trace is None:
        return [result("evidence.creative_requirements", "evidence", WARN,
                       "funded placements carry creative requirements on their current limit; cannot verify without a trace: "
                       + "; ".join(f"{p.ad_id}/{p.scope_id} {p.limit['limit_id']}: “{p.limit['reason'][:140]}”" for p in reqs))]
    rq = step(trace, "requirements") or {}
    checks = [c for c in rq.get("checks") or [] if isinstance(c, dict)]
    fails, reviews, oks = [], [], []
    for p in reqs:
        lid = p.limit["limit_id"]
        mine = [c for c in checks if str(c.get("rule_id") or "").split("#")[0] == lid
                or (c.get("ad_id") == p.ad_id and c.get("scope_id") in (p.scope_id, None))]
        if not mine:
            reviews.append(f"{p.ad_id}/{p.scope_id}: no requirement check recorded for {lid} (“{p.limit['reason'][:120]}”)")
        elif any(c.get("satisfied") is False for c in mine):
            fails.append(f"{p.ad_id}/{p.scope_id}: trace records {lid} requirement as not satisfied but the placement is funded")
        elif all(c.get("satisfied") is True for c in mine):
            oks.append(f"{p.ad_id}/{p.scope_id} {lid}")
        else:
            reviews.append(f"{p.ad_id}/{p.scope_id}: requirement {lid} unresolved in trace")
    status = FAIL if fails else (REVIEW if reviews else PASS)
    return [result("evidence.creative_requirements", "evidence", status,
                   "; ".join(fails + reviews) if (fails or reviews) else "creative requirements verified in trace: " + ", ".join(oks))]


# ---------------------------------------------------------------------------
# Decision metrics
# ---------------------------------------------------------------------------

def _net_values(case: Case, ad_id: str, spend: int, count: int) -> list[Fraction]:
    """Plausible net-value readings in USD (unit value x count - incentives - spend)."""
    vals = []
    units = []
    if ad_id in case.terms.contributions:
        units.append(case.terms.contributions[ad_id])
    if case.outcome_value_cents is not None:
        units.append(case.outcome_value_cents)
    for u in units:
        vals.append(Fraction(u * count - spend, 100))
        if case.incentive_cents:
            vals.append(Fraction((u - case.incentive_cents) * count - spend, 100))
    return vals


def _metric_mismatches(case: Case, item: dict, alt: dict, ad_id: str) -> tuple[list[str], list[str], dict]:
    fails, warns, recomputed = [], [], {}
    prim = item.get("primary") if isinstance(item.get("primary"), dict) else {}
    sec = item.get("secondary") if isinstance(item.get("secondary"), dict) else {}
    spend, count, ost = alt["spend_cents"], alt["count"], alt["outcome_status"]
    recomputed.update({"reading": alt["label"], "spend_cents": spend, "outcome_status": ost, "count": count})
    if "spend_usd" in item:
        c, _ = cents_of(item["spend_usd"])
        if c != spend:
            fails.append(f"spend_usd {item['spend_usd']} != recomputed {usd(spend)}")
    if "qualifying_outcomes" in item:
        q = item["qualifying_outcomes"]
        if ost == "confirmed":
            if q is None:
                fails.append(f"qualifying_outcomes null but the confirmed count is {count}" + (" (confirmed zero reported as null)" if count == 0 else ""))
            elif to_int_or_none(q) != count:
                fails.append(f"qualifying_outcomes {q} != recomputed {count}")
        elif q is not None:
            fails.append(f"qualifying_outcomes {q} but the count is {ost}" + (" (pending treated as zero)" if q == 0 else ""))
    pname, pstatus, pval = prim.get("name"), prim.get("status"), prim.get("value")
    if pstatus in ("projected", "partial_window"):
        warns.append(f"primary status {pstatus}: value {pval} not independently recomputed")
    else:
        if ost == "confirmed" and count == 0 and pname in ("cost_per_outcome",):
            if pval is not None:
                fails.append(f"primary cost_per_outcome {pval} but the confirmed count is 0 (undefined)")
        elif pstatus != ost:
            fails.append(f"primary status {pstatus!r} != recomputed {ost!r}")
        if ost != "confirmed":
            if pval is not None:
                fails.append(f"primary value {pval} reported for a {ost} outcome" + (" (pending treated as zero)" if pval == 0 else ""))
        elif count:
            if pname == "cost_per_outcome":
                exact = Fraction(spend, 100 * count)
                recomputed["cost_per_outcome"] = exact
                if not close_to(pval, exact):
                    fails.append(f"cost_per_outcome {pval} != {usd(spend)}/{count} = {float(exact):.4f}")
                elif not is_two_dp(pval):
                    warns.append(f"cost_per_outcome {pval} not rounded to 0.01")
            elif pname in ("max_confirmed_outcomes", "confirmed_outcomes", "qualifying_outcomes"):
                recomputed["outcomes"] = count
                if to_int_or_none(pval) != count:
                    fails.append(f"{pname} {pval} != recomputed count {count}")
            elif pname == "net_value":
                cands = _net_values(case, ad_id, spend, count)
                recomputed["net_value_candidates"] = cands
                if not cands:
                    warns.append("net_value reported but no unit value is available to recompute it")
                elif not any(close_to(pval, c) for c in cands):
                    warns.append(f"net_value {pval} matches none of {', '.join(f'{float(c):.2f}' for c in cands)}")
            elif pname is not None:
                warns.append(f"primary metric {pname!r} not independently recomputed")
    # secondary
    if sec:
        sname = sec.get("name")
        sst, sval = sec.get("status"), sec.get("value")
        num, den, sstatus = alt["sec_num"], alt["sec_den"], alt["sec_status"]
        if sname and sname != case.sec_metric:
            warns.append(f"secondary name {sname!r} differs from the request metric {case.sec_metric!r}; not recomputed")
            return fails, warns, recomputed
        recomputed.update({"secondary_status": sstatus, "secondary": f"{num}/{den}" if sstatus == "confirmed" else None})
        if sst != sstatus:
            fails.append(f"secondary status {sst!r} != recomputed {sstatus!r}")
        if sstatus == "confirmed":
            exact = pct(num, den)
            recomputed["secondary_pct"] = exact
            if sval is None:
                fails.append(f"secondary value null but {num}/{den} is confirmed" + (" (confirmed zero reported as null)" if num == 0 else ""))
            elif not close_to(sval, exact):
                fails.append(f"secondary {sval}% != {num}/{den} = {float(exact):.4f}%")
            if "numerator" in sec and to_int_or_none(sec.get("numerator")) != num:
                fails.append(f"secondary numerator {sec.get('numerator')} != {num}")
            if "denominator" in sec and to_int_or_none(sec.get("denominator")) != den:
                fails.append(f"secondary denominator {sec.get('denominator')} != {den}")
        else:
            if sval is not None:
                fails.append(f"secondary value {sval} reported for a {sstatus} metric" + (" (pending treated as zero)" if sval == 0 else ""))
            if sstatus == "pending" and sec.get("numerator") == 0:
                fails.append("secondary numerator 0 for a pending report (pending treated as zero)")
        if "operator" in sec and sec.get("operator") != case.sec_op:
            fails.append(f"operator {sec.get('operator')!r} != request {case.sec_op!r}")
        if "limit" in sec:
            lf = fraction_of(sec.get("limit"))
            if lf != case.sec_limit:
                fails.append(f"limit {sec.get('limit')} != request {fmt_frac(case.sec_limit)}")
        expected = meets_limit(num, den, case.sec_op, case.sec_limit) if sstatus == "confirmed" and case.sec_limit is not None else None
        recomputed["meets_limit"] = expected
        if "meets_limit" in sec and sec.get("meets_limit") is not expected:
            fails.append(f"meets_limit {sec.get('meets_limit')} != recomputed {expected}")
    return fails, warns, recomputed


def check_metrics(ds: Dataset, case: Case, parsed: dict) -> list[dict]:
    items = [x for x in parsed.get("decision_metrics_json") or [] if isinstance(x, dict)]
    fails, warns, rec = [], [], []
    seen = set()
    for it in items:
        ad = it.get("ad_variant_id")
        sid = (it.get("scope") or {}).get("scope_id") if isinstance(it.get("scope"), dict) else None
        seen.add((ad, sid))
        p = case.pairs.get((ad, sid))
        if p is None:
            d = ds.ads.get(ad)
            warns.append(f"{ad}/{sid}: no delivery of this ad in the case scopes by the cutoff; metric not recomputed"
                         + (f" ({d['ad_source']} ad)" if d else ""))
            continue
        best = None
        for alt in p.alternatives():
            f, w, r = _metric_mismatches(case, it, alt, ad)
            if best is None or len(f) < len(best[0]):
                best = (f, w, r)
            if not f:
                break
        f, w, r = best
        rec.append({"ad": ad, "scope": sid, **r})
        fails += [f"{ad}/{sid}: {x}" for x in f]
        warns += [f"{ad}/{sid}: {x}" for x in w]
    lines, _ = allocation_lines(parsed)
    missing = [f"{l['ad']}/{l['scope']}" for l in lines if (l["ad"], l["scope"]) not in seen]
    if missing:
        warns.append(f"funded placements without a decision_metrics entry: {', '.join(missing)}")
    status = FAIL if fails else (WARN if warns else PASS)
    reason = "; ".join(fails + warns) if (fails or warns) else f"{len(items)} decision metric item(s) recomputed from raw reports; statuses and limit checks agree"
    return [result("metrics.values", "reasoning", status, reason, recomputed=rec)]


# ---------------------------------------------------------------------------
# Comparisons
# ---------------------------------------------------------------------------

def arm_metrics(ds: Dataset, case: Case, comparison_id: str, *, only_delivery=None) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in ds.ab_by_comparison.get(comparison_id, []):
        if only_delivery and r["delivery_id"] != only_delivery:
            continue
        if r["reported_on"] > case.as_of:
            continue
        a = out.setdefault(r["arm_id"], {"deliveries": [], "spend_cents": 0, "count": 0, "num": 0, "den": 0,
                                         "outcome_status": "confirmed", "sec_status": "confirmed", "ads": []})
        a["deliveries"].append(r["delivery_id"])
        d = ds.deliveries.get(r["delivery_id"])
        if not d:
            continue
        a["ads"].append(d["ad_id"])
        a["spend_cents"] += cents_of(d["spend_usd"])[0] or 0
        o = select_outcome(ds.outcomes_by_delivery.get(d["delivery_id"], []), case.success_event, case.as_of)
        s = select_secondary(ds.secondaries_by_delivery.get(d["delivery_id"], []), case.sec_metric, case.as_of)
        if o.status != "confirmed":
            a["outcome_status"] = o.status if a["outcome_status"] == "confirmed" else a["outcome_status"]
        else:
            a["count"] += o.count
        if s.status != "confirmed":
            a["sec_status"] = s.status if a["sec_status"] == "confirmed" else a["sec_status"]
        else:
            a["num"] += s.numerator
            a["den"] += s.denominator
    for a in out.values():
        vals: list[Fraction] = [Fraction(a["spend_cents"], 100)]
        if a["outcome_status"] == "confirmed":
            vals.append(Fraction(a["count"]))
            if a["count"]:
                vals.append(Fraction(a["spend_cents"], 100 * a["count"]))
                a["cpo"] = Fraction(a["spend_cents"], 100 * a["count"])
                if case.objective == "net_value" and len(set(a["ads"])) == 1:
                    vals.extend(_net_values(case, a["ads"][0], a["spend_cents"], a["count"]))
        if a["sec_status"] == "confirmed" and a["den"]:
            a["rate"] = pct(a["num"], a["den"])
            vals += [a["rate"], Fraction(a["num"]), Fraction(a["den"])]
        a["values"] = vals
    return out


_NUM_IN_TEXT = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)|(\d+(?:\.\d+)?)\s?%")


def _claimed_numbers(sentence: str) -> list[tuple[str, Fraction]]:
    out = []
    for m in _NUM_IN_TEXT.finditer(sentence):
        lit = m.group(0)
        f = fraction_of(m.group(1) or m.group(2))
        if f is not None:
            out.append((lit, f))
    return out


def _matches(f: Fraction, vals: list[Fraction]) -> bool:
    return any(abs(f - v) <= Fraction(1, 200) for v in vals)


def _check_arm_results(arms: dict, arm_results: list, where: str, singles=None) -> tuple[list[str], list[str]]:
    fails, warns = [], []
    if singles:
        seen = [d for row in arm_results if isinstance(row, dict) for d in row.get("delivery_ids", [])]
        if sorted(seen) != sorted(singles):
            fails.append(f"{where}: report every assigned delivery exactly once, with no pooling")
    for ar in arm_results:
        if not isinstance(ar, dict):
            continue
        aid = ar.get("arm_id")
        if aid not in arms:
            fails.append(f"{where}: arm_results arm {aid!r} is not a recorded arm")
            continue
        a = arms[aid]
        dels = ar.get("delivery_ids") or ar.get("deliveries")
        if singles:
            if (not isinstance(dels, list) or len(dels) != 1 or dels[0] not in a["deliveries"]
                    or ar.get("pooled") is not False):
                fails.append(f"{where}: {aid} requires separate results for assigned deliveries {a['deliveries']}")
                continue
            a = singles[dels[0]]
            if sorted(ar.get("ad_ids") or []) != sorted(a["ads"]):
                fails.append(f"{where}: {dels[0]} has the wrong ad")
        if isinstance(dels, list) and sorted(map(str, dels), key=num_key) != sorted(a["deliveries"], key=num_key):
            other = [k for k, v in arms.items() if sorted(v["deliveries"], key=num_key) == sorted(map(str, dels), key=num_key)]
            fails.append(f"{where}: {aid} lists deliveries {dels} but ab_tests assigns {a['deliveries']}" + (f" (those belong to {other[0]}: arms swapped)" if other else ""))
        sc = ar.get("spend_cents")
        if sc is None and "spend_usd" in ar:
            sc = cents_of(ar["spend_usd"])[0]
        if sc is not None and sc != a["spend_cents"]:
            fails.append(f"{where}: {aid} spend {usd(sc)} != recomputed {usd(a['spend_cents'])}")
        oc = ar.get("outcomes", ar.get("qualifying_outcomes"))
        if oc is not None and a["outcome_status"] == "confirmed" and to_int_or_none(oc) != a["count"]:
            fails.append(f"{where}: {aid} outcomes {oc} != recomputed {a['count']}")
        for key, exact_key in (("primary", "cpo"), ("secondary", "rate")):
            m = ar.get(key)
            if not isinstance(m, dict):
                continue
            v = m.get("value")
            ex = a.get(exact_key)
            if key == "primary" and m.get("name") not in (None, "cost_per_outcome"):
                continue
            if v is not None and ex is not None and not close_to(v, ex):
                swapped = [k for k, o in arms.items() if k != aid and o.get(exact_key) is not None and close_to(v, o[exact_key])]
                fails.append(f"{where}: {aid} {key} {v} != recomputed {float(ex):.2f}" + (f" (matches {swapped[0]}: swapped)" if swapped else ""))
            if key == "secondary":
                for nk, ak in (("numerator", "num"), ("denominator", "den")):
                    if nk in m and a["sec_status"] == "confirmed" and to_int_or_none(m[nk]) != a[ak]:
                        fails.append(f"{where}: {aid} secondary {nk} {m[nk]} != {a[ak]}")
    return fails, warns


def check_comparisons(ds: Dataset, case: Case, parsed: dict, cells: dict, trace: Optional[dict]) -> list[dict]:
    items = [x for x in parsed.get("comparisons_json") or [] if isinstance(x, dict)]
    out = []
    un_cents, _ = cents_of(cells.get("unallocated_budget_usd"))
    a_f, a_w, a_rec = [], [], []
    p_f, p_w, p_rec = [], [], []
    trace_items = []
    st = step(trace, "comparisons") or {}
    for t in st.get("items") or []:
        if isinstance(t, dict):
            trace_items.append(t)
    for i, it in enumerate(items):
        status = it.get("status")
        for key in ("arms", "varied", "held_fixed"):
            v = it.get(key)
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                (a_f if status == "analyzed" else p_f).append(f"comparison {i}: {key} must be a list of strings")
        if status == "analyzed":
            cid = it.get("comparison_id")
            rows = ds.ab_by_comparison.get(cid or "")
            if not rows:
                a_f.append(f"comparison {i}: {cid!r} does not exist in ab_tests")
                continue
            vis = [r for r in rows if r["reported_on"] <= case.as_of]
            if not vis:
                a_f.append(f"{cid}: every arm row is published after {case.as_of} ({', '.join(sorted({r['reported_on'] for r in rows}))})")
                continue
            recorded = sorted({r["arm_id"] for r in vis}, key=num_key)
            late_arms = sorted({r["arm_id"] for r in rows} - set(recorded), key=num_key)
            cited = []
            for a in it.get("arms") or []:
                if isinstance(a, str):
                    cited += re.findall(r"\barm_\d+\b", a)
            arms = arm_metrics(ds, case, cid)
            singles = {}
            # A named arm can contain separately eligible or pending batches.
            # Rebuild each from its own source even when the agent pooled it.
            notes = [r["assignment_method"] or "" for r in case.comparisons.get(cid, [])]
            multi_unverified = (any("assigned treatment has multiple deliveries" in n.lower() for n in notes)
                                and not any(re.search(r"disjoint|deduplicated roster|distinct eligible keys", n, re.I)
                                            for n in notes))
            if multi_unverified or any(re.search(r"repeat shoppers|no cross-list|reconcile within each delivery only|"
                             r"publisher check for both treatment batches is still open|"
                             r"automatic audience expansion replenished|unlinked roster of returning|"
                             r"cannot clear household overlap",
                             r["assignment_method"] or "", re.I) for r in case.comparisons.get(cid, [])):
                for aid, totals in arms.items():
                    for did in totals["deliveries"]:
                        singles[did] = arm_metrics(ds, case, cid, only_delivery=did)[aid]
                    # Only the separated observations may support numbers in the finding.
                    totals["values"] = [v for did in totals["deliveries"] for v in singles[did]["values"]]
            a_rec.append({"comparison_id": cid, "recorded_arms": recorded,
                          "arms": {k: {"deliveries": v["deliveries"], "spend_cents": v["spend_cents"],
                                       "outcome_status": v["outcome_status"], "count": v["count"] if v["outcome_status"] == "confirmed" else None,
                                       "secondary": f"{v['num']}/{v['den']}" if v["sec_status"] == "confirmed" else v["sec_status"],
                                       "cpo": v.get("cpo"), "rate": v.get("rate")} for k, v in arms.items()}})
            if singles:
                a_rec[-1]["separate_deliveries"] = singles
                a_rec[-1]["arms"] = {a: {"deliveries": r["deliveries"], "pooled": False} for a, r in arms.items()}
            if not cited:
                a_f.append(f"{cid}: arms {it.get('arms')} do not use the recorded arm IDs {recorded}")
            else:
                bad = [a for a in cited if a not in recorded]
                if bad:
                    a_f.append(f"{cid}: arm IDs {bad} are not recorded arms visible at the cutoff {recorded}" + (f" (late: {late_arms})" if set(bad) & set(late_arms) else ""))
                missing = [a for a in recorded if a not in cited]
                if missing:
                    a_w.append(f"{cid}: recorded arms {missing} not reported")
            if cid not in case.comparisons:
                a_w.append(f"{cid}: not linked to this case's deliveries")
            if not (it.get("finding") or "").strip():
                a_w.append(f"{cid}: no finding text")
            # structured arm results in the row and in the trace
            f, w = _check_arm_results(arms, it.get("arm_results") or [], f"{cid} row", singles)
            a_f += f
            a_w += w
            for t in trace_items:
                if t.get("comparison_id") == cid:
                    records = list(t.get("arm_results") or [])
                    if singles:
                        records.extend((t.get("extra") or {}).get("separate", []))
                    f, w = _check_arm_results(arms, records, f"{cid} trace", singles)
                    a_f += f
                    a_w += w
            # arm-attributed numbers in the finding text
            all_vals = [v for a in arms.values() for v in a["values"]]
            for x, y in itertools.permutations([] if singles else arms.values(), 2):
                for k in ("count", "cpo", "rate", "spend_cents"):
                    xv, yv = x.get(k), y.get(k)
                    if xv is None or yv is None:
                        continue
                    xv, yv = Fraction(xv), Fraction(yv)
                    if k == "spend_cents":
                        xv, yv = xv / 100, yv / 100
                    all_vals.append(abs(xv - yv))
                    if yv:
                        all_vals.append(abs(100 * (xv - yv) / yv))
            if case.sec_limit is not None:
                all_vals.append(case.sec_limit)
            if case.budget_cents is not None:
                all_vals.append(Fraction(case.budget_cents, 100))
            for s in re.split(r"(?<=[.;])\s+", it.get("finding") or ""):
                ids = set(re.findall(r"\barm_\d+\b", s))
                nums = _claimed_numbers(s)
                if len(ids) == 1:
                    aid = ids.pop()
                    if aid in arms:
                        own = arms[aid]["values"] + ([case.sec_limit] if case.sec_limit is not None else [])
                        for lit, f_ in nums:
                            if not _matches(f_, own):
                                others = [k for k, v in arms.items() if k != aid and _matches(f_, v["values"])]
                                if others:
                                    a_f.append(f"{cid}: finding attributes {lit} to {aid} but it is {others[0]}'s value (arms or rates swapped): “{s.strip()}”")
                                else:
                                    a_w.append(f"{cid}: {lit} in “{s.strip()[:120]}” does not match {aid}'s recomputed values")
                else:
                    for lit, f_ in nums:
                        if not _matches(f_, all_vals):
                            a_w.append(f"{cid}: {lit} in the finding matches no recomputed arm value")
        elif status == "proposed":
            if it.get("comparison_id") is not None:
                p_f.append(f"proposed test {i}: comparison_id must be null, got {it.get('comparison_id')!r}")
            arms_ = it.get("arms") or []
            if len(arms_) < 2:
                p_f.append(f"proposed test {i}: needs at least two arms")
            if not it.get("varied"):
                p_f.append(f"proposed test {i}: varied is empty")
            if not it.get("held_fixed"):
                p_f.append(f"proposed test {i}: held_fixed is empty")
            rule = (it.get("decision_rule") or "").strip()
            if not rule:
                p_f.append(f"proposed test {i}: decision_rule missing")
            else:
                low = rule.lower()
                sec_tokens = [t for t in re.split(r"[_\W]+", case.sec_metric.lower()) if len(t) > 3 and t not in ("rate", "share", "first", "seven", "with")]
                lim = fmt_frac(case.sec_limit).split("/")[0] if case.sec_limit is not None and case.sec_limit.denominator == 1 else None
                has_sec = any(t[:6] in low for t in sec_tokens) or (lim is not None and re.search(rf"\b{re.escape(lim)}(\.0+)?\s?%", low)) \
                    or any(w in low for w in ("secondary", "limit", "ceiling", "floor"))
                pri_tokens = [t for t in re.split(r"[_\W]+", case.success_event.lower()) if len(t) > 3]
                has_pri = any(w in low for w in ("cost", "cheaper", "per ", "more ", "outcome", "value", "contribution", "volume")) or any(t[:6] in low for t in pri_tokens)
                if not (has_sec and has_pri):
                    p_w.append(f"proposed test {i}: decision_rule does not clearly name both the primary and the secondary metric: “{rule[:160]}”")
            est = it.get("estimated_cost_usd")
            avail = it.get("available_for_test_usd")
            fits = it.get("fits_budget")
            rec = {"index": i}
            if est is not None or avail is not None or fits is not None:
                ec, _ = cents_of(est) if est is not None else (None, "")
                ac, _ = cents_of(avail) if avail is not None else (None, "")
                rec.update({"estimated_cents": ec, "available_cents": ac, "unallocated_cents": un_cents})
                if avail is not None and ac != un_cents:
                    p_f.append(f"proposed test {i}: available_for_test_usd {avail} != unallocated {usd(un_cents)} after the rollout")
                if est is not None and ec is not None and fits is not None and ac is not None:
                    exp = ec <= ac
                    rec["fits_expected"] = exp
                    if fits is not exp:
                        p_f.append(f"proposed test {i}: fits_budget {fits} but {usd(ec)} {'<=' if exp else '>'} {usd(ac)}")
                if case.terms.test_per_arm_cents is not None and ec is not None:
                    n_arms = max(2, len(arms_))
                    expected = n_arms * case.terms.test_per_arm_cents + case.terms.test_setup_cents
                    rec["expected_estimate_cents"] = expected
                    if ec != expected:
                        p_f.append(f"proposed test {i}: estimated_cost {usd(ec)} != {n_arms} x {usd(case.terms.test_per_arm_cents)}"
                                   + (f" + {usd(case.terms.test_setup_cents)} setup" if case.terms.test_setup_cents else "")
                                   + f" = {usd(expected)} (“{case.terms.test_price_text}”)")
            elif case.terms.test_per_arm_cents is not None:
                p_w.append(f"proposed test {i}: the request prices the test (“{case.terms.test_price_text}”) but no estimated_cost_usd / available_for_test_usd / fits_budget is given")
            if "fits_deadline" in it and not isinstance(it.get("fits_deadline"), bool):
                p_f.append(f"proposed test {i}: fits_deadline must be true/false")
            m = TEST_DEADLINE_RE.search(case.question)
            if m and "fits_deadline" not in it:
                p_w.append(f"proposed test {i}: the request gives a result date (“{m.group(0)}”) but fits_deadline is missing")
            if m:
                rec["deadline_text"] = m.group(0)
            p_rec.append(rec)
        else:
            a_f.append(f"comparison {i}: status {status!r} is neither analyzed nor proposed")
    if any(x.get("status") == "analyzed" for x in items):
        out.append(result("comparisons.analyzed", "reasoning", FAIL if a_f else (WARN if a_w else PASS),
                          "; ".join(a_f + a_w) if (a_f or a_w) else "analyzed comparisons exist by the cutoff and use the recorded arms",
                          recomputed=a_rec))
    else:
        reason = "no analyzed comparison reported"
        st_ = SKIP
        vis_comps = [c for c, rows in case.comparisons.items() if any(r["reported_on"] <= case.as_of for r in rows)]
        if vis_comps and re.search(r"\b(completed|finished) (comparison|test)|\bboth (completed )?arms\b|\bthe test\b", case.question, re.I):
            st_, reason = WARN, f"question refers to a completed comparison ({', '.join(vis_comps)}) but none is analyzed"
        out.append(result("comparisons.analyzed", "reasoning", st_, reason + ("; " + "; ".join(a_f) if a_f else "")))
    if any(x.get("status") == "proposed" for x in items):
        out.append(result("comparisons.proposed", "reasoning", FAIL if p_f else (WARN if p_w else PASS),
                          "; ".join(p_f + p_w) if (p_f or p_w) else "proposed tests are complete (null id, arms, varied, held fixed, two-metric rule) and priced against the post-rollout balance",
                          recomputed=p_rec))
    else:
        out.append(result("comparisons.proposed", "reasoning", SKIP if not p_f else FAIL, "no proposed test" + ("; " + "; ".join(p_f) if p_f else "")))
    # conditional follow-up test
    ad = case.terms.conditional_test_ad
    if ad:
        pairs = [p for p in case.pairs.values() if p.ad_id == ad]
        elig = [p for p in pairs if case.scopes[p.scope_id]["eligible"] == 1] or pairs
        holds = False
        detail = "no delivery"
        if elig:
            newest = sorted((d for p in elig for d in p.deliveries), key=lambda d: (d.delivery_date, num_key(d.delivery_id)))[-1]
            holds = newest.outcome.status == "confirmed" and newest.outcome.count == 0
            detail = f"{newest.delivery_id}: {newest.outcome.status} count={newest.outcome.count} ({newest.outcome.report_id})"
        proposed = [x for x in items if x.get("status") == "proposed"]
        if holds and not proposed:
            st_, why = WARN, f"settled zero holds for {ad} ({detail}) but no follow-up test is proposed"
        elif not holds and proposed:
            st_, why = FAIL, f"a follow-up test is proposed although {ad} has no settled zero at the cutoff ({detail}); the question allows it “only if the current cohort has a settled count of zero”"
        else:
            st_, why = PASS, f"conditional test handled: condition {'holds' if holds else 'does not hold'} ({detail})"
        out.append(result("comparisons.conditional_test", "reasoning", st_, why, recomputed={"ad": ad, "holds": holds}))
    return out


# ---------------------------------------------------------------------------
# Creative references
# ---------------------------------------------------------------------------

def asset_duration_ms(ds, ad):
    """Read the asset independently when there is no report of a shorter cut."""
    from pathlib import Path
    import cv2
    path = (ds.ads.get(ad) or {}).get("media_path") or ""
    if not path.lower().endswith((".mp4", ".mov", ".webm")) or not hasattr(ds, "dir"):
        return None
    src = Path(ds.dir) / path
    if not src.is_file():
        return None
    video = cv2.VideoCapture(str(src))
    try:
        fps, frames = video.get(cv2.CAP_PROP_FPS), video.get(cv2.CAP_PROP_FRAME_COUNT)
        return round(1000 * frames / fps) if frames > 0 and fps > 0 else None
    finally:
        video.release()


def check_creative(ds: Dataset, case: Case, parsed: dict) -> list[dict]:
    fails, warns, rec = [], [], []
    checks = []
    for rcm in parsed.get("creative_recommendations_json") or []:
        if isinstance(rcm, dict):
            checks.append((rcm.get("ad_variant_id"), rcm.get("source_id"), str(rcm.get("reference") or ""), "creative_recommendations_json", rcm))
    for e in parsed.get("evidence_refs_json") or []:
        if isinstance(e, dict) and str(e.get("source_id") or "").startswith("video-segment_"):
            seg = ds.segments.get(e["source_id"])
            ad = ds.deliveries.get(seg["delivery_id"], {}).get("ad_id") if seg else None
            checks.append((ad, e["source_id"], str(e.get("detail") or ""), "evidence_refs_json", e))
    for ad, src, ref, where, obj in checks:
        if not ad and isinstance(src, str) and src.startswith("ad_") and src in ds.ads:
            ad = src
        ranges = time_ranges(ref)
        windows = []
        if isinstance(src, str) and src.startswith("video-segment_"):
            seg = ds.segments.get(src)
            if seg is None:
                continue        # existence is reported by evidence.citations
            if seg["reported_on"] > case.as_of:
                fails.append(f"{where}: {src} is published {seg['reported_on']}, after {case.as_of}")
            d = ds.deliveries.get(seg["delivery_id"])
            if ad and d and d["ad_id"] != ad:
                fails.append(f"{where}: {src} belongs to {seg['delivery_id']} ({d['ad_id']}), not {ad}")
            w = served_window(ds, seg["delivery_id"], case.as_of)
            if w:
                windows.append((seg["delivery_id"], w))
        elif ad:
            for did, d in list(case.deliveries.items()) + [(n, ds.deliveries[n]) for n in case.named_ids if n in ds.deliveries]:
                if d["ad_id"] == ad:
                    w = served_window(ds, did, case.as_of)
                    if w:
                        windows.append((did, w))
        if not ranges:
            if where == "creative_recommendations_json" and ad and ref and (not src or src == ad):
                arow = ds.ads.get(ad)
                el = str(obj.get("element") or "").lower()
                if arow and arow["ad_copy"] and any(w in el for w in ("copy", "caption", "headline", "sentence", "line", "text")):
                    norm = lambda s: re.sub(r"[“”\"‘’']", "", s).strip().rstrip(".").lower()
                    if norm(ref) not in norm(arow["ad_copy"]):
                        warns.append(f"{where}: reference copy “{ref[:100]}” not found in {ad}'s ad_copy")
            continue
        if not windows and ad:
            length = asset_duration_ms(ds, ad)
            if length and all(0 <= a < b <= length + 5 for a, b, _ in ranges):
                rec.append({"where": where, "ad": ad, "asset_duration_ms": length,
                            "basis": "asset reference only, delivery window unknown", "ranges": ranges})
                continue
            if length and any(a < 0 or b > length + 5 for a,b,_ in ranges):
                fails.append(f"{where}: {ad} references a range outside its {length} ms source video")
                continue
        if not windows:
            warns.append(f"{where}: timestamps {[r[2] for r in ranges]} for {ad or src} cannot be checked (no served-window segments visible by {case.as_of})")
            continue
        for s, e, lit in ranges:
            inside = [did for did, (a, b) in windows if a <= s and e <= b]
            rec.append({"where": where, "source": src, "ad": ad, "literal": lit, "ms": [s, e],
                        "windows": {did: list(w) for did, w in windows}})
            if not inside:
                fails.append(f"{where}: {lit} ({s}–{e} ms) for {ad or src} is outside the served window "
                             + ", ".join(f"{did} {a}–{b} ms" for did, (a, b) in windows))
    status = FAIL if fails else (WARN if warns else (PASS if rec else SKIP))
    return [result("creative.references", "reasoning", status,
                   "; ".join(fails + warns) if (fails or warns) else (f"{len(rec)} cited timestamp(s) checked against reported windows or source asset bounds" if rec else "no timestamped creative references"),
                   recomputed=rec)]


# ---------------------------------------------------------------------------
# Independent decision (warning only)
# ---------------------------------------------------------------------------

def signed_booking_plan(case):
    """Independently enumerate the two standalone buys and their overlapping bundle."""
    q = case.question
    if "bundle overlaps both standalone buys" not in q.lower():
        return None
    buys = re.findall(r"spend \$(\d+) on (ad_\d+) in (\w+) for (\d+) qualifying orders "
                      r"from (\d+) installs with (\d+) expected uninstall", q, re.I)
    combo = re.findall(r"\$(\d+) on (\w+) (ad_\d+) for (\d+)", q, re.I)
    counts = re.findall(r"(\d+)(?: uninstall)? from (\d+) (\w+) installs", q, re.I)
    if len(buys) != 2 or len(combo) != 2 or len(counts) != 2:
        return None
    units = {city: (int(installs), int(loss)) for loss, installs, city in counts}
    if any(city not in units for cost, city, ad, target in combo):
        return None
    singles = [(ad, city, int(cost)*100, int(target), int(base), int(loss))
               for cost,ad,city,target,base,loss in buys]
    bundle = [(ad, city, int(cost)*100, int(target), *units[city]) for cost,city,ad,target in combo]
    maximum = re.search(r"(\d+(?:\.\d+)?)% uninstall cap in every funded market",q)
    good = [(0,0,{})]
    for offer in ([singles[0]], [singles[1]], singles, bundle):
        cost = sum(x[2] for x in offer)
        if cost > case.budget_cents:
            continue
        installs, losses = (sum(x[i] for x in offer) for i in (4,5))
        if not installs or case.sec_limit is None or 100*losses > case.sec_limit * installs:
            continue
        lines = {}
        for ad,city,spend,orders,base,loss in offer:
            pairs = [p for p in case.pairs.values() if p.ad_id==ad and p.fundable
                     and case.scopes[p.scope_id]["region"]==city]
            if len(pairs)!=1 or not base or (maximum and loss*100>Fraction(maximum[1])*base):
                break
            p = pairs[0]
            if any(amt is not None and spend>cents_of(amt)[0] for amt in (
                case.scopes[p.scope_id]["max_spend_usd"],(p.limit or {}).get("max_spend_usd"))):
                break
            lines[f"{ad}|{p.scope_id}"] = spend
        else:
            good.append((sum(x[3] for x in offer),cost,lines))
    count, cost, lines = max(good,key=lambda x:(x[0],-x[1]))
    return {"lines":lines,"unallocated_cents":case.budget_cents-cost,"score":count,
            "ranking":["signed projections with aggregate and market limits"],"not_fundable":{}}


def independent_plan(case: Case) -> dict:
    """Simple greedy allocation over fundable candidates; blocks enumerated."""
    fixed = signed_booking_plan(case)
    if fixed is not None:
        return fixed
    budget = case.budget_cents or 0
    cands = [p for p in case.pairs.values() if p.fundable and p.spend_cents > 0 and p.count]
    rank: dict[tuple, Fraction] = {}
    for p in cands:
        if case.objective == "net_value":
            unit = case.terms.contributions.get(p.ad_id, case.outcome_value_cents)
            if unit is None:
                continue
            inc = case.incentive_cents or 0
            rank[p.key] = Fraction((unit - inc) * p.count, p.spend_cents) - 1
        else:
            rank[p.key] = Fraction(p.count, p.spend_cents)
    cands = [p for p in cands if p.key in rank and (case.objective != "net_value" or rank[p.key] > 0)]
    order = sorted(cands, key=lambda p: (-rank[p.key], -(p.count or 0), num_key(p.ad_id), num_key(p.scope_id)))
    blocks = [p for p in order if p.block_price_cents is not None]
    divisible = [p for p in order if p.block_price_cents is None]
    scope_max = {}
    for sid, s in case.scopes.items():
        scope_max[sid] = None if s["max_spend_usd"] is None else cents_of(s["max_spend_usd"])[0]

    def pair_cap(p):
        if p.limit is None or p.limit["max_spend_usd"] is None:
            return None
        return cents_of(p.limit["max_spend_usd"])[0]

    caps = [(set(c.members), set(c.scope_ids), c.active.amount_cents) for c in case.terms.shared_caps if c.active]

    def room(p, lines, left):
        r = left
        sm = scope_max.get(p.scope_id)
        if sm is not None:
            r = min(r, sm - sum(v for (a, s), v in lines.items() if s == p.scope_id))
        pc = pair_cap(p)
        if pc is not None:
            r = min(r, pc - lines.get(p.key, 0))
        for mem, scs, amt in caps:
            if (not mem or p.ad_id in mem) and (not scs or p.scope_id in scs):
                r = min(r, amt - sum(v for (a, s), v in lines.items() if (not mem or a in mem) and (not scs or s in scs)))
        return max(r, 0)

    def score(lines):
        tot = Fraction(0)
        for k, v in lines.items():
            p = case.pairs[k]
            if case.objective == "net_value":
                if "project whole qualifying outcomes" in case.question.lower():
                    unit = case.terms.contributions.get(p.ad_id, case.outcome_value_cents)
                    tot += ((v * p.count) // p.spend_cents) * (unit - (case.incentive_cents or 0)) - v
                else:
                    tot += v * rank[k]
            elif p.block_price_cents is not None:
                tot += (v * p.count) // p.spend_cents
            else:
                tot += Fraction(v * p.count, p.spend_cents)
        return tot

    best = None
    max_blocks = case.terms.max_blocks
    subsets = []
    for n in range(0, min(len(blocks), 10) + 1):
        if max_blocks is not None and n > max_blocks:
            break
        subsets += list(itertools.combinations(blocks, n))
    for sub in subsets:
        lines: dict[tuple, int] = {}
        left = budget
        ok = True
        for b in sub:
            if room(b, lines, left) < b.block_price_cents:
                ok = False
                break
            lines[b.key] = b.block_price_cents
            left -= b.block_price_cents
        if not ok:
            continue
        for p in divisible:
            r = room(p, lines, left)
            if r > 0:
                lines[p.key] = lines.get(p.key, 0) + r
                left -= r
        if case.terms.max_lines is not None and len(lines) > case.terms.max_lines:
            # keep the best single line of this plan
            ranked = sorted(lines.items(), key=lambda kv: -score({kv[0]: kv[1]}))
            lines = dict(ranked[: case.terms.max_lines])
            left = budget - sum(lines.values())
        sc = score(lines)
        if best is None or sc > best[0] or (sc == best[0] and sum(lines.values()) < sum(best[1].values())):
            best = (sc, lines, left)
    if best is None:
        best = (Fraction(0), {}, budget)
    return {"lines": {f"{a}|{s}": v for (a, s), v in sorted(best[1].items(), key=lambda kv: (num_key(kv[0][1]), num_key(kv[0][0])))},
            "unallocated_cents": best[2], "score": best[0],
            "ranking": [f"{p.ad_id}/{p.scope_id} {fmt_frac(rank[p.key])}" for p in order],
            "not_fundable": {f"{p.ad_id}|{p.scope_id}": p.blockers for p in case.pairs.values() if not p.fundable}}


def check_independent(case: Case, parsed: dict) -> list[dict]:
    plan = independent_plan(case)
    lines, _ = allocation_lines(parsed)
    agent = {f"{l['ad']}|{l['scope']}": l["cents"] for l in lines if l["cents"]}
    mine = plan["lines"]
    if agent == mine:
        return [result("decision.independent", "decision", PASS,
                       f"independent greedy plan agrees ({', '.join(f'{k} {usd(v)}' for k, v in mine.items()) or 'hold everything'})",
                       recomputed=plan)]
    diff = []
    for k in sorted(set(agent) | set(mine)):
        if agent.get(k) != mine.get(k):
            diff.append(f"{k}: agent {usd(agent.get(k, 0))} vs independent {usd(mine.get(k, 0))}")
    note = ""
    if re.search(r"spend \$\d+ on ad_\d+|bundle|fixed and cannot be prorated|signed contribution|block", case.question, re.I):
        note = " (question states fixed options/bundles or signed terms the simple greedy does not model)"
    strict = any(p.authorization or p.live_review or "played_window_exceeds_slot" in p.blockers
                 for p in case.pairs.values())
    # Holding the full budget is structurally allowed. Flag a missed opportunity for review.
    status = (FAIL if agent else REVIEW) if strict else WARN
    return [result("decision.independent", "decision", status,
                   "independent plan disagrees: " + "; ".join(diff) + note, recomputed=plan)]


# ---------------------------------------------------------------------------
# Trace checks
# ---------------------------------------------------------------------------

REQUEST_FIELDS = ("case_id", "campaign_id", "as_of", "decision_deadline", "budget_usd", "objective", "success_event",
                  "secondary_metric", "secondary_operator", "secondary_limit_pct", "outcome_value_usd", "incentive_cost_usd")


def check_trace(ds: Dataset, case: Case, cells: dict, parsed: dict, trace: Optional[dict], trace_path: str) -> list[dict]:
    out = []
    if trace.get("case_id") not in (None, case.case_id):
        out.append(result("trace.case", "trace", FAIL, f"trace case_id {trace.get('case_id')!r} != {case.case_id}"))
    # request echo
    treq = trace.get("request") if isinstance(trace.get("request"), dict) else {}
    mism = []
    for k in REQUEST_FIELDS:
        if k in treq and k in case.req:
            a, b = str(treq[k] if treq[k] is not None else "").strip(), str(case.req[k] or "").strip()
            if a != b and not (decimal_of(a) is not None and decimal_of(a) == decimal_of(b)):
                mism.append(f"{k}: trace {a!r} vs request {b!r}")
    out.append(result("trace.request", "trace", FAIL if mism else PASS,
                      "; ".join(mism) if mism else "trace request matches the request row"))
    # row linkage
    trow, rh = trace_row(trace)
    if trow is None:
        out.append(result("trace.row_match", "trace", FAIL, "trace has no row step"))
    else:
        diffs = [c for c in cells if c in trow and str(trow.get(c)) != str(cells.get(c))]
        missing = [c for c in cells if c not in trow]
        hashes = row_hash_candidates({k: cells[k] for k in cells})
        if diffs or missing:
            out.append(result("trace.row_match", "trace", FAIL,
                              f"trace row differs from the CSV row in {', '.join(diffs + [m + ' (missing)' for m in missing])}",
                              recomputed={"row_sha256_candidates": hashes[:2]}))
        elif rh and rh not in hashes:
            out.append(result("trace.row_match", "trace", WARN,
                              f"fields equal but row_sha256 {str(rh)[:16]}… matches no compact encoding of the row",
                              recomputed={"row_sha256_candidates": hashes[:2]}))
        else:
            out.append(result("trace.row_match", "trace", PASS, "trace row equals the CSV row" + (" (row_sha256 verified)" if rh else "")))
    # selected ids
    sel = selected_ids(trace)
    bad, late, foreign = [], [], []
    all_sel = set()
    for k, ids in sel.items():
        for sid in ids:
            all_sel.add(sid)
            kind, row = ds.record(sid)
            if kind is None:
                bad.append(sid)
                continue
            d = ds.record_date(kind, row)
            if d and d > case.as_of:
                late.append(f"{sid} ({d})")
            if kind == "scope" and row["case_id"] != case.case_id:
                foreign.append(f"{sid} belongs to {row['case_id']}")
            elif sid.split("/")[0] not in case.linked_ids and kind not in ("case", "campaign", "brief", "arm"):
                foreign.append(f"{sid} not linked to the case")
    probs = [f"unknown IDs {bad}"] if bad else []
    if late:
        probs.append(f"selected records dated after {case.as_of}: {', '.join(late)}")
    st = FAIL if probs else (WARN if foreign else PASS)
    out.append(result("trace.selected", "evidence", st,
                      "; ".join(probs + foreign) if (probs or foreign) else f"{len(all_sel)} selected IDs exist, are visible by the cutoff and belong to the case"))
    g = step(trace, "gather") or {}
    if g.get("brief") is not None:
        exp = case.brief["path"] if case.brief else None
        okb = exp is not None and str(g.get("brief")).replace("\\", "/").endswith(exp)
        out.append(result("evidence.brief", "evidence", PASS if okb else FAIL,
                          f"brief {g.get('brief')} " + ("matches " if okb else "does not match ") + f"{exp} for {case.campaign_id}"))
    # exclusions
    ex_f, ex_w, ex_ok = [], [], 0
    for e in exclusions(trace):
        sid, reason = str(e.get("source_id") or ""), str(e.get("reason") or "")
        kind, row = ds.record(sid)
        ok = None
        if reason in ("reported_after_cutoff", "published_after_cutoff"):
            d = row.get("reported_on") if isinstance(row, dict) and "reported_on" in row else (ds.record_date(kind, row) if kind else None)
            if kind == "ab_test":
                parts = sid.split("/")
                rows = [r for r in ds.ab_by_comparison.get(parts[0], []) if len(parts) < 2 or r["arm_id"] == parts[1]]
                d = min((r["reported_on"] for r in rows), default=None)
            ok = d is not None and d > case.as_of
        elif reason == "effective_after_cutoff":
            ok = kind == "ad_limit" and row["effective_on"] > case.as_of
        elif reason == "delivered_after_cutoff":
            ok = kind == "delivery" and row["delivery_date"] > case.as_of
        elif reason == "superseded":
            if kind == "ad_limit":
                cur, _ = current_limit(ds.limits_by_pair.get((row["scope_id"], row["ad_id"]), []), case.as_of)
                ok = cur is not None and cur["limit_id"] != sid
        elif reason == "ineligible_scope":
            ok = kind == "scope" and row["eligible"] != 1
        elif reason == "peer_ad":
            ok = kind == "ad" and row["ad_source"] == "peer"
        elif reason == "other_campaign":
            ok = kind == "ad" and row["campaign_id"] != case.campaign_id
        elif reason == "outside_case_scopes":
            ok = kind == "delivery" and row["scope_id"] not in case.scopes
        elif reason == "unknown_reference":
            ok = kind is None
        elif reason.strip().lower() in ("", "irrelevant", "not relevant", "ignored"):
            ok = False
            ex_f.append(f"{sid}: blanket exclusion reason {reason!r}")
            continue
        if ok is None:
            ex_w.append(f"{sid}: exclusion reason {reason!r} not independently checkable")
        elif ok:
            ex_ok += 1
        else:
            ex_f.append(f"{sid}: excluded as {reason!r} but the record does not satisfy that reason")
    out.append(result("trace.excluded", "evidence", FAIL if ex_f else (WARN if ex_w else PASS),
                      "; ".join(ex_f + ex_w) if (ex_f or ex_w) else f"{ex_ok} exclusion(s) verified against raw dates/flags"))
    # omitted eligible records
    excluded_ids = {str(e.get("source_id") or "").split("/")[0] for e in exclusions(trace)}
    omitted = []
    if sel:
        for did, d in case.deliveries.items():
            if did not in all_sel and did not in excluded_ids:
                omitted.append(did)
            for r in ds.outcomes_by_delivery.get(did, []):
                if r["event"] == case.success_event and r["stage"] == "outcome" and r["reported_on"] <= case.as_of \
                        and r["report_id"] not in all_sel and r["report_id"] not in excluded_ids:
                    omitted.append(r["report_id"])
            for r in ds.secondaries_by_delivery.get(did, []):
                if r["metric"] == case.sec_metric and r["reported_on"] <= case.as_of and r["report_id"] not in all_sel and r["report_id"] not in excluded_ids:
                    omitted.append(r["report_id"])
        for p in case.pairs.values():
            if p.limit and p.limit["limit_id"] not in all_sel and p.limit["limit_id"] not in excluded_ids:
                omitted.append(p.limit["limit_id"])
        for cid, rows in case.comparisons.items():
            if any(r["reported_on"] <= case.as_of for r in rows) and cid not in all_sel and cid not in excluded_ids:
                omitted.append(cid)
    out.append(result("trace.omitted", "evidence", WARN if omitted else (PASS if sel else SKIP),
                      (f"reconstructed records visible at the cutoff missing from the trace selection: {', '.join(sorted(set(omitted), key=num_key)[:20])}"
                       if omitted else ("trace selection covers the reconstructed source set" if sel else "trace has no selection"))))
    # metrics step vs reconstruction
    ms = step(trace, "metrics") or {}
    mf, mw = [], []
    for dm in ms.get("deliveries") or []:
        if not isinstance(dm, dict):
            continue
        did = dm.get("delivery_id")
        mine = None
        for p in case.pairs.values():
            for d in p.deliveries:
                if d.delivery_id == did:
                    mine = d
        if mine is None:
            continue
        tst, tcount = dm.get("outcome_status"), dm.get("outcome_count")
        if tst == "confirmed" and mine.outcome.status != "confirmed":
            mf.append(f"{did}: trace treats the outcome as confirmed ({tcount}) but it is {mine.outcome.status} at {case.as_of} ({mine.outcome.report_id})")
        elif tst == "confirmed" and to_int_or_none(tcount) != mine.outcome.count:
            mw.append(f"{did}: trace count {tcount} ({dm.get('outcome_report_id')}) vs reconstructed {mine.outcome.count} ({mine.outcome.report_id})")
        elif tst and tst != mine.outcome.status:
            mw.append(f"{did}: trace outcome {tst} vs reconstructed {mine.outcome.status}")
        if tst == "pending" and tcount == 0:
            mf.append(f"{did}: pending outcome recorded as 0")
        sst = dm.get("secondary_status")
        if sst == "confirmed" and mine.secondary.status != "confirmed":
            mf.append(f"{did}: trace treats the secondary as confirmed but it is {mine.secondary.status} ({mine.secondary.report_id})")
        elif sst == "confirmed" and (to_int_or_none(dm.get("secondary_numerator")), to_int_or_none(dm.get("secondary_denominator"))) != (mine.secondary.numerator, mine.secondary.denominator):
            mw.append(f"{did}: trace secondary {dm.get('secondary_numerator')}/{dm.get('secondary_denominator')} vs reconstructed {mine.secondary.numerator}/{mine.secondary.denominator}")
        if sst == "pending" and dm.get("secondary_numerator") == 0:
            mf.append(f"{did}: pending secondary recorded as 0")
        if mine.outcome.status == "confirmed" and mine.outcome.count == 0 and tst == "confirmed" and tcount is None:
            mf.append(f"{did}: confirmed zero recorded as null")
    if ms:
        out.append(result("trace.metrics", "evidence", FAIL if mf else (WARN if mw else PASS),
                          "; ".join(mf + mw) if (mf or mw) else "trace delivery metrics agree with the reconstruction"))
    # allocate step vs CSV
    al = step(trace, "allocate") or {}
    res = al.get("result") if isinstance(al.get("result"), dict) else None
    if res is not None:
        lines, _ = allocation_lines(parsed)
        agent = {(l["ad"], l["scope"]): l["cents"] for l in lines}
        tlines = {(x.get("ad_id"), x.get("scope_id")): x.get("amount_cents") for x in res.get("lines") or [] if isinstance(x, dict)}
        un_cents, _ = cents_of(cells.get("unallocated_budget_usd"))
        probs = []
        if tlines != agent:
            probs.append(f"trace allocation {tlines} != CSV {agent}")
        if res.get("unallocated_cents") is not None and res.get("unallocated_cents") != un_cents:
            probs.append(f"trace unallocated {res.get('unallocated_cents')} != CSV {un_cents}")
        out.append(result("trace.allocate", "trace", FAIL if probs else PASS,
                          "; ".join(probs) if probs else "trace allocation equals the CSV allocation"))
    # agent's own review flags
    ext = step(trace, "extract") or {}
    flags = [f for f in trace.get("flags") or [] if f] + [u for u in ext.get("unresolved") or [] if u]
    out.append(result("trace.flags", "trace", REVIEW if flags else PASS,
                      ("agent flagged unresolved items: " + "; ".join(str(f)[:120] for f in flags[:5])) if flags else "no unresolved items flagged by the agent"))
    return out


def check_quotes(scan: dict) -> list[dict]:
    issues = scan.get("quote_issues") or []
    fails = [q for q in issues if q["issue"] in ("not_in_source", "empty quote")]
    warns = [q for q in issues if q["issue"] not in ("not_in_source", "empty quote")]
    reason = "; ".join(
        [f"{q['source']}: quote {str(q.get('quote'))[:90]!r} ({q.get('rule_id') or q.get('answer_id')}) does not occur in the source" for q in fails]
        + [f"{q['source']}: quote {str(q.get('quote'))[:60]!r} {q['issue']} (claimed {q.get('claimed')}, actual {q.get('actual')})" for q in warns[:6]])
    return [result("trace.quotes", "trace", FAIL if fails else (WARN if warns else PASS),
                   reason or "every rule and required-answer quote occurs in its source at the stated span",
                   recomputed={"issues": len(issues)})]


def check_scan(scan: dict) -> list[dict]:
    un = scan["unaccounted"]
    occ = scan["occurrences"]
    if un:
        shown = "; ".join(f"{o['source_id']}[{o['field']}] {o['kind']} “{o['text']}” @{o['start']}-{o['end']}"
                          + (f" (blanket exclusion {o['blanket_exclusion']!r})" if o.get("blanket_exclusion") else "") for o in un[:8])
        more = f" (+{len(un) - 8} more)" if len(un) > 8 else ""
        return [result("trace.omission_scan", "evidence", REVIEW,
                       f"{len(un)} of {len(occ)} literal/clause occurrence(s) unaccounted: {shown}{more}",
                       recomputed={"occurrences": len(occ), "unaccounted": len(un), "sources": scan["sources"]})]
    return [result("trace.omission_scan", "evidence", PASS,
                   f"all {len(occ)} literal/clause occurrences in {scan['sources']} source text(s) are covered by a rule quote, a row fact or a specific exclusion",
                   recomputed={"occurrences": len(occ), "unaccounted": 0, "sources": scan["sources"]})]
