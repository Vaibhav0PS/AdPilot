"""Delivery metrics, fundability gates and allocation candidates.

Pure functions over ``CaseEvidence`` (already filtered by ``as_of``) and the
validated ``CaseRules`` for the same request. No I/O and no model calls.

* ``delivery_metrics`` selects one qualifying outcome report and one
  secondary report per delivery (defaults in CONTRACTS.md "Allocation",
  refined by measurement rules bound to report IDs).
* ``build_candidates`` turns (client ad, case scope) pairs into
  ``Candidate`` objects with display metrics, blockers, caps and a rank value.

Every decision is made with integer cents and ``Fraction``; ``round2`` is
used for display values only. The code works with an empty ``CaseRules``.
"""
from __future__ import annotations

import re
from fractions import Fraction
from typing import Iterable, Optional

from models import (
    AdLimit,
    Candidate,
    CaseEvidence,
    CaseRules,
    DeliveryMetrics,
    MetricValue,
    OutcomeReport,
    RequirementCheck,
    Rule,
    SecondaryReport,
    pct_fraction,
    round2,
)

AD_RE = re.compile(r"^ad_\d+$")
SCOPE_RE = re.compile(r"^scope_\d+$")
ID_IN_TEXT_RE = re.compile(r"\b(?:ad|scope|delivery|ad-limit|outcome-report|secondary-report)_\d+\b")

# Measurement-rule flags that make an outcome report non-qualifying (contract
# defaults: dashboard placeholder, operational export, planning attribution,
# session/funnel denominators, peer next-step counts).
EXCLUDE_FLAGS = frozenset({"non_qualifying", "dashboard", "operational", "planning_attribution",
                           "peer_outcome", "funnel_count"})
FINAL_FLAGS = frozenset({"final", "replaces_previous"})
SIGNED_FLAGS = frozenset({"final", "replaces_previous", "signed", "qualifying", "deduplicated"})
PENDING_FLAGS = frozenset({"pending_review"})
PARTIAL_FLAGS = frozenset({"partial_window"})
QUESTION_MEASUREMENT_FLAGS = frozenset({"latest_signed_replaces", "exclude_operational_dashboard",
                                        "use_latest_even_if_pending", "defer_if_pending"})
CLOSED_MARKET_FLAGS = frozenset({"closed", "full", "ended"})

# Blockers waived for a fixed-option leg whose own projected counts replace the history.
OUTCOME_EVIDENCE_BLOCKERS = frozenset({"outcome_pending", "outcome_unavailable", "outcome_partial_window",
                                       "zero_outcomes", "no_spend", "no_unit_value", "nonpositive_net_value"})
SECONDARY_EVIDENCE_BLOCKERS = frozenset({"secondary_pending", "secondary_unavailable", "secondary_fail"})

_STOP_TOKENS = frozenset({
    "the", "a", "an", "of", "in", "on", "and", "or", "for", "to", "by", "with", "must", "be", "is", "are",
    "at", "least", "most", "no", "more", "than", "require", "requir", "zero", "separa", "separate", "rate",
    "share", "percent", "count", "per", "review", "audit", "audite", "audited", "check", "limit", "floor",
    "ceilin", "ceiling", "metric", "this", "that", "each", "all", "any", "only",
})


# ---------------------------------------------------------------------------
# Small shared helpers (also used by solver.py)
# ---------------------------------------------------------------------------


def num_key(identifier: Optional[str]) -> tuple:
    """Order IDs by prefix then number: ad_9 < ad_10."""
    if identifier is None:
        return ("", -1)
    m = re.search(r"(\d+)$", identifier)
    return (identifier.rsplit("_", 1)[0], int(m.group(1)) if m else 0)


def meets_limit(numerator: Optional[int], denominator: Optional[int], operator: str,
                limit_pct: Optional[Fraction]) -> Optional[bool]:
    """Inclusive percentage check by cross-multiplication.

    ``100*n <= limit*d`` for "<=" and ``100*n >= limit*d`` for ">=". Returns
    None when the ratio is undefined (missing count or non-positive denominator).
    """
    if numerator is None or denominator is None or denominator <= 0 or limit_pct is None:
        return None
    lhs = Fraction(100 * numerator)
    rhs = Fraction(limit_pct) * denominator
    op = (operator or "").strip()
    if op == "<=":
        return lhs <= rhs
    if op == ">=":
        return lhs >= rhs
    if op == "<":
        return lhs < rhs
    if op == ">":
        return lhs > rhs
    if op in ("=", "=="):
        return lhs == rhs
    raise ValueError(f"unknown secondary operator {operator!r}")


def display_limit(limit_pct: Optional[Fraction]) -> Optional[float | int]:
    if limit_pct is None:
        return None
    f = Fraction(limit_pct)
    if f.denominator == 1:
        return int(f)
    return round2(f)


def flags_of(rule: Rule) -> set[str]:
    return set(rule.flags or ())


def limit_index(ev: CaseEvidence) -> dict[str, AdLimit]:
    """limit_id -> AdLimit for every row valid at the cutoff (current and older)."""
    out: dict[str, AdLimit] = {}
    for rows in ev.limits.values():
        for lim in rows:
            out[lim.limit_id] = lim
    return out


def current_limit_ids(ev: CaseEvidence) -> dict[str, tuple[str, str]]:
    """Current (newest) limit_id -> (scope_id, ad_id)."""
    out: dict[str, tuple[str, str]] = {}
    for (sid, aid), rows in ev.limits.items():
        if rows:
            out[rows[0].limit_id] = (sid, aid)
    return out


def case_scopes(ev: CaseEvidence):
    """Scopes that belong to this case (peer scopes never count)."""
    cid = ev.request.case_id
    return [s for s in ev.scopes if s.case_id == cid]


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).casefold()


norm_text = _norm


def scopes_for_market(ev: CaseEvidence, name: str) -> list[str]:
    """Case scope IDs whose region (or country) equals the market name, case-insensitively."""
    n = _norm(name)
    if not n:
        return []
    out = []
    for s in case_scopes(ev):
        if n in (_norm(s.region or ""), _norm(s.country or "")):
            out.append(s.scope_id)
    return out


def rule_targets(rule: Rule, ev: CaseEvidence, subjects: Optional[Iterable[str]] = None
                 ) -> tuple[Optional[set[str]], Optional[set[str]], list[str]]:
    """Resolve a rule's subjects to (ad ids or None, scope ids or None, unmatched subjects).

    None means "no restriction on this axis". A rule whose source is an ad-limit
    row is bound to that row's (scope, ad). Market names map to case scopes by
    region/country; names that match no case scope are returned as unmatched.
    """
    lim = limit_index(ev).get(rule.source_id)
    if lim is not None and subjects is None:
        return {lim.ad_id}, {lim.scope_id}, []
    ads: set[str] = set()
    scopes: set[str] = set()
    unmatched: list[str] = []
    for subj in (rule.subjects if subjects is None else subjects):
        s = (subj or "").strip()
        if AD_RE.match(s):
            ads.add(s)
        elif SCOPE_RE.match(s):
            scopes.add(s)
        elif s:
            hit = scopes_for_market(ev, s)
            if hit:
                scopes.update(hit)
            else:
                unmatched.append(s)
    scope_set: Optional[set[str]]
    if scopes:
        scope_set = scopes
    elif unmatched and not ads:
        # Only names that match no case market: the rule targets nothing in this case.
        scope_set = set()
    else:
        scope_set = None
    return (ads or None), scope_set, unmatched


def applies_to(rule: Rule, ev: CaseEvidence, ad_id: str, scope_id: str) -> bool:
    """Strict match: names that match no case market make the rule target nothing."""
    ads, scopes, _ = rule_targets(rule, ev)
    if ads is not None and ad_id not in ads:
        return False
    if scopes is not None and scope_id not in scopes:
        return False
    return True


def targets_candidate(rule: Rule, ev: CaseEvidence, ad_id: str, scope_id: str) -> bool:
    """Lenient match for gates whose subjects may be hint words: only IDs and known markets restrict."""
    ads, scopes, _ = rule_targets(rule, ev)
    if ads is not None and ad_id not in ads:
        return False
    if scopes and scope_id not in scopes:
        return False
    return True


# ---------------------------------------------------------------------------
# Delivery metrics
# ---------------------------------------------------------------------------


def _report_flags(rules: CaseRules) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for r in rules.of_kind("measurement_rule"):
        out.setdefault(r.source_id, set()).update(r.flags or ())
    return out


def question_measurement_flags(ev: CaseEvidence, rules: CaseRules) -> set[str]:
    flags: set[str] = set()
    for r in rules.of_kind("measurement_rule"):
        if r.source_id == ev.request.case_id:
            flags.update(set(r.flags or ()) & QUESTION_MEASUREMENT_FLAGS)
    return flags


def _rep_key(rep) -> tuple:
    return (rep.reported_on, num_key(rep.report_id))


def _excluded_by_flags(flags: set[str], rep: OutcomeReport) -> Optional[str]:
    """Reason to drop an outcome report as non-qualifying, or None to keep it.

    A signed/final replacement always qualifies. Definitional flags (dashboard,
    operational export, planning attribution, peer count, funnel/session count)
    exclude the report. A bare ``non_qualifying`` flag excludes it unless the
    same text is also marked qualifying or the report is a pending qualifying
    count (null count or ``pending_review``), which stays pending instead.
    """
    if flags & FINAL_FLAGS:
        return None
    definitional = flags & (EXCLUDE_FLAGS - {"non_qualifying"})
    if definitional:
        return "non_qualifying_definition:" + ",".join(sorted(definitional))
    if "non_qualifying" in flags:
        if rep.count is None or flags & PENDING_FLAGS or "qualifying" in flags:
            return None
        return "non_qualifying_definition"
    return None


def delivery_metrics(ev: CaseEvidence, rules: Optional[CaseRules]) -> dict[str, DeliveryMetrics]:
    """Select the qualifying outcome and secondary evidence for every delivery in ``ev``."""
    req = ev.request
    rules = rules or CaseRules(req.case_id)
    rep_flags = _report_flags(rules)
    qflags = question_measurement_flags(ev, rules)
    out: dict[str, DeliveryMetrics] = {}
    for d in ev.deliveries:
        reps: list[OutcomeReport] = list(ev.outcomes.get(d.delivery_id, []))
        rejected: list[tuple[str, str]] = []
        funnel: dict[str, int] = {}
        qualifying: list[OutcomeReport] = []
        for rep in sorted(reps, key=_rep_key):
            if rep.stage != "outcome":
                if rep.count is not None:
                    funnel[rep.event] = rep.count
                rejected.append((rep.report_id, "funnel_stage"))
                continue
            if rep.event != req.success_event:
                rejected.append((rep.report_id, "wrong_event"))
                continue
            why = _excluded_by_flags(rep_flags.get(rep.report_id, set()), rep)
            if why:
                rejected.append((rep.report_id, why))
                continue
            qualifying.append(rep)
        chosen: Optional[OutcomeReport] = qualifying[-1] if qualifying else None
        if "latest_signed_replaces" in qflags:
            signed = [r for r in qualifying if rep_flags.get(r.report_id, set()) & SIGNED_FLAGS]
            if signed:
                chosen = signed[-1]
        for rep in qualifying:
            if chosen is not None and rep.report_id != chosen.report_id:
                reason = "replaced_by_newer_report" if _rep_key(rep) < _rep_key(chosen) else "not_signed_replacement"
                rejected.append((rep.report_id, reason))
        status = "unavailable"
        count: Optional[int] = None
        settles = None
        if chosen is not None:
            cflags = rep_flags.get(chosen.report_id, set())
            settles = chosen.settles_on
            if chosen.count is None or (cflags & PENDING_FLAGS):
                status = "pending"
            elif cflags & PARTIAL_FLAGS:
                status, count = "partial_window", chosen.count
            else:
                status, count = "confirmed", chosen.count

        secs: list[SecondaryReport] = list(ev.secondaries.get(d.delivery_id, []))
        sec_rejected: list[tuple[str, str]] = []
        matching = []
        for s in sorted(secs, key=_rep_key):
            if s.metric != req.secondary_metric:
                sec_rejected.append((s.report_id, "wrong_metric"))
            else:
                matching.append(s)
        sec = matching[-1] if matching else None
        for s in matching[:-1]:
            sec_rejected.append((s.report_id, "replaced_by_newer_report"))
        if sec is None:
            sec_status = "unavailable"
        elif sec.numerator is None:
            sec_status = "pending"
        elif sec.denominator is None or sec.denominator <= 0:
            sec_status = "unavailable"
        else:
            sec_status = "confirmed"

        out[d.delivery_id] = DeliveryMetrics(
            delivery_id=d.delivery_id, ad_id=d.ad_id, scope_id=d.scope_id, spend_cents=d.spend_cents,
            outcome_count=count, outcome_status=status,
            outcome_report_id=chosen.report_id if chosen else None,
            outcome_rejected=rejected,
            secondary_numerator=sec.numerator if sec else None,
            secondary_denominator=sec.denominator if sec else None,
            secondary_status=sec_status,
            secondary_report_id=sec.report_id if sec else None,
            secondary_settles_on=sec.settles_on if sec else None,
            outcome_settles_on=settles,
            secondary_rejected=sec_rejected,
            funnel=funnel,
        )
    return out


# ---------------------------------------------------------------------------
# Candidates
# ---------------------------------------------------------------------------


def _tokens(text: str) -> set[str]:
    toks = set()
    for w in re.findall(r"[a-z]+", (text or "").lower()):
        stem = w[:6]
        if len(w) < 3 or stem in _STOP_TOKENS or w in _STOP_TOKENS:
            continue
        toks.add(stem)
    return toks


def match_secondary_metric(rule: Rule, metrics: Iterable[str], primary_metric: str) -> tuple[Optional[str], str]:
    """Pick the secondary report metric a ``secondary_requirement`` refers to.

    Tokens come from the rule's hint subjects (falling back to its quotes and
    condition). The metric with the largest stem overlap wins; ties prefer the
    request's own secondary metric. With no overlap, a rule that states a
    percentage applies to the request's secondary metric.
    """
    hint = " ".join(rule.subjects) if rule.subjects else ""
    if not _tokens(hint):
        hint = " ".join([q.text for q in rule.quotes] + [rule.condition or ""])
    want = _tokens(hint)
    best: list[tuple[int, str]] = []
    for m in sorted(set(metrics)):
        score = len(want & _tokens(m.replace("_", " ")))
        if score > 0:
            best.append((score, m))
    if best:
        top = max(s for s, _ in best)
        tops = [m for s, m in best if s == top]
        if len(tops) == 1:
            return tops[0], f"matched by tokens {sorted(want & _tokens(tops[0].replace('_', ' ')))}"
        if primary_metric in tops:
            return primary_metric, "tie resolved to the request secondary metric"
        return None, f"ambiguous metric match {tops}"
    if rule.get("limit_pct") is not None:
        return primary_metric, "no token match; percentage applied to the request secondary metric"
    return None, "no secondary report metric matches the requirement"


def _newest_secondary(ev: CaseEvidence, delivery_ids: list[str], metric: str) -> list[SecondaryReport]:
    """Newest report of ``metric`` for each delivery (deliveries without one are skipped)."""
    out = []
    for did in delivery_ids:
        reps = [s for s in ev.secondaries.get(did, []) if s.metric == metric]
        if reps:
            out.append(max(reps, key=_rep_key))
    return out


def evaluate_secondary_requirement(rule: Rule, ev: CaseEvidence, delivery_ids: list[str]) -> dict:
    """Check one extra secondary requirement for a candidate. Returns a result dict with ``met``."""
    req = ev.request
    flags = flags_of(rule)
    if not ("zero_required" in flags or rule.val("limit_pct") is not None or rule.val("count") is not None):
        # Restates or describes the secondary check without a threshold: nothing extra to gate on.
        return {"rule_id": rule.rule_id, "source_id": rule.source_id, "metric": None,
                "match": "no threshold in the requirement", "report_ids": [], "numerator": None,
                "denominator": None, "operator": None, "limit": None, "status": "no_condition", "met": None}
    own_metrics = {s.metric for did in delivery_ids for s in ev.secondaries.get(did, [])}
    all_metrics = {s.metric for reps in ev.secondaries.values() for s in reps} | {req.secondary_metric}
    metric, why = match_secondary_metric(rule, all_metrics, req.secondary_metric)
    res = {"rule_id": rule.rule_id, "source_id": rule.source_id, "metric": metric, "match": why,
           "report_ids": [], "numerator": None, "denominator": None, "operator": None, "limit": None,
           "status": "unavailable", "met": None}
    if metric is None:
        return res
    reps = _newest_secondary(ev, delivery_ids, metric) if metric in own_metrics else []
    if len(reps) != len(delivery_ids) or not reps:
        return res
    res["report_ids"] = [r.report_id for r in reps]
    if any(r.numerator is None for r in reps):
        res["status"] = "pending"
        return res
    num = sum(r.numerator for r in reps)
    den = sum((r.denominator or 0) for r in reps)
    res["numerator"], res["denominator"] = num, den
    if any(r.denominator is None for r in reps) or den <= 0:
        return res
    res["status"] = "confirmed"
    checks: list[Optional[bool]] = []
    if "zero_required" in flags:
        checks.append(num == 0)
        res["operator"], res["limit"] = "==", 0
    limit_pct = rule.val("limit_pct")
    if limit_pct is not None:
        if "floor" in flags:
            op = ">="
        elif "ceiling" in flags:
            op = "<="
        elif metric == req.secondary_metric:
            op = req.secondary_operator
        else:
            op = "<="
        res["operator"], res["limit"] = op, display_limit(Fraction(limit_pct))
        checks.append(meets_limit(num, den, op, Fraction(limit_pct)))
    count = rule.val("count")
    if count is not None and "zero_required" not in flags:
        if "floor" in flags:
            checks.append(num >= int(count))
            res["operator"], res["limit"] = ">=", int(count)
        elif "ceiling" in flags:
            checks.append(num <= int(count))
            res["operator"], res["limit"] = "<=", int(count)
        else:
            res["status"] = "unresolved"
            return res
    if not checks:
        res["status"] = "unresolved"
        return res
    res["met"] = all(c is True for c in checks)
    return res


def _incentive_deducted(rule: Rule) -> bool:
    """True when the contribution is already net of the per-order incentive.

    Only an explicit ``after_incentive`` without ``before_incentive`` counts;
    conflicting flags fall back to subtracting the request's incentive.
    """
    fl = flags_of(rule)
    return "after_incentive" in fl and "before_incentive" not in fl


def _contribution(ev: CaseEvidence, rules: CaseRules, ad_id: str, scope_id: str,
                  current: Optional[AdLimit]) -> tuple[Optional[int], Optional[str], bool]:
    """(unit value cents, source id, incentive already deducted) for one placement."""
    contribs = [r for r in rules.of_kind("contribution") if "not_approved" not in flags_of(r)
                and r.val("amount_usd") is not None]
    lim_ids = limit_index(ev)
    if current is not None:
        own = [r for r in contribs if r.source_id == current.limit_id]
        if own:
            r = own[0]
            return int(r.val("amount_usd")), r.source_id, _incentive_deducted(r)
    q = [r for r in contribs if r.source_id not in lim_ids and applies_to(r, ev, ad_id, scope_id)
         and rule_targets(r, ev)[0] is not None]
    if q:
        q.sort(key=lambda r: (r.val("effective_date") or "", r.val("published_date") or "", num_key(r.rule_id)))
        as_of = ev.request.as_of
        q = [r for r in q if (r.val("effective_date") or "") <= as_of and (r.val("published_date") or "") <= as_of]
        if q:
            r = q[-1]
            return int(r.val("amount_usd")), r.source_id, _incentive_deducted(r)
    if ev.request.outcome_value_cents is not None:
        return ev.request.outcome_value_cents, ev.request.case_id, False
    return None, None, False


def parse_unresolved(entry: str) -> tuple[Optional[str], Optional[str], Optional[str], str]:
    """Split a terms.unresolved_entry "source_id|field|status|detail"; free text gives (None, None, None, text)."""
    parts = entry.split("|", 3)
    if len(parts) == 4:
        return parts[0], parts[1], parts[2], parts[3]
    return None, None, None, entry


def unresolved_hits(entries: Iterable[str], ids: set[str]) -> list[str]:
    """Unresolved entries that block a placement whose evidence IDs are ``ids``.

    Formatted entries block through their source ID only, and never when the
    status is "offline" (no model: structured defaults apply). Free-text notes
    block when they name one of the IDs.
    """
    hits = []
    for e in entries:
        src, _, status, _ = parse_unresolved(e)
        if src is not None:
            if status != "offline" and src in ids:
                hits.append(e)
        elif set(ID_IN_TEXT_RE.findall(e)) & ids:
            hits.append(e)
    return hits


def _check_source(rules: CaseRules, rule_id: str) -> str:
    for r in rules.rules:
        if r.rule_id == rule_id:
            return r.source_id
    return rule_id.rsplit("#", 1)[0]


def _combine(ev: CaseEvidence, dms: list[DeliveryMetrics]) -> tuple[dict, list[str]]:
    """Merge several deliveries of one ad in one scope into one evidence record."""
    notes: list[str] = []
    if len(dms) == 1:
        d = dms[0]
        return {"spend": d.spend_cents, "count": d.outcome_count, "status": d.outcome_status,
                "out_ids": [d.outcome_report_id] if d.outcome_report_id else [],
                "num": d.secondary_numerator, "den": d.secondary_denominator, "sec_status": d.secondary_status,
                "sec_ids": [d.secondary_report_id] if d.secondary_report_id else [],
                "delivery_ids": [d.delivery_id], "settles": d.outcome_settles_on,
                "sec_settles": d.secondary_settles_on}, notes
    dates = {x.delivery_id: (ev.delivery(x.delivery_id).delivery_date if ev.delivery(x.delivery_id) else "") for x in dms}
    if all(x.outcome_status == "confirmed" for x in dms):
        if all(x.secondary_status == "confirmed" for x in dms):
            num = sum(x.secondary_numerator for x in dms)
            den = sum(x.secondary_denominator for x in dms)
            sec_status = "confirmed"
        else:
            num = den = None
            sec_status = "pending" if any(x.secondary_status == "pending" for x in dms) else "unavailable"
        notes.append("summed spend and counts across deliveries " + ", ".join(x.delivery_id for x in dms))
        return {"spend": sum(x.spend_cents for x in dms), "count": sum(x.outcome_count for x in dms),
                "status": "confirmed", "out_ids": [x.outcome_report_id for x in dms],
                "num": num, "den": den, "sec_status": sec_status,
                "sec_ids": [x.secondary_report_id for x in dms if x.secondary_report_id],
                "delivery_ids": [x.delivery_id for x in dms], "settles": None,
                "sec_settles": max((x.secondary_settles_on or "" for x in dms), default="") or None}, notes
    settled = [x for x in dms if x.outcome_status == "confirmed"]
    pool = settled or dms
    pick = max(pool, key=lambda x: (dates[x.delivery_id], num_key(x.delivery_id)))
    others = [x.delivery_id for x in dms if x.delivery_id != pick.delivery_id]
    notes.append(f"used {'newest settled' if settled else 'newest'} delivery {pick.delivery_id}; "
                 f"not summed with {', '.join(others)} because not every count is confirmed")
    single, _ = _combine(ev, [pick])
    return single, notes


def build_candidates(ev: CaseEvidence, rules: Optional[CaseRules], dm: dict[str, DeliveryMetrics],
                     checks: Optional[list[RequirementCheck]] = None) -> list[Candidate]:
    """One candidate per (ad, case scope) with at least one delivery there."""
    req = ev.request
    rules = rules or CaseRules(req.case_id)
    checks = list(checks or [])
    incentive = req.incentive_cost_cents or 0
    scope_by_id = {s.scope_id: s for s in case_scopes(ev)}
    groups: dict[tuple[str, str], list[str]] = {}
    for d in ev.deliveries:
        if d.scope_id in scope_by_id and d.delivery_id in dm:
            groups.setdefault((d.ad_id, d.scope_id), []).append(d.delivery_id)

    market_rules = [r for r in rules.of_kind("market_status") if flags_of(r) & CLOSED_MARKET_FLAGS]
    min_rules = [r for r in rules.of_kind("min_outcomes") if r.val("count") is not None]
    sec_rules = rules.of_kind("secondary_requirement")
    cur_ids = current_limit_ids(ev)

    out: list[Candidate] = []
    for (ad_id, scope_id) in sorted(groups, key=lambda k: (num_key(k[1]), num_key(k[0]))):
        scope = scope_by_id[scope_id]
        ad = ev.ads.get(ad_id)
        dids = groups[(ad_id, scope_id)]
        comb, notes = _combine(ev, [dm[x] for x in dids])
        blockers: list[str] = []
        extra: dict = {"delivery_ids": comb["delivery_ids"]}

        if ad is None:
            blockers.append("not_client_ad")
        elif ad.ad_source != "campaign":
            blockers.append("peer_ad")
        elif ad.campaign_id != req.campaign_id:
            blockers.append("not_client_ad")
        if scope.eligible is not True:
            blockers.append("ineligible_scope")

        current = ev.current_limit(scope_id, ad_id)
        cap_cents = None
        cap_sources: list[str] = []
        if scope.max_spend_cents is not None and scope.max_spend_cents <= 0:
            blockers.append("zero_cap")
            extra["zero_cap_source"] = scope_id
        if current is not None:
            extra["current_limit_id"] = current.limit_id
            if current.max_spend_cents is not None:
                cap_cents = current.max_spend_cents
                cap_sources.append(current.limit_id)
                if current.max_spend_cents <= 0 and "zero_cap" not in blockers:
                    blockers.append("zero_cap")
                    extra["zero_cap_source"] = current.limit_id
            if current.remaining_capacity is not None:
                extra["remaining_capacity"] = current.remaining_capacity
                if current.remaining_capacity <= 0:
                    blockers.append("closed_capacity")

        for r in market_rules:
            if applies_to(r, ev, ad_id, scope_id) and rule_targets(r, ev)[1] is not None:
                blockers.append("market_closed")
                extra.setdefault("market_rules", []).append(r.rule_id)
                break

        status = comb["status"]
        count = comb["count"]
        spend = comb["spend"]
        if status == "pending":
            blockers.append("outcome_pending")
        elif status == "unavailable":
            blockers.append("outcome_unavailable")
        elif status == "partial_window":
            blockers.append("outcome_partial_window")
        elif count == 0:
            blockers.append("zero_outcomes")
        elif spend <= 0:
            blockers.append("no_spend")

        for r in min_rules:
            if targets_candidate(r, ev, ad_id, scope_id) and status == "confirmed" and count is not None \
                    and count < int(r.val("count")):
                blockers.append("min_outcomes")
                extra.setdefault("min_outcomes_rules", []).append(r.rule_id)
                break

        # Request secondary metric.
        sec_ok = meets_limit(comb["num"], comb["den"], req.secondary_operator, req.secondary_limit_pct) \
            if comb["sec_status"] == "confirmed" else None
        cohort = next((r for r in sec_rules if r.get("size") and "worst_case_required" in flags_of(r)), None)
        bound = None
        # The worst-case bound for an unsettled cohort used a hand-written parser for one question wording
        # (routing_audit.py, removed). Without a model-extracted bound the report stays pending.
        _ = cohort
        if bound:
            extra["routing_bound"] = bound
            if not bound["passes"]:
                blockers.append("routing_bound_exceeded")
        elif comb["sec_status"] == "pending":
            blockers.append("secondary_pending")
        elif comb["sec_status"] == "unavailable":
            blockers.append("secondary_unavailable")
        elif sec_ok is False:
            blockers.append("secondary_fail")

        # Extra audited requirements.
        req_results = []
        for r in sec_rules:
            if r is cohort:  # evaluated above against the specified pending language only
                continue
            if not targets_candidate(r, ev, ad_id, scope_id):
                continue
            res = evaluate_secondary_requirement(r, ev, comb["delivery_ids"])
            req_results.append(res)
        if req_results:
            extra["secondary_requirements"] = req_results
            gating = [x for x in req_results if x["status"] != "no_condition"]
            if any(x["met"] is False for x in gating):
                blockers.append("secondary_requirement")
            elif any(x["status"] == "pending" for x in gating):
                blockers.append("secondary_requirement_pending")
            elif any(x["status"] == "unresolved" for x in gating):
                blockers.append("secondary_requirement_unresolved")
            elif any(x["met"] is None for x in gating):
                blockers.append("secondary_requirement_unavailable")

        # Creative requirement checks from media.
        cre = []
        for c in checks:
            if c.ad_id != ad_id or (c.scope_id is not None and c.scope_id != scope_id):
                continue
            src = _check_source(rules, c.rule_id)
            on_current_row = current is not None and src == current.limit_id
            cre.append({"rule_id": c.rule_id, "satisfied": c.satisfied, "current_limit_row": on_current_row})
            if c.satisfied is False or (c.satisfied is None and on_current_row):
                if "creative_requirement" not in blockers:
                    blockers.append("creative_requirement")
        if cre:
            extra["creative_checks"] = cre

        # Unresolved material notes bound to this placement's evidence.
        mine = {ad_id, scope_id} | set(comb["delivery_ids"]) | set(comb["out_ids"]) | set(comb["sec_ids"])
        mine |= {lid for lid, key in cur_ids.items() if key == (scope_id, ad_id)}
        hits = unresolved_hits(rules.unresolved, mine)
        if hits:
            blockers.append("unresolved_rule")
            extra["unresolved"] = hits

        # Value per outcome for net_value.
        contribution, contrib_src, after_inc = _contribution(ev, rules, ad_id, scope_id, current)
        net_unit = None
        if contribution is not None:
            net_unit = contribution if after_inc else contribution - incentive
            extra["contribution_source"] = contrib_src
            extra["net_unit_cents"] = net_unit
            extra["incentive_deducted"] = not after_inc and incentive > 0

        primary, efficiency = _primary(req.objective, spend, count, status, net_unit)
        if req.objective == "net_value":
            if net_unit is None and status == "confirmed":
                blockers.append("no_unit_value")
            elif efficiency is not None and efficiency <= 0 and "zero_outcomes" not in blockers:
                blockers.append("nonpositive_net_value")
        primary.source_ids = list(comb["out_ids"])

        sec_value = pct_fraction(comb["num"], comb["den"]) if comb["sec_status"] == "confirmed" else None
        secondary = MetricValue(
            name=req.secondary_metric, value=round2(sec_value), unit="percent", status=comb["sec_status"],
            exact=sec_value, numerator=comb["num"], denominator=comb["den"],
            operator=req.secondary_operator, limit=display_limit(req.secondary_limit_pct),
            meets_limit=sec_ok, source_ids=list(comb["sec_ids"]),
        )
        if comb["settles"]:
            extra["outcome_settles_on"] = comb["settles"]
        if comb["sec_settles"]:
            extra["secondary_settles_on"] = comb["sec_settles"]

        out.append(Candidate(
            ad_id=ad_id, scope_id=scope_id, delivery_ids=list(comb["delivery_ids"]), spend_cents=spend,
            outcome_count=count if status in ("confirmed", "partial_window") else None,
            outcome_status=status, outcome_report_ids=list(comb["out_ids"]),
            secondary_report_ids=list(comb["sec_ids"]), primary=primary, secondary=secondary,
            fundable=not blockers, blockers=blockers, cap_cents=cap_cents, cap_sources=cap_sources,
            scope_cap_cents=scope.max_spend_cents, contribution_cents=contribution,
            efficiency=efficiency if status == "confirmed" else None, notes=notes, extra=extra,
        ))
    return out


def _primary(objective: str, spend: int, count: Optional[int], status: str,
             net_unit: Optional[int]) -> tuple[MetricValue, Optional[Fraction]]:
    """Display metric and rank value (higher is better) for one candidate."""
    confirmed = status == "confirmed" and count is not None
    eff: Optional[Fraction] = None
    if objective == "net_value":
        value = exact = None
        st = status
        if confirmed and net_unit is not None:
            exact = Fraction(count * net_unit - spend, 100)
            value = round2(exact)
            if spend > 0:
                eff = Fraction(count * net_unit, spend) - 1
        elif confirmed:
            st = "unavailable"
        return MetricValue(name="net_value", value=value, unit="USD", status=st, exact=exact), eff
    if objective == "max_confirmed_outcomes":
        value = count if confirmed else None
        if confirmed and spend > 0:
            eff = Fraction(count, spend)
        return MetricValue(name="max_confirmed_outcomes", value=value, unit="count", status=status,
                           exact=Fraction(count) if confirmed else None), eff
    # cost_per_outcome (default)
    exact = Fraction(spend, 100 * count) if confirmed and count > 0 else None
    if confirmed and spend > 0:
        eff = Fraction(count, spend)
    return MetricValue(name="cost_per_outcome", value=round2(exact), unit="USD", status=status, exact=exact), eff


def rank_key(c: Candidate) -> tuple:
    """Sort key: higher efficiency, then more outcomes, then ad id, then scope id."""
    eff = c.efficiency if c.efficiency is not None else Fraction(-10 ** 9)
    return (-eff, -(c.outcome_count or 0), num_key(c.ad_id), num_key(c.scope_id))
