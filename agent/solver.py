"""Budget allocation for one request.

``allocate(ev, rules, candidates)`` starts a fresh ledger from the request's
``budget_cents`` and returns an ``AllocationResult``:

* Divisible spend: greedy by the candidate rank value (``metrics.rank_key``)
  under per-placement ad limits, scope caps shared by every ad in the scope,
  shared and spend caps from validated question rules, and the budget.
* Fixed options and indivisible blocks (question ``fixed_option`` rules,
  limit-row blocks, full-budget alternatives or an "at most one" booking):
  enumerate every legal subset including buying nothing and keep the best by
  the objective, honouring at-most-one / overlap / no-partial, placement,
  scope and shared caps, the budget and an optional combined secondary limit.

All money is integer cents and every comparison uses exact Fractions.
``unallocated_cents`` is always ``budget_cents - sum(lines)``.
"""
from __future__ import annotations

import re

import math
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Callable, Optional

import metrics
from metrics import (
    OUTCOME_EVIDENCE_BLOCKERS,
    SECONDARY_EVIDENCE_BLOCKERS,
    applies_to,
    flags_of,
    meets_limit,
    num_key,
    rank_key,
    scopes_for_market,
)
from models import (
    AllocationLine,
    AllocationResult,
    Candidate,
    CaseEvidence,
    CaseRules,
    OptionResult,
    RejectedOption,
    Rule,
    RuleLeg,
    usd_text,
)

MAX_ENUMERATED_OPTIONS = 16          # 2**16 subsets at most
MAX_RECORDED_SUBSETS = 64
EXCLUSIVE_FLAGS = frozenset({"at_most_one", "mutually_exclusive", "full_budget_alternatives"})
BLOCK_FLAGS = frozenset({"indivisible", "no_partial"})
PRICE_VALUE_NAMES = ("spend_usd", "amount_usd", "total_usd", "price_usd")


# ---------------------------------------------------------------------------
# Ceilings
# ---------------------------------------------------------------------------


@dataclass
class _Group:
    gid: str                      # unique id (scope_29, ad-limit_01, case_82#1)
    source_id: str                # citation id for binding lists
    cap_cents: int
    kind: str                     # scope | ad_limit | shared_cap | spend_cap
    test: Callable[[str, str], bool]
    detail: str = ""
    _seen: dict = field(default_factory=dict, repr=False)

    def member(self, ad_id: str, scope_id: str) -> bool:
        key = (ad_id, scope_id)
        if key not in self._seen:
            self._seen[key] = bool(self.test(ad_id, scope_id))
        return self._seen[key]


def _active_caps(ev: CaseEvidence, rules: CaseRules, kind: str, notes: list[str]) -> list[tuple[Rule, Rule]]:
    """(newest version, rule naming the members) for each cap over the same members.

    Only versions with both dates on or before ``as_of`` count.
    """
    as_of = ev.request.as_of
    by_members: dict[tuple, list[Rule]] = {}
    for r in rules.of_kind(kind):
        if r.val("amount_usd") is None:
            notes.append(f"{r.rule_id}: {kind} without an amount ignored")
            continue
        eff, pub = r.val("effective_date"), r.val("published_date")
        if (eff and eff > as_of) or (pub and pub > as_of):
            notes.append(f"{r.rule_id}: {kind} dated after the cutoff ignored")
            continue
        ads, scopes, unmatched = metrics.rule_targets(r, ev)
        key = (tuple(sorted(ads or ())), tuple(sorted(scopes)) if scopes is not None else None,
               tuple(sorted(unmatched)))
        by_members.setdefault(key, []).append(r)
    # Versions quoted without their member sentence belong to the only cap that names members.
    bare = ((), None, ())
    named = [k for k in by_members if k != bare]
    member_rule: dict[tuple, Rule] = {}
    if bare in by_members and len(named) == 1:
        member_rule[named[0]] = by_members[named[0]][0]
        by_members[named[0]].extend(by_members.pop(bare))
        notes.append(f"{kind} versions without member IDs merged with the cap over {', '.join(member_rule[named[0]].subjects)}")
    out = []
    for key, rs in by_members.items():
        rs.sort(key=lambda r: (r.val("effective_date") or r.val("published_date") or "",
                               r.val("published_date") or "", num_key(r.rule_id)))
        out.append((rs[-1], member_rule.get(key, rs[-1])))
        for old in rs[:-1]:
            notes.append(f"{old.rule_id}: {kind} {usd_text(old.val('amount_usd'))} replaced by {rs[-1].rule_id} "
                         f"{usd_text(rs[-1].val('amount_usd'))}")
    return sorted(out, key=lambda pair: num_key(pair[0].rule_id))


def _groups(ev: CaseEvidence, rules: CaseRules, notes: list[str]) -> list[_Group]:
    groups: list[_Group] = []
    for s in metrics.case_scopes(ev):
        if s.max_spend_cents is not None:
            sid = s.scope_id
            groups.append(_Group(sid, sid, s.max_spend_cents, "scope", lambda a, sc, sid=sid: sc == sid,
                                 f"scope cap {usd_text(s.max_spend_cents)}"))
    for (sid, aid), rows in sorted(ev.limits.items(), key=lambda kv: (num_key(kv[0][0]), num_key(kv[0][1]))):
        lim = rows[0]
        if lim.max_spend_cents is not None:
            groups.append(_Group(lim.limit_id, lim.limit_id, lim.max_spend_cents, "ad_limit",
                                 lambda a, sc, k=(aid, sid): (a, sc) == k,
                                 f"ad limit {usd_text(lim.max_spend_cents)} for {aid} in {sid}"))
    for kind in ("shared_cap", "spend_cap"):
        for r, members in _active_caps(ev, rules, kind, notes):
            groups.append(_Group(r.rule_id, r.source_id, int(r.val("amount_usd")), kind,
                                 lambda a, sc, m=members: applies_to(m, ev, a, sc),
                                 f"{kind.replace('_', ' ')} {usd_text(r.val('amount_usd'))}"
                                 + (f" over {', '.join(members.subjects)}" if members.subjects else "")))
    return groups


# ---------------------------------------------------------------------------
# Greedy fill
# ---------------------------------------------------------------------------


@dataclass
class _Fill:
    lines: list[AllocationLine] = field(default_factory=list)
    outcomes: Fraction = Fraction(0)
    net: Fraction = Fraction(0)
    rejected: list[RejectedOption] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _greedy(ev: CaseEvidence, cands: list[Candidate], groups: list[_Group], remaining: dict[str, int],
            budget_left: int) -> tuple[_Fill, int]:
    fill = _Fill()
    case_id = ev.request.case_id
    for c in sorted(cands, key=rank_key):
        mine = [g for g in groups if g.member(c.ad_id, c.scope_id)]
        limits = [(remaining[g.gid], g) for g in mine] + [(budget_left, None)]
        amt = min(x for x, _ in limits)
        if amt <= 0:
            stop = [g.source_id if g else case_id for x, g in limits if x <= 0]
            fill.rejected.append(RejectedOption(c.ad_id, c.scope_id, "no_remaining_room",
                                                "fundable but no room left under " + ", ".join(stop), stop))
            continue
        binding_groups = [g for x, g in limits if x == amt]
        binding = []
        for g in binding_groups:
            sid = g.source_id if g else case_id
            if sid not in binding:
                binding.append(sid)
        fill.lines.append(AllocationLine(c.ad_id, c.scope_id, amt, binding))
        why = "; ".join((g.detail + f" ({g.source_id})") if g else f"remaining budget ({case_id})" for g in binding_groups)
        fill.notes.append(f"{c.ad_id}/{c.scope_id}: {usd_text(amt)} stopped by {why}")
        for g in mine:
            remaining[g.gid] -= amt
        budget_left -= amt
        if c.outcome_count is not None and c.spend_cents > 0:
            fill.outcomes += Fraction(amt * c.outcome_count, c.spend_cents)
            nu = c.extra.get("net_unit_cents")
            if nu is not None:
                fill.net += Fraction(amt * c.outcome_count * nu, c.spend_cents) - amt
    return fill, budget_left


# ---------------------------------------------------------------------------
# Fixed options
# ---------------------------------------------------------------------------


@dataclass
class _Leg:
    ad_id: Optional[str]
    scope_id: Optional[str]
    price: int
    stated_outcomes: Optional[int] = None
    sec_num: Optional[int] = None
    sec_den: Optional[int] = None
    cand: Optional[Candidate] = None
    projected: Optional[Fraction] = None      # exact or rounded projection
    net: Optional[Fraction] = None


@dataclass
class _Option:
    label: str
    source_id: str
    rule_id: Optional[str]
    kind: str                                 # question_fixed | limit_block | full_budget | exclusive_candidate
    legs: list[_Leg]
    issues: list[str] = field(default_factory=list)
    group: Optional[str] = None               # alternatives expanded from one block: at most one of them

    @property
    def cost(self) -> int:
        return sum(l.price for l in self.legs)


def _price(values_get, names=PRICE_VALUE_NAMES) -> Optional[int]:
    for n in names:
        v = values_get(n)
        if v is not None and v.value is not None:
            return int(v.value)
    return None


def _int_value(values_get, *names) -> Optional[int]:
    for n in names:
        v = values_get(n)
        if v is not None and v.value is not None:
            return int(v.value)
    return None


def _projection_mode(rules: CaseRules) -> Optional[str]:
    prs = rules.of_kind("projection_rule")
    if not prs:
        return None
    mode = prs[0].val("rounding") or "down"
    return mode if mode in ("down", "up", "nearest") else "down"


def _round(x: Fraction, mode: Optional[str]) -> Fraction:
    if mode is None:
        return x
    if mode == "down":
        return Fraction(math.floor(x))
    if mode == "up":
        return Fraction(math.ceil(x))
    return Fraction(math.floor(x + Fraction(1, 2)))


def _resolve_leg_scope(ev: CaseEvidence, ad_id: Optional[str], subjects: list[str],
                       cand_by_key: dict) -> tuple[Optional[str], Optional[str]]:
    scope_ids = [s for s in subjects if metrics.SCOPE_RE.match(s)]
    names = [s for s in subjects if not metrics.SCOPE_RE.match(s) and not metrics.AD_RE.match(s)]
    if scope_ids:
        return (scope_ids[0], None) if len(set(scope_ids)) == 1 else (None, f"several scope ids {scope_ids}")
    hits: list[str] = []
    for n in names:
        hits.extend(x for x in scopes_for_market(ev, n) if x not in hits)
    if not hits:
        return None, f"market {names} matches no case scope"
    if len(hits) > 1 and ad_id:
        with_cand = [h for h in hits if (ad_id, h) in cand_by_key]
        if with_cand:
            hits = with_cand
    if len(hits) > 1:
        elig = [h for h in hits if (ev.scope(h) and ev.scope(h).eligible)]
        if elig:
            hits = elig
    if len(hits) > 1:
        return None, f"market {names} is ambiguous: {hits}"
    return hits[0], None


_NEVER_LISTED = frozenset({"peer_ad", "not_client_ad", "ineligible_scope"})


def _bookable(c: Candidate) -> bool:
    """Fundable, or blocked only by a non-positive historical net value (a priced option decides itself)."""
    return c.fundable or set(c.blockers) <= {"nonpositive_net_value"}


def _listable(c: Candidate) -> bool:
    """A client placement in an eligible case scope: shown as an alternative even when blocked."""
    return not (set(c.blockers) & _NEVER_LISTED)


def _leg_from_spec(spec: RuleLeg, ad_id: Optional[str], scope_id: Optional[str], issues: list[str]) -> _Leg:
    price = _price(spec.get)
    if price is None:
        issues.append(f"leg {list(spec.subjects)} has no price")
        price = 0
    return _Leg(ad_id, scope_id, price,
                stated_outcomes=_int_value(spec.get, "outcomes_count"),
                sec_num=_int_value(spec.get, "secondary_count"),
                sec_den=_int_value(spec.get, "denominator_count", "installs_count"))


def _single_leg_options(ev: CaseEvidence, r: Rule, label: str, spec: RuleLeg, cands: list[Candidate],
                        cand_by_key: dict, notes: list[str]) -> list[_Option]:
    """One option for a fully named leg; otherwise one alternative per matching placement.

    The market may sit on the option's own subjects instead of the leg. An
    option that names no ad, or an ad without a case market, becomes a set of
    mutually exclusive alternatives (one block, any matching placement).
    """
    subj = list(spec.subjects)
    ads = [s for s in subj if metrics.AD_RE.match(s)] or [s for s in r.subjects if metrics.AD_RE.match(s)]
    if len(set(ads)) > 1:
        issues = [f"option names several ads {sorted(set(ads))} in one leg"]
        return [_Option(label, r.source_id, r.rule_id, "question_fixed", [_leg_from_spec(spec, None, None, issues)], issues)]
    ad_id = ads[0] if ads else None
    scope_id, why = _resolve_leg_scope(ev, ad_id, subj, cand_by_key)
    if why:
        alt, _ = _resolve_leg_scope(ev, ad_id, list(r.subjects), cand_by_key)
        if alt:
            scope_id, why = alt, None
    if not why:
        issues: list[str] = []
        if ad_id is None:
            issues.append(f"leg {subj} does not name an ad")
        return [_Option(label, r.source_id, r.rule_id, "question_fixed", [_leg_from_spec(spec, ad_id, scope_id, issues)], issues)]
    if ad_id:
        keys = sorted((k for k in cand_by_key if k[0] == ad_id), key=lambda k: (num_key(k[1]), num_key(k[0])))
    else:
        keys = sorted((c.key for c in cands if _bookable(c)), key=lambda k: (num_key(k[1]), num_key(k[0])))
    if not keys:
        issues = [why]
        return [_Option(label, r.source_id, r.rule_id, "question_fixed", [_leg_from_spec(spec, ad_id, None, issues)], issues)]
    notes.append(f"{r.rule_id}: '{label}' names no single placement; compared as one block over "
                 + ", ".join(f"{a}/{s}" for a, s in keys))
    out = []
    for a, s in keys:
        issues = []
        out.append(_Option(f"{label}: {a} in {s}", r.source_id, r.rule_id, "question_fixed",
                           [_leg_from_spec(spec, a, s, issues)], issues, group=r.rule_id))
    return out


def _build_options(ev: CaseEvidence, rules: CaseRules, cands: list[Candidate], groups: list[_Group],
                   notes: list[str]) -> tuple[list[_Option], bool]:
    """Options to enumerate and whether divisible spend outside them is excluded."""
    req = ev.request
    case_id = req.case_id
    cand_by_key = {c.key: c for c in cands}
    lim_index = metrics.limit_index(ev)
    cur_ids = metrics.current_limit_ids(ev)
    budget = req.budget_cents
    bcs = rules.of_kind("booking_constraint")
    bflags = set().union(*[flags_of(r) for r in bcs]) if bcs else set()
    has_max_count = any(r.val("max_count") is not None for r in bcs)
    options: list[_Option] = []

    # 1. Question-level fixed options with explicit legs.
    q_fixed = [r for r in rules.of_kind("fixed_option") if r.source_id not in lim_index]
    for r in q_fixed:
        leg_specs = list(r.legs)
        if not leg_specs and r.subjects:
            leg_specs = [RuleLeg(subjects=r.subjects, values=r.values)]
        label = r.label or r.rule_id
        if len(leg_specs) == 1:
            options.extend(_single_leg_options(ev, r, label, leg_specs[0], cands, cand_by_key, notes))
            continue
        legs: list[_Leg] = []
        issues: list[str] = []
        for spec in leg_specs:
            subj = list(spec.subjects)
            ads = [s for s in subj if metrics.AD_RE.match(s)]
            ad_id = ads[0] if len(set(ads)) == 1 else None
            if ad_id is None:
                issues.append(f"leg {subj} does not name exactly one ad")
            scope_id, why = _resolve_leg_scope(ev, ad_id, subj, cand_by_key)
            if why:
                issues.append(why)
            legs.append(_leg_from_spec(spec, ad_id, scope_id, issues))
        if not legs:
            issues.append("option has no legs")
        options.append(_Option(label, r.source_id, r.rule_id, "question_fixed", legs, issues))

    # 2. Blocks bound to the current ad-limit row.
    seen_limits: set[str] = set()
    for r in rules.rules:
        if r.status != "accepted" or r.source_id not in lim_index:
            continue
        if not (r.kind == "fixed_option" or (flags_of(r) & BLOCK_FLAGS)):
            continue
        lim = lim_index[r.source_id]
        if r.source_id not in cur_ids:
            notes.append(f"{r.rule_id}: block on non-current limit row {r.source_id} ignored")
            continue
        if r.source_id in seen_limits:
            continue
        seen_limits.add(r.source_id)
        price = None
        if r.kind == "fixed_option":
            price = _price(r.get)
            if price is None and r.legs:
                price = _price(r.legs[0].get)
        if price is None:
            price = lim.max_spend_cents
        issues = [] if price else [f"{r.source_id} has no block price"]
        options.append(_Option(f"{lim.ad_id} in {lim.scope_id} block", r.source_id, r.rule_id, "limit_block",
                               [_Leg(lim.ad_id, lim.scope_id, price or 0)], issues))

    # 3. "No partial blocks" in the question: every client placement with a signed limit is a block.
    #    Blocked placements stay in the table as infeasible alternatives with their reasons.
    q_block = any(r.source_id == case_id and (flags_of(r) & BLOCK_FLAGS) for r in bcs)
    if q_block and not q_fixed:
        for c in sorted(cands, key=lambda c: (num_key(c.scope_id), num_key(c.ad_id))):
            lid = c.extra.get("current_limit_id")
            if not _listable(c) or not lid or lid in seen_limits:
                continue
            lim = lim_index[lid]
            if lim.max_spend_cents:
                seen_limits.add(lid)
                options.append(_Option(f"{c.ad_id} in {c.scope_id} block", lid, None, "limit_block",
                                       [_Leg(c.ad_id, c.scope_id, lim.max_spend_cents)]))
        missing = [f"{c.ad_id}/{c.scope_id}" for c in cands if c.fundable and not c.extra.get("current_limit_id")]
        if missing:
            notes.append("no signed block price for " + ", ".join(missing) + "; not bookable as a complete block")

    # 4. Full-budget alternatives.
    if "full_budget_alternatives" in bflags and not options:
        for c in sorted(cands, key=lambda c: (num_key(c.scope_id), num_key(c.ad_id))):
            if _listable(c):
                options.append(_Option(f"{c.ad_id} in {c.scope_id} full budget", case_id, None, "full_budget",
                                       [_Leg(c.ad_id, c.scope_id, budget)]))

    exclusive = bool(q_fixed) or bool(bflags & EXCLUSIVE_FLAGS) or has_max_count

    # 5. "At most one" booking without priced blocks: each fundable placement at its full ceiling.
    if exclusive and not options:
        for c in sorted(cands, key=lambda c: (num_key(c.scope_id), num_key(c.ad_id))):
            if not _bookable(c):
                continue
            ceiling = min([budget] + [g.cap_cents for g in groups if g.member(c.ad_id, c.scope_id)])
            if ceiling > 0:
                options.append(_Option(f"{c.ad_id} in {c.scope_id}", case_id, None, "exclusive_candidate",
                                       [_Leg(c.ad_id, c.scope_id, ceiling)]))
    return options, exclusive


def _prepare_option(opt: _Option, ev: CaseEvidence, cand_by_key: dict, mode: Optional[str], objective: str,
                    combined: bool, sec_op: str, sec_limit: Fraction) -> None:
    """Attach candidates, projections and static issues to one option."""
    for leg in opt.legs:
        if leg.ad_id is None or leg.scope_id is None:
            continue
        c = cand_by_key.get((leg.ad_id, leg.scope_id))
        if c is None:
            opt.issues.append(f"no delivery history for {leg.ad_id} in {leg.scope_id}")
            continue
        leg.cand = c
        waived: set[str] = {"nonpositive_net_value"}       # the option's own projected net value decides
        if leg.stated_outcomes is not None:
            waived |= OUTCOME_EVIDENCE_BLOCKERS - {"no_unit_value"}
        if leg.sec_num is not None and leg.sec_den is not None:
            waived |= SECONDARY_EVIDENCE_BLOCKERS
        hard = [b for b in c.blockers if b not in waived]
        if hard:
            opt.issues.append(f"{leg.ad_id}/{leg.scope_id} blocked: {', '.join(hard)}")
        if leg.price <= 0:
            opt.issues.append(f"{leg.ad_id}/{leg.scope_id} has no positive price")
        if leg.stated_outcomes is not None:
            leg.projected = Fraction(leg.stated_outcomes)
        elif c.outcome_status == "confirmed" and c.outcome_count is not None and c.spend_cents > 0:
            leg.projected = _round(Fraction(leg.price * c.outcome_count, c.spend_cents), mode)
        else:
            opt.issues.append(f"{leg.ad_id}/{leg.scope_id} has no confirmed history to project from")
        if objective == "net_value" and leg.projected is not None:
            nu = c.extra.get("net_unit_cents")
            if nu is None:
                opt.issues.append(f"{leg.ad_id}/{leg.scope_id} has no contribution per outcome")
            else:
                leg.net = leg.projected * nu - leg.price
    if not combined:
        nums = [l.sec_num for l in opt.legs if l.sec_num is not None and l.sec_den is not None]
        dens = [l.sec_den for l in opt.legs if l.sec_num is not None and l.sec_den is not None]
        if nums:
            ok = meets_limit(sum(nums), sum(dens), sec_op, sec_limit)
            if ok is not True:
                opt.issues.append(f"projected secondary {sum(nums)}/{sum(dens)} fails {sec_op} {sec_limit}%")


def _label_index(subjects: tuple[str, ...], options: list[_Option]) -> list[int]:
    out: list[int] = []
    norm = [metrics.norm_text(o.label) for o in options]
    for s in subjects:
        n = metrics.norm_text(s)
        if not n:
            continue
        exact = [i for i, x in enumerate(norm) if x == n]
        hits = exact or [i for i, x in enumerate(norm) if n in x or x in n]
        if len(hits) == 1 and hits[0] not in out:
            out.append(hits[0])
    return out


def _enumerate(ev: CaseEvidence, rules: CaseRules, cands: list[Candidate], groups: list[_Group],
               options: list[_Option], exclusive: bool, notes: list[str]) -> tuple[list[AllocationLine], list[OptionResult], list[RejectedOption], dict]:
    req = ev.request
    case_id = req.case_id
    budget = req.budget_cents
    objective = req.objective
    cand_by_key = {c.key: c for c in cands}
    mode = _projection_mode(rules)
    bcs = rules.of_kind("booking_constraint")
    bflags = set().union(*[flags_of(r) for r in bcs]) if bcs else set()
    projections = bcs + rules.of_kind("secondary_requirement")
    combined = (any("combined_secondary" in flags_of(r) for r in projections) or
                bool(re.search(r"using its combined projected .+? counts", req.question, re.I)))
    market_cap = re.search(r"(\d+(?:\.\d+)?)% uninstall cap in every funded market", req.question, re.I)
    sec_op, sec_limit = req.secondary_operator, req.secondary_limit_pct
    for r in projections:
        if "combined_secondary" in flags_of(r) and r.val("limit_pct") is not None:
            sec_limit = Fraction(r.val("limit_pct"))
    for opt in options:
        _prepare_option(opt, ev, cand_by_key, mode, objective, combined, sec_op, sec_limit)
    if mode:
        notes.append(f"projection rounds {mode}: price x historical outcomes / historical spend")

    n = len(options)
    # Count limits and pairwise conflicts.
    count_limits: list[tuple[int, list[int], str]] = []
    conflicts: set[tuple[int, int]] = set()
    by_group: dict[str, list[int]] = {}
    for i, o in enumerate(options):
        if o.group:
            by_group.setdefault(o.group, []).append(i)
    for gid, members in by_group.items():
        if len(members) > 1:
            count_limits.append((1, members, gid))
    for r in bcs:
        fl = flags_of(r)
        idx = _label_index(r.subjects, options)
        members = idx if len(idx) >= 2 else list(range(n))
        if "at_most_one" in fl and "at_most_once" in fl:
            # "each option at most once" and "at most one option" cannot both describe one clause.
            notes.append(f"{r.rule_id}: at_most_once and at_most_one on one clause; applied as at most once")
            fl = fl - {"at_most_one"}
        if "at_most_one" in fl:
            count_limits.append((1, members, r.rule_id))
        if r.val("max_count") is not None:
            count_limits.append((int(r.val("max_count")), members, r.rule_id))
        if "full_budget_alternatives" in fl and "at_most_one" not in fl:
            count_limits.append((1, list(range(n)), r.rule_id))
        if "mutually_exclusive" in fl:
            if len(idx) >= 2:
                conflicts |= {(a, b) for a in idx for b in idx if a < b}
            else:
                count_limits.append((1, list(range(n)), r.rule_id))
        if "overlaps" in fl:
            pool = idx if len(idx) >= 2 else list(range(n))
            for a in pool:
                for b in pool:
                    if a < b:
                        pa = {(l.ad_id, l.scope_id) for l in options[a].legs}
                        pb = {(l.ad_id, l.scope_id) for l in options[b].legs}
                        if pa & pb:
                            conflicts.add((a, b))
    leave_if_nonpositive = "leave_unallocated_if_nonpositive" in bflags

    covered = {(l.ad_id, l.scope_id) for o in options for l in o.legs}
    divisible = [] if exclusive else [c for c in cands if c.fundable and c.key not in covered]
    if divisible:
        notes.append("divisible placements outside the options are filled greedily with what remains: "
                     + ", ".join(f"{c.ad_id}/{c.scope_id}" for c in divisible))

    # Per-option spend against every ceiling, computed once.
    opt_cost = [o.cost for o in options]
    opt_use: list[dict[str, int]] = []
    for o in options:
        use: dict[str, int] = {}
        for l in o.legs:
            if l.ad_id and l.scope_id:
                for g in groups:
                    if g.member(l.ad_id, l.scope_id):
                        use[g.gid] = use.get(g.gid, 0) + l.price
        opt_use.append(use)

    opt_out = [sum((l.projected for l in o.legs if l.projected is not None), Fraction(0)) for o in options]
    opt_net = [sum((l.net for l in o.legs if l.net is not None), Fraction(0)) for o in options]
    opt_sec: list[Optional[tuple[int, int]]] = []
    for o in options:
        st = [l for l in o.legs if l.sec_num is not None and l.sec_den is not None]
        opt_sec.append((sum(l.sec_num for l in st), sum(l.sec_den for l in st)) if st else None)

    results: list[tuple[int, OptionResult, Optional[tuple], Optional[_Fill]]] = []
    singles: dict[int, list[str]] = {}
    best = None
    if n > MAX_ENUMERATED_OPTIONS:
        notes.append(f"{n} options exceed the enumeration limit; only single options and buying nothing are compared")
        masks = [0] + [1 << i for i in range(n)]
    else:
        masks = list(range(1 << n))
    record_all = len(masks) <= MAX_RECORDED_SUBSETS
    for mask in masks:
        chosen = [i for i in range(n) if mask >> i & 1]
        reasons: list[str] = []
        for i in chosen:
            reasons += [f"{options[i].label}: {x}" for x in options[i].issues]
        for lim, members, rid in count_limits:
            k = sum(1 for i in chosen if i in members)
            if k > lim:
                reasons.append(f"books {k} options where {rid} allows at most {lim}")
        for a, b in sorted(conflicts):
            if a in chosen and b in chosen:
                reasons.append(f"{options[a].label} overlaps {options[b].label}")
        cost = sum(opt_cost[i] for i in chosen)
        used: dict[str, int] = {}
        for i in chosen:
            for gid, v in opt_use[i].items():
                used[gid] = used.get(gid, 0) + v
        remaining = {g.gid: g.cap_cents - used.get(g.gid, 0) for g in groups}
        for g in groups:
            if used.get(g.gid, 0) > g.cap_cents:
                reasons.append(f"spends {usd_text(used[g.gid])} over {g.detail} ({g.source_id})")
        if cost > budget:
            reasons.append(f"costs {usd_text(cost)} over the {usd_text(budget)} budget ({case_id})")
        snum = sden = None
        if any(opt_sec[i] is not None for i in chosen):
            snum = sum(opt_sec[i][0] for i in chosen if opt_sec[i] is not None)
            sden = sum(opt_sec[i][1] for i in chosen if opt_sec[i] is not None)
            if combined and meets_limit(snum, sden, sec_op, sec_limit) is not True:
                reasons.append(f"combined secondary {snum}/{sden} fails {sec_op} {metrics.display_limit(sec_limit)}%")
        if market_cap and chosen:
            markets = {}
            for i in chosen:
                for leg in options[i].legs:
                    name = ev.scope(leg.scope_id).region if leg.scope_id and ev.scope(leg.scope_id) else None
                    if not name or leg.sec_num is None or not leg.sec_den:
                        reasons.append("market-level projected counts missing")
                        continue
                    num, den = markets.get(name, (0, 0))
                    markets[name] = num + leg.sec_num, den + leg.sec_den
            for name, (num, den) in markets.items():
                if num * 100 > Fraction(market_cap[1]) * den:
                    reasons.append(f"{name} projected rate {num}/{den} exceeds the {market_cap[1]}% market cap")
        feasible = not reasons
        if len(chosen) == 1:
            singles[chosen[0]] = list(reasons)
        if not feasible and not record_all:
            continue
        outcomes = sum((opt_out[i] for i in chosen), Fraction(0))
        net = sum((opt_net[i] for i in chosen), Fraction(0))
        fill = None
        if feasible and divisible:
            fill, _ = _greedy(ev, divisible, groups, dict(remaining), budget - cost)
            outcomes += fill.outcomes
            net += fill.net
            cost += sum(l.amount_cents for l in fill.lines)
        res = OptionResult(labels=[options[i].label for i in chosen], cost_cents=cost,
                           projected_outcomes=math.floor(outcomes) if (chosen or fill) else 0,
                           net_value_cents=(math.floor(net) if objective == "net_value" else None),
                           secondary_numerator=snum, secondary_denominator=sden, feasible=feasible,
                           reasons=reasons)
        key = None
        if feasible:
            primary = net if objective == "net_value" else outcomes
            key = (primary, -cost, -len(chosen))
            if best is None or key > best[0]:
                best = (key, mask, fill, res)
        results.append((mask, res, key, fill))

    assert best is not None  # buying nothing is always feasible
    key, mask, fill, best_res = best
    if objective == "net_value" and mask and key[0] <= 0:
        notes.append("best option has no positive net value; buying nothing")
        mask, fill = 0, None
        best_res = next(r for m, r, _, _ in results if m == 0)
    elif objective == "net_value" and leave_if_nonpositive and mask == 0:
        notes.append("no option offers positive net value; budget left unallocated as instructed")
    chosen = [i for i in range(n) if mask >> i & 1]

    lines: list[AllocationLine] = []
    by_key: dict[tuple, AllocationLine] = {}
    for i in chosen:
        for l in options[i].legs:
            k = (l.ad_id, l.scope_id)
            if k in by_key:
                by_key[k].amount_cents += l.price
                if options[i].source_id not in by_key[k].binding:
                    by_key[k].binding.append(options[i].source_id)
            else:
                line = AllocationLine(l.ad_id, l.scope_id, l.price, [options[i].source_id])
                by_key[k] = line
                lines.append(line)
    if fill:
        lines.extend(fill.lines)
        notes.extend(fill.notes)

    rejected: list[RejectedOption] = []
    for i, opt in enumerate(options):
        if i in chosen:
            continue
        single = singles.get(i)
        if opt.issues:
            reason, detail = "option_infeasible", "; ".join(opt.issues)
        elif single:
            reason, detail = "option_infeasible", "; ".join(single)
        else:
            reason = "option_not_selected"
            detail = (f"cost {usd_text(opt.cost)}, projected outcomes "
                      f"{math.floor(sum((l.projected for l in opt.legs if l.projected is not None), Fraction(0)))}")
            if objective == "net_value":
                nv = sum((l.net for l in opt.legs if l.net is not None), Fraction(0))
                detail += f", net value {usd_text(math.floor(nv))}"
        ad = opt.legs[0].ad_id if len(opt.legs) == 1 else None
        sc = opt.legs[0].scope_id if len(opt.legs) == 1 else None
        rejected.append(RejectedOption(ad, sc, reason, f"{opt.label}: {detail}", [opt.source_id]))
    if fill:
        rejected.extend(fill.rejected)

    option_results = [r for _, r, _, _ in results]
    if not record_all:
        notes.append(f"{len(masks)} subsets enumerated; {len(option_results)} feasible ones recorded")
    info = {"chosen": [options[i].label for i in chosen], "best": best_res}
    return lines, option_results, rejected, info


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def _tie_rule(objective: str, method: str) -> str:
    if method == "enumerate_options":
        what = "net value" if objective == "net_value" else "projected outcomes"
        return f"highest total {what}, then lower cost, then fewer options, then listed option order"
    if objective == "net_value":
        return "higher net value per dollar of historical spend, then more outcomes, then ad_id, then scope_id"
    return "lower historical cost per outcome (more outcomes per dollar), then more outcomes, then ad_id, then scope_id"


def allocate(ev: CaseEvidence, rules: Optional[CaseRules], candidates: list[Candidate]) -> AllocationResult:
    """Fund the request's budget across fundable candidates. Deterministic for equal inputs."""
    req = ev.request
    rules = rules or CaseRules(req.case_id)
    budget = req.budget_cents
    notes: list[str] = []
    rejected: list[RejectedOption] = []
    case_scope_ids = {s.scope_id for s in metrics.case_scopes(ev)}

    cands: list[Candidate] = []
    for c in candidates:
        if c.scope_id not in case_scope_ids:
            rejected.append(RejectedOption(c.ad_id, c.scope_id, "outside_case_scopes", "scope is not part of this case"))
            continue
        cands.append(c)
        if not c.fundable:
            srcs = list(c.outcome_report_ids) + list(c.secondary_report_ids)
            if c.extra.get("current_limit_id"):
                srcs.append(c.extra["current_limit_id"])
            if "ineligible_scope" in c.blockers or "zero_cap" in c.blockers:
                srcs.append(c.scope_id)
            rejected.append(RejectedOption(c.ad_id, c.scope_id, ",".join(c.blockers), _blocker_detail(c), srcs))

    if budget <= 0:
        return AllocationResult(lines=[], unallocated_cents=budget, rejected=rejected, binding=[req.case_id],
                                tie_rule=_tie_rule(req.objective, "hold"), method="hold",
                                notes=["no budget to allocate"])

    for entry in rules.unresolved:
        src, fld, status, detail = metrics.parse_unresolved(entry)
        if src == req.case_id and status != "offline":
            notes.append(f"review: question text unresolved ({detail}); caps or options stated only in the "
                         f"question may be missing from this allocation")

    groups = _groups(ev, rules, notes)
    options, exclusive = _build_options(ev, rules, cands, groups, notes)
    option_results: list[OptionResult] = []
    if options:
        method = "enumerate_options"
        lines, option_results, opt_rejected, info = _enumerate(ev, rules, cands, groups, options, exclusive, notes)
        rejected.extend(opt_rejected)
        notes.append("selected options: " + (", ".join(info["chosen"]) or "buy nothing"))
    else:
        method = "greedy"
        fundable = [c for c in cands if c.fundable]
        remaining = {g.gid: g.cap_cents for g in groups}
        fill, _ = _greedy(ev, fundable, groups, remaining, budget)
        lines = fill.lines
        rejected.extend(fill.rejected)
        notes.extend(fill.notes)
    if not lines:
        method = "hold" if method == "greedy" else method
        if not any(c.fundable for c in cands):
            notes.append("no candidate passes every gate; whole budget held")

    allocated = sum(l.amount_cents for l in lines)
    if allocated > budget:          # defensive: never overspend
        raise AssertionError(f"allocation {allocated} exceeds budget {budget}")
    binding: list[str] = []
    for l in lines:
        for b in l.binding:
            if b not in binding:
                binding.append(b)
    return AllocationResult(lines=lines, unallocated_cents=budget - allocated, rejected=rejected, binding=binding,
                            tie_rule=_tie_rule(req.objective, method), method=method, options=option_results,
                            notes=notes)


_BLOCKER_TEXT = {
    "peer_ad": "peer creative, context only",
    "not_client_ad": "not an ad of this client campaign",
    "ineligible_scope": "scope is not eligible for spend",
    "zero_cap": "spend cap is $0",
    "closed_capacity": "remaining capacity is 0",
    "market_closed": "market closed, full or ended per the request",
    "outcome_pending": "qualifying outcome still pending",
    "outcome_unavailable": "no qualifying outcome report at the cutoff",
    "outcome_partial_window": "outcome covers only part of the window",
    "zero_outcomes": "confirmed zero qualifying outcomes",
    "no_spend": "no historical spend to rate",
    "min_outcomes": "below the minimum confirmed outcomes",
    "routing_bound_exceeded": "worst-case routing rate exceeds the authorized limit",
    "secondary_pending": "secondary result still pending",
    "secondary_unavailable": "secondary result unavailable",
    "secondary_fail": "secondary metric misses the limit",
    "secondary_requirement": "fails an extra secondary requirement",
    "secondary_requirement_pending": "extra secondary requirement still pending",
    "secondary_requirement_unavailable": "extra secondary requirement cannot be checked",
    "secondary_requirement_unresolved": "extra secondary requirement has unclear semantics",
    "creative_requirement": "creative requirement not met or not established",
    "unresolved_rule": "unresolved material condition",
    "no_unit_value": "no value per outcome for net value",
    "nonpositive_net_value": "historical net value is not positive",
}


def _blocker_detail(c: Candidate) -> str:
    parts = []
    for b in c.blockers:
        t = _BLOCKER_TEXT.get(b, b)
        if b == "secondary_fail" and c.secondary.value is not None:
            t += f" ({c.secondary.numerator}/{c.secondary.denominator} = {c.secondary.value}% vs "\
                 f"{c.secondary.operator} {c.secondary.limit}%)"
        if b in ("secondary_pending", "outcome_pending"):
            settles = c.extra.get("secondary_settles_on" if b == "secondary_pending" else "outcome_settles_on")
            if settles:
                t += f" (settles {settles})"
        parts.append(t)
    return "; ".join(parts)
