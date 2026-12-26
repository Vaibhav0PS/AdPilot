"""Completed A/B comparisons and proposed follow-up tests.

``analyze_comparisons`` reconstructs every recorded comparison from its rows:
arms map by recorded delivery IDs (arm labels can be reversed between cases),
deliveries of one arm are pooled only when the assignment terms establish a
disjoint, deduplicated roster (spend and counts are summed before dividing),
and the varied / held-fixed lists are verified against the ad catalog, the
scopes, the delivery dates and the played windows. A specific element gets
credit only when the comparison isolates it.

``propose_test`` designs one controlled follow-up when the request asks for a
test or a conditional_test condition holds today. Pricing adds both arms and
any one-time fee (an all-in total counts once) and compares it with the money
left after the rollout (``alloc.unallocated_cents``); the test is never
deducted from today's balance. Result date = start + full delivery days +
review days with the stated day-zero convention; unique participants per arm
must cover the minimum.
"""
from __future__ import annotations

import math
import re
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any, Optional

import media
from models import (
    Ad,
    AllocationResult,
    ArmResult,
    CaseEvidence,
    Comparison,
    DeliveryMetrics,
    MetricValue,
    Observation,
    Rule,
    cents_to_usd,
    pct_fraction,
    round2,
    usd_text,
)

ALLOW_POOL = {"pooling_allowed", "deduplicated_roster"}
BLOCK_POOL = {"pooling_not_allowed", "overlap", "repeat_users"}
# Fallback used only when no assignment_rule term was extracted for the comparison.
TEXT_ALLOW = re.compile(r"disjoint|passed deduplication|deduplicated roster|distinct eligible keys|one eligible assignment per subject", re.I)
TEXT_BLOCK = re.compile(r"repeat (?:shoppers|users|visitors|customers)|overlap|cannot be joined|unlinked|no cross-list|"
                        r"replenish|still open|not deduplicated", re.I)
PROVISIONAL = {"provisional", "superseded", "next_window", "not_approved"}


def _num(identifier: str) -> tuple:
    m = re.search(r"(\d+)$", identifier)
    return (identifier.rsplit("_", 1)[0], int(m.group(1)) if m else 0)


def meets_limit(numerator: Optional[int], denominator: Optional[int], operator: str, limit_pct: Fraction) -> Optional[bool]:
    """Inclusive cross-multiplied check (same semantics as metrics.meets_limit)."""
    if numerator is None or denominator is None or denominator <= 0:
        return None
    if operator == ">=":
        return 100 * numerator >= limit_pct * denominator
    return 100 * numerator <= limit_pct * denominator


def _limit_display(limit: Fraction) -> float | int:
    return int(limit) if limit.denominator == 1 else round2(limit)


def pct_text(x: Optional[Fraction]) -> str:
    if x is None:
        return "n/a"
    return media._pct_text(x) + "%"


def cents_round(x: Fraction) -> int:
    """Match the displayed primary metric, leaving exact comparisons unchanged."""
    return round(100 * round2(x / 100))


def _humanize(name: str) -> str:
    return name.replace("_", " ")


# ---------------------------------------------------------------------------
# Arm metrics
# ---------------------------------------------------------------------------


def _unit_value_cents(ev: CaseEvidence, rules: list[Rule], ad_id: str) -> tuple[Optional[int], bool]:
    """Contribution per outcome for net value: validated contribution rule for the ad, else outcome_value_usd.

    Returns (cents, already_after_incentive).
    """
    for r in rules:
        if r.kind != "contribution" or r.val("amount_usd") is None:
            continue
        srcs = media.limit_sources(ev)
        bound = r.source_id in srcs and srcs[r.source_id][1] == ad_id and srcs[r.source_id][2]
        if ad_id in r.subjects or bound:
            if "not_approved" in r.flags:
                continue
            return int(r.val("amount_usd")), "after_incentive" in r.flags
    return ev.request.outcome_value_cents, False


def arm_result(ev: CaseEvidence, rules: list[Rule], dm: dict[str, DeliveryMetrics], arm_id: str, delivery_ids: list[str],
               pooled: bool, note: str = "") -> ArmResult:
    req = ev.request
    mets = [dm.get(d) for d in delivery_ids]
    dels = [ev.delivery(d) for d in delivery_ids]
    spend = sum((m.spend_cents if m else (d.spend_cents if d else 0)) for m, d in zip(mets, dels))
    ad_ids = list(dict.fromkeys(d.ad_id for d in dels if d))
    o_status = "confirmed"
    outcomes: Optional[int] = 0
    o_src: list[str] = []
    for m in mets:
        if m is None or m.outcome_status == "unavailable":
            o_status, outcomes = ("unavailable" if o_status != "pending" else "pending"), None
        elif m.outcome_status != "confirmed" or m.outcome_count is None:
            o_status, outcomes = "pending", None
        elif outcomes is not None:
            outcomes += m.outcome_count
        if m and m.outcome_report_id:
            o_src.append(m.outcome_report_id)
    s_status = "confirmed"
    num: Optional[int] = 0
    den: Optional[int] = 0
    s_src: list[str] = []
    for m in mets:
        if m is None or m.secondary_status == "unavailable" or (m.secondary_status == "confirmed" and not m.secondary_denominator):
            s_status = "unavailable" if s_status != "pending" else "pending"
            num = den = None
        elif m.secondary_status != "confirmed" or m.secondary_numerator is None:
            s_status = "pending"
            num = den = None
        elif num is not None and den is not None:
            num += m.secondary_numerator
            den += m.secondary_denominator
        if m and m.secondary_report_id:
            s_src.append(m.secondary_report_id)
    if s_status != "confirmed":
        num = den = None
    # Primary metric by objective (cost per outcome is also kept in the finding for every objective).
    obj = req.objective
    if obj == "max_confirmed_outcomes":
        primary = MetricValue(name="max_confirmed_outcomes", value=outcomes if o_status == "confirmed" else None, unit="count",
                              status=o_status, exact=Fraction(outcomes) if outcomes is not None else None, source_ids=o_src)
    elif obj == "net_value":
        unit, after = _unit_value_cents(ev, rules, ad_ids[0]) if ad_ids else (None, False)
        inc = 0 if after else (req.incentive_cost_cents or 0)
        if o_status == "confirmed" and outcomes is not None and unit is not None:
            net = outcomes * (unit - inc) - spend
            primary = MetricValue(name="net_value", value=cents_to_usd(net), unit="USD", status="confirmed", exact=Fraction(net, 100), source_ids=o_src)
        else:
            primary = MetricValue(name="net_value", value=None, unit="USD", status=o_status if o_status != "confirmed" else "unavailable", source_ids=o_src)
    else:
        if o_status == "confirmed" and outcomes:
            exact = Fraction(spend, outcomes * 100)
            primary = MetricValue(name="cost_per_outcome", value=round2(exact), unit="USD", status="confirmed", exact=exact, source_ids=o_src)
        else:
            primary = MetricValue(name="cost_per_outcome", value=None, unit="USD",
                                  status="unavailable" if o_status == "confirmed" else o_status, source_ids=o_src)
    rate = pct_fraction(num, den) if s_status == "confirmed" else None
    secondary = MetricValue(name=req.secondary_metric, value=round2(rate) if rate is not None else None, unit="percent",
                            status=s_status if not (s_status == "confirmed" and rate is None) else "unavailable", exact=rate,
                            numerator=num, denominator=den, operator=req.secondary_operator,
                            limit=_limit_display(req.secondary_limit_pct),
                            meets_limit=meets_limit(num, den, req.secondary_operator, req.secondary_limit_pct) if s_status == "confirmed" else None,
                            source_ids=s_src)
    return ArmResult(arm_id=arm_id, delivery_ids=list(delivery_ids), ad_ids=ad_ids, spend_cents=spend,
                     outcomes=outcomes if o_status == "confirmed" else None, primary=primary, secondary=secondary,
                     pooled=pooled, pool_note=note)


# ---------------------------------------------------------------------------
# Pooling
# ---------------------------------------------------------------------------


def _assignment_flags(rules: list[Rule], cid: str, arm_id: str, delivery_ids: list[str]) -> tuple[set[str], bool]:
    """Assignment flags for the comparison (rows of this arm and comparison-wide), and whether any term exists."""
    flags: set[str] = set()
    found = False
    prefix = f"{cid}/"
    for r in rules:
        if r.kind != "assignment_rule" or not r.source_id.startswith(prefix):
            continue
        found = True
        flags |= set(r.flags)
    return flags, found


def pool_decision(ev: CaseEvidence, rules: list[Rule], cid: str, arm_id: str, delivery_ids: list[str],
                  unresolved: Optional[list[str]] = None) -> tuple[bool, str]:
    """(pool?, reason) for several deliveries recorded under one arm.

    Conservative: pooling needs an allowing term and no blocking evidence. An
    assignment note of this comparison that could not be extracted, or a
    blocking phrase anywhere in the arm's notes, keeps the deliveries separate.
    """
    flags, found = _assignment_flags(rules, cid, arm_id, delivery_ids)
    rows = [r for r in ev.ab_rows.get(cid, []) if r.arm_id == arm_id and r.delivery_id in delivery_ids]
    pending = [u for u in (unresolved or []) if u.startswith(f"{cid}/") and "|ab_tests.assignment_method|" in u]
    if pending:
        return False, "an assignment note for this comparison is unresolved; deliveries kept separate"
    note = " ".join(r.assignment_method for r in rows)
    if TEXT_BLOCK.search(note):
        return False, "assignment note reports overlapping or unlinked cohorts; deliveries kept separate"
    if found:
        blocked = sorted(flags & BLOCK_POOL)
        allowed = sorted(flags & ALLOW_POOL)
        if blocked:
            return False, f"assignment terms flag {', '.join(blocked)}; cohorts are not shown to be disjoint"
        if allowed:
            return True, f"assignment terms establish {', '.join(allowed)}"
        # Terms exist but say nothing about pooling: fall through to the recorded assignment text.
    text = " ".join(r.assignment_method for r in rows)
    src = "terms silent on pooling; read from the assignment note" if found else "no extracted term; read from the assignment note"
    if TEXT_BLOCK.search(text):
        return False, f"assignment note reports overlapping or unlinked cohorts ({src})"
    if TEXT_ALLOW.search(text):
        return True, f"assignment note reports a disjoint, deduplicated roster ({src})"
    return False, "no assignment term establishes a disjoint, deduplicated roster"


# ---------------------------------------------------------------------------
# What changed and what stayed fixed (verified against records)
# ---------------------------------------------------------------------------


def _copy_change(a: Optional[str], b: Optional[str]) -> Optional[str]:
    a, b = (a or "").strip(), (b or "").strip()
    if a == b:
        return None
    if a and b.endswith(a) and len(b) > len(a):
        return f"opening sentence added: “{b[: len(b) - len(a)].strip()}”"
    if b and a.endswith(b) and len(a) > len(b):
        return f"opening sentence removed: “{a[: len(a) - len(b)].strip()}”"
    if a and b.startswith(a):
        return f"closing sentence added: “{b[len(a):].strip()}”"
    if b and a.startswith(b):
        return f"closing sentence removed: “{a[len(b):].strip()}”"
    return "ad copy wording"


def _media_label(path: str) -> str:
    return media.asset_kind(path) or "media"


def _stated(rules: list[Rule], cid: str) -> tuple[list[str], list[str]]:
    """Changed / held-fixed element words from arm_change terms (control-side 'retains' rows excluded)."""
    changed: list[str] = []
    fixed: list[str] = []
    for r in rules:
        if r.kind != "arm_change" or not r.source_id.startswith(f"{cid}/"):
            continue
        words = [s for s in r.subjects if not media.ID_RE.match(s)]
        if r.field == "ab_tests.held_fixed" or "held_fixed" in r.flags:
            fixed += words
        elif "control" not in r.flags or "treatment" in r.flags:
            changed += words
    return list(dict.fromkeys(changed)), list(dict.fromkeys(fixed))


# Change categories, most specific first. Unknown words form their own category.
_CHANGE_CATEGORIES: list[tuple[str, tuple[str, ...]]] = [
    ("language", ("language", "translat", "marathi", "hindi", "english", "spanish")),
    ("cta", ("cta", "button", "call to action")),
    ("flavor", ("flavor", "flavour", "taste", "variant")),
    ("composition", ("composition", "framing", "layout", "count", "crop")),
    ("offer", ("offer", "price", "discount", "incentive")),
    ("audience", ("audience", "targeting", "region", "market")),
    ("placement", ("placement", "platform", "channel")),
    ("copy", ("copy", "caption", "sentence", "line", "headline", "text", "wording", "message")),
    ("media", ("video", "image", "still", "attachment", "asset", "media", "presentation", "cut", "footage", "playback", "played")),
]


def change_category(word: str) -> str:
    low = word.lower()
    for cat, toks in _CHANGE_CATEGORIES:
        if any(t in low for t in toks):
            return cat
    return low


_FIXED_TOKENS = {
    "copy": ("copy", "caption", "body"), "CTA": ("cta", "button", "call to action"), "media asset": ("media", "asset", "video", "image", "still", "attachment"),
    "audience": ("audience", "cohort", "eligib"), "placement": ("placement", "platform", "channel", "feed"),
    "delivery dates": ("date",), "spend per arm": ("spend", "budget"),
}


def _visual_changes(ev, cid, arm_dels):
    """Only trust explicit descriptions of a change shared by the compared arms."""
    evidence = []
    for arm, deliveries in arm_dels.items():
        labels = set()
        for row in ev.ab_rows.get(cid, []):
            if (row.arm_id != arm or row.delivery_id not in deliveries
                    or row.reported_on > ev.request.as_of):
                continue
            for phrase in re.findall(r"\b(?:image|photo|still|visual)\s+(?:changed|differed|differs)\b([^.!?]+)",
                                     row.changed_element or "", re.I):
                # The changed visual element is recorded as stated; no product-specific vocabulary.
                labels.add(re.sub(r"\s+", " ", phrase).strip(" ,;:").lower()[:60] or "visual")
        evidence.append(labels)
    return set.intersection(*evidence) if len(evidence) >= 2 else set()


def verify_design(ev: CaseEvidence, rules: list[Rule], cid: str, arm_dels: dict[str, list[str]]) -> dict:
    """Verified varied / held_fixed lists for a comparison, plus stated items and contradictions.

    Each arm is represented by its first counted delivery. Copy, CTA, media,
    played window, copy language, scope (audience, placement), delivery dates
    and spend are compared from the records. Stated changes from arm_change
    terms that the records do not already show are appended as "(stated)".
    """
    arms = list(arm_dels)
    first = {a: ev.delivery(arm_dels[a][0]) for a in arms if arm_dels[a]}
    ads = {a: ev.ads.get(d.ad_id) for a, d in first.items() if d}
    scopes = {a: ev.scope(d.scope_id) for a, d in first.items() if d}
    changes: list[tuple[str, str]] = []          # (label, category)
    fixed: list[str] = []
    notes: list[str] = []
    if len(ads) < 2 or any(v is None for v in ads.values()) or any(v is None for v in scopes.values()):
        return {"varied": [], "held_fixed": [], "verified_varied": [], "stated_changed": [], "stated_fixed": [],
                "contradictions": [], "notes": ["arms incomplete"]}
    a0 = arms[0]
    others = arms[1:]
    ad0, sc0 = ads[a0], scopes[a0]

    def all_same(fn) -> bool:
        return all(fn(ads[a], scopes[a]) == fn(ad0, sc0) for a in others)

    # Copy and its language (check both the copy and the audience language setting)
    lang = {a: media.copy_language(ads[a].ad_copy, scopes[a].language) for a in arms}
    if any(lang[a]["script"] != lang[a0]["script"] or lang[a]["language"] != lang[a0]["language"] for a in others):
        changes.append(("copy language (" + " vs ".join(lang[a]["label"] or "unknown" for a in arms) + ")", "language"))
        notes.append("audience language setting: " + ", ".join(sorted({scopes[a].language or "unset" for a in arms})))
    elif all_same(lambda ad, sc: (ad.ad_copy or "").strip()):
        if ad0.ad_copy:
            fixed.append("copy")
    else:
        for a in others:
            ch = _copy_change(ad0.ad_copy, ads[a].ad_copy)
            if ch and ch not in [c[0] for c in changes]:
                changes.append((ch, "copy"))
    # CTA
    if all_same(lambda ad, sc: (ad.cta or "")):
        if ad0.cta:
            fixed.append("CTA")
    else:
        changes.append(("CTA (" + " vs ".join(ads[a].cta or "none" for a in arms) + ")", "cta"))
    # Media and the portion that played
    if all_same(lambda ad, sc: ad.media_path or ""):
        if ad0.media_path:
            fixed.append("media asset")
            wins = {a: media.served_window(ev, arm_dels[a][0]) for a in arms}
            if all(w is not None for w in wins.values()):
                if len(set(wins.values())) > 1:
                    changes.append(("played portion of the same video (" +
                                    " vs ".join(media.fmt_range(w[0], w[1], precise_end=True, short=True) for w in wins.values()) + ")",
                                    "media"))
                else:
                    fixed.append("played portion")
    else:
        paths = [ads[a].media_path for a in arms]
        if any(not p for p in paths):
            kind = next(_media_label(p) for p in paths if p)
            changes.append((f"{kind} attached versus text only", "media"))
        else:
            changes.append(("media asset (" + " vs ".join(Path(p).name for p in paths) + ")", "media"))
    # Audience and placement
    if all(scopes[a].scope_id == sc0.scope_id for a in others):
        fixed += ["audience", "placement"]
    else:
        aud_fields = ("country", "region", "audience", "language", "age_band", "os", "device")
        diff = [f for f in aud_fields if any(getattr(scopes[a], f, None) != getattr(sc0, f, None) for a in others)]
        if diff:
            changes.append(("audience (" + ", ".join(diff) + ")", "audience"))
        else:
            fixed.append("audience")
        if any((scopes[a].platform, scopes[a].channel) != (sc0.platform, sc0.channel) for a in others):
            changes.append(("placement", "placement"))
        else:
            fixed.append("placement")
    # Dates and spend per arm (design balance, not creative changes)
    dates = {a: sorted({ev.delivery(d).delivery_date for d in arm_dels[a] if ev.delivery(d)}) for a in arms}
    if all(dates[a] == dates[a0] for a in others):
        fixed.append("delivery dates")
    else:
        notes.append("delivery dates differ: " + "; ".join(f"{a} {', '.join(dates[a])}" for a in arms))
    spends = {a: sum(ev.delivery(d).spend_cents for d in arm_dels[a] if ev.delivery(d)) for a in arms}
    if len(set(spends.values())) == 1:
        fixed.append("spend per arm")
    else:
        notes.append("spend differs: " + "; ".join(f"{a} {usd_text(spends[a])}" for a in arms))
    verified = [c[0] for c in changes]
    verified_cats = {c[1] for c in changes}
    stated_changed, stated_fixed = _stated(rules, cid)
    visual = _visual_changes(ev, cid, arm_dels) if "media" in verified_cats else set()
    # Descriptions of a caption or an absent CTA do not establish a change.
    same = set()
    if all_same(lambda ad, sc: (ad.ad_copy or "").strip()):
        same.add("copy")
    if all_same(lambda ad, sc: (ad.cta or "").strip()):
        same.add("cta")
    if all_same(lambda ad, sc: ad.media_path or ""):
        same.update(("composition", "flavor"))
    stated_changed = [s for s in stated_changed if change_category(s) not in same]
    if visual:
        stated_changed = [s for s in stated_changed if change_category(s) not in {"composition", "flavor"}]
        stated_changed.extend(sorted(visual))
    varied = list(verified)
    for s in stated_changed:
        cat = change_category(s)
        if cat not in verified_cats:
            varied.append(f"{s} (stated)")
            verified_cats.add(cat)
    contradictions = []
    for item in stated_fixed:
        cat = change_category(item)
        if "body copy" in item.lower() and any(v.startswith("opening sentence added") for v in verified):
            fixed.append("original body copy")
            continue
        if cat in {c[1] for c in changes}:
            contradictions.append(f"'{item}' is stated as held fixed but the records show a change in {cat}")
    extra_fixed = [item for item in stated_fixed
                   if not any(any(t in item.lower() for t in toks) for toks in _FIXED_TOKENS.values())]
    if not stated_fixed:
        text = " ".join(r.held_fixed for r in ev.ab_rows.get(cid, []))
        for word in ("offer", "destination"):
            if re.search(rf"\b{word}\b", text, re.I):
                extra_fixed.append(word)
    return {"varied": varied, "held_fixed": list(dict.fromkeys(fixed + extra_fixed)), "verified_varied": verified,
            "stated_changed": stated_changed, "stated_fixed": stated_fixed, "contradictions": contradictions, "notes": notes}


# ---------------------------------------------------------------------------
# Completed comparisons
# ---------------------------------------------------------------------------


def _arm_label(ar: ArmResult) -> str:
    pooled = " pooled" if ar.pooled and len(ar.delivery_ids) > 1 else ""
    return f"{ar.arm_id} ({' + '.join(ar.delivery_ids)}{pooled}, {', '.join(ar.ad_ids)})"


def _arm_sentence(ev: CaseEvidence, ar: ArmResult) -> str:
    req = ev.request
    sec_name = _humanize(req.secondary_metric)
    limit = f"{pct_text(req.secondary_limit_pct)}"
    op_word = "at or below" if req.secondary_operator == "<=" else "at or above"
    if ar.outcomes is not None:
        money = f"{usd_text(ar.spend_cents)} spend, {ar.outcomes} qualifying outcomes"
        if ar.outcomes:
            money += f", {usd_text(cents_round(Fraction(ar.spend_cents, ar.outcomes)))} per outcome"
        else:
            money += " (cost per outcome undefined)"
    else:
        money = f"{usd_text(ar.spend_cents)} spend, qualifying outcomes {ar.primary.status}"
    if ar.primary.name == "net_value" and ar.primary.value is not None:
        money += f", net value {usd_text(int(ar.primary.exact * 100))}"
    s = ar.secondary
    if s.status == "confirmed" and s.exact is not None:
        verdict = "meets" if s.meets_limit else "misses"
        sec = f"{sec_name} {s.numerator}/{s.denominator} = {pct_text(s.exact)}, {verdict} the {op_word} {limit} limit"
    else:
        sec = f"{sec_name} {s.status}"
    return f"{_arm_label(ar)}: {money}; {sec}."


def _better(ev: CaseEvidence, a: ArmResult, b: ArmResult) -> Optional[ArmResult]:
    """Arm better on the primary metric, or None when not comparable or tied."""
    if a.primary.exact is None or b.primary.exact is None:
        return None
    if a.primary.exact == b.primary.exact:
        return None
    if a.primary.name == "cost_per_outcome":
        return a if a.primary.exact < b.primary.exact else b
    return a if a.primary.exact > b.primary.exact else b


def build_finding(ev: CaseEvidence, results: list[ArmResult], design: dict, separate: list[ArmResult], pool_notes: list[str]) -> str:
    parts = [_arm_sentence(ev, ar) for ar in results]
    req = ev.request
    if len(results) == 2:
        a, b = results
        win = _better(ev, a, b)
        passing = [ar for ar in results if ar.secondary.meets_limit is True]
        failing = [ar for ar in results if ar.secondary.meets_limit is False]
        pending = [ar for ar in results if ar.secondary.meets_limit is None or ar.outcomes is None]
        metric = "cost per outcome" if win is None or win.primary.name == "cost_per_outcome" else _humanize(win.primary.name)
        if win is not None:
            lose = b if win is a else a
            s = f"{win.arm_id} is better on {metric}"
            if win in failing:
                s += f" but misses the {_humanize(req.secondary_metric)} limit"
                if lose in passing:
                    s += f"; {lose.arm_id} is the only arm within it"
            elif win in passing and lose in failing:
                s += f" and is the only arm within the {_humanize(req.secondary_metric)} limit"
            elif win in passing and lose in passing:
                s += "; both arms meet the secondary limit"
            parts.append(s + ".")
        if pending:
            parts.append("Pending or unavailable: " + ", ".join(ar.arm_id for ar in pending) + ".")
    varied = design.get("varied") or []
    if separate or len(results) != len({ar.arm_id for ar in results}):
        parts.append("The common-scope comparison is descriptive. The assignment audit prevents pooling "
                     "or attributing the dashboard advantage to the opening alone.")
    elif len(varied) == 1:
        parts.append(f"The arms differ only in {varied[0]}, so the result can be credited to that change.")
    elif varied:
        parts.append(f"The arms differ in {'; '.join(varied)}, so credit the result to the package, not to a single element.")
    for note in pool_notes:
        parts.append(note)
    for note in design.get("notes") or []:
        if note.startswith(("spend differs", "delivery dates differ")):
            parts.append(f"Design note: {note}.")
    for ar in separate:
        parts.append(f"Kept separate, not pooled: {_arm_sentence(ev, ar)} {ar.pool_note}".strip())
    for c in design.get("contradictions") or []:
        parts.append(f"Record conflict: {c}.")
    return " ".join(parts)


def analyze_comparisons(ev: CaseEvidence, rules: Any, dm: dict[str, DeliveryMetrics]) -> list[Comparison]:
    """One analyzed Comparison per recorded comparison with rows visible at the cutoff."""
    rl = media.rule_list(rules)
    out: list[Comparison] = []
    for cid in sorted(ev.ab_rows, key=_num):
        rows = ev.ab_rows[cid]
        arms = sorted({r.arm_id for r in rows}, key=_num)
        arm_dels: dict[str, list[str]] = {}
        missing: list[str] = []
        for a in arms:
            ids = sorted({r.delivery_id for r in rows if r.arm_id == a}, key=_num)
            arm_dels[a] = [d for d in ids if ev.delivery(d) is not None]
            missing += [d for d in ids if ev.delivery(d) is None]
        if any(not v for v in arm_dels.values()):
            out.append(Comparison(status="analyzed", comparison_id=cid, arms=arms, varied=[], held_fixed=[],
                                  finding="An arm has no delivery visible at the cutoff, so the comparison cannot be read.",
                                  source_ids=[cid], extra={"missing_deliveries": missing}))
            continue
        scope_sets = [{ev.delivery(d).scope_id for d in arm_dels[a]} for a in arms]
        common = set.intersection(*scope_sets) if scope_sets else set()
        results: list[ArmResult] = []
        separate: list[ArmResult] = []
        pool_notes: list[str] = []
        main: dict[str, list[str]] = {}
        for a in arms:
            dels = arm_dels[a]
            if len(dels) == 1:
                main[a] = dels
                results.append(arm_result(ev, rl, dm, a, dels, pooled=False))
                continue
            ok, why = pool_decision(ev, rl, cid, a, dels, unresolved=list(getattr(rules, "unresolved", []) or []))
            if ok:
                main[a] = dels
                results.append(arm_result(ev, rl, dm, a, dels, pooled=True, note=f"Pooled {' + '.join(dels)}: {why}; spend and counts summed before dividing."))
                pool_notes.append(f"{a} pools {' + '.join(dels)} because the {why}; spend and counts are summed before dividing.")
                continue
            matched = [d for d in dels if ev.delivery(d).scope_id in common]
            if len(matched) == 1:
                main[a] = matched
                results.append(arm_result(ev, rl, dm, a, matched, pooled=False,
                                          note=f"Uses {matched[0]} only: {why}."))
                for d in dels:
                    if d not in matched:
                        sc = ev.delivery(d).scope_id
                        separate.append(arm_result(ev, rl, dm, a, [d], pooled=False,
                                                   note=f"{d} ran in {sc}, outside the scope shared by both arms; {why}."))
                pool_notes.append(f"{a} compares {matched[0]} only because the {why}.")
            else:
                main[a] = [dels[0]]
                for d in dels:
                    results.append(arm_result(ev, rl, dm, a, [d], pooled=False, note=f"Reported per delivery: {why}."))
                pool_notes.append(f"{a} deliveries {' and '.join(dels)} are reported separately because {why}.")
        design = verify_design(ev, rl, cid, main)
        finding = build_finding(ev, results, design, separate, pool_notes)
        src = [cid] + [d for a in arms for d in arm_dels[a]]
        for ar in results + separate:
            src += ar.primary.source_ids + ar.secondary.source_ids
        credited = design["varied"][0] if len(design["varied"]) == 1 and not separate and len(results) == len(arms) else None
        out.append(Comparison(
            status="analyzed", comparison_id=cid, arms=arms, varied=design["varied"], held_fixed=design["held_fixed"],
            finding=finding, arm_results=results, source_ids=list(dict.fromkeys(src)),
            extra={"separate": separate, "credited_element": credited, "package": credited is None and bool(design["varied"]),
                   "verified_varied": design["verified_varied"], "stated_changed": design["stated_changed"],
                   "stated_fixed": design["stated_fixed"], "contradictions": design.get("contradictions", []),
                   "design_notes": design["notes"], "arm_deliveries": arm_dels, "missing_deliveries": missing}))
    return out


# ---------------------------------------------------------------------------
# Proposed tests
# ---------------------------------------------------------------------------

_TEST_ASK = re.compile(r"\b(A/B|test|experiment|trial|comparison|split)\b", re.I)
_TEST_VERB = re.compile(r"\b(propose|design|draft|sketch|recommend|specify|plan|give|run|follow-up|set up|price)\b", re.I)


def asks_for_test(rules: Any, ev: CaseEvidence) -> tuple[bool, str]:
    """(asked, text of the asks). Uses RequiredAnswer topics; falls back to question sentences."""
    ras = media.required_answers(rules)
    if ras:
        rel = [ra for ra in ras if ra.topic == "test_design"]
        return bool(rel), " ".join(f"{ra.quote.text} {ra.ask}" for ra in rel)
    sents = [s for s in re.split(r"(?<=[.?!])\s+", ev.request.question) if _TEST_ASK.search(s) and _TEST_VERB.search(s)]
    return bool(sents), " ".join(sents)


def _latest_outcome(ev: CaseEvidence, delivery_id: str) -> tuple[Optional[int], str]:
    reps = [r for r in ev.outcomes.get(delivery_id, []) if r.stage == "outcome" and r.event == ev.request.success_event]
    if not reps:
        return None, "unavailable"
    r = sorted(reps, key=lambda x: (x.reported_on, _num(x.report_id)))[-1]
    return (r.count, "confirmed") if r.count is not None else (None, "pending")


def condition_holds(rule: Rule, ev: CaseEvidence, candidates: list) -> tuple[Optional[bool], str]:
    """Evaluate a conditional_test rule today. Settled-count conditions use confirmed counts only."""
    ads = [s for s in rule.subjects if s.startswith("ad_") and media.ID_RE.match(s)]
    target = rule.val("count")
    if target is None and "settled_zero_required" in rule.flags:
        target = 0
    if target is None:
        return None, f"condition not machine-checkable: {rule.condition or media.rule_text(rule)}"
    elig = {s.scope_id for s in ev.scopes if s.eligible}
    rows: list[tuple[str, str, Optional[int], str]] = []
    for c in candidates or []:
        if (not ads or c.ad_id in ads) and c.scope_id in elig:
            rows.append((c.ad_id, c.scope_id, c.outcome_count, c.outcome_status))
    if not rows:
        for d in ev.deliveries:
            if (not ads or d.ad_id in ads) and d.scope_id in elig:
                cnt, st = _latest_outcome(ev, d.delivery_id)
                rows.append((d.ad_id, d.scope_id, cnt, st))
    if not rows:
        return None, f"no current cohort for {', '.join(ads) or 'the named ads'} in an eligible scope"
    for ad_id, scope_id, cnt, st in rows:
        if st != "confirmed" or cnt is None:
            return False, f"{ad_id} in {scope_id}: qualifying count is {st}, not a settled {target}"
        if cnt != target:
            return False, f"{ad_id} in {scope_id}: settled count {cnt}, not {target}"
    return True, "; ".join(f"{a} in {s}: settled count {c}" for a, s, c, _ in rows)


def _current_rules(rl: list[Rule], ev: CaseEvidence, kind: str) -> list[Rule]:
    out = []
    for r in rl:
        if r.kind != kind or not media.rule_is_current(r, ev, rl):
            continue
        if set(r.flags) & PROVISIONAL:
            continue
        out.append(r)
    return out


def _parse_date(s: Optional[str]) -> Optional[date]:
    if not s:
        return None
    try:
        return date.fromisoformat(str(s))
    except ValueError:
        return None


def _usd(c: Optional[int]) -> Optional[float | int]:
    return cents_to_usd(c) if c is not None else None


def _slots(rl: list[Rule], ev: CaseEvidence) -> list[dict]:
    """Merge test_slot rules: labelled slots inherit shared values and flags from their source."""
    rules = _current_rules(rl, ev, "test_slot")
    by_src: dict[str, list[Rule]] = {}
    for r in rules:
        by_src.setdefault(r.source_id, []).append(r)
    slots = []
    for src, rs in by_src.items():
        shared: dict[str, Any] = {}
        flags: set[str] = set()
        text = " ".join(media.rule_text(r) for r in rs)
        for r in rs:
            flags |= set(r.flags)
            if not r.label:
                for v in r.values:
                    shared.setdefault(v.name, v.value)
        labelled = [r for r in rs if r.label] or rs
        for r in labelled:
            vals = dict(shared)
            for v in r.values:
                vals[v.name] = v.value
            if not any(name in vals for name in ("total_usd", "per_arm_usd", "needed_per_arm_count",
                                                   "available_per_arm_count", "per_day_per_arm_count")):
                # An instruction to inspect the signed slots is not an offer.
                continue
            slots.append({"label": r.label or "quoted slot", "rule_id": r.rule_id, "source_id": src, "values": vals,
                          "day_zero": "start_is_day_zero" in flags or bool(re.search(r"day zero", text, re.I)),
                          "mutually_exclusive": "mutually_exclusive" in flags})
    return slots


def _evaluate_slot(slot: dict, arms: int, available: Optional[int], deadline: Optional[date]) -> dict:
    v = slot["values"]
    total = v.get("total_usd")
    per_arm = v.get("per_arm_usd")
    fee = v.get("setup_fee_usd") or 0
    cost = int(total) if total is not None else (arms * int(per_arm) + int(fee) if per_arm is not None else None)
    needed, have, per_day = v.get("needed_per_arm_count"), v.get("available_per_arm_count"), v.get("per_day_per_arm_count")
    review = v.get("review_days")
    start = _parse_date(v.get("start_date") or v.get("slot_date"))
    supply_ok = (have >= needed) if (have is not None and needed is not None) else None
    days = math.ceil(needed / per_day) if (needed is not None and per_day) else None
    result = None
    if start is not None and days is not None:
        offset = days + (review or 0) - (0 if slot["day_zero"] else 1)
        result = start + timedelta(days=offset)
    fits_budget = (cost <= available) if (cost is not None and available is not None) else None
    timing_ok = (result <= deadline) if (result is not None and deadline is not None) else None
    fits_deadline = None
    if deadline is not None:
        fits_deadline = False if supply_ok is False else timing_ok
    blockers = []
    if supply_ok is False:
        blockers.append(f"only {have} approved unique users per arm against the {needed} needed ({needed - have} short per arm)")
    if timing_ok is False:
        blockers.append(f"result {result.isoformat()} is after the {deadline.isoformat()} deadline")
    if fits_budget is False:
        blockers.append(f"costs {usd_text(cost)} against {usd_text(available)} left after the rollout")
    feasible = not blockers and None not in (fits_budget,) and (deadline is None or timing_ok is not None)
    return {"label": slot["label"], "rule_id": slot["rule_id"], "source_id": slot["source_id"], "cost_cents": cost,
            "cost_usd": _usd(cost), "needed_per_arm": needed, "available_per_arm": have, "per_day_per_arm": per_day,
            "delivery_days": days, "review_days": review, "start_date": start.isoformat() if start else None,
            "day_zero": slot["day_zero"], "result_date": result.isoformat() if result else None,
            "supply_ok": supply_ok, "supply_shortfall_per_arm": (needed - have) if supply_ok is False else 0,
            "timing_ok": timing_ok, "fits_budget": fits_budget, "fits_deadline": fits_deadline,
            "remaining_after_test_usd": _usd(available - cost) if (fits_budget and cost is not None) else None,
            "shortfall_usd": _usd(max(0, cost - available)) if (cost is not None and available is not None) else None,
            "feasible": feasible, "blockers": blockers}


def price_test(rl: list[Rule], ev: CaseEvidence, available: Optional[int]) -> dict:
    """Pricing and timing for a proposed two-arm test (cents in *_cents, display USD in *_usd)."""
    deadlines = [d for d in (_parse_date(r.val("deadline_date")) for r in _current_rules(rl, ev, "result_deadline")) if d]
    if not deadlines:
        import calendar
        m = re.search(r"\b(?:report by |(?:settled )?result by |(?=[A-Z][a-z]+ \d+ (?:result deadline|readout)))"
                      r"([A-Za-z]+) (\d{1,2})\b", ev.request.question)
        if m and m[1] in calendar.month_name:
            start = date.fromisoformat(str(ev.request.as_of))
            month = list(calendar.month_name).index(m[1])
            year = start.year + int(start.month == 12 and month == 1)
            if 1 <= int(m[2]) <= calendar.monthrange(year, month)[1]:
                deadlines.append(date(year, month, int(m[2])))
    deadline = min(deadlines) if deadlines else None
    budgets = _current_rules(rl, ev, "test_budget")
    arms = 2
    for r in budgets:
        if r.val("arms_count"):
            arms = int(r.val("arms_count"))
    slots = _slots(rl, ev)
    out: dict[str, Any] = {"arms_count": arms, "available_cents": available, "deadline": deadline.isoformat() if deadline else None,
                           "priced": bool(budgets or slots), "source_ids": [], "rule_ids": []}
    if slots:
        evals = [_evaluate_slot(s, arms, available, deadline) for s in slots]
        feasible = [e for e in evals if e["feasible"]]
        out["slots"] = evals
        out["source_ids"] = list(dict.fromkeys(e["source_id"] for e in evals))
        out["rule_ids"] = [e["rule_id"] for e in evals]
        if feasible:
            chosen = max(feasible, key=lambda e: (e["needed_per_arm"] or 0, -(e["cost_cents"] or 0)))
            out.update({"decision": "run", "chosen_slot": chosen["label"], "slot": chosen})
        else:
            def rank(e: dict) -> tuple:
                return (e["timing_ok"] is not False and e["fits_budget"] is not False, e["fits_budget"] is not False,
                        -(e["cost_cents"] or 0))
            rep = max(evals, key=rank)
            out.update({"decision": "defer", "chosen_slot": None, "slot": rep})
        s = out["slot"]
        out.update({"cost_cents": s["cost_cents"], "fits_budget": s["fits_budget"], "fits_deadline": s["fits_deadline"],
                    "result_date": s["result_date"]})
        return out
    if budgets:
        r = next((b for b in budgets if b.val("total_usd") is not None), None)
        per_arm = next((b.val("per_arm_usd") for b in budgets if b.val("per_arm_usd") is not None), None)
        fee = sum(int(b.val("setup_fee_usd")) for b in budgets if b.val("setup_fee_usd") is not None)
        if r is not None:
            cost = int(r.val("total_usd"))
            basis = f"all-in total {usd_text(cost)} counted once"
        elif per_arm is not None:
            cost = arms * int(per_arm) + fee
            basis = f"{arms} arms x {usd_text(int(per_arm))}" + (f" + {usd_text(fee)} one-time fee" if fee else "")
        else:
            cost, basis = None, "price not parsed"
        fits = (cost <= available) if (cost is not None and available is not None) else None
        out.update({"cost_cents": cost, "basis": basis, "fits_budget": fits, "fits_deadline": None, "result_date": None,
                    "decision": "run" if fits else ("defer" if fits is False else "unpriced"),
                    "source_ids": list(dict.fromkeys(b.source_id for b in budgets)), "rule_ids": [b.rule_id for b in budgets],
                    "minimum": any("minimum" in b.flags for b in budgets)})
        if per_arm is not None:
            out["per_arm_cents"] = int(per_arm)
        if available is not None:
            afford = (available - fee) // arms if available - fee > 0 else 0
            out["affordable_per_arm_cents"] = afford
            if per_arm is not None and afford < int(per_arm):
                out["per_arm_shortfall_cents"] = int(per_arm) - afford
        return out
    return out


def _base(ev: CaseEvidence, rl: list[Rule], alloc: Optional[AllocationResult], candidates: list, conds: list[Rule],
          needs_video: bool) -> Optional[tuple[Ad, str]]:
    pairs = media.client_pairs(ev, True)

    def ok(ad_id: str) -> bool:
        ad = ev.ads.get(ad_id)
        return ad is not None and (not needs_video or media.asset_kind(ad.media_path) == "video")

    for r in conds:
        for s in r.subjects:
            if s in ev.ads:
                scope = next((sc for (a, sc) in sorted(pairs, key=media.pair_key) if a == s), None)
                if scope:
                    return ev.ads[s], scope
    lines = sorted((l for l in (alloc.lines if alloc else []) if l.amount_cents > 0), key=lambda l: (-l.amount_cents, l.ad_id, l.scope_id))
    for l in lines:
        if ok(l.ad_id):
            return ev.ads[l.ad_id], l.scope_id
    if lines and not needs_video:
        return ev.ads[lines[0].ad_id], lines[0].scope_id
    ranked = sorted((c for c in candidates or [] if (c.ad_id, c.scope_id) in pairs),
                    key=lambda c: (not c.fundable, -(c.efficiency or Fraction(0)), c.ad_id, c.scope_id))
    for c in ranked:
        if ok(c.ad_id):
            return ev.ads[c.ad_id], c.scope_id
    for (a, s) in sorted(pairs, key=media.pair_key):
        if ok(a):
            return ev.ads[a], s
    if lines:
        return ev.ads[lines[0].ad_id], lines[0].scope_id
    return None


def _decision_rule(ev: CaseEvidence, arm_a: str, arm_b: str) -> str:
    req = ev.request
    event = _humanize(req.success_event)
    sec = _humanize(req.secondary_metric)
    lim = pct_text(req.secondary_limit_pct)
    bound = "at or below" if req.secondary_operator == "<=" else "at or above"
    if req.objective == "net_value":
        primary = f"net value per dollar (after incentives) from {event} is higher"
    elif req.objective == "max_confirmed_outcomes":
        primary = f"it delivers more confirmed {event}s at equal spend per arm"
    else:
        primary = f"settled cost per {event} is lower"
    return (f"Split the eligible audience at random. After both arms settle, switch to {arm_b} only if {primary} than {arm_a} "
            f"and {sec} stays {bound} {lim}; otherwise keep {arm_a}.")


def _arms_for(kind: str, ref: dict, ad: Ad) -> tuple[str, str]:
    el = ref.get("element") or kind.replace("_", " ")
    if kind == "opening_scene" and ref.get("reference"):
        return f"{ad.ad_id} current opening", f"{ad.ad_id} opening with the {ref['reference']} scene"
    if kind == "cta":
        return f"{ad.ad_id} CTA “{ad.cta}”", f"{ad.ad_id} with one new CTA"
    if kind == "language":
        return f"{ad.ad_id} current copy language", f"{ad.ad_id} copy in the audience language"
    if kind == "composition":
        return f"{ad.ad_id} current still", f"{ad.ad_id} still with one composition change"
    return f"{ad.ad_id} with current {el}", f"{ad.ad_id} with new {el}"


def propose_test(ev: CaseEvidence, rules: Any, alloc: Optional[AllocationResult], candidates: list,
                 observations: list[Observation]) -> list[Comparison]:
    """At most one proposed controlled test (status "proposed", comparison_id None)."""
    rl = media.rule_list(rules)
    if re.search(r"clean comparison if needed", ev.request.question, re.I):
        # Reuse both approved captions. Only an unresolved assignment needs a retest.
        for cid, rows in ev.ab_rows.items():
            if not any(TEXT_BLOCK.search(r.assignment_method or "") for r in rows):
                continue
            ads = [ev.ads[ad_id] for ad_id in dict.fromkeys(
                ev.delivery(r.delivery_id).ad_id for r in rows if ev.delivery(r.delivery_id))]
            if len(ads) != 2 or ads[0].media_path != ads[1].media_path or ads[0].cta != ads[1].cta:
                continue
            a, b = sorted(ads, key=lambda ad: len(ad.ad_copy or ""))
            if not a.ad_copy or not (b.ad_copy or "").endswith(a.ad_copy):
                continue
            held = ["original body copy", "CTA", "offer", "placement", "eligible audience", "spend per arm"]
            held.extend(o.description for o in observations if o.ad_id == a.ad_id and o.obs_id.endswith(":crop"))
            return [Comparison(status="proposed", comparison_id=None, arms=[a.ad_id, b.ad_id],
                    varied=["added opening sentence"], held_fixed=held,
                    decision_rule="Use one deduplicated roster with mutually exclusive codes and one paid receipt per eligible code. "
                                  + _decision_rule(ev, a.ad_id, b.ad_id),
                    source_ids=[cid, a.ad_id, b.ad_id], extra={"supplied_variants": True, "base_ad_id": a.ad_id})]
        return []
    conds = [r for r in rl if r.kind == "conditional_test"]
    asked, ask_text = asks_for_test(rules, ev)
    if not asked and re.search(r"\b(?:opening|model.check) test\b", ev.request.question, re.I) and any(
            r.kind == "test_slot" for r in rl):
        asked, ask_text = True, ev.request.question
    if not asked and not conds:
        return []
    cond_results = [(r, *condition_holds(r, ev, candidates)) for r in conds]
    if any(res is False for _, res, _ in cond_results):
        return []
    # A list of controls is not a menu of edits.
    ask_text = re.sub(r"\bKeep the currently approved [^.?!]+single proposed change\.?", "", ask_text, flags=re.I)
    element = media.resolve_element(ask_text)
    if re.search(r"write a testable sentence", ask_text, re.I):
        element = ("sentence", "review") if "review" in ask_text.lower() else ("first_line", None)
    probe = _base(ev, rl, alloc, candidates, conds, needs_video=False)
    if probe is None:
        return []
    kind, topic = element or (media._default_element(probe[0]), None)
    needs_video = kind in ("opening_scene", "opening_headline")
    base = _base(ev, rl, alloc, candidates, conds, needs_video=needs_video) or probe
    ad, scope_id = base
    if needs_video and media.asset_kind(ad.media_path) != "video":
        kind = "first_line"
    ref = media.element_reference(ev, ad, scope_id, kind, topic, observations)
    kind = ref["kind"]
    arm_a, arm_b = _arms_for(kind, ref, ad)
    scope = ev.scope(scope_id)
    held: list[str] = []
    for o in observations:
        if o.obs_id.startswith(f"obs:{ad.ad_id}:{scope_id}:cue:") and o.verified_by == "model" and not o.obs_id.endswith((":absent", ":outside")):
            m = re.match(r"“([^”]+)”", o.description)
            rng = f" ({media.fmt_range(o.start_ms, o.end_ms, short=True)})" if o.start_ms is not None and o.end_ms is not None else ""
            held.append(f"approved cue: {m.group(1) if m else 'required cue'}{rng}")
    dels = [d for d in ev.deliveries if d.ad_id == ad.ad_id and d.scope_id == scope_id]
    wins = [w for w in (media.served_window(ev, d.delivery_id) for d in dels) if w]
    if wins and kind != "opening_scene":
        w = max(wins, key=lambda x: x[1] - x[0])
        held.append(f"served cut {media.fmt_range(w[0], w[1], precise_end=True, short=True)}")
    if kind not in ("first_line", "sentence", "language"):
        held.append("copy")
    elif kind == "sentence":
        held.append("other copy sentences")
    if kind != "cta" and ad.cta:
        held.append(f"CTA “{ad.cta}”")
    if kind not in ("composition", "crop", "opening_scene") and ad.media_path:
        held.append(f"{media.asset_kind(ad.media_path) or 'media'} asset")
    if scope is not None:
        held.append(f"audience: {scope.audience} ({scope.region or scope.country})")
        held.append(f"placement: {scope.platform} {scope.channel.split(chr(95), 1)[-1] if scope.channel.lower().startswith(scope.platform.lower().split()[0]) else scope.channel.replace(chr(95), chr(32))}")
    held += ["offer", "destination", "spend per arm"]
    available = alloc.unallocated_cents if alloc else None
    pricing = price_test(rl, ev, available)
    feas: dict[str, Any] = {"conditions": [{"rule_id": r.rule_id, "holds": res, "detail": d} for r, res, d in cond_results]}
    comp = Comparison(status="proposed", comparison_id=None, arms=[arm_a, arm_b], varied=[ref["element"]],
                      held_fixed=list(dict.fromkeys(held)), decision_rule=_decision_rule(ev, arm_a, arm_b))
    if pricing.get("priced"):
        comp.estimated_cost_cents = pricing.get("cost_cents")
        comp.available_for_test_cents = available
        comp.fits_budget = pricing.get("fits_budget")
        if pricing.get("deadline"):
            comp.fits_deadline = pricing.get("fits_deadline")
        comp.result_date = pricing.get("result_date")
        feas.update(_feasibility(pricing))
    comp.feasibility = feas
    srcs = [ad.ad_id] + ([ref["source_id"]] if ref.get("source_id") else []) + pricing.get("source_ids", []) + [r.source_id for r in conds]
    comp.source_ids = list(dict.fromkeys(s for s in srcs if s))
    comp.extra = {"base_ad_id": ad.ad_id, "scope_id": scope_id, "element_kind": kind, "reference": ref,
                  "proposed_change": media.edit_text(ref, ad), "new_language": kind not in ("opening_scene", "crop", "composition"),
                  "pricing": _strip(pricing)}
    return [comp]


def _feasibility(p: dict) -> dict:
    f: dict[str, Any] = {"decision": p.get("decision"), "arms_count": p.get("arms_count")}
    avail = p.get("available_cents")
    cost = p.get("cost_cents")
    f["estimated_cost_usd"] = _usd(cost)
    f["available_for_test_usd"] = _usd(avail)
    if cost is not None and avail is not None:
        f["shortfall_usd"] = _usd(max(0, cost - avail))
        f["remaining_after_test_usd"] = _usd(avail - cost) if cost <= avail else 0
    if "basis" in p:
        f["cost_basis"] = p["basis"]
    if "per_arm_cents" in p:
        f["per_arm_usd"] = _usd(p["per_arm_cents"])
    if "affordable_per_arm_cents" in p:
        f["affordable_per_arm_usd"] = _usd(p["affordable_per_arm_cents"])
    if "per_arm_shortfall_cents" in p:
        f["per_arm_shortfall_usd"] = _usd(p["per_arm_shortfall_cents"])
    if p.get("deadline"):
        f["deadline"] = p["deadline"]
    if "slots" in p:
        f["chosen_slot"] = p.get("chosen_slot")
        s = p["slot"]
        f["sample_per_arm"] = {"needed": s["needed_per_arm"], "available": s["available_per_arm"], "per_day": s["per_day_per_arm"]}
        f["delivery_days"] = s["delivery_days"]
        f["review_days"] = s["review_days"]
        f["start_date"] = s["start_date"]
        f["start_is_day_zero"] = s["day_zero"]
        f["result_date"] = s["result_date"]
        if s["supply_shortfall_per_arm"]:
            f["supply_shortfall_per_arm"] = s["supply_shortfall_per_arm"]
        f["slots"] = [{k: e[k] for k in ("label", "cost_usd", "needed_per_arm", "available_per_arm", "per_day_per_arm", "delivery_days",
                                           "review_days", "result_date", "supply_ok", "fits_budget", "fits_deadline", "feasible", "blockers",
                                           "source_id")} for e in p["slots"]]
    return f


def _strip(p: dict) -> dict:
    return {k: v for k, v in p.items() if k not in ("slot",)}
