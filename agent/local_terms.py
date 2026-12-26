"""Local (no-model) extraction for templated texts whose coverage can be proven.

A text is handled locally only when *every* sentence matches a known
template. The composed answer uses the same schema as the model and is then
validated by ``rules.validate_extraction`` exactly like a model answer: every
quote must be an exact span, every value literal must sit inside its quote,
every flag needs a quoted trigger word, and every amount, percentage, date and
ID must be covered. Anything that does not match, or fails validation, is
routed to the model (or left unresolved offline). Local results are never
cached under a provider's key and are labelled ``route: local``.

Free-form or judgment-bearing clauses (creative clearances, test slots,
pooling exceptions such as refills or overlapping panels, question text) are
deliberately not handled here.
"""
from __future__ import annotations

import re
from typing import Callable, Optional

LOCAL_VERSION = "local-1"

Term = dict
Builder = Callable[[re.Match, str], list[Term]]


# ---------------------------------------------------------------------------
# Quote-aware sentence splitting
# ---------------------------------------------------------------------------

_OPEN, _CLOSE = "\u201c", "\u201d"


def split_sentences(text: str) -> list[str]:
    """Split on '.', '?' or '!' followed by whitespace, never inside curly double quotes."""
    out: list[str] = []
    depth = 0
    start = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == _OPEN:
            depth += 1
        elif ch == _CLOSE:
            depth = max(0, depth - 1)
        elif ch in ".?!" and depth == 0:
            j = i + 1
            while j < n and text[j] in "\"')\u2019":
                j += 1
            if j >= n or text[j].isspace():
                seg = text[start:j].strip()
                if seg:
                    out.append(seg)
                while j < n and text[j].isspace():
                    j += 1
                start = j
                i = j
                continue
        i += 1
    tail = text[start:].strip()
    if tail:
        out.append(tail)
    return out


def _t(kind: str, quotes: list[str], *, flags: tuple[str, ...] = (), subjects: tuple[str, ...] = (),
       values: tuple[tuple[str, str], ...] = (), label: Optional[str] = None) -> Term:
    return {"kind": kind, "label": label, "subjects": list(subjects), "quotes": list(quotes),
            "values": [{"name": n, "text": v} for n, v in values], "flags": list(flags), "condition": None, "legs": []}


def _simple(kind: str, flags: tuple[str, ...] = ()) -> Builder:
    return lambda m, s: [_t(kind, [s], flags=flags)]


Q = r"\u201c[^\u201d]*\u201d"          # a curly-quoted span
DATE = r"\d{4}-\d{2}-\d{2}"
MONEY = r"\$\d[\d,]*(?:\.\d{1,2})?"


# ---------------------------------------------------------------------------
# Templates per field: (regex for the whole sentence, builder)
# ---------------------------------------------------------------------------

ASSIGNMENT = [
    (r"Account experiment export\.", _simple("other")),
    (r"Owner-signed pilot audit\.", _simple("other")),
    (r"Eligibility was established before randomization\.", _simple("assignment_rule", ("randomized",))),
    (r"Subjects were assigned to mutually exclusive arms; the settlement counted each eligible event once\.",
     _simple("assignment_rule", ("deduplicated_roster", "pooling_allowed"))),
    (r"The delivered payload follows delivery_\d+ and its ad ID\.", _simple("other")),
    (rf"Arm A drew its control group at random from {Q}\.", _simple("assignment_rule", ("randomized", "control"))),
    (rf"Arm B received a randomized share of {Q}\.", _simple("assignment_rule", ("randomized", "treatment"))),
    (rf"[A-Z][^.]{{0,40}} ran this ad in [^.]{{1,60}} on {DATE}\.", _simple("other")),
    (r"(?:First|Second|Main) (?:treatment|control) delivery\.", _simple("other")),
    (r"The assigned treatment has multiple deliveries\.", _simple("other")),
    (r"The assignment roster passed deduplication and no replacements joined it\.",
     _simple("assignment_rule", ("deduplicated_roster", "pooling_allowed"))),
    (r"The independent post-flight roster reconciliation found one eligible assignment per subject across both arms\.",
     _simple("assignment_rule", ("deduplicated_roster", "pooling_allowed"))),
    (r"The second treatment batch was preassigned on the same roster, with disjoint subjects\.",
     _simple("assignment_rule", ("deduplicated_roster", "pooling_allowed"))),
    (r"The event export used distinct eligible keys across the entire experiment\.",
     _simple("assignment_rule", ("deduplicated_roster", "pooling_allowed"))),
]

CHANGED = [
    (r"This is the .{1,40} (?:control|treatment) in [^.]{1,60}\.", _simple("other")),
    (rf"The caption opens with {Q} (?:The button reads {Q}|The ad has no CTA label)\.", _simple("other")),
    (rf"The caption opens with {Q}\.?", _simple("other")),
    (rf"The button reads {Q}\.", _simple("other")),
    (r"Arm B contains the change\.", _simple("other")),
    (r"Added an opening line to the existing ad copy\.",
     lambda m, s: [_t("arm_change", [s], subjects=("opening line",))]),
    (rf"The CTA changed from (?:{Q}|no label) to {Q}\.", lambda m, s: [_t("arm_change", [s], subjects=("CTA",))]),
    (rf"The caption adds {Q} before the original first sentence\.", lambda m, s: [_t("arm_change", [s], subjects=("caption",))]),
    (r"Primary ad copy language from [A-Z][a-z]+ to [A-Z][a-z]+\.",
     lambda m, s: [_t("arm_change", [s], subjects=("ad copy language",))]),
    (r"The attachment changed from video to text only\.", lambda m, s: [_t("arm_change", [s], subjects=("attachment",))]),
]


def _shared_list(m: re.Match, s: str) -> list[Term]:
    items = []
    for part in re.split(r",\s*", m.group(1)):
        part = re.sub(r"^and\s+", "", part.strip())
        if part:
            items.append(part)
    return [_t("arm_change", [s], flags=("held_fixed",), subjects=tuple(items))]


HELD = [
    (r"Both arms shared ([^.]+)\.", _shared_list),
    (rf"The .{{1,40}} (?:control|treatment) ran on [^.]{{1,60}} in [^.]{{1,60}} on {DATE}\.", _simple("other")),
    (r"Same eligible randomized audience, placement, delivery dates and qualifying cohort\.",
     lambda m, s: [_t("arm_change", [s], flags=("held_fixed",),
                      subjects=("eligible randomized audience", "placement", "delivery dates", "qualifying cohort"))]),
    (r"Offer and destination held fixed\.", lambda m, s: [_t("arm_change", [s], flags=("held_fixed",), subjects=("Offer", "destination"))]),
]

# Measurement definitions. Generic descriptive sentences are accepted only when
# they contain none of these words (anything that could make a report
# non-qualifying, pending, partial or a funnel count goes to the model).
_RISK = re.compile(r"\b(dashboard|operational|placeholder|planning|deck|provisional|pending|preview|session|clicks?|"
                   r"denominator|numerator|partial|incomplete|rolling|refresh|peer|not|never|no|except|exclud\w*|draft|"
                   r"estimat\w*|model\w*|projected|open|review|cancel\w*|refund\w*|repeat\w*|duplicate\w*|starts?|"
                   r"installs?|installations?|attempts?|views?|opens?|tracked|export|label\w*|later|until|awaiting|"
                   r"migrat\w*|engag\w*|interactions?|submissions?|booking|booked)\b", re.I)

MEASUREMENT = [
    (r"Signed review replacing the cumulative snapshot\.", _simple("measurement_rule", ("final", "qualifying", "replaces_previous"))),
    (r"Exclusions include [^.]+\.", _simple("measurement_rule")),
    (r"Signed seven-day reconciliation\.", _simple("measurement_rule", ("final", "qualifying"))),
    (r"One eligible kit request per household\.", _simple("measurement_rule", ("qualifying", "deduplicated"))),
    (r"Complete [A-Z][A-Za-z ]{1,40} cohort\.", _simple("measurement_rule")),
    (r"Qualification review still open for this cohort\.", _simple("measurement_rule", ("pending_review",))),
    (r"Final unique qualifying outcomes after reconciliation\.", _simple("measurement_rule", ("final", "qualifying", "deduplicated"))),
    (r"Final attributed outcome for the randomized placement pilot\.", _simple("measurement_rule", ("final", "qualifying"))),
    (r"Deduplicated within the assignment roster and counted under the campaign\u2019s qualifying outcome rule\.",
     _simple("measurement_rule", ("qualifying", "deduplicated"))),
    (r"Operational dashboard export\.", _simple("measurement_rule", ("operational", "dashboard", "non_qualifying"))),
    (r"Rolling (\d+)-day request submissions at refresh time\.",
     lambda m, s: [_t("measurement_rule", [s], flags=("non_qualifying",), values=(("window_days", f"{m.group(1)}-day"),))]),
    (r"Includes repeated household submissions and pending model checks\.", _simple("measurement_rule", ("non_qualifying",))),
    (r"Dashboard placeholder\.", _simple("measurement_rule", ("dashboard", "non_qualifying"))),
    (r"Signed return reconciliation\.", _simple("measurement_rule", ("final", "qualifying"))),
    (r"[A-Z][a-z]+ of the \d+ originally credited orders were returned and removed from the retained-order total\.",
     _simple("measurement_rule")),
    (r"Migration reconciliation pending\.", _simple("measurement_rule", ("pending_review",))),
]


def _generic_definition(s: str) -> Optional[list[Term]]:
    if _RISK.search(s) or re.search(r"\$|%|\d{4}-\d{2}-\d{2}|\b(?:ad|delivery|scope)_\d+", s):
        return None
    if not re.fullmatch(r"[A-Z][A-Za-z0-9 ,\-\u2019']{8,220}\.", s):
        return None
    return [_t("measurement_rule", [s], flags=("qualifying",))]


LIMIT_STATUS = [
    (r"Current signed spend clearance for this placement\.", ("signed",)),
    (r"Placement approval for this variant and segment\.", ()),
    (r"Current approved ceiling for this delivery line\.", ()),
    (r"Approved local backup capacity\.", ("backup", "local_only")),
    (r"Earlier provisional allocation limit\.", ("provisional", "superseded")),
    (r"Next allocation window after the current booking closes\.", ("next_window",)),
    (r"Provisional clearance before the placement review\.", ("provisional",)),
    (r"Revised placement clearance after the next inventory check\.", ("next_window",)),
    (r"Signed placement clearance for the current rollout\.", ("signed",)),
    (r"Signed [A-Z][A-Za-z ]{1,30} rollout clearance for the [a-z\- ]{1,40} ad\.", ("signed",)),
    (r"Provisional allocation before review of [^.$%]{1,90}\.", ("provisional",)),
    (r"Updated operations approval for [^.$%]{1,90}\.", ()),
    (r"Availability is local and cannot be transferred\.", ("local_only",)),
    (r"Next release for [^.$%]{1,90}\.", ("next_window",)),
    (r"Earlier provisional booking quote\.", ("provisional", "superseded")),
    (r"The signed quote supersedes it\.", ("signed", "superseded")),
    (r"The dealer on this route has no remaining eligible appointments\.", ()),
]

_BLOCK_HEAD = re.compile(rf"Signed indivisible booking for the next flight: ({MONEY}) total, one market and ad\.")
_BLOCK_TAIL = [re.compile(r"This is the full block price, not a per-arm test fee\."),
               re.compile(r"Capacity is already included in the quote\."),
               re.compile(r"No partial placement\.")]
_FIN_HEAD = re.compile(rf"Signed account finance terms for this full ({MONEY}) booking\.")
_FIN_CONTRIB = re.compile(rf"Contribution is ({MONEY}) per qualifying order, after merchandise and fulfillment costs and "
                          r"before the per-order incentive\.")
_FIN_ONLY = re.compile(r"Use these terms for this reservation only\.")
_NEXT_FIN = re.compile(rf"Next-cycle finance revision: contribution ({MONEY}) before incentive\.")
_NOT_APPROVED = re.compile(r"Not approved for the current booking\.")
_SPEND_CAP = [re.compile(rf"The available stock supports only ({MONEY}) of additional spend for this version in the scope\."),
              re.compile(rf"[A-Z][A-Za-z ]{{1,30}} operations cleared up to ({MONEY}) of additional spend for this placement and variant\."),
              re.compile(rf"The dealer can support ({MONEY}) of additional spend in this window\.")]


def _limit_terms(sents: list[str]) -> tuple[Optional[list[Term]], str]:
    terms: list[Term] = []
    used = [False] * len(sents)
    for i, s in enumerate(sents):
        m = _BLOCK_HEAD.fullmatch(s)
        if m:
            quotes = [s]
            used[i] = True
            for j in range(i + 1, len(sents)):
                if any(p.fullmatch(sents[j]) for p in _BLOCK_TAIL):
                    quotes.append(sents[j])
                    used[j] = True
            flags = ("indivisible", "no_partial") if any("No partial" in q for q in quotes) else ("indivisible",)
            terms.append(_t("fixed_option", quotes, flags=flags, values=(("spend_usd", m.group(1)),), label="Signed indivisible booking"))
            terms.append(_t("limit_status", [s], flags=("signed",)))
            continue
        m = _FIN_HEAD.fullmatch(s)
        if m:
            used[i] = True
            terms.append(_t("fixed_option", [s], flags=("indivisible",), values=(("spend_usd", m.group(1)),),
                            label=f"full {m.group(1)} booking"))
            terms.append(_t("limit_status", [s], flags=("signed",)))
            continue
        m = _FIN_CONTRIB.fullmatch(s)
        if m:
            used[i] = True
            quotes = [s]
            flags = ["before_incentive"]
            if i + 1 < len(sents) and _FIN_ONLY.fullmatch(sents[i + 1]):
                quotes.append(sents[i + 1])
                used[i + 1] = True
                flags.append("this_booking_only")
            terms.append(_t("contribution", quotes, flags=tuple(flags), values=(("amount_usd", m.group(1)),)))
            continue
        m = _NEXT_FIN.fullmatch(s)
        if m:
            used[i] = True
            quotes = [s]
            flags = ["before_incentive"]
            if i + 1 < len(sents) and _NOT_APPROVED.fullmatch(sents[i + 1]):
                quotes.append(sents[i + 1])
                used[i + 1] = True
                flags.append("not_approved")
            terms.append(_t("contribution", quotes, flags=tuple(flags), values=(("amount_usd", m.group(1)),)))
            terms.append(_t("limit_status", quotes, flags=tuple(["next_window"] + (["not_approved"] if len(quotes) > 1 else []))))
            continue
        for p in _SPEND_CAP:
            m = p.fullmatch(s)
            if m:
                used[i] = True
                terms.append(_t("spend_cap", [s], values=(("amount_usd", m.group(1)),)))
                break
        if used[i]:
            continue
        for pat, flags in LIMIT_STATUS:
            if re.fullmatch(pat, s):
                used[i] = True
                terms.append(_t("limit_status", [s], flags=flags))
                break
    missing = [s for s, u in zip(sents, used) if not u]
    if missing:
        return None, f"no local template for: {missing[0][:120]}"
    return terms, "all sentences matched local limit templates"


def _templated(sents: list[str], table: list[tuple[str, Builder]], generic: Optional[Callable[[str], Optional[list[Term]]]] = None
               ) -> tuple[Optional[list[Term]], str]:
    terms: list[Term] = []
    for s in sents:
        for pat, build in table:
            m = re.fullmatch(pat, s)
            if m:
                terms.extend(build(m, s))
                break
        else:
            g = generic(s) if generic else None
            if g is None:
                return None, f"no local template for: {s[:120]}"
            terms.extend(g)
    return terms, "all sentences matched local templates"


FIELD_TABLES = {
    "ab_tests.assignment_method": ASSIGNMENT,
    "ab_tests.changed_element": CHANGED,
    "ab_tests.held_fixed": HELD,
    "outcome_reports.measurement_definition": MEASUREMENT,
}


def extract_local(text: str, field: str) -> tuple[Optional[dict], str]:
    """(raw answer in the model schema, reason). The answer is None when coverage cannot be proven locally."""
    if not text or not text.strip():
        return {"terms": [], "questions": [], "ignored": []}, "empty text"
    if field == "question":
        return None, "question text always needs interpretation (required answers, alternatives)"
    sents = split_sentences(text)
    if field == "ad_limits.reason":
        terms, why = _limit_terms(sents)
    elif field in FIELD_TABLES:
        terms, why = _templated(sents, FIELD_TABLES[field], _generic_definition if field.endswith("measurement_definition") else None)
    else:
        return None, f"no local templates for field {field}"
    if terms is None:
        return None, why
    return {"terms": terms, "questions": [], "ignored": []}, why
