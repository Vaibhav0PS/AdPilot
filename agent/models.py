"""Shared data contracts for the campaign agent.

Every production module exchanges these types. Money is held as integer
cents, ratios as ``fractions.Fraction`` and dates as ISO ``YYYY-MM-DD``
strings (lexicographic order equals date order). Original source strings are
kept unchanged so quotes can be checked against them.

Interface changes go through the lead agent. Keep this module free of I/O.
"""
from __future__ import annotations

import dataclasses
import json
import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal  # noqa: F401
from fractions import Fraction
from typing import Any, Iterable, Optional

MODELS_VERSION = "1"

# ---------------------------------------------------------------------------
# Exact money and ratio helpers
# ---------------------------------------------------------------------------

_MONEY_RE = re.compile(r"^\s*(?:USD\s*)?\$?\s*(-?\d[\d,]*)(?:\.(\d+))?\s*$")


def to_cents(value: Any) -> Optional[int]:
    """Convert '180.0', '$1,453.08', 55, 55.0 or Decimal to integer cents.

    Returns None for None or an empty string. Raises ValueError when the value
    has more than two significant decimal places (never silently rounds).
    """
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("boolean is not money")
    if isinstance(value, int):
        return value * 100
    if isinstance(value, float):
        value = repr(value)
    if isinstance(value, Decimal):
        value = str(value)
    text = str(value).strip()
    if text == "":
        return None
    m = _MONEY_RE.match(text)
    if not m:
        raise ValueError(f"not a money literal: {text!r}")
    whole = int(m.group(1).replace(",", ""))
    frac = (m.group(2) or "").rstrip("0")
    if len(frac) > 2:
        raise ValueError(f"sub-cent money literal: {text!r}")
    frac = (frac + "00")[:2]
    sign = -1 if whole < 0 or m.group(1).startswith("-") else 1
    return sign * (abs(whole) * 100 + int(frac))


def cents_to_usd(cents: Optional[int]) -> Optional[float | int]:
    """Display value for JSON: whole dollars as int, otherwise 2-decimal float."""
    if cents is None:
        return None
    if cents % 100 == 0:
        return cents // 100
    return float(Decimal(cents) / Decimal(100))


def usd_text(cents: Optional[int]) -> str:
    """Human text: $55, $72.50, $1,453.08."""
    if cents is None:
        return "n/a"
    sign = "-" if cents < 0 else ""
    c = abs(cents)
    if c % 100 == 0:
        return f"{sign}${c // 100:,}"
    return f"{sign}${c // 100:,}.{c % 100:02d}"


def round2(x: Fraction | int | float | None) -> Optional[float]:
    """Round to two decimals for display (half to even, as the worked samples do).

    Never used for decisions; decisions compare exact Fractions.
    """
    if x is None:
        return None
    # Python's round() on the float value reproduces every display value in
    # dataset/sample_output.csv (e.g. 5.125 -> 5.12, 8.805 -> 8.8).
    return round(float(x), 2)


def pct_fraction(numerator: Optional[int], denominator: Optional[int]) -> Optional[Fraction]:
    """Exact percentage 100*n/d, or None when undefined (missing or zero denominator)."""
    if numerator is None or denominator is None or denominator <= 0:
        return None
    return Fraction(100 * numerator, denominator)


def parse_fraction(text: Any) -> Optional[Fraction]:
    """Exact Fraction from '10.0', '6', 4.5 or None."""
    if text is None:
        return None
    s = str(text).strip()
    if s == "":
        return None
    return Fraction(Decimal(s))


# ---------------------------------------------------------------------------
# Raw records (read-only views of the dataset)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Request:
    case_id: str
    campaign_id: str
    question: str
    as_of: str                      # evidence cutoff, inclusive
    decision_deadline: str
    budget_cents: int
    budget_text: str
    objective: str                  # cost_per_outcome | max_confirmed_outcomes | net_value
    success_event: str
    outcome_value_cents: Optional[int]
    incentive_cost_cents: Optional[int]
    secondary_metric: str
    secondary_operator: str         # "<=" (ceiling) or ">=" (floor)
    secondary_limit_pct: Fraction
    secondary_limit_text: str
    source_file: str = ""
    raw: dict = field(default_factory=dict, compare=False, hash=False)


@dataclass(frozen=True)
class Brief:
    campaign_id: str
    path: str                       # relative to dataset/, e.g. campaign_briefs/starbucks.md
    brand: str
    text: str


@dataclass(frozen=True)
class Scope:
    scope_id: str
    case_id: Optional[str]          # None for peer scopes
    country: str
    region: Optional[str]
    audience: str
    platform: str
    channel: str
    device: Optional[str]
    os: Optional[str]
    language: Optional[str]
    age_band: Optional[str]
    eligible: Optional[bool]
    max_spend_cents: Optional[int]


@dataclass(frozen=True)
class Ad:
    ad_id: str
    campaign_id: str
    ad_copy: Optional[str]
    cta: Optional[str]
    media_path: str                 # relative to dataset/, '' for text-only
    ad_source: str                  # campaign | peer
    brand: str


@dataclass(frozen=True)
class Delivery:
    delivery_id: str
    scope_id: str
    delivery_date: str
    impressions: int
    clicks: int
    interactions: Optional[int]
    video_starts: Optional[int]
    spend_cents: int
    ad_id: str


@dataclass(frozen=True)
class OutcomeReport:
    report_id: str
    delivery_id: str
    event: str
    stage: str                      # funnel | outcome
    count: Optional[int]            # None = pending (settles_on set) or unpublished
    reported_on: str
    settles_on: Optional[str]
    measurement_definition: Optional[str]


@dataclass(frozen=True)
class SecondaryReport:
    report_id: str
    delivery_id: str
    metric: str
    numerator: Optional[int]
    denominator: Optional[int]
    window_days: int
    reported_on: str
    settles_on: Optional[str]


@dataclass(frozen=True)
class AdLimit:
    limit_id: str
    scope_id: str
    ad_id: str
    max_spend_cents: Optional[int]
    remaining_capacity: Optional[int]   # a quantity, never USD. 0 closes the placement.
    effective_on: str
    reported_on: str
    reason: str


@dataclass(frozen=True)
class ABTestRow:
    comparison_id: str
    arm_id: str
    delivery_id: str
    assignment_method: str
    changed_element: str
    held_fixed: str
    reported_on: str


@dataclass(frozen=True)
class VideoSegment:
    segment_report_id: str
    delivery_id: str
    segment_start_ms: int
    segment_end_ms: int
    playbacks_at_start: int
    playbacks_at_end: int
    cta_clicks: Optional[int]
    reported_on: str


@dataclass(frozen=True)
class Exclusion:
    """A record kept out of today's decision, with an independently checkable reason."""
    source_id: str
    reason: str                     # code, e.g. reported_after_cutoff, effective_after_cutoff,
                                    # ineligible_scope, peer_ad, other_campaign, superseded,
                                    # wrong_event, funnel_stage, wrong_metric, non_qualifying_definition
    detail: str = ""


@dataclass
class CaseEvidence:
    """Everything selected for one request, already filtered by the as_of cutoff."""
    request: Request
    brief: Brief
    scopes: list[Scope]
    deliveries: list[Delivery]                       # case-scope deliveries plus named extras
    ads: dict[str, Ad]
    outcomes: dict[str, list[OutcomeReport]]         # delivery_id -> reported_on <= as_of, oldest first
    secondaries: dict[str, list[SecondaryReport]]    # delivery_id -> reported_on <= as_of, oldest first
    limits: dict[tuple[str, str], list[AdLimit]]     # (scope_id, ad_id) -> valid rows, newest first
    ab_rows: dict[str, list[ABTestRow]]              # comparison_id -> rows reported_on <= as_of
    segments: dict[str, list[VideoSegment]]          # delivery_id -> segments reported_on <= as_of
    named_delivery_ids: list[str] = field(default_factory=list)
    named_ad_ids: list[str] = field(default_factory=list)
    extra_delivery_ids: list[str] = field(default_factory=list)   # named deliveries outside the case join
    exclusions: list[Exclusion] = field(default_factory=list)

    def scope(self, scope_id: str) -> Optional[Scope]:
        return next((s for s in self.scopes if s.scope_id == scope_id), None)

    def delivery(self, delivery_id: str) -> Optional[Delivery]:
        return next((d for d in self.deliveries if d.delivery_id == delivery_id), None)

    def current_limit(self, scope_id: str, ad_id: str) -> Optional[AdLimit]:
        rows = self.limits.get((scope_id, ad_id)) or []
        return rows[0] if rows else None


# ---------------------------------------------------------------------------
# Extracted terms (rules)
# ---------------------------------------------------------------------------

# Rule kinds understood by the solver, metrics and experiments modules. The
# extraction prompts list the same vocabulary. Value names carry their type
# by suffix: *_usd money, *_pct percent, *_date date, *_days integer days,
# *_seconds seconds, count/*_count integers, *_fraction decimal fraction.
RULE_KINDS = {
    # question text
    "budget_statement": "Money the client says is available (cross-check only). values: amount_usd",
    "shared_cap": "One ceiling across several ads/scopes. subjects: ad/scope ids. values: amount_usd, published_date, effective_date",
    "spend_cap": "Ceiling for one ad or market stated in text. subjects: ids or market names. values: amount_usd",
    "fixed_option": "A priced booking option that cannot be prorated. label; legs[] each with subjects (ad id, market) and values spend_usd, outcomes_count, installs_count/denominator_count, secondary_count",
    "booking_constraint": "Rules over options: at_most_once, at_most_n (values: max_count), mutually_exclusive, overlaps (subjects: option labels), no_partial, full_budget_alternatives, leave_unallocated_if_nonpositive",
    "projection_rule": "How to project outcomes for a priced option. values: rounding (text: down/nearest/up)",
    "contribution": "Signed value per qualifying outcome. subjects: ad ids. values: amount_usd, effective_date; condition says before/after incentive",
    "min_outcomes": "Minimum confirmed outcomes before funding. values: count",
    "test_budget": "Price of a proposed test. values: per_arm_usd, setup_fee_usd, total_usd, arms_count",
    "test_slot": "A signed test inventory option. label; values: total_usd, per_arm_usd, setup_fee_usd, needed_per_arm_count, available_per_arm_count, per_day_per_arm_count, review_days, start_date, slot_date",
    "result_deadline": "Date a test result must be usable by. values: deadline_date",
    "conditional_test": "Recommend a test only under a condition. subjects: ad ids. condition text; values: count when numeric",
    "reference_delivery": "Delivery named as the reference record. subjects: delivery ids",
    "secondary_requirement": "Extra audited condition beyond the request's secondary limit. values: limit_pct and/or count; condition gives operator words",
    "creative_requirement": "What the served creative must or must not show. condition text; values: max_duration_seconds, crop_fraction, etc.",
    "peer_reference": "A peer/competitor record named for ideas or benchmarks. subjects: ids",
    "market_status": "A market or placement closed, full, ended or open per the text. subjects: market names",
    "measurement_rule": "Which count qualifies (signed, final, dashboard, planning, provisional, pending). values: window dates",
    "limit_status": "Status of an ad-limit row: signed, provisional, superseded, next_window, not_approved",
    "assignment_rule": "How A/B arms were assigned: randomized, overlap, deduplicated, pooling allowed",
    "arm_change": "What an arm changed or held fixed",
    "other": "Any other decision clause; keep the quote",
}

# Closed flag vocabulary. rules.py keeps a flag only when one of its trigger
# words occurs in a validated quote (see CONTRACTS.md "Flag checks").
RULE_FLAGS = {
    # booking / options
    "at_most_once", "at_most_one", "mutually_exclusive", "overlaps", "no_partial", "indivisible",
    "full_budget_alternatives", "leave_unallocated_if_nonpositive", "combined_secondary",
    "price_times_outcomes_per_dollar",
    # contributions
    "before_incentive", "after_incentive", "net_of_returns", "this_booking_only",
    # limit status
    "signed", "provisional", "superseded", "next_window", "not_approved", "backup", "local_only",
    # measurement
    "qualifying", "non_qualifying", "pending_review", "final", "replaces_previous", "dashboard",
    "operational", "planning_attribution", "partial_window", "peer_outcome", "funnel_count", "deduplicated",
    # question-level outcome selection instructions
    "latest_signed_replaces", "exclude_operational_dashboard", "use_latest_even_if_pending", "defer_if_pending",
    # tests
    "minimum", "start_is_day_zero", "settled_zero_required", "worst_case_required",
    # secondary requirements
    "floor", "ceiling", "zero_required", "separate",
    # A/B assignment
    "randomized", "deduplicated_roster", "overlap", "repeat_users", "pooling_allowed", "pooling_not_allowed",
    "control", "treatment", "held_fixed",
    # creative requirements
    "must_show", "must_not_show", "served_window", "max_duration", "crop", "text_only", "copy_language",
    # market status
    "closed", "full", "ended", "open",
}

FIELDS = (
    "question",
    "ad_limits.reason",
    "outcome_reports.measurement_definition",
    "ab_tests.assignment_method",
    "ab_tests.changed_element",
    "ab_tests.held_fixed",
)


@dataclass(frozen=True)
class Quote:
    text: str
    start: int                      # character offsets in the original source string
    end: int


@dataclass(frozen=True)
class Value:
    name: str                       # e.g. amount_usd, effective_date, count
    text: str                       # literal exactly as written in the source
    value: Any                      # parsed: cents (int) for *_usd, Fraction for *_pct, int, ISO date str, bool, str
    start: int = -1
    end: int = -1


@dataclass(frozen=True)
class RuleLeg:
    subjects: tuple[str, ...]
    values: tuple[Value, ...]

    def get(self, name: str) -> Optional[Value]:
        return next((v for v in self.values if v.name == name), None)


@dataclass(frozen=True)
class Rule:
    rule_id: str                    # "<source_id>#<n>"
    source_id: str                  # case_82 | ad-limit_698 | outcome-report_1654 | ab-test_249/arm_01
    field: str                      # one of FIELDS
    kind: str                       # one of RULE_KINDS
    label: Optional[str] = None
    subjects: tuple[str, ...] = ()
    values: tuple[Value, ...] = ()
    quotes: tuple[Quote, ...] = ()
    condition: Optional[str] = None
    legs: tuple[RuleLeg, ...] = ()
    flags: tuple[str, ...] = ()     # e.g. ("at_most_once",), ("superseded",), ("not_approved",)
    status: str = "accepted"        # accepted | rejected | unresolved
    notes: tuple[str, ...] = ()

    def get(self, name: str) -> Optional[Value]:
        return next((v for v in self.values if v.name == name), None)

    def val(self, name: str, default: Any = None) -> Any:
        v = self.get(name)
        return default if v is None else v.value


@dataclass(frozen=True)
class RequiredAnswer:
    """One thing the client asked for that the rationale/comparisons must answer."""
    answer_id: str                  # "<case_id>.q<n>"
    quote: Quote
    ask: str                        # short normalized instruction
    topic: str = "other"            # allocation | comparison | test_design | creative | metric | bound | timing | other


@dataclass
class CaseRules:
    case_id: str
    rules: list[Rule] = field(default_factory=list)
    required_answers: list[RequiredAnswer] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)     # material issues that block unsupported spend
    rejected: list[dict] = field(default_factory=list)      # extraction items rejected by validation, with reason

    def of_kind(self, *kinds: str) -> list[Rule]:
        return [r for r in self.rules if r.kind in kinds and r.status == "accepted"]

    def for_source(self, source_id: str) -> list[Rule]:
        return [r for r in self.rules if r.source_id == source_id and r.status == "accepted"]


# ---------------------------------------------------------------------------
# Metrics, candidates and allocation
# ---------------------------------------------------------------------------

STATUSES = ("confirmed", "pending", "unavailable", "partial_window", "projected")


@dataclass
class DeliveryMetrics:
    """Selected qualifying evidence for one delivery (shared by solver and experiments)."""
    delivery_id: str
    ad_id: str
    scope_id: str
    spend_cents: int
    outcome_count: Optional[int]                 # None when pending/unavailable
    outcome_status: str                          # confirmed | pending | unavailable
    outcome_report_id: Optional[str]             # report used (or the pending one)
    outcome_rejected: list[tuple[str, str]] = field(default_factory=list)   # (report_id, reason)
    secondary_numerator: Optional[int] = None
    secondary_denominator: Optional[int] = None
    secondary_status: str = "unavailable"        # confirmed | pending | unavailable
    secondary_report_id: Optional[str] = None
    secondary_settles_on: Optional[str] = None
    outcome_settles_on: Optional[str] = None
    secondary_rejected: list[tuple[str, str]] = field(default_factory=list)
    funnel: dict[str, int] = field(default_factory=dict)   # event -> latest funnel count (diagnosis only)


@dataclass
class MetricValue:
    """Matches decision_metrics_json primary/secondary objects."""
    name: str
    value: Optional[float]          # display value (rounded) or None
    unit: str                       # USD | percent | count | USD_per_100 ...
    status: str                     # one of STATUSES
    exact: Optional[Fraction] = None
    numerator: Optional[int] = None
    denominator: Optional[int] = None
    operator: Optional[str] = None
    limit: Optional[float | int] = None
    meets_limit: Optional[bool] = None
    source_ids: list[str] = field(default_factory=list)

    def to_json(self) -> dict:
        out: dict[str, Any] = {"name": self.name, "value": self.value, "unit": self.unit, "status": self.status}
        if self.numerator is not None or self.denominator is not None:
            out["numerator"] = self.numerator
            out["denominator"] = self.denominator
        if self.operator is not None:
            out["operator"] = self.operator
            out["limit"] = self.limit
            out["meets_limit"] = self.meets_limit
        return out


@dataclass
class Candidate:
    """One (ad, scope) placement with its evidence and caps."""
    ad_id: str
    scope_id: str
    delivery_ids: list[str]
    spend_cents: int                            # historical spend behind the metric
    outcome_count: Optional[int]                # qualifying count (None = pending/unavailable)
    outcome_status: str                         # confirmed | pending | unavailable
    outcome_report_ids: list[str]
    secondary_report_ids: list[str]
    primary: MetricValue
    secondary: MetricValue
    fundable: bool = False                      # passes every gate today
    blockers: list[str] = field(default_factory=list)   # codes: ineligible_scope, peer_ad, closed_capacity, zero_cap,
                                                        # secondary_fail, secondary_pending, secondary_unavailable,
                                                        # outcome_pending, outcome_unavailable, zero_outcomes, min_outcomes,
                                                        # creative_requirement, unresolved_rule, not_client_ad
    cap_cents: Optional[int] = None             # tightest individual ceiling (ad limit), None = no extra limit
    cap_sources: list[str] = field(default_factory=list)
    scope_cap_cents: Optional[int] = None
    contribution_cents: Optional[int] = None    # per outcome, for net_value
    efficiency: Optional[Fraction] = None       # objective-specific rank value (higher is better)
    notes: list[str] = field(default_factory=list)
    extra: dict = field(default_factory=dict)

    @property
    def key(self) -> tuple[str, str]:
        return (self.ad_id, self.scope_id)


@dataclass
class AllocationLine:
    ad_id: str
    scope_id: str
    amount_cents: int
    binding: list[str] = field(default_factory=list)    # source ids of the constraint that stopped it


@dataclass
class RejectedOption:
    ad_id: Optional[str]
    scope_id: Optional[str]
    reason: str
    detail: str = ""
    source_ids: list[str] = field(default_factory=list)


@dataclass
class OptionResult:
    """One enumerated combination of fixed options (including buying nothing)."""
    labels: list[str]
    cost_cents: int
    projected_outcomes: Optional[int]
    net_value_cents: Optional[int]
    secondary_numerator: Optional[int]
    secondary_denominator: Optional[int]
    feasible: bool
    reasons: list[str] = field(default_factory=list)


@dataclass
class AllocationResult:
    lines: list[AllocationLine]
    unallocated_cents: int
    rejected: list[RejectedOption] = field(default_factory=list)
    binding: list[str] = field(default_factory=list)
    tie_rule: str = "lower historical cost per outcome, then more outcomes, then ad_id, then scope_id"
    method: str = "greedy"                      # greedy | enumerate_options | hold
    options: list[OptionResult] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def allocated_cents(self) -> int:
        return sum(l.amount_cents for l in self.lines)


# ---------------------------------------------------------------------------
# Creative observations, comparisons and recommendations
# ---------------------------------------------------------------------------


@dataclass
class Observation:
    """A verified fact about a creative as served."""
    obs_id: str
    ad_id: str
    asset_path: str
    kind: str                       # scene | text | crop | duration | copy | cta | language | still_limit
    description: str
    start_ms: Optional[int] = None  # original-video time range (inclusive start, exclusive end)
    end_ms: Optional[int] = None
    frame_ids: list[int] = field(default_factory=list)
    crop: Optional[dict] = None     # {"top": 0, "height_px": 456, "of_px": 600}
    verified_by: str = "opencv"     # opencv | model | copy_text | metadata
    confidence: str = "high"        # high | medium | low
    source_ids: list[str] = field(default_factory=list)


@dataclass
class RequirementCheck:
    """Result of checking a creative_requirement against what was served."""
    rule_id: str
    ad_id: str
    scope_id: Optional[str]
    satisfied: Optional[bool]       # None = could not establish
    detail: str
    observation_ids: list[str] = field(default_factory=list)


@dataclass
class ArmResult:
    arm_id: str
    delivery_ids: list[str]
    ad_ids: list[str]
    spend_cents: int
    outcomes: Optional[int]
    primary: MetricValue
    secondary: MetricValue
    pooled: bool = False
    pool_note: str = ""


@dataclass
class Comparison:
    status: str                     # analyzed | proposed
    comparison_id: Optional[str]
    arms: list[str]
    varied: list[str]
    held_fixed: list[str]
    finding: Optional[str] = None
    decision_rule: Optional[str] = None
    arm_results: list[ArmResult] = field(default_factory=list)
    estimated_cost_cents: Optional[int] = None
    available_for_test_cents: Optional[int] = None
    fits_budget: Optional[bool] = None
    fits_deadline: Optional[bool] = None
    result_date: Optional[str] = None
    feasibility: dict = field(default_factory=dict)     # sample sizes, slot choice, shortfall...
    source_ids: list[str] = field(default_factory=list)
    extra: dict = field(default_factory=dict)


@dataclass
class CreativeRecommendation:
    ad_variant_id: Optional[str]
    element: str
    proposed_change: str
    reference: Optional[str] = None     # timestamp range, image detail or exact copy line
    reason: Optional[str] = None
    source_id: Optional[str] = None
    extra: dict = field(default_factory=dict)


@dataclass
class EvidenceRef:
    source_id: str
    detail: str


@dataclass
class Plan:
    """The frozen decision for one case, before prose is written."""
    case_id: str
    allocation: AllocationResult
    candidates: list[Candidate]
    comparisons: list[Comparison] = field(default_factory=list)
    creative: list[CreativeRecommendation] = field(default_factory=list)
    evidence: list[EvidenceRef] = field(default_factory=list)
    observations: list[Observation] = field(default_factory=list)
    requirement_checks: list[RequirementCheck] = field(default_factory=list)
    facts: list[dict] = field(default_factory=list)     # verified facts handed to the writer
    rationale: str = ""
    flags: list[str] = field(default_factory=list)      # review flags (unresolved conditions, rejected drafts)


# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------


def to_jsonable(obj: Any) -> Any:
    """Convert dataclasses, Fractions and tuples to JSON-safe structures."""
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: to_jsonable(getattr(obj, f.name)) for f in dataclasses.fields(obj)}
    if isinstance(obj, Fraction):
        return {"fraction": f"{obj.numerator}/{obj.denominator}", "approx": round(float(obj), 6)}
    if isinstance(obj, dict):
        return {str(k) if not isinstance(k, tuple) else "|".join(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [to_jsonable(v) for v in obj]
    if isinstance(obj, Decimal):
        return str(obj)
    return obj


def compact_json(items: Any) -> str:
    """Serialization used for every *_json output cell."""
    return json.dumps(items, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def iter_ids(text: str) -> Iterable[str]:
    """IDs that may appear in source text or prose."""
    return re.findall(r"\b(?:ad|delivery|scope|case|campaign|arm|ab-test|ad-limit|outcome-report|secondary-report|video-segment)_\d+\b", text)
