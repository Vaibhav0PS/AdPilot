"""Independent, read-only reconstruction of each case from the raw dataset.

Every SQLite file is opened with a ``file:...?mode=ro`` URI and loaded into
memory once (the tables are small). Selection rules here are the evaluator's
own and deliberately simple:

* deliveries count only when ``delivery_date <= as_of``;
* outcome = newest ``stage='outcome'`` report for the request's
  ``success_event`` with ``reported_on <= as_of`` whose definition is not a
  dashboard / operational / planning / placeholder / session-denominator /
  provisional export. A null count is pending (never zero);
* secondary = newest report for the request's ``secondary_metric`` with
  ``reported_on <= as_of``; null numerator = pending, missing/zero denominator
  = unavailable;
* current ad limit = rows with ``reported_on <= as_of`` and
  ``effective_on <= as_of``, newest ``effective_on`` then ``reported_on``.
"""
from __future__ import annotations

import csv
import re
import sqlite3
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

from ev_common import cents_of, fraction_of, meets_limit, num_key

DB_FILES = {
    "ab_tests": "ab_tests.sqlite",
    "ad_limits": "ad_limits.sqlite",
    "ads": "ads.sqlite",
    "case_scopes": "case_scopes.sqlite",
    "delivery_report": "delivery_report.sqlite",
    "outcome_reports": "outcome_reports.sqlite",
    "secondary_reports": "secondary_reports.sqlite",
    "video_segment_metrics": "video_segment_metrics.sqlite",
}

NONQUALIFYING_DEFINITION_WORDS = (
    "dashboard",
    "operational",
    "planning",
    "placeholder",
    "session denominator",
    "provisional",
)

NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30,
    "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
}

ISO_DATE = r"\d{4}-\d{2}-\d{2}"
MONEY = r"\$(\d[\d,]*(?:\.\d+)?)"


def ro_connect(path: Path) -> sqlite3.Connection:
    uri = "file:" + quote(Path(path).resolve().as_posix(), safe="/:") + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    return con


def parse_int_word(text: str) -> Optional[int]:
    t = (text or "").strip().lower()
    if t.isdigit():
        return int(t)
    return NUMBER_WORDS.get(t)


# ---------------------------------------------------------------------------
# Raw dataset
# ---------------------------------------------------------------------------

class Dataset:
    """All eight tables plus the briefs, loaded read-only into memory."""

    def __init__(self, dataset_dir: Path):
        self.dir = Path(dataset_dir)
        missing = [f for f in DB_FILES.values() if not (self.dir / f).exists()]
        if missing:
            raise FileNotFoundError(f"dataset files missing under {self.dir}: {', '.join(missing)}")
        self.tables: dict[str, list[dict]] = {}
        for name, fname in DB_FILES.items():
            con = ro_connect(self.dir / fname)
            try:
                self.tables[name] = [dict(r) for r in con.execute(f"select * from {name}")]
            finally:
                con.close()
        t = self.tables
        self.scopes = {r["scope_id"]: r for r in t["case_scopes"]}
        self.scopes_by_case: dict[str, list[dict]] = {}
        for r in t["case_scopes"]:
            if r["case_id"]:
                self.scopes_by_case.setdefault(r["case_id"], []).append(r)
        self.deliveries = {r["delivery_id"]: r for r in t["delivery_report"]}
        self.deliveries_by_scope: dict[str, list[dict]] = {}
        for r in t["delivery_report"]:
            self.deliveries_by_scope.setdefault(r["scope_id"], []).append(r)
        self.ads = {r["ad_id"]: r for r in t["ads"]}
        self.outcomes = {r["report_id"]: r for r in t["outcome_reports"]}
        self.outcomes_by_delivery: dict[str, list[dict]] = {}
        for r in t["outcome_reports"]:
            self.outcomes_by_delivery.setdefault(r["delivery_id"], []).append(r)
        self.secondaries = {r["report_id"]: r for r in t["secondary_reports"]}
        self.secondaries_by_delivery: dict[str, list[dict]] = {}
        for r in t["secondary_reports"]:
            self.secondaries_by_delivery.setdefault(r["delivery_id"], []).append(r)
        self.limits = {r["limit_id"]: r for r in t["ad_limits"]}
        self.limits_by_pair: dict[tuple[str, str], list[dict]] = {}
        for r in t["ad_limits"]:
            self.limits_by_pair.setdefault((r["scope_id"], r["ad_id"]), []).append(r)
        self.ab_by_comparison: dict[str, list[dict]] = {}
        self.ab_by_delivery: dict[str, list[dict]] = {}
        for r in t["ab_tests"]:
            self.ab_by_comparison.setdefault(r["comparison_id"], []).append(r)
            self.ab_by_delivery.setdefault(r["delivery_id"], []).append(r)
        self.arm_ids = {r["arm_id"] for r in t["ab_tests"]}
        self.segments = {r["segment_report_id"]: r for r in t["video_segment_metrics"]}
        self.segments_by_delivery: dict[str, list[dict]] = {}
        for r in t["video_segment_metrics"]:
            self.segments_by_delivery.setdefault(r["delivery_id"], []).append(r)
        self.briefs: dict[str, dict] = {}
        bdir = self.dir / "campaign_briefs"
        if bdir.exists():
            for p in sorted(bdir.glob("*.md")):
                text = p.read_text(encoding="utf-8")
                ids = re.findall(r"\bcampaign_\d+\b", text)
                if ids:
                    self.briefs.setdefault(ids[0], {"path": f"campaign_briefs/{p.name}", "text": text})
        self.case_ids: set[str] = set()
        for fname in ("marketing_requests.csv", "sample_marketing_requests.csv"):
            p = self.dir / fname
            if p.exists():
                with open(p, encoding="utf-8", newline="") as fh:
                    self.case_ids.update(r["case_id"] for r in csv.DictReader(fh))
        self.case_ids.update(self.scopes_by_case)

    # -- record lookups ---------------------------------------------------------
    def record(self, source_id: str) -> tuple[Optional[str], Optional[dict]]:
        """(kind, row) for any citable source ID, or (None, None)."""
        sid = (source_id or "").strip()
        base = sid.split("/")[0]
        if base in self.outcomes:
            return "outcome_report", self.outcomes[base]
        if base in self.secondaries:
            return "secondary_report", self.secondaries[base]
        if base in self.deliveries:
            return "delivery", self.deliveries[base]
        if base in self.scopes:
            return "scope", self.scopes[base]
        if base in self.ads:
            return "ad", self.ads[base]
        if base in self.limits:
            return "ad_limit", self.limits[base]
        if base in self.segments:
            return "video_segment", self.segments[base]
        if base in self.ab_by_comparison:
            return "ab_test", {"comparison_id": base, "rows": self.ab_by_comparison[base]}
        if base in self.briefs:
            return "campaign", self.briefs[base]
        if base in self.case_ids:
            return "case", {"case_id": base}
        if base in self.arm_ids:
            return "arm", {"arm_id": base}
        for cid, b in self.briefs.items():
            if base == b["path"] or base == "dataset/" + b["path"]:
                return "brief", b
        return None, None

    @staticmethod
    def record_date(kind: Optional[str], row: Optional[dict]) -> Optional[str]:
        """The publication/visibility date of a cited record (None when undated)."""
        if not row:
            return None
        if kind in ("outcome_report", "secondary_report", "video_segment"):
            return row["reported_on"]
        if kind == "ad_limit":
            return max(row["reported_on"], row["effective_on"])
        if kind == "delivery":
            return row["delivery_date"]
        if kind == "ab_test":
            return min(r["reported_on"] for r in row["rows"])
        return None


def load_requests(path: Path) -> dict[str, dict]:
    with open(path, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    out: dict[str, dict] = {}
    for r in rows:
        out[r["case_id"].strip()] = r
    return out


# ---------------------------------------------------------------------------
# Question terms (the evaluator's own small scanner)
# ---------------------------------------------------------------------------

_SENTENCE_RE = re.compile(r".+?(?:[.?!]+(?=\s|$)|$)", re.S)


def sentences(text: str) -> list[tuple[int, int, str]]:
    """(start, end, sentence) split at ./?/! followed by whitespace (keeps $9.50 and 2.03 s intact)."""
    out = []
    for m in _SENTENCE_RE.finditer(text or ""):
        s = m.group(0)
        if not s.strip():
            continue
        lead = len(s) - len(s.lstrip())
        out.append((m.start() + lead, m.end(), s.strip()))
    return out


@dataclass
class CapVersion:
    amount_cents: int
    published: Optional[str]
    effective: Optional[str]
    text: str
    start: int
    end: int


@dataclass
class SharedCap:
    members: list[str]
    scope_ids: list[str]
    versions: list[CapVersion]
    active: Optional[CapVersion]
    member_text: str = ""


@dataclass
class QuestionTerms:
    shared_caps: list[SharedCap] = field(default_factory=list)
    min_outcomes: Optional[int] = None
    min_outcomes_text: str = ""
    max_blocks: Optional[int] = None
    max_blocks_text: str = ""
    max_lines: Optional[int] = None
    max_lines_text: str = ""
    conditional_test_ad: Optional[str] = None
    conditional_test_text: str = ""
    test_per_arm_cents: Optional[int] = None
    test_setup_cents: int = 0
    test_price_text: str = ""
    contributions: dict[str, int] = field(default_factory=dict)
    contribution_text: str = ""
    notes: list[str] = field(default_factory=list)


def _dates_in(s: str) -> tuple[Optional[str], Optional[str]]:
    """(published, effective) dates stated in a sentence."""
    pub = eff = None
    m = re.search(r"published and effective (?:on )?(" + ISO_DATE + ")", s)
    if m:
        return m.group(1), m.group(1)
    m = re.search(r"published (?:on )?(" + ISO_DATE + ")", s)
    if m:
        pub = m.group(1)
    m = re.search(r"effective (?:on |from )?(" + ISO_DATE + ")", s)
    if m:
        eff = m.group(1)
    if pub is None and eff is None:
        ds = re.findall(ISO_DATE, s)
        if ds:
            pub = eff = ds[0]
    return pub, eff


def parse_question_terms(question: str, as_of: str) -> QuestionTerms:
    qt = QuestionTerms()
    sents = sentences(question)
    member_sents = []
    version_sents = []
    for start, end, s in sents:
        low = s.lower()
        if re.search(r"\b(shared|combined|joint) (spend )?(cap|ceiling|limit)\b", low):
            if re.search(r"\bcovers?\b|\btogether\b|\bacross\b", low) and not re.search(MONEY, s):
                member_sents.append((start, end, s))
            elif re.search(MONEY, s):
                version_sents.append((start, end, s))
        m = re.search(r"require at least (\w+) confirmed outcomes? before funding", low)
        if m:
            n = parse_int_word(m.group(1))
            if n is not None:
                qt.min_outcomes, qt.min_outcomes_text = n, s
        if re.search(r"\bat most one (complete )?block\b|\b(just|only) one (\w+ )?block\b", low):
            qt.max_blocks, qt.max_blocks_text = 1, s
        if re.search(r"\buse at most one\b", low):
            qt.max_lines, qt.max_lines_text = 1, s
        m = re.search(r"recommend a follow-up creative test for (ad_\d+) only if the current cohort has a settled count of zero", low)
        if m:
            qt.conditional_test_ad, qt.conditional_test_text = m.group(1), s
        m = (re.search(r"at least " + MONEY + r" of media per arm", s)
             or re.search(r"experiment at " + MONEY + r" of media for each arm", s)
             or re.search(MONEY + r"-per-arm minimum", s)
             or re.search(MONEY + r" (?:of media )?per arm", s))
        if m:
            c, _ = cents_of(m.group(1))
            qt.test_per_arm_cents = c
            qt.test_price_text = s
            m2 = re.search(r"one-time " + MONEY + r" setup fee", s) or re.search(MONEY + r" setup fee", s)
            if m2:
                qt.test_setup_cents = cents_of(m2.group(1))[0] or 0
        m = re.search(r"contribution terms published and effective on (" + ISO_DATE + r") are " + MONEY +
                      r" per qualifying unit for (ad_\d+) and " + MONEY + r" for (ad_\d+)", s)
        if m and m.group(1) <= as_of:
            qt.contributions[m.group(3)] = cents_of(m.group(2))[0]
            qt.contributions[m.group(5)] = cents_of(m.group(4))[0]
            qt.contribution_text = s
    if version_sents or member_sents:
        members: list[str] = []
        scope_ids: list[str] = []
        mtext = ""
        for _, _, s in member_sents:
            members += [a for a in re.findall(r"\bad_\d+\b", s) if a not in members]
            scope_ids += [x for x in re.findall(r"\bscope_\d+\b", s) if x not in scope_ids]
            mtext = s
        versions = []
        for start, end, s in version_sents:
            m = re.search(MONEY, s)
            amount = cents_of(m.group(1))[0] if m else None
            if amount is None:
                continue
            pub, eff = _dates_in(s)
            versions.append(CapVersion(amount, pub, eff, s, start, end))
            for a in re.findall(r"\bad_\d+\b", s):
                if a not in members:
                    members.append(a)
        visible = [v for v in versions if (v.published or "") <= as_of and (v.effective or "") <= as_of]
        active = None
        if visible:
            active = sorted(visible, key=lambda v: (v.effective or "", v.published or "", v.start))[-1]
        if versions:
            qt.shared_caps.append(SharedCap(members, scope_ids, versions, active, mtext))
        elif member_sents:
            qt.notes.append("shared cap membership stated without an amount")
    return qt


# ---------------------------------------------------------------------------
# Per-case reconstruction
# ---------------------------------------------------------------------------

@dataclass
class OutcomeSel:
    status: str                         # confirmed | pending | unavailable
    count: Optional[int]
    report_id: Optional[str]
    settles_on: Optional[str] = None
    rejected: list[tuple[str, str]] = field(default_factory=list)
    late: list[str] = field(default_factory=list)


@dataclass
class SecondarySel:
    status: str                         # confirmed | pending | unavailable
    numerator: Optional[int]
    denominator: Optional[int]
    report_id: Optional[str]
    settles_on: Optional[str] = None
    late: list[str] = field(default_factory=list)


@dataclass
class DeliveryEv:
    delivery_id: str
    ad_id: str
    scope_id: str
    delivery_date: str
    spend_cents: int
    outcome: OutcomeSel
    secondary: SecondarySel


@dataclass
class Pair:
    ad_id: str
    scope_id: str
    deliveries: list[DeliveryEv]
    spend_cents: int
    outcome_status: str
    count: Optional[int]
    sec_status: str
    sec_num: Optional[int]
    sec_den: Optional[int]
    meets: Optional[bool]
    pooled: bool
    limit: Optional[dict]
    limit_history: list[dict]
    blockers: list[str] = field(default_factory=list)
    block_price_cents: Optional[int] = None
    authorization: Optional[dict] = None
    live_review: Optional[SecondarySel] = None

    @property
    def key(self) -> tuple[str, str]:
        return (self.ad_id, self.scope_id)

    @property
    def fundable(self) -> bool:
        return not self.blockers

    def alternatives(self) -> list[dict]:
        """Acceptable (spend, count, num, den) readings: pooled and each single delivery."""
        alts = [{"spend_cents": self.spend_cents, "count": self.count, "sec_num": self.sec_num,
                 "sec_den": self.sec_den, "outcome_status": self.outcome_status, "sec_status": self.sec_status,
                 "label": "pooled" if len(self.deliveries) > 1 else self.deliveries[0].delivery_id}]
        if len(self.deliveries) > 1:
            for d in self.deliveries:
                alts.append({"spend_cents": d.spend_cents, "count": d.outcome.count, "sec_num": d.secondary.numerator,
                             "sec_den": d.secondary.denominator, "outcome_status": d.outcome.status,
                             "sec_status": d.secondary.status, "label": d.delivery_id})
        return alts


@dataclass
class Case:
    case_id: str
    req: dict
    campaign_id: str
    as_of: str
    deadline: str
    budget_cents: Optional[int]
    objective: str
    success_event: str
    outcome_value_cents: Optional[int]
    incentive_cents: Optional[int]
    sec_metric: str
    sec_op: str
    sec_limit: Optional[Fraction]
    question: str
    scopes: dict[str, dict]
    deliveries: dict[str, dict]           # case-scope deliveries that ran by the cutoff
    late_deliveries: list[str]
    pairs: dict[tuple[str, str], Pair]
    terms: QuestionTerms
    brief: Optional[dict]
    comparisons: dict[str, list[dict]]    # comparison_id -> rows (all dates)
    linked_ids: set[str]                  # every record ID reachable from the case
    named_ids: list[str]


def select_outcome(reports: list[dict], event: str, as_of: str) -> OutcomeSel:
    cands = [r for r in reports if r["stage"] == "outcome" and r["event"] == event]
    late = [r["report_id"] for r in cands if r["reported_on"] > as_of]
    rejected: list[tuple[str, str]] = []
    qual = []
    for r in cands:
        if r["reported_on"] > as_of:
            continue
        d = (r["measurement_definition"] or "").lower()
        bad = next((w for w in NONQUALIFYING_DEFINITION_WORDS if w in d), None)
        if bad:
            rejected.append((r["report_id"], f"non-qualifying definition ({bad})"))
            continue
        qual.append(r)
    if not qual:
        return OutcomeSel("unavailable", None, None, rejected=rejected, late=late)
    qual.sort(key=lambda r: (r["reported_on"], num_key(r["report_id"])))
    sel = qual[-1]
    if sel["count"] is None:
        return OutcomeSel("pending", None, sel["report_id"], sel["settles_on"], rejected, late)
    return OutcomeSel("confirmed", int(sel["count"]), sel["report_id"], None, rejected, late)


def select_secondary(reports: list[dict], metric: str, as_of: str) -> SecondarySel:
    cands = [r for r in reports if r["metric"] == metric]
    late = [r["report_id"] for r in cands if r["reported_on"] > as_of]
    vis = [r for r in cands if r["reported_on"] <= as_of]
    if not vis:
        return SecondarySel("unavailable", None, None, None, late=late)
    vis.sort(key=lambda r: (r["reported_on"], num_key(r["report_id"])))
    sel = vis[-1]
    if sel["numerator"] is None:
        return SecondarySel("pending", None, sel["denominator"], sel["report_id"], sel["settles_on"], late)
    if not sel["denominator"]:
        return SecondarySel("unavailable", sel["numerator"], sel["denominator"], sel["report_id"], late=late)
    return SecondarySel("confirmed", int(sel["numerator"]), int(sel["denominator"]), sel["report_id"], late=late)


def current_limit(rows: list[dict], as_of: str) -> tuple[Optional[dict], list[dict]]:
    vis = [r for r in rows if r["reported_on"] <= as_of and r["effective_on"] <= as_of]
    vis.sort(key=lambda r: (r["effective_on"], r["reported_on"], num_key(r["limit_id"])))
    return (vis[-1] if vis else None), vis


def block_price(limit: Optional[dict]) -> Optional[int]:
    """Block price for an indivisible current limit, else None."""
    if not limit:
        return None
    reason = limit["reason"] or ""
    low = reason.lower()
    if "indivisible" not in low and "no partial" not in low and "cannot be prorated" not in low:
        return None
    m = re.search(MONEY + r" total", reason) or re.search(MONEY, reason)
    if m:
        c, _ = cents_of(m.group(1))
        if c is not None:
            return c
    if limit["max_spend_usd"] is not None:
        return cents_of(limit["max_spend_usd"])[0]
    return None


def _pending_authorization(req, ad, deliveries):
    """Removed: parsed one question wording and Spanish copy words. A pending report stays pending."""
    return None


def _peer_by_description(ds, req, scopes):
    """Recover a peer reference by matching the flight, publisher, platform and offer."""
    q = req["question"].casefold()
    if "peer" not in q or "free delivery" not in q:
        return set()
    flights = set()
    for scope in scopes.values():
        if not scope["eligible"]:
            continue
        for other in ds.scopes.values():
            if other["case_id"] or any(other[k] != scope[k] for k in ("country", "region", "audience", "platform", "channel")):
                continue
            for d in ds.deliveries_by_scope.get(other["scope_id"], []):
                ad = ds.ads.get(d["ad_id"])
                if not ad or ad["ad_source"] != "peer" or ad["campaign_id"] != req["campaign_id"]:
                    continue
                copy = (ad["ad_copy"] or "").casefold()
                if (ad["brand"] and re.search(rf"\b{re.escape(ad['brand'].casefold())}\b", q)
                        and "free delivery" in copy and d["delivery_date"] <= req["as_of"]
                        and ("first order" not in q.replace("-", " ") or "first order" in copy.replace("-", " "))):
                    flights.add(d["delivery_id"])
    return flights if len(flights) == 1 else set()


def build_case(ds: Dataset, req: dict) -> Case:
    case_id = req["case_id"].strip()
    as_of = req["as_of"].strip()
    budget_cents = cents_of(req.get("budget_usd", ""))[0]
    ov = (req.get("outcome_value_usd") or "").strip()
    inc = (req.get("incentive_cost_usd") or "").strip()
    sec_limit = fraction_of(req.get("secondary_limit_pct", ""))
    scopes = {s["scope_id"]: s for s in ds.scopes_by_case.get(case_id, [])}
    deliveries: dict[str, dict] = {}
    late_deliveries = []
    for sid in sorted(scopes, key=num_key):
        for d in ds.deliveries_by_scope.get(sid, []):
            if d["delivery_date"] <= as_of:
                deliveries[d["delivery_id"]] = d
            else:
                late_deliveries.append(d["delivery_id"])
    event = req["success_event"].strip()
    metric = req["secondary_metric"].strip()
    op = req["secondary_operator"].strip()
    dev: dict[str, DeliveryEv] = {}
    for did, d in deliveries.items():
        o = select_outcome(ds.outcomes_by_delivery.get(did, []), event, as_of)
        s = select_secondary(ds.secondaries_by_delivery.get(did, []), metric, as_of)
        dev[did] = DeliveryEv(did, d["ad_id"], d["scope_id"], d["delivery_date"], cents_of(d["spend_usd"])[0] or 0, o, s)
    terms = parse_question_terms(req["question"], as_of)
    pairs: dict[tuple[str, str], Pair] = {}
    groups: dict[tuple[str, str], list[DeliveryEv]] = {}
    for e in dev.values():
        groups.setdefault((e.ad_id, e.scope_id), []).append(e)
    for (ad_id, scope_id), evs in sorted(groups.items(), key=lambda kv: (num_key(kv[0][1]), num_key(kv[0][0]))):
        evs.sort(key=lambda e: (e.delivery_date, num_key(e.delivery_id)))
        spend = sum(e.spend_cents for e in evs)
        pooled = len(evs) > 1
        if all(e.outcome.status == "confirmed" for e in evs):
            ostatus, count = "confirmed", sum(e.outcome.count for e in evs)
        elif any(e.outcome.status == "pending" for e in evs):
            ostatus, count = "pending", None
        else:
            ostatus, count = "unavailable", None
        if all(e.secondary.status == "confirmed" for e in evs):
            sstatus = "confirmed"
            sn = sum(e.secondary.numerator for e in evs)
            sd = sum(e.secondary.denominator for e in evs)
        elif any(e.secondary.status == "pending" for e in evs):
            sstatus, sn, sd = "pending", None, None
        else:
            sstatus, sn, sd = "unavailable", None, None
        meets = meets_limit(sn, sd, op, sec_limit) if (sstatus == "confirmed" and sec_limit is not None) else None
        lim, hist = current_limit(ds.limits_by_pair.get((scope_id, ad_id), []), as_of)
        p = Pair(ad_id, scope_id, evs, spend, ostatus, count, sstatus, sn, sd, meets, pooled, lim, hist)
        p.block_price_cents = block_price(lim)
        # Signed contribution is pre-incentive. Use only the selected limit for
        # this ad and scope, never a later row or a historical dashboard value.
        if lim and scopes[scope_id]["eligible"]:
            amount = re.search(r"\bContribution is \$(\d+(?:\.\d{1,2})?) per qualifying order\b", lim["reason"] or "", re.I)
            if amount:
                terms.contributions[ad_id] = cents_of(amount[1])[0]
        scope = scopes[scope_id]
        ad = ds.ads.get(ad_id)
        if scope["eligible"] != 1:
            p.blockers.append("ineligible_scope")
        if scope["max_spend_usd"] is not None and cents_of(scope["max_spend_usd"])[0] == 0:
            p.blockers.append("scope_cap_zero")
        if ad is None or ad["ad_source"] != "campaign" or ad["campaign_id"] != req["campaign_id"].strip():
            p.blockers.append("not_client_campaign_ad")
        if lim is not None:
            if lim["max_spend_usd"] is not None and cents_of(lim["max_spend_usd"])[0] == 0:
                p.blockers.append("ad_limit_zero")
            if lim["remaining_capacity"] is not None and lim["remaining_capacity"] == 0:
                p.blockers.append("capacity_zero")
        if ostatus != "confirmed":
            p.blockers.append(f"outcome_{ostatus}")
        elif not count:
            p.blockers.append("zero_outcomes")
        elif terms.min_outcomes is not None and count < terms.min_outcomes:
            p.blockers.append("below_min_outcomes")
        if lim:
            slot = re.search(r"maximum (\d+(?:\.\d+)?)-second video slot", lim.get("reason") or "", re.I)
            if slot:
                windows = [served_window(ds, d.delivery_id, as_of) for d in evs]
                if any(w and w[1] - w[0] > Fraction(slot[1]) * 1000 for w in windows):
                    p.blockers.append("played_window_exceeds_slot")
        # Visual and creative clearances are not re-judged here: the evaluator has no vision model and no
        # hand-labelled media. They are reported as unverified by the creative-requirements check instead.
        p.authorization = _pending_authorization(req, ad, evs)
        if p.authorization:
            if not p.authorization["passes"]:
                p.blockers.append("secondary_worst_case")
        elif sstatus != "confirmed":
            p.blockers.append(f"secondary_{sstatus}")
        elif meets is False:
            p.blockers.append("secondary_fail")
        elif meets is None:
            p.blockers.append("secondary_unchecked")
        pairs[(ad_id, scope_id)] = p
    comparisons: dict[str, list[dict]] = {}
    for did in list(deliveries):
        for r in ds.ab_by_delivery.get(did, []):
            comparisons.setdefault(r["comparison_id"], ds.ab_by_comparison[r["comparison_id"]])
    named = sorted(set(re.findall(r"\b(?:ad|delivery|scope|ad-limit|outcome-report|secondary-report|video-segment|ab-test)_\d+\b",
                                  req["question"])), key=num_key)
    for did in [n for n in named if n.startswith("delivery_")]:
        for r in ds.ab_by_delivery.get(did, []):
            comparisons.setdefault(r["comparison_id"], ds.ab_by_comparison[r["comparison_id"]])
    linked: set[str] = {case_id, req["campaign_id"].strip()} | set(scopes) | set(deliveries) | set(late_deliveries) | set(named)
    linked_deliveries = set(deliveries) | set(late_deliveries) | {n for n in named if n in ds.deliveries}
    if not any(n.startswith(("ad_", "delivery_")) for n in named):
        linked_deliveries.update(_peer_by_description(ds, req, scopes))
    for cid, rows in comparisons.items():
        linked.add(cid)
        for r in rows:
            linked.add(r["arm_id"])
            linked_deliveries.add(r["delivery_id"])
    for did in linked_deliveries:
        linked.add(did)
        d = ds.deliveries.get(did)
        if d:
            linked.add(d["ad_id"])
            linked.add(d["scope_id"])
        linked.update(r["report_id"] for r in ds.outcomes_by_delivery.get(did, []))
        linked.update(r["report_id"] for r in ds.secondaries_by_delivery.get(did, []))
        linked.update(r["segment_report_id"] for r in ds.segments_by_delivery.get(did, []))
    for sid in scopes:
        for (s, a), rows in ds.limits_by_pair.items():
            if s == sid:
                linked.update(r["limit_id"] for r in rows)
    return Case(
        case_id=case_id, req=req, campaign_id=req["campaign_id"].strip(), as_of=as_of,
        deadline=(req.get("decision_deadline") or "").strip(), budget_cents=budget_cents,
        objective=req["objective"].strip(), success_event=event,
        outcome_value_cents=cents_of(ov)[0] if ov else None, incentive_cents=cents_of(inc)[0] if inc else None,
        sec_metric=metric, sec_op=op, sec_limit=sec_limit, question=req["question"], scopes=scopes,
        deliveries=deliveries, late_deliveries=late_deliveries, pairs=pairs, terms=terms,
        brief=ds.briefs.get(req["campaign_id"].strip()), comparisons=comparisons, linked_ids=linked, named_ids=named,
    )


def served_window(ds: Dataset, delivery_id: str, as_of: str) -> Optional[tuple[int, int]]:
    segs = [s for s in ds.segments_by_delivery.get(delivery_id, []) if s["reported_on"] <= as_of]
    if not segs:
        return None
    return min(s["segment_start_ms"] for s in segs), max(s["segment_end_ms"] for s in segs)


def case_texts(ds: Dataset, case: Case) -> list[tuple[str, str, str]]:
    """(source_id, field, text) for the omission scan: question, current limit
    reasons, measurement definitions on qualifying-event outcome reports
    visible at the cutoff, and A/B notes visible at the cutoff."""
    out: list[tuple[str, str, str]] = [(case.case_id, "question", case.question)]
    for p in case.pairs.values():
        if p.limit is not None and p.limit["reason"]:
            out.append((p.limit["limit_id"], "ad_limits.reason", p.limit["reason"]))
    seen = set()
    for did in case.deliveries:
        for r in ds.outcomes_by_delivery.get(did, []):
            if (r["event"] == case.success_event and r["reported_on"] <= case.as_of and r["measurement_definition"]
                    and r["report_id"] not in seen):
                seen.add(r["report_id"])
                out.append((r["report_id"], "outcome_reports.measurement_definition", r["measurement_definition"]))
    for cid in sorted(case.comparisons, key=num_key):
        for r in sorted(case.comparisons[cid], key=lambda x: (x["arm_id"], num_key(x["delivery_id"]))):
            if r["reported_on"] > case.as_of:
                continue
            sid = f"{cid}/{r['arm_id']}/{r['delivery_id']}"
            for fld in ("assignment_method", "changed_element", "held_fixed"):
                if r[fld]:
                    out.append((sid, f"ab_tests.{fld}", r[fld]))
    return out


def to_int_or_none(v: Any) -> Optional[int]:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    f = fraction_of(v)
    if f is not None and f.denominator == 1:
        return f.numerator
    return None
