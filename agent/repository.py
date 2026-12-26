"""Read-only access to the kickoff dataset with cutoff filtering.

All SQLite files are opened with ``mode=ro``. ``gather(request)`` selects the
records for one request before any prompting:

    request -> scopes (case_id) -> deliveries (scope_id) -> ads (ad_id)
            -> outcome / secondary / video reports (delivery_id)
            -> ad limits (scope_id, ad_id)
            -> A/B comparisons that include any selected delivery

Named delivery and ad IDs in the question are resolved separately; named
deliveries outside the case join are kept as context (never fundable).
Records published after ``as_of`` are excluded and listed with a reason.
"""
from __future__ import annotations

import csv
import hashlib
import re
import sqlite3
import threading
from pathlib import Path
from typing import Iterable, Optional

import config
from models import (
    ABTestRow,
    Ad,
    AdLimit,
    Brief,
    CaseEvidence,
    Delivery,
    Exclusion,
    OutcomeReport,
    Request,
    Scope,
    SecondaryReport,
    VideoSegment,
    parse_fraction,
    to_cents,
)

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

DELIVERY_RE = re.compile(r"\bdelivery_\d+\b")
AD_RE = re.compile(r"\bad_\d+\b")
CAMPAIGN_RE = re.compile(r"\bcampaign_\d+\b")


def _num_key(identifier: str) -> tuple:
    m = re.search(r"(\d+)$", identifier)
    return (identifier.rsplit("_", 1)[0], int(m.group(1)) if m else 0)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class Repository:
    """Thread-safe (one connection per thread) read-only dataset reader."""

    def __init__(self, dataset_dir: Path = config.DATASET_DIR) -> None:
        self.dataset_dir = Path(dataset_dir)
        self._local = threading.local()
        self._briefs: Optional[dict[str, Brief]] = None
        self._lock = threading.Lock()
        self._cache: dict[str, object] = {}

    # -- connections ----------------------------------------------------------
    def _con(self, name: str) -> sqlite3.Connection:
        cons = getattr(self._local, "cons", None)
        if cons is None:
            cons = self._local.cons = {}
        if name not in cons:
            path = (self.dataset_dir / DB_FILES[name]).resolve()
            uri = "file:" + path.as_posix() + "?mode=ro"
            con = sqlite3.connect(uri, uri=True, check_same_thread=True)
            con.row_factory = sqlite3.Row
            cons[name] = con
        return cons[name]

    def _rows(self, db: str, sql: str, args: Iterable = ()) -> list[sqlite3.Row]:
        return list(self._con(db).execute(sql, tuple(args)))

    # -- requests and briefs -------------------------------------------------
    def load_requests(self, which: str = "scored") -> list[Request]:
        path = config.SCORED_REQUESTS if which == "scored" else config.SAMPLE_REQUESTS
        if self.dataset_dir != config.DATASET_DIR:
            path = self.dataset_dir / path.name
        with open(path, encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        return [self.parse_request(r, path.name) for r in rows]

    @staticmethod
    def parse_request(r: dict, source_file: str = "") -> Request:
        def opt_cents(s: str) -> Optional[int]:
            s = (s or "").strip()
            return to_cents(s) if s else None

        return Request(
            case_id=r["case_id"].strip(),
            campaign_id=r["campaign_id"].strip(),
            question=r["question"],
            as_of=r["as_of"].strip(),
            decision_deadline=r["decision_deadline"].strip(),
            budget_cents=to_cents(r["budget_usd"]),
            budget_text=r["budget_usd"],
            objective=r["objective"].strip(),
            success_event=r["success_event"].strip(),
            outcome_value_cents=opt_cents(r.get("outcome_value_usd", "")),
            incentive_cost_cents=opt_cents(r.get("incentive_cost_usd", "")),
            secondary_metric=r["secondary_metric"].strip(),
            secondary_operator=r["secondary_operator"].strip(),
            secondary_limit_pct=parse_fraction(r["secondary_limit_pct"]),
            secondary_limit_text=r["secondary_limit_pct"],
            source_file=source_file,
            raw=dict(r),
        )

    def briefs(self) -> dict[str, Brief]:
        with self._lock:
            if self._briefs is None:
                out: dict[str, Brief] = {}
                for p in sorted((self.dataset_dir / "campaign_briefs").glob("*.md")):
                    text = p.read_text(encoding="utf-8")
                    ids = CAMPAIGN_RE.findall(text)
                    if not ids:
                        continue
                    title = text.splitlines()[0].lstrip("# ").strip() if text else p.stem
                    brand = title.split("·")[0].strip() if "·" in title else title
                    out[ids[0]] = Brief(campaign_id=ids[0], path=f"campaign_briefs/{p.name}", brand=brand, text=text)
                self._briefs = out
            return self._briefs

    def brief(self, campaign_id: str) -> Brief:
        b = self.briefs().get(campaign_id)
        if b is None:
            raise KeyError(f"no brief for {campaign_id}")
        return b

    # -- single-record lookups -------------------------------------------------
    @staticmethod
    def _scope(r: sqlite3.Row) -> Scope:
        elig = r["eligible"]
        return Scope(
            scope_id=r["scope_id"], case_id=r["case_id"], country=r["country"], region=r["region"],
            audience=r["audience"], platform=r["platform"], channel=r["channel"], device=r["device"],
            os=r["os"], language=r["language"], age_band=r["age_band"],
            eligible=None if elig is None else bool(elig),
            max_spend_cents=None if r["max_spend_usd"] is None else to_cents(r["max_spend_usd"]),
        )

    @staticmethod
    def _delivery(r: sqlite3.Row) -> Delivery:
        return Delivery(
            delivery_id=r["delivery_id"], scope_id=r["scope_id"], delivery_date=r["delivery_date"],
            impressions=r["impressions"], clicks=r["clicks"], interactions=r["interactions"],
            video_starts=r["video_starts"], spend_cents=to_cents(r["spend_usd"]), ad_id=r["ad_id"],
        )

    @staticmethod
    def _ad(r: sqlite3.Row) -> Ad:
        return Ad(ad_id=r["ad_id"], campaign_id=r["campaign_id"], ad_copy=r["ad_copy"], cta=r["cta"],
                  media_path=r["media_path"] or "", ad_source=r["ad_source"], brand=r["brand"])

    def scope(self, scope_id: str) -> Optional[Scope]:
        rows = self._rows("case_scopes", "select * from case_scopes where scope_id=?", (scope_id,))
        return self._scope(rows[0]) if rows else None

    def ad(self, ad_id: str) -> Optional[Ad]:
        rows = self._rows("ads", "select * from ads where ad_id=?", (ad_id,))
        return self._ad(rows[0]) if rows else None

    def delivery(self, delivery_id: str) -> Optional[Delivery]:
        rows = self._rows("delivery_report", "select * from delivery_report where delivery_id=?", (delivery_id,))
        return self._delivery(rows[0]) if rows else None

    def media_file(self, ad: Ad) -> Optional[Path]:
        if not ad.media_path:
            return None
        return self.dataset_dir / ad.media_path

    def input_hashes(self) -> dict[str, str]:
        files = sorted(DB_FILES.values()) + ["marketing_requests.csv", "sample_marketing_requests.csv", "output.csv"]
        out = {f: sha256_file(self.dataset_dir / f) for f in files}
        for p in sorted((self.dataset_dir / "campaign_briefs").glob("*.md")):
            out[f"campaign_briefs/{p.name}"] = sha256_file(p)
        return out

    # -- per-case evidence -------------------------------------------------------
    def _peer_flight(self, request: Request, scopes: list[Scope]) -> Optional[Delivery]:
        """Find a named peer offer only when the market, creative and dated flight are unambiguous."""
        q = request.question
        if not re.search(r"\bpeer\b", q, re.I) or not re.search(r"\bfree delivery\b", q, re.I):
            return None
        markets = {(s.country, s.region, s.audience, s.platform, s.channel) for s in scopes if s.eligible}
        matches = []
        for row in self._rows("ads", "select * from ads where ad_source='peer' and campaign_id=?",
                              (request.campaign_id,)):
            ad = self._ad(row)
            if not ad.brand or not re.search(rf"\b{re.escape(ad.brand)}\b", q, re.I):
                continue
            if not re.search(r"\bfree delivery\b", ad.ad_copy or "", re.I):
                continue
            if re.search(r"first[- ]order", q, re.I) and not re.search(r"first[- ]order", ad.ad_copy, re.I):
                continue
            for d in self._rows("delivery_report", "select * from delivery_report where ad_id=? and delivery_date<=?",
                                (ad.ad_id, request.as_of)):
                peer = self.scope(d["scope_id"])
                if peer and not peer.case_id and (peer.country, peer.region, peer.audience, peer.platform, peer.channel) in markets:
                    matches.append(self._delivery(d))
        return matches[0] if len(matches) == 1 else None

    def gather(self, request: Request) -> CaseEvidence:
        as_of = request.as_of
        exclusions: list[Exclusion] = []
        brief = self.brief(request.campaign_id)

        scopes = [self._scope(r) for r in self._rows("case_scopes", "select * from case_scopes where case_id=?", (request.case_id,))]
        scopes.sort(key=lambda s: _num_key(s.scope_id))
        for s in scopes:
            if not s.eligible:
                exclusions.append(Exclusion(s.scope_id, "ineligible_scope", f"{s.region or s.country} {s.platform} scope is not eligible for spend"))

        deliveries: list[Delivery] = []
        for s in scopes:
            for r in self._rows("delivery_report", "select * from delivery_report where scope_id=?", (s.scope_id,)):
                deliveries.append(self._delivery(r))

        named_deliveries = sorted(set(DELIVERY_RE.findall(request.question)), key=_num_key)
        named_ads = sorted(set(AD_RE.findall(request.question)), key=_num_key)
        known = {d.delivery_id for d in deliveries}
        extra_ids: list[str] = []
        for did in named_deliveries:
            if did in known:
                continue
            d = self.delivery(did)
            if d is None:
                exclusions.append(Exclusion(did, "unknown_reference", "named in the question but absent from delivery_report"))
                continue
            deliveries.append(d)
            known.add(did)
            extra_ids.append(did)

        # A/B comparisons touching any selected delivery: include all of their rows and deliveries.
        ab_rows_all: dict[str, list[ABTestRow]] = {}
        comp_ids: set[str] = set()
        for d in list(deliveries):
            for r in self._rows("ab_tests", "select comparison_id from ab_tests where delivery_id=?", (d.delivery_id,)):
                comp_ids.add(r["comparison_id"])
        for cid in sorted(comp_ids, key=_num_key):
            rows = self._rows("ab_tests", "select * from ab_tests where comparison_id=? order by arm_id, delivery_id", (cid,))
            kept = []
            for r in rows:
                row = ABTestRow(comparison_id=r["comparison_id"], arm_id=r["arm_id"], delivery_id=r["delivery_id"],
                                assignment_method=r["assignment_method"], changed_element=r["changed_element"],
                                held_fixed=r["held_fixed"], reported_on=r["reported_on"])
                if row.reported_on > as_of:
                    exclusions.append(Exclusion(f"{cid}/{row.arm_id}/{row.delivery_id}", "reported_after_cutoff", f"comparison row published {row.reported_on}"))
                    continue
                kept.append(row)
                if row.delivery_id not in known:
                    d = self.delivery(row.delivery_id)
                    if d is not None:
                        deliveries.append(d)
                        known.add(d.delivery_id)
                        extra_ids.append(d.delivery_id)
            if kept:
                ab_rows_all[cid] = kept

        # A peer is context only. Never expand its A/B links or funding scopes.
        if not named_deliveries and not named_ads:
            peer = self._peer_flight(request, scopes)
            if peer and peer.delivery_id not in known:
                deliveries.append(peer)
                extra_ids.append(peer.delivery_id)

        # Deliveries that had not run by the cutoff are not evidence.
        kept_deliveries = []
        for d in deliveries:
            if d.delivery_date > as_of:
                exclusions.append(Exclusion(d.delivery_id, "delivered_after_cutoff", f"delivery date {d.delivery_date}"))
                continue
            kept_deliveries.append(d)
        deliveries = kept_deliveries

        # Ads
        ads: dict[str, Ad] = {}
        for aid in sorted({d.ad_id for d in deliveries} | set(named_ads), key=_num_key):
            a = self.ad(aid)
            if a is None:
                exclusions.append(Exclusion(aid, "unknown_reference", "ad not in catalog"))
                continue
            ads[aid] = a
            if a.ad_source != "campaign":
                exclusions.append(Exclusion(aid, "peer_ad", f"{a.brand} peer creative; context only, never funded"))
            elif a.campaign_id != request.campaign_id:
                exclusions.append(Exclusion(aid, "other_campaign", f"belongs to {a.campaign_id}"))

        scope_ids = {s.scope_id for s in scopes}
        for did in extra_ids:
            d = next((x for x in deliveries if x.delivery_id == did), None)
            if d and d.scope_id not in scope_ids:
                exclusions.append(Exclusion(did, "outside_case_scopes", f"named/linked delivery in {d.scope_id}; context only"))

        # Reports by delivery, filtered at the cutoff
        outcomes: dict[str, list[OutcomeReport]] = {}
        secondaries: dict[str, list[SecondaryReport]] = {}
        segments: dict[str, list[VideoSegment]] = {}
        for d in deliveries:
            outs = []
            for r in self._rows("outcome_reports", "select * from outcome_reports where delivery_id=? order by reported_on, report_id", (d.delivery_id,)):
                rep = OutcomeReport(report_id=r["report_id"], delivery_id=r["delivery_id"], event=r["event"], stage=r["stage"],
                                    count=r["count"], reported_on=r["reported_on"], settles_on=r["settles_on"],
                                    measurement_definition=r["measurement_definition"])
                if rep.reported_on > as_of:
                    exclusions.append(Exclusion(rep.report_id, "reported_after_cutoff", f"published {rep.reported_on}"))
                    continue
                outs.append(rep)
            outcomes[d.delivery_id] = outs
            secs = []
            for r in self._rows("secondary_reports", "select * from secondary_reports where delivery_id=? order by reported_on, report_id", (d.delivery_id,)):
                rep = SecondaryReport(report_id=r["report_id"], delivery_id=r["delivery_id"], metric=r["metric"],
                                      numerator=r["numerator"], denominator=r["denominator"], window_days=r["window_days"],
                                      reported_on=r["reported_on"], settles_on=r["settles_on"])
                if rep.reported_on > as_of:
                    exclusions.append(Exclusion(rep.report_id, "reported_after_cutoff", f"published {rep.reported_on}"))
                    continue
                secs.append(rep)
            secondaries[d.delivery_id] = secs
            segs = []
            for r in self._rows("video_segment_metrics", "select * from video_segment_metrics where delivery_id=? order by segment_start_ms", (d.delivery_id,)):
                seg = VideoSegment(segment_report_id=r["segment_report_id"], delivery_id=r["delivery_id"],
                                   segment_start_ms=r["segment_start_ms"], segment_end_ms=r["segment_end_ms"],
                                   playbacks_at_start=r["playbacks_at_start"], playbacks_at_end=r["playbacks_at_end"],
                                   cta_clicks=r["cta_clicks"], reported_on=r["reported_on"])
                if seg.reported_on > as_of:
                    exclusions.append(Exclusion(seg.segment_report_id, "reported_after_cutoff", f"published {seg.reported_on}"))
                    continue
                segs.append(seg)
            if segs:
                segments[d.delivery_id] = segs

        # Ad limits: both dates must be on or before the cutoff. Newest effective, then newest published, first.
        limits: dict[tuple[str, str], list[AdLimit]] = {}
        for s in scopes:
            for r in self._rows("ad_limits", "select * from ad_limits where scope_id=?", (s.scope_id,)):
                lim = AdLimit(limit_id=r["limit_id"], scope_id=r["scope_id"], ad_id=r["ad_id"],
                              max_spend_cents=None if r["max_spend_usd"] is None else to_cents(r["max_spend_usd"]),
                              remaining_capacity=r["remaining_capacity"], effective_on=r["effective_on"],
                              reported_on=r["reported_on"], reason=r["reason"])
                if lim.reported_on > as_of:
                    exclusions.append(Exclusion(lim.limit_id, "reported_after_cutoff", f"published {lim.reported_on}"))
                    continue
                if lim.effective_on > as_of:
                    exclusions.append(Exclusion(lim.limit_id, "effective_after_cutoff", f"effective {lim.effective_on}"))
                    continue
                limits.setdefault((lim.scope_id, lim.ad_id), []).append(lim)
        for key, rows in limits.items():
            rows.sort(key=lambda l: (l.effective_on, l.reported_on, _num_key(l.limit_id)), reverse=True)
            for older in rows[1:]:
                exclusions.append(Exclusion(older.limit_id, "superseded", f"replaced by {rows[0].limit_id} effective {rows[0].effective_on}"))

        deliveries.sort(key=lambda d: (_num_key(d.scope_id), d.delivery_date, _num_key(d.delivery_id)))
        return CaseEvidence(
            request=request, brief=brief, scopes=scopes, deliveries=deliveries, ads=ads,
            outcomes=outcomes, secondaries=secondaries, limits=limits, ab_rows=ab_rows_all, segments=segments,
            named_delivery_ids=named_deliveries, named_ad_ids=named_ads, extra_delivery_ids=extra_ids,
            exclusions=exclusions,
        )

    # -- sizing helpers ------------------------------------------------------------
    def decision_texts(self, ev: CaseEvidence) -> tuple[list[tuple[str, str, str]], list[dict]]:
        """Texts that can change today's decision, plus the skipped ones with a checkable reason.

        Structured metadata decides relevance before any text is read:
        * an ad-limit reason counts only on the current row for its (scope, ad); older rows are
          superseded by the effective/published ordering and stay as historical context;
        * a measurement definition counts only on outcome-stage reports of the requested event;
          funnel and other-event definitions cannot select the qualifying count.
        """
        current = {rows[0].limit_id for rows in ev.limits.values() if rows}
        reports = {r.report_id: r for reps in ev.outcomes.values() for r in reps}
        keep: list[tuple[str, str, str]] = []
        skipped: list[dict] = []
        for sid, field, text in self.case_texts(ev):
            if field == "ad_limits.reason" and sid not in current:
                skipped.append({"source_id": sid, "field": field, "reason": "superseded_limit_row",
                                "detail": "not the current limit row for its scope and ad at the cutoff"})
                continue
            if field == "outcome_reports.measurement_definition":
                rep = reports.get(sid)
                if rep is not None and (rep.stage != "outcome" or rep.event != ev.request.success_event):
                    skipped.append({"source_id": sid, "field": field, "reason": "not_requested_outcome",
                                    "detail": f"{rep.stage} report for event {rep.event}; cannot be the qualifying count"})
                    continue
            keep.append((sid, field, text))
        return keep, skipped

    def case_texts(self, ev: CaseEvidence) -> list[tuple[str, str, str]]:
        """(source_id, field, text) for every dated text available to this request."""
        out: list[tuple[str, str, str]] = [(ev.request.case_id, "question", ev.request.question)]
        for (sid, aid), rows in sorted(ev.limits.items()):
            for lim in rows:
                out.append((lim.limit_id, "ad_limits.reason", lim.reason))
        for did, reps in ev.outcomes.items():
            for rep in reps:
                if rep.measurement_definition:
                    out.append((rep.report_id, "outcome_reports.measurement_definition", rep.measurement_definition))
        for cid, rows in ev.ab_rows.items():
            for row in rows:
                sid = f"{cid}/{row.arm_id}/{row.delivery_id}"
                out.append((sid, "ab_tests.assignment_method", row.assignment_method))
                out.append((sid, "ab_tests.changed_element", row.changed_element))
                out.append((sid, "ab_tests.held_fixed", row.held_fixed))
        return out
