"""Pure-Python checks that turn model-proposed terms into validated rules.

Nothing in this module calls a model. It implements CONTRACTS.md "Evidence &
terms":

* ``locate`` / ``occurrences`` find exact quote spans in the original text
  (a narrow fallback tolerates typographic quotes, dashes and whitespace runs;
  the recorded quote is always the exact source slice).
* ``parse_value`` reads a literal by the value name's suffix. The model only
  supplies the literal text; Python produces every number and date.
* ``literal_spans`` lists money, percent, dates, IDs, integers, number words
  and decision clauses with offsets (used by the omission check and traces).
* ``validate_extraction`` / ``validate_terms`` apply validation rules 1-5.
* ``bind`` attaches source IDs, default subjects and context-year dates.
* ``active`` selects applicable versions and the current ad-limit row.

Validated terms are JSON-safe dicts so they can be cached context-free.
"""
from __future__ import annotations

import dataclasses
import datetime as _dt
import re
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Any, Iterable, Optional

import models
from models import CaseEvidence, Quote, Rule, RuleLeg, Value

VALIDATOR_VERSION = "rules-3-adpilot"

TOPICS = ("allocation", "comparison", "test_design", "creative", "metric", "bound", "timing", "other")

# Literal kinds that must be accounted for (validation rule 5).
OMISSION_KINDS = ("money", "percent", "date", "id")

# Kinds whose dated versions supersede each other (newest with dates <= as_of wins).
VERSIONED_KINDS = ("shared_cap", "spend_cap", "contribution")

# ---------------------------------------------------------------------------
# Literal patterns
# ---------------------------------------------------------------------------

NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
}
_NUMBER_WORD_ALT = "|".join(sorted(NUMBER_WORDS, key=len, reverse=True))

_NUM = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
MONEY_RE = re.compile(
    rf"(?<![\w$.,])(?:USD\s?\$?\s?{_NUM}|\$\s?{_NUM}(?:\s?USD\b)?|{_NUM}\s?(?:USD|dollars)\b)"
)
PERCENT_RE = re.compile(r"(?<![\w.,])\d+(?:\.\d+)?\s?(?:%|percent\b|per cent\b)", re.I)
ISO_DATE_RE = re.compile(r"(?<![\w-])(\d{4})-(\d{2})-(\d{2})(?![\w-])")
_MONTH_NAME = (r"(?:January|February|March|April|May|June|July|August|September|October|November|December|"
               r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)")
MONTH_DATE_RE = re.compile(
    rf"\b(?P<m1>{_MONTH_NAME})\.?\s+(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(?P<y1>\d{{4}})\b)?"
    rf"|\b(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<m2>{_MONTH_NAME})\b\.?(?:,?\s+(?P<y2>\d{{4}})\b)?"
)
ID_RE = re.compile(
    r"\b(?:ad-limit|ab-test|outcome-report|secondary-report|video-segment|delivery|campaign|scope|case|arm|ad)_\d+\b"
)
INT_RE = re.compile(r"(?<![\w.,])\d+(?:,\d{3})*(?:\.\d+)?(?!\w)")
NUMBER_WORD_RE = re.compile(rf"\b(?:{_NUMBER_WORD_ALT})\b", re.I)

MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10,
    "nov": 11, "dec": 12,
}

# Decision clauses reported by literal_spans (they do not trigger repairs).
CLAUSE_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("each ... at most once", re.compile(r"\beach\b[^.;]{0,80}?\bat most once\b", re.I)),
    ("only if", re.compile(r"\bonly if\b", re.I)),
    ("both", re.compile(r"\bboth\b", re.I)),
    ("at most", re.compile(r"\bat most\b", re.I)),
    ("at least", re.compile(r"\bat least\b", re.I)),
    ("unless", re.compile(r"\bunless\b", re.I)),
    ("cannot be prorated", re.compile(r"\bcannot be prorated\b", re.I)),
    ("no partial", re.compile(r"\bno partial\b", re.I)),
    ("not approved", re.compile(r"\bnot approved\b", re.I)),
    ("supersede", re.compile(r"\bsupersed\w*", re.I)),
    ("mutually exclusive", re.compile(r"\bmutually exclusive\b", re.I)),
    ("zero", re.compile(r"\bzero\b", re.I)),
    ("except", re.compile(r"\bexcept\b", re.I)),
    ("excluded", re.compile(r"\bexclu(?:ded|des|de|sions?)\b", re.I)),
    ("replaces", re.compile(r"\breplac(?:es|ing|ed|e)\b", re.I)),
    ("cannot", re.compile(r"\bcannot\b", re.I)),
    ("do not", re.compile(r"\b(?:do|does) not\b", re.I)),
]

# ---------------------------------------------------------------------------
# Flag trigger table (validation rule 4). A flag survives only when one of
# its patterns occurs in one of the term's validated quotes.
# ---------------------------------------------------------------------------

_T = {
    # booking / options
    "at_most_once": [r"at most once", r"only once", r"no more than once", r"once each", r"\bonce\b"],
    "at_most_one": [r"at most one\b", r"only one\b", r"no more than one\b", r"\bone of\b", r"\buse one\b",
                    r"\ba single\b", r"\beither\b", r"\bone complete\b", r"\bone more\b"],
    "mutually_exclusive": [r"mutually exclusive", r"\beither\b", r"alternatives?", r"only one\b", r"at most one\b",
                           r"cannot be combined", r"not both"],
    "overlaps": [r"overlap", r"both standalone", r"conflict", r"same inventory", r"\bshares?\b"],
    "no_partial": [r"no partial", r"cannot be prorated", r"not be prorated", r"indivisible", r"complete block",
                   r"full block", r"whole block", r"\bfixed\b", r"\bcomplete\b"],
    "indivisible": [r"indivisible", r"cannot be prorated", r"not be prorated", r"no partial", r"full block",
                    r"complete block", r"\bfixed\b", r"full-budget", r"\bfull \$", r"\bfull budget"],
    "full_budget_alternatives": [r"full-budget alternatives?", r"full budget", r"alternatives?"],
    "leave_unallocated_if_nonpositive": [r"unallocated", r"positive net value", r"\bhold\b", r"leave the budget"],
    "combined_secondary": [r"combined", r"together", r"pooled", r"\btotal\b"],
    "price_times_outcomes_per_dollar": [r"outcomes per", r"per historical", r"divide its quoted budget", r"multipl"],
    # contributions
    "before_incentive": [r"before (?:the )?(?:per-order )?incentives?", r"before incentives?"],
    "after_incentive": [r"after (?:the )?(?:per-order )?incentives?", r"net of (?:the )?incentives?",
                        r"subtract the per-order incentive", r"offer credits"],
    "net_of_returns": [r"\breturns?\b", r"net of", r"already reflect"],
    "this_booking_only": [r"this (?:reservation|booking|block|flight) only", r"only for this", r"this full",
                          r"for this (?:reservation|booking)"],
    # limit status
    "signed": [r"\bsigned\b", r"sign-off", r"signed off"],
    "provisional": [r"provisional", r"preliminary", r"\bdraft\b", r"\bpending\b", r"not yet", r"not been"],
    "superseded": [r"supersed", r"replac", r"\bearlier\b", r"\bprevious\b", r"no longer", r"outdated"],
    "next_window": [r"\bnext\b", r"after the current", r"\blater\b", r"\bfuture\b", r"upcoming", r"too late"],
    "not_approved": [r"not approved", r"unapproved", r"not cleared", r"not signed", r"awaiting approval",
                     r"pending approval", r"too late to use", r"cannot (?:be )?use", r"not in this booking",
                     r"outside (?:its|the|this) clearance", r"\bnot\b.{0,20}\bapproved\b"],
    "backup": [r"back-?up", r"fallback"],
    "local_only": [r"\blocal\b", r"cannot be transferred", r"non-transferable"],
    # measurement
    "qualifying": [r"qualif", r"\bsigned\b", r"\bfinal\b", r"\beligible\b", r"reconcil", r"verified", r"confirmed",
                   r"counted", r"\bunique\b", r"\bone\b[^.]{0,60}\bper\b", r"dedup", r"\boutcome\b",
                   r"\bpaid\b", r"fulfilled", r"\bfirst\b"],
    "non_qualifying": [r"dashboard", r"operational", r"placeholder", r"repeat", r"\bpending\b", r"provisional",
                       r"planning", r"\bpeer\b", r"session", r"denominator", r"numerator", r"clicks?\b",
                       r"not count", r"does not", r"exclud", r"tracked starts", r"incomplete", r"partial",
                       r"preview", r"more than once", r"rolling", r"refresh", r"still open", r"modell?ed",
                       r"attempts?\b", r"installations?\b"],
    "pending_review": [r"\bpending\b", r"still open", r"\breview\b", r"not yet", r"awaiting", r"provisional"],
    "final": [r"\bfinal\b", r"\bsigned\b", r"reconcil", r"settled", r"\bcomplete\b"],
    "replaces_previous": [r"replac", r"supersed", r"revision", r"revised", r"\blatest\b"],
    "dashboard": [r"dashboard"],
    "operational": [r"operational"],
    "planning_attribution": [r"planning", r"attribution model", r"modell?ed", r"projected", r"\bdeck\b"],
    "partial_window": [r"partial", r"incomplete", r"only the first", r"first \w+ hours", r"not complete"],
    "peer_outcome": [r"\bpeer\b"],
    "funnel_count": [r"session", r"clicks?\b", r"\bstarts?\b", r"attempts?\b", r"denominator", r"numerator",
                     r"funnel", r"install", r"\bopens?\b", r"\bviews?\b", r"next step"],
    "deduplicated": [r"dedup", r"de-dup", r"\bunique\b", r"\bonce\b", r"\bone\b[^.]{0,60}\bper\b", r"distinct",
                     r"duplicate"],
    # question-level outcome selection instructions
    "latest_signed_replaces": [r"latest signed", r"replaces earlier", r"\breplac", r"supersed"],
    "exclude_operational_dashboard": [r"dashboard", r"operational"],
    "use_latest_even_if_pending": [r"even if (?:it is |still )?pending", r"\blatest\b", r"even though"],
    "defer_if_pending": [r"\bpending\b", r"\bwait\b", r"\buntil\b", r"settle", r"\bdefer"],
    # tests
    "minimum": [r"at least", r"minimum", r"\brequires?\b", r"\bfloor\b", r"\bmust book\b", r"\bneeds?\b"],
    "start_is_day_zero": [r"day zero", r"day 0\b"],
    "settled_zero_required": [r"zero", r"\bsettled\b"],
    "worst_case_required": [r"worst", r"upper bound", r"\bbounds?\b"],
    # secondary requirements
    "floor": [r"at least", r"\bfloor\b", r"minimum", r"no less than", r"≥", r">="],
    "ceiling": [r"at most", r"ceiling", r"maximum", r"no more than", r"\bcaps?\b", r"\bbelow\b", r"\bunder\b",
                r"exceed", r"≤", r"<="],
    "zero_required": [r"\bzero\b", r"\bno\b", r"\bnone\b", r"(?<![\d.])0(?![\d.])"],
    "separate": [r"separate", r"independent", r"in addition", r"\balso\b", r"\bboth\b"],
    # A/B assignment
    "randomized": [r"random"],
    "deduplicated_roster": [r"dedup", r"one eligible assignment per subject", r"disjoint", r"mutually exclusive",
                            r"distinct", r"\bonce\b"],
    "overlap": [r"overlap", r"\brepeat", r"same roster", r"\bshared\b", r"replenish", r"\bcontains\b"],
    "repeat_users": [r"\brepeat", r"more than once", r"returning", r"same (?:shoppers|people|users)"],
    "pooling_allowed": [r"disjoint", r"dedup", r"distinct", r"one eligible assignment per subject", r"\bpool",
                        r"across the entire experiment", r"same roster", r"mutually exclusive"],
    "pooling_not_allowed": [r"\brepeat", r"overlap", r"not been signed off", r"no cross-list", r"within each",
                            r"separately", r"never used", r"replenish", r"do not pool", r"cannot be pooled",
                            r"\boutside\b", r"recorded separately"],
    "control": [r"control", r"incumbent", r"\barm a\b", r"\boriginal\b"],
    "treatment": [r"treatment", r"\barm b\b", r"\bvariant\b", r"contains the change", r"\bchanged?\b", r"\badds?\b"],
    "held_fixed": [r"held fixed", r"\bshared\b", r"\bsame\b", r"unchanged", r"\bkept\b", r"both arms",
                   r"\bfixed\b", r"controls"],
    # creative requirements
    "must_show": [r"\bmust\b", r"\bshow", r"visible", r"\brequir", r"\bneeds?\b", r"\bkeep\b", r"only if",
                  r"legible", r"readable", r"display", r"\buse\b"],
    "must_not_show": [r"exclud", r"\bnot\b", r"\boutside\b", r"cannot", r"\bno\b", r"\bnever\b", r"without",
                      r"insufficient", r"does not"],
    "served_window": [r"\bplayed\b", r"\bserved\b", r"first second", r"\bwindow\b", r"footage", r"\bduring\b"],
    "max_duration": [r"maximum", r"\bsecond", r"fit the slot", r"at most", r"no longer than"],
    "crop": [r"\bcrop", r"\btop\b", r"\brender\b", r"of its height", r"uncropped"],
    "text_only": [r"text[ -]only", r"caption-only", r"no attached image", r"copy only", r"no image",
                  r"send no attached"],
    "copy_language": [r"language", r"english", r"hindi", r"marathi", r"\bcaption\b", r"\bcopy\b", r"translat"],
    # market status
    "closed": [r"\bclosed?\b", r"paused", r"unavailable", r"not eligible", r"no longer"],
    "full": [r"\bfull\b", r"sold out", r"no room", r"no capacity"],
    "ended": [r"\bended\b", r"\bover\b", r"finished", r"expired"],
    "open": [r"\bopen", r"reopen", r"available", r"\blive\b"],
}
TRIGGERS: dict[str, list[re.Pattern]] = {flag: [re.compile(p, re.I) for p in pats] for flag, pats in _T.items()}

# Values a term must carry to be usable (missing -> material error).
REQUIRED_VALUES = {
    "budget_statement": ("amount_usd",),
    "shared_cap": ("amount_usd",),
    "spend_cap": ("amount_usd",),
    "contribution": ("amount_usd",),
    "min_outcomes": ("count",),
    "result_deadline": ("deadline_date",),
}
_OPTION_SPEND_NAMES = ("spend_usd", "total_usd", "amount_usd")
_TEST_BUDGET_NAMES = ("per_arm_usd", "setup_fee_usd", "total_usd")

_BLANKET_REASONS = {"", "irrelevant", "not relevant", "n/a", "na", "none", "not needed", "unimportant", "ignore",
                    "ignored", "no reason", "not important", "noise", "other"}

# ---------------------------------------------------------------------------
# Quote location
# ---------------------------------------------------------------------------

_TRANSLATE = {
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u2032": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"', "\u2033": '"',
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2212": "-",
    "\u00a0": " ", "\u2009": " ", "\u202f": " ", "\u2026": "...",
}


def _normalize_with_map(s: str) -> tuple[str, list[int]]:
    out: list[str] = []
    idx: list[int] = []
    prev_space = False
    for i, ch in enumerate(s):
        rep = _TRANSLATE.get(ch, ch)
        if rep.isspace():
            if prev_space:
                continue
            out.append(" ")
            idx.append(i)
            prev_space = True
            continue
        for c in rep:
            out.append(c)
            idx.append(i)
        prev_space = False
    return "".join(out), idx


def _normalize(s: str) -> str:
    return _normalize_with_map(s)[0]


def _find_all(hay: str, needle: str) -> list[int]:
    out = []
    pos = hay.find(needle)
    while pos != -1:
        out.append(pos)
        pos = hay.find(needle, pos + 1)
    return out


def occurrences(source: str, quote: str) -> list[tuple[int, int]]:
    """All spans of ``quote`` in ``source``.

    Exact matches first. Only when there is none, a narrow normalization
    (typographic quotes and dashes, non-breaking spaces, whitespace runs) is
    tried; spans always refer to the original string.
    """
    if not isinstance(source, str) or not isinstance(quote, str):
        return []
    q = quote.strip()
    if not q:
        return []
    exact = [(p, p + len(q)) for p in _find_all(source, q)]
    if exact:
        return exact
    ns, idx = _normalize_with_map(source)
    nq = _normalize(q).strip()
    if not nq:
        return []
    return [(idx[p], idx[p + len(nq) - 1] + 1) for p in _find_all(ns, nq)]


def locate(source: str, quote: str) -> Optional[tuple[int, int]]:
    """First exact span of ``quote`` in ``source`` or None.

    Repeated quotes are identical text, so every occurrence yields the same
    values (validation rule 1); callers record the first span and may note
    the ambiguity using ``occurrences``.
    """
    occ = occurrences(source, quote)
    return occ[0] if occ else None


# ---------------------------------------------------------------------------
# Literal parsing
# ---------------------------------------------------------------------------


def _parse_money(t: str) -> int:
    m = MONEY_RE.search(t)
    if m:
        num = re.search(_NUM, m.group(0)).group(0)
        return models.to_cents(num)
    if re.fullmatch(rf"\s*{_NUM}\s*", t):
        return models.to_cents(t.strip())
    raise ValueError(f"no money literal in {t!r}")


def _decimal_fraction(s: str) -> Fraction:
    try:
        return Fraction(Decimal(s.replace(",", "")))
    except (InvalidOperation, ValueError):
        raise ValueError(f"not a number: {s!r}") from None


def _parse_pct(t: str) -> Fraction:
    m = re.search(r"(\d+(?:\.\d+)?)\s?(?:%|percent\b|per cent\b)", t, re.I)
    if m:
        return _decimal_fraction(m.group(1))
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*", t)
    if m:
        return _decimal_fraction(m.group(1))
    raise ValueError(f"no percent literal in {t!r}")


def _check_date(y: int, m: int, d: int) -> None:
    _dt.date(y, m, d)  # raises ValueError for impossible dates


def _parse_date(t: str, context_year: Optional[int]) -> str:
    m = ISO_DATE_RE.search(t)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        _check_date(y, mo, d)
        return f"{y:04d}-{mo:02d}-{d:02d}"
    m = MONTH_DATE_RE.search(t)
    if m:
        mon = m.group("m1") or m.group("m2")
        day = int(m.group("d1") or m.group("d2"))
        year_txt = m.group("y1") or m.group("y2")
        mo = MONTHS[mon[:3].lower()]
        if year_txt:
            y = int(year_txt)
        elif context_year is not None:
            y = int(context_year)
        else:
            _check_date(2000, mo, day)  # leap year: accepts February 29
            return f"--{mo:02d}-{day:02d}"
        _check_date(y, mo, day)
        return f"{y:04d}-{mo:02d}-{day:02d}"
    raise ValueError(f"no date literal in {t!r}")


_INT_TOKEN_RE = re.compile(rf"(?<![\w.,])(\d+(?:,\d{{3}})*)(?:\.(\d+))?(?!\w)|\b({_NUMBER_WORD_ALT})\b", re.I)
_ONE_RE = re.compile(r"\b(an?|single|once)\b", re.I)


def _parse_int(t: str) -> int:
    m = _INT_TOKEN_RE.search(t)
    if m:
        if m.group(1) is not None:
            frac = (m.group(2) or "").rstrip("0")
            if frac:
                raise ValueError(f"not a whole number: {m.group(0)!r}")
            return int(m.group(1).replace(",", ""))
        return NUMBER_WORDS[m.group(3).lower()]
    if re.search(r"\btwice\b", t, re.I):
        return 2
    if _ONE_RE.search(t):
        return 1
    raise ValueError(f"no whole-number literal in {t!r}")


def _parse_seconds(t: str) -> Fraction:
    m = re.search(r"(?<![\w.])(\d+(?:\.\d+)?)", t)
    if m:
        return _decimal_fraction(m.group(1))
    m = NUMBER_WORD_RE.search(t)
    if m:
        return Fraction(NUMBER_WORDS[m.group(0).lower()])
    raise ValueError(f"no seconds literal in {t!r}")


def _parse_fraction(t: str) -> Fraction:
    m = re.search(r"(\d+(?:\.\d+)?)\s?(?:%|percent\b|per cent\b)", t, re.I)
    if m:
        return _decimal_fraction(m.group(1)) / 100
    m = re.search(r"(\d+)\s*(?:/|out of|of)\s*(?:the\s+|its\s+)?(\d+)", t, re.I)
    if m:
        den = int(m.group(2))
        if den == 0:
            raise ValueError("zero denominator")
        return Fraction(int(m.group(1)), den)
    m = re.search(r"(?<![\w.])(\d*\.\d+|\d+)(?![\w.])", t)
    if m:
        return _decimal_fraction(m.group(1))
    low = t.lower()
    if "three quarters" in low or "three-quarters" in low:
        return Fraction(3, 4)
    if "half" in low:
        return Fraction(1, 2)
    if "quarter" in low:
        return Fraction(1, 4)
    raise ValueError(f"no fraction literal in {t!r}")


def _parse_rounding(t: str) -> str:
    low = t.lower()
    if re.search(r"\bnearest\b|\bhalf[- ]up\b|\bstandard rounding\b", low):
        return "nearest"
    if re.search(r"\bdown(?:ward)?\b|\bfloor\b|\btruncat", low):
        return "down"
    if re.search(r"\bup(?:ward)?\b|\bceil", low):
        return "up"
    raise ValueError(f"no rounding direction in {t!r}")


def value_type(name: str) -> str:
    n = (name or "").strip().lower()
    if n.endswith("_usd"):
        return "money"
    if n.endswith("_pct"):
        return "percent"
    if n.endswith("_date"):
        return "date"
    if n.endswith("_days") or n.endswith("_count") or n == "count":
        return "integer"
    if n.endswith("_seconds"):
        return "seconds"
    if n.endswith("_fraction"):
        return "fraction"
    if n == "rounding":
        return "rounding"
    return "text"


def parse_value(name: str, text: str, context_year: Optional[int]) -> Any:
    """Parse the literal in ``text`` by the suffix of ``name``.

    *_usd -> integer cents; *_pct -> Fraction percent; *_date -> ISO date
    (month-name dates take ``context_year``; with None they return the ISO
    8601 no-year form ``--MM-DD``); *_days/*_count/count -> int (digits or
    number words zero..twenty, "a"/"single"/"once" -> 1); *_seconds ->
    Fraction; *_fraction -> Fraction ("top 76%" -> 19/25); rounding ->
    down|up|nearest. Other names return the stripped text. The first literal
    of the right type is used. Raises ValueError when none is present.
    """
    t = (text or "").strip()
    if not t:
        raise ValueError("empty value text")
    kind = value_type(name)
    if kind == "money":
        return _parse_money(t)
    if kind == "percent":
        return _parse_pct(t)
    if kind == "date":
        return _parse_date(t, context_year)
    if kind == "integer":
        return _parse_int(t)
    if kind == "seconds":
        return _parse_seconds(t)
    if kind == "fraction":
        return _parse_fraction(t)
    if kind == "rounding":
        return _parse_rounding(t)
    return t


def jsonable_value(v: Any) -> Any:
    if isinstance(v, Fraction):
        return f"{v.numerator}/{v.denominator}"
    return v


# ---------------------------------------------------------------------------
# Literal spans
# ---------------------------------------------------------------------------


def _overlaps(s: int, e: int, spans: Iterable[tuple[int, int]]) -> bool:
    return any(s < e2 and s2 < e for s2, e2 in spans)


def literal_spans(text: str) -> list[dict]:
    """Money, percent, dates, IDs, integers, number words and decision clauses.

    Returns dicts {kind, text, start, end} sorted by start. Integers inside a
    money, percent, date or ID literal are not repeated.
    """
    if not text:
        return []
    out: list[dict] = []
    taken: list[tuple[int, int]] = []

    def add(kind: str, s: int, e: int, block: bool = True) -> None:
        out.append({"kind": kind, "text": text[s:e], "start": s, "end": e})
        if block:
            taken.append((s, e))

    for m in ISO_DATE_RE.finditer(text):
        add("date", m.start(), m.end())
    for m in MONTH_DATE_RE.finditer(text):
        if not _overlaps(m.start(), m.end(), taken):
            add("date", m.start(), m.end())
    for m in ID_RE.finditer(text):
        if not _overlaps(m.start(), m.end(), taken):
            add("id", m.start(), m.end())
    for m in MONEY_RE.finditer(text):
        if not _overlaps(m.start(), m.end(), taken):
            add("money", m.start(), m.end())
    for m in PERCENT_RE.finditer(text):
        if not _overlaps(m.start(), m.end(), taken):
            add("percent", m.start(), m.end())
    for m in INT_RE.finditer(text):
        if not _overlaps(m.start(), m.end(), taken):
            add("integer", m.start(), m.end(), block=False)
    for m in NUMBER_WORD_RE.finditer(text):
        add("number_word", m.start(), m.end(), block=False)
    for label, pat in CLAUSE_PATTERNS:
        for m in pat.finditer(text):
            out.append({"kind": "clause", "text": text[m.start():m.end()], "start": m.start(), "end": m.end(), "clause": label})
    out.sort(key=lambda d: (d["start"], d["end"], d["kind"]))
    return out


def checklist(text: str) -> list[str]:
    """Distinct money/percent/date/ID literals, in order (shown to the model)."""
    seen: list[str] = []
    for sp in literal_spans(text):
        if sp["kind"] in OMISSION_KINDS and sp["text"] not in seen:
            seen.append(sp["text"])
    return seen


# ---------------------------------------------------------------------------
# Validation (rules 1-5)
# ---------------------------------------------------------------------------


def _is_id(s: str) -> bool:
    return bool(ID_RE.fullmatch(s.strip()))


def _contains_word(hay: str, needle: str) -> bool:
    if not needle:
        return False
    pat = r"(?<![\w-])" + re.escape(needle) + r"(?![\w])"
    if re.search(pat, hay):
        return True
    return re.search(r"(?<![\w-])" + re.escape(_normalize(needle)) + r"(?![\w])", _normalize(hay)) is not None


def _contains_ci(hay: str, needle: str) -> bool:
    n = _normalize(needle).strip().lower()
    return bool(n) and n in _normalize(hay).lower()


def _snippet(source: str, s: int, e: int, width: int = 60) -> str:
    a = max(0, s - width)
    b = min(len(source), e + width)
    return ("..." if a > 0 else "") + source[a:b].replace("\n", " ") + ("..." if b < len(source) else "")


def _as_str_list(x: Any) -> list[str]:
    if not isinstance(x, list):
        return []
    return [s.strip() for s in x if isinstance(s, str) and s.strip()]


class _TermError(Exception):
    pass


# A creative_requirement must state a gating condition on what may run. Descriptions of what a
# creative says, or requests to inspect or compare creatives, are not requirements. Signed limit
# reasons are written as clearances, so a lenient pattern applies there; question text needs an
# explicit approval or clearance condition.
_GATE_RE = re.compile(
    r"\b(requires?|required|requirement|must|only|cannot|can't|may not|needs?|keep|show|shows|showing|visible|legible|"
    r"readable|excluded?|not approved|outside (?:this|the) (?:booking|slot|placement|clearance)|cleared for|"
    r"is cleared|are cleared|reserved for|accepts exactly|is fine|do not ship|use the|uses)\b", re.I)
_OPTION_WORDS_RE = re.compile(
    r"\b(blocks?|bundles?|options?|fixed|indivisible|prorat\w*|partial|reservations?|reserved|package|slots?|"
    r"alternatives?|standalone|quoted|quote|signed media plan)\b", re.I)
_BUDGET_WORDS_RE = re.compile(r"\b(available|on hand|left|remaining|budget|to spend|to split|to commit|can commit|has|have)\b", re.I)
_QUESTION_GATE_RE = re.compile(
    r"\b(approval requires|requires the|required to|must (?:show|use|display|keep|include|be)|only if|"
    r"can (?:only )?use [^.]*\b(?:with|that|which)\b|cleared only|is cleared|are cleared|not approved|cannot (?:run|use|ship|be used)|"
    r"may not (?:run|use|ship)|production rule|sign-?off requires|clearance requires)\b", re.I)


def _token_bounded(source: str, s: int, e: int) -> bool:
    left = s == 0 or not source[s - 1].isalnum()
    right = e >= len(source) or not source[e].isalnum()
    return left and right


def _check_values(raw_values: Any, quotes: list[dict], source: str, where: str, used: set,
                  dropped: Optional[list[str]] = None) -> list[dict]:
    """Validate values; with ``dropped`` given, unsupported values are dropped (and reported) instead of
    rejecting the whole term. A term that then lacks a required value is still rejected."""
    out: list[dict] = []
    if not isinstance(raw_values, list):
        return out
    for j, v in enumerate(raw_values):
        if not isinstance(v, dict):
            raise _TermError(f"{where}[{j}]: value must be an object with name and text")
        name = (v.get("name") or "").strip()
        text = v.get("text") if isinstance(v.get("text"), str) else ""
        if not name or not text.strip():
            if dropped is not None:
                dropped.append(f"{where}[{j}]: value without a name or literal text dropped")
                continue
            raise _TermError(f"{where}[{j}]: value needs a name and the literal text")
        span = None
        cands: list[tuple[int, int]] = []
        for q in quotes:
            for rs, re_ in occurrences(q["text"], text):
                cands.append((q["start"] + rs, q["start"] + re_))
        if not cands:
            msg = (f'{where}[{j}] {name}: text "{text.strip()}" is not inside this term\'s quotes; '
                   f"copy the literal exactly as written in one of the quotes")
            if dropped is not None:
                dropped.append(msg)
                continue
            raise _TermError(msg)
        # Prefer whole-token occurrences ("1" should not point inside "12"), then unused ones.
        cands.sort(key=lambda c: (not _token_bounded(source, c[0], c[1]), c))
        span = next((c for c in cands if c not in used), cands[0])
        exact = source[span[0]:span[1]]
        try:
            parsed = parse_value(name, exact, None)
        except ValueError as exc:
            msg = f'{where}[{j}] {name}: text "{exact}" cannot be read as {value_type(name)} ({exc})'
            if dropped is not None:
                dropped.append(msg)
                continue
            raise _TermError(msg) from None
        used.add(span)
        out.append({"name": name, "text": exact, "value": jsonable_value(parsed), "start": span[0], "end": span[1]})
    return out


def _check_subjects(raw: Any, quotes: list[dict], source: str, where: str, notes: list[str]) -> list[str]:
    out: list[str] = []
    qtexts = [q["text"] for q in quotes]
    for s in _as_str_list(raw):
        if _is_id(s):
            if not any(_contains_word(qt, s) for qt in qtexts):
                raise _TermError(f'{where}: subject "{s}" does not occur in this term\'s quotes; '
                                 f"quote the sentence that names it")
        elif not any(_contains_ci(qt, s) for qt in qtexts) and not _contains_ci(source, s):
            notes.append(f'subject "{s}" not found in the text; dropped')
            continue
        if s not in out:
            out.append(s)
    return out


def _check_flags(raw: Any, quotes: list[dict], notes: list[str], flag_issues: list[str], where: str) -> list[str]:
    out: list[str] = []
    qtexts = [q["text"] for q in quotes]
    for f in _as_str_list(raw):
        if f not in models.RULE_FLAGS:
            notes.append(f"unknown flag {f!r} dropped")
            continue
        pats = TRIGGERS.get(f, [])
        if not any(p.search(qt) for p in pats for qt in qtexts):
            notes.append(f"flag {f!r} dropped: no trigger word in the quotes")
            flag_issues.append(f"{where}: flag {f} needs a quote that states it")
            continue
        if f not in out:
            out.append(f)
    return out


def _required_errors(kind: str, values: list[dict], legs: list[dict], where: str) -> list[str]:
    names = {v["name"] for v in values}
    errs = []
    for need in REQUIRED_VALUES.get(kind, ()):
        if need not in names:
            errs.append(f"{where} ({kind}): missing required value {need}")
    if kind == "fixed_option":
        if legs:
            for k, leg in enumerate(legs):
                if not any(v["name"] in _OPTION_SPEND_NAMES for v in leg["values"]):
                    errs.append(f"{where}.legs[{k}] (fixed_option): missing spend_usd")
        elif not names & set(_OPTION_SPEND_NAMES):
            errs.append(f"{where} (fixed_option): missing spend_usd (term value or one leg)")
    if kind == "test_budget" and not names & set(_TEST_BUDGET_NAMES):
        errs.append(f"{where} (test_budget): needs per_arm_usd, setup_fee_usd or total_usd")
    return errs


def _validate_term(i: int, t: Any, source: str) -> tuple[dict, list[str], list[str]]:
    """Return (accepted term, notes, flag issues) or raise _TermError."""
    where = f"terms[{i}]"
    if not isinstance(t, dict):
        raise _TermError(f"{where}: term must be an object")
    kind = t.get("kind")
    if kind not in models.RULE_KINDS:
        raise _TermError(f"{where}: unknown kind {kind!r}")
    where = f"{where} ({kind})"
    notes: list[str] = []
    flag_issues: list[str] = []
    raw_quotes = _as_str_list(t.get("quotes"))
    if not raw_quotes:
        raise _TermError(f"{where}: needs at least one exact quote")
    quotes: list[dict] = []
    for q in raw_quotes:
        occ = occurrences(source, q)
        if not occ:
            raise _TermError(f'{where}: quote not found in the text: "{q}"')
        s, e = occ[0]
        exact = source[s:e]
        if any(x["start"] == s and x["end"] == e for x in quotes):
            continue
        if exact != q:
            notes.append("quote matched after normalizing typographic characters or spacing")
        if len(occ) > 1:
            notes.append(f'quote occurs {len(occ)} times; first span recorded: "{exact[:60]}"')
        quotes.append({"text": exact, "start": s, "end": e})
    used: set = set()
    dropped: list[str] = []
    values = _check_values(t.get("values"), quotes, source, f"{where}.values", used, dropped)
    subjects = _check_subjects(t.get("subjects"), quotes, source, where, notes)
    legs: list[dict] = []
    raw_legs = t.get("legs") if isinstance(t.get("legs"), list) else []
    for k, leg in enumerate(raw_legs):
        if not isinstance(leg, dict):
            raise _TermError(f"{where}.legs[{k}]: leg must be an object")
        lsub = _check_subjects(leg.get("subjects"), quotes, source, f"{where}.legs[{k}]", notes)
        lval = _check_values(leg.get("values"), quotes, source, f"{where}.legs[{k}].values", used, dropped)
        legs.append({"subjects": lsub, "values": lval})
    for d in dropped:
        notes.append(f"value dropped: {d}")
        flag_issues.append(d)
    flags = _check_flags(t.get("flags"), quotes, notes, flag_issues, where)
    req = _required_errors(kind, values, legs, where)
    if req:
        raise _TermError("; ".join(req + dropped))
    label = t.get("label") if isinstance(t.get("label"), str) and t.get("label").strip() else None
    cond = t.get("condition") if isinstance(t.get("condition"), str) and t.get("condition").strip() else None
    term = {
        "kind": kind, "label": label.strip() if label else None, "subjects": subjects, "quotes": quotes,
        "values": values, "flags": flags, "condition": cond.strip() if cond else None, "legs": legs,
        "notes": sorted(set(notes), key=notes.index),
    }
    return term, notes, flag_issues


def validate_extraction(source: str, field: str, raw: Any) -> dict:
    """Full validation report for one model answer about one source text.

    Returns a JSON-safe dict:
      terms       accepted terms (quotes with spans, values with text/value/spans)
      questions   accepted required-answer clauses {quote{text,start,end}, ask, topic}
      ignored     accepted ignored literals {text, reason, spans}
      rejected    items rejected by validation {item, reason, detail}
      errors      material problems (trigger repair; persisting -> unresolved)
      repairable  problems worth one repair that never block (question quotes, ignored entries)
      notes       dropped flags/subjects and other non-blocking remarks
      uncovered   money/percent/date/id literal spans not accounted for
    """
    report: dict[str, Any] = {"terms": [], "questions": [], "ignored": [], "rejected": [], "errors": [],
                              "repairable": [], "notes": [], "uncovered": [], "flag_issues": []}
    if not isinstance(raw, dict):
        report["errors"].append("answer must be a JSON object with terms, questions and ignored")
        raw = {}
    covered: list[tuple[int, int]] = []

    for i, t in enumerate(raw.get("terms") or []):
        try:
            term, notes, flag_issues = _validate_term(i, t, source)
        except _TermError as exc:
            # A rejected term is repairable, not material by itself: the omission check below
            # decides whether any money/percent/date/ID literal is left unaccounted for.
            msg = str(exc)
            report["repairable"].append(msg)
            report["rejected"].append({"item": f"terms[{i}]", "kind": t.get("kind") if isinstance(t, dict) else None,
                                       "label": t.get("label") if isinstance(t, dict) else None,
                                       "reason": "validation", "detail": msg})
            continue
        if (field == "question" and term["kind"] == "fixed_option" and not term["legs"]
                and not any(_OPTION_WORDS_RE.search(q["text"]) for q in term["quotes"])
                and (any(_BUDGET_WORDS_RE.search(q["text"]) for q in term["quotes"]) or not _OPTION_WORDS_RE.search(source))):
            # "Approve the bookings from the $200 available" is money on hand, not a priced option.
            amount = next((v for v in term["values"] if v["name"] in _OPTION_SPEND_NAMES), None)
            if amount is not None and not term["legs"]:
                term["kind"] = "budget_statement"
                term["values"] = [{**amount, "name": "amount_usd"}]
            else:
                term["kind"] = "other"
            term["notes"] = list(term["notes"]) + ["fixed_option demoted: no quote names a block, bundle, option, "
                                                   "reservation, slot or no-proration term"]
            notes = list(notes) + ["fixed_option demoted (no booking-option language)"]
        gate = _QUESTION_GATE_RE if field == "question" else _GATE_RE
        if term["kind"] == "creative_requirement" and not any(gate.search(q["text"]) for q in term["quotes"]):
            term["kind"] = "other"
            term["notes"] = list(term["notes"]) + ["creative_requirement demoted to other: no quote states a gating "
                                                   "condition (requires, must, only, cannot, needs, keep, show ...)"]
            notes = list(notes) + ["creative_requirement demoted (no gating language)"]
        report["terms"].append(term)
        report["notes"].extend(f"terms[{i}]: {n}" for n in notes)
        report["flag_issues"].extend(flag_issues)
        for q in term["quotes"]:
            covered.extend(occurrences(source, q["text"]))

    for i, q in enumerate(raw.get("questions") or []):
        if not isinstance(q, dict):
            continue
        qt = q.get("quote") if isinstance(q.get("quote"), str) else ""
        occ = occurrences(source, qt)
        if not occ:
            msg = f'questions[{i}]: quote not found in the text: "{qt.strip()}"'
            report["repairable"].append(msg)
            report["rejected"].append({"item": f"questions[{i}]", "kind": "question", "label": None,
                                       "reason": "validation", "detail": msg})
            continue
        s, e = occ[0]
        topic = q.get("topic") if q.get("topic") in TOPICS else "other"
        if topic != q.get("topic"):
            report["notes"].append(f"questions[{i}]: topic {q.get('topic')!r} replaced by 'other'")
        ask = q.get("ask").strip() if isinstance(q.get("ask"), str) and q.get("ask").strip() else source[s:e]
        report["questions"].append({"quote": {"text": source[s:e], "start": s, "end": e}, "ask": ask, "topic": topic})
        covered.extend(occ)

    for i, ig in enumerate(raw.get("ignored") or []):
        if not isinstance(ig, dict):
            continue
        txt = ig.get("text") if isinstance(ig.get("text"), str) else ""
        reason = ig.get("reason").strip() if isinstance(ig.get("reason"), str) else ""
        occ = occurrences(source, txt)
        if not occ:
            report["repairable"].append(f'ignored[{i}]: text not found in the text: "{txt.strip()}"')
            continue
        if reason.lower().strip(" .!") in _BLANKET_REASONS or len(reason.split()) < 2:
            report["repairable"].append(f'ignored[{i}] "{txt.strip()}": give a specific reason (what it is and why it '
                                        f"does not change the decision)")
            continue
        report["ignored"].append({"text": source[occ[0][0]:occ[0][1]], "reason": reason, "spans": [list(o) for o in occ]})
        covered.extend(occ)

    for sp in literal_spans(source):
        if sp["kind"] not in OMISSION_KINDS:
            continue
        if any(s <= sp["start"] and sp["end"] <= e for s, e in covered):
            continue
        report["uncovered"].append(sp)
        report["errors"].append(
            f'omitted {sp["kind"]} "{sp["text"]}" at [{sp["start"]},{sp["end"]}) in "{_snippet(source, sp["start"], sp["end"])}": '
            f'add a term whose quote contains it, or list it under "ignored" with a specific reason')
        report["rejected"].append({"item": "literal", "kind": sp["kind"], "label": None, "reason": "omitted_literal",
                                   "detail": f'{sp["text"]} at [{sp["start"]},{sp["end"]})'})
    return report


def validate_terms(source: str, field: str, raw: Any) -> tuple[list[dict], list[dict]]:
    """(accepted_terms, rejected) per CONTRACTS.md validation rules 1-5.

    Accepted terms carry quote spans and parsed values (JSON-safe: cents int,
    Fraction as "n/d", ISO date or "--MM-DD" when the text has no year).
    Rejected items include fabricated quotes, values outside their quotes and
    omitted money/percent/date/ID literals (reason "omitted_literal").
    """
    rep = validate_extraction(source, field, raw)
    return rep["terms"], rep["rejected"]


# ---------------------------------------------------------------------------
# Binding
# ---------------------------------------------------------------------------


def _find_limit(ev: CaseEvidence, limit_id: str):
    for key, rows in ev.limits.items():
        for pos, lim in enumerate(rows):
            if lim.limit_id == limit_id:
                return key, pos, lim
    return None, None, None


def _find_report(ev: CaseEvidence, report_id: str):
    for did, reps in ev.outcomes.items():
        for rep in reps:
            if rep.report_id == report_id:
                return rep
    return None


def source_text(source_id: str, field: str, ev: CaseEvidence) -> Optional[str]:
    """The original string behind (source_id, field) in this case, if present."""
    if field == "question":
        return ev.request.question if source_id == ev.request.case_id else None
    if field == "ad_limits.reason":
        _, _, lim = _find_limit(ev, source_id)
        return lim.reason if lim else None
    if field == "outcome_reports.measurement_definition":
        rep = _find_report(ev, source_id)
        return rep.measurement_definition if rep else None
    if field.startswith("ab_tests."):
        parts = source_id.split("/")
        if len(parts) == 3:
            attr = field.split(".", 1)[1]
            for row in ev.ab_rows.get(parts[0], []):
                if row.arm_id == parts[1] and row.delivery_id == parts[2]:
                    return getattr(row, attr, None)
    return None


def default_subjects(source_id: str, field: str, ev: CaseEvidence) -> tuple[str, ...]:
    """IDs a context-free term inherits from the record that carries the text."""
    if field == "ad_limits.reason":
        _, _, lim = _find_limit(ev, source_id)
        return (lim.ad_id, lim.scope_id) if lim else ()
    if field == "outcome_reports.measurement_definition":
        rep = _find_report(ev, source_id)
        return (rep.report_id, rep.delivery_id) if rep else (source_id,)
    if field.startswith("ab_tests."):
        parts = source_id.split("/")
        return tuple(parts) if len(parts) == 3 else (source_id,)
    return ()


def _merge_subjects(given: list[str], field: str, defaults: tuple[str, ...]) -> tuple[str, ...]:
    if not defaults:
        return tuple(given)
    if field == "ad_limits.reason":
        has_ad = any(s.startswith("ad_") and _is_id(s) for s in given)
        has_scope = any(s.startswith("scope_") and _is_id(s) for s in given)
        lead = [] if has_ad else [defaults[0]]
        if not has_scope:
            lead.append(defaults[1])
        return tuple(lead + [s for s in given if s not in lead])
    return tuple(list(defaults) + [s for s in given if s not in defaults])


def _bind_values(vals: list[dict], year: int) -> tuple[Value, ...]:
    out = []
    for v in vals:
        out.append(Value(name=v["name"], text=v["text"], value=parse_value(v["name"], v["text"], year),
                         start=int(v.get("start", -1)), end=int(v.get("end", -1))))
    return tuple(out)


def bind(source_id: str, field: str, terms: list[dict], ev: CaseEvidence, *, start: int = 1) -> list[Rule]:
    """Turn validated context-free terms into Rule objects for this case.

    rule_id is "<source_id>#<n>" with n counting from ``start`` (pass a
    running counter when one source carries several fields). Spans are
    rechecked against the case's copy of the text; month-name dates take the
    request's year. Limit-reason terms (and their legs) without ad/scope IDs
    inherit the limit row's (ad_id, scope_id); measurement definitions inherit
    (report_id, delivery_id); A/B texts inherit (comparison_id, arm_id,
    delivery_id). A fixed_option without legs gets one leg built from its
    spend value and those subjects.
    """
    year = int(ev.request.as_of[:4])
    text = source_text(source_id, field, ev)
    defaults = default_subjects(source_id, field, ev)
    out: list[Rule] = []
    n = start
    for t in terms or []:
        notes = list(t.get("notes") or [])
        status = "accepted"
        quotes: list[Quote] = []
        for q in t.get("quotes") or []:
            s, e = int(q["start"]), int(q["end"])
            if text is not None and text[s:e] != q["text"]:
                occ = occurrences(text, q["text"])
                if not occ:
                    status = "rejected"
                    notes.append(f'quote not present in this case\'s text: "{q["text"][:60]}"')
                    continue
                s, e = occ[0]
                notes.append("quote span re-located in this case's text")
            quotes.append(Quote(text=q["text"] if text is None else text[s:e], start=s, end=e))
        try:
            values = _bind_values(t.get("values") or [], year)
            legs_raw = [(tuple(leg.get("subjects") or []), _bind_values(leg.get("values") or [], year))
                        for leg in t.get("legs") or []]
        except ValueError as exc:
            status = "rejected"
            notes.append(f"value could not be parsed for this case: {exc}")
            values, legs_raw = (), []
        subjects = _merge_subjects(list(t.get("subjects") or []), field, defaults)
        legs: list[RuleLeg] = []
        for lsub, lval in legs_raw:
            legs.append(RuleLeg(subjects=_merge_subjects(list(lsub), field, defaults) if field != "question" else lsub,
                                values=lval))
        if t.get("kind") == "fixed_option" and not legs and status == "accepted":
            spend = next((v for v in values if v.name in _OPTION_SPEND_NAMES), None)
            if spend is not None:
                leg_vals = tuple([Value("spend_usd", spend.text, spend.value, spend.start, spend.end)]
                                 + [v for v in values if v.name not in _OPTION_SPEND_NAMES and v.name.endswith("_count")])
                leg_subjects = tuple(s for s in subjects if _is_id(s)) or subjects
                legs.append(RuleLeg(subjects=leg_subjects, values=leg_vals))
                notes.append("single leg built from the option's spend and bound subjects")
        out.append(Rule(
            rule_id=f"{source_id}#{n}", source_id=source_id, field=field, kind=t.get("kind", "other"),
            label=t.get("label"), subjects=subjects, values=values, quotes=tuple(quotes),
            condition=t.get("condition"), legs=tuple(legs), flags=tuple(t.get("flags") or []),
            status=status, notes=tuple(notes),
        ))
        n += 1
    return out


# ---------------------------------------------------------------------------
# Applicability
# ---------------------------------------------------------------------------


def _version_dates(r: Rule) -> tuple[Optional[str], Optional[str]]:
    eff = r.val("effective_date")
    pub = r.val("published_date")
    eff = eff if isinstance(eff, str) and len(eff) == 10 else None
    pub = pub if isinstance(pub, str) and len(pub) == 10 else None
    return eff, pub


def active(rules: list[Rule], ev: CaseEvidence) -> tuple[list[Rule], list[dict]]:
    """Split rules into (active, inactive) for this request.

    Inactive entries are {"rule": Rule, "reason": code, "detail": text}:
    * not_accepted: the rule failed binding checks;
    * superseded_limit_row / limit_row_not_selected: a limit-reason rule that
      does not come from the current row ev.limits[(scope, ad)][0];
    * published_after_cutoff / effective_after_cutoff: a dated version of a
      shared_cap, spend_cap or contribution not yet in force at as_of;
    * superseded_version: an older dated version for the same kind and
      subject set (the newest version with both dates <= as_of is kept).
    Undated versions are kept. Equal-date versions with different amounts
    are all kept and noted as conflicting.
    """
    as_of = ev.request.as_of
    keep: list[Rule] = []
    inactive: list[dict] = []
    for r in rules:
        if r.status != "accepted":
            inactive.append({"rule": r, "reason": "not_accepted", "detail": "; ".join(r.notes)})
            continue
        if r.field == "ad_limits.reason":
            key, pos, lim = _find_limit(ev, r.source_id)
            if lim is None:
                inactive.append({"rule": r, "reason": "limit_row_not_selected",
                                 "detail": f"{r.source_id} is not a valid limit row at {as_of}"})
                continue
            if pos != 0:
                cur = ev.limits[key][0]
                inactive.append({"rule": r, "reason": "superseded_limit_row",
                                 "detail": f"current row for {key[1]} in {key[0]} is {cur.limit_id} effective {cur.effective_on}"})
                continue
        if r.kind in VERSIONED_KINDS:
            eff, pub = _version_dates(r)
            if pub and pub > as_of:
                inactive.append({"rule": r, "reason": "published_after_cutoff", "detail": f"published {pub} > as_of {as_of}"})
                continue
            if eff and eff > as_of:
                inactive.append({"rule": r, "reason": "effective_after_cutoff", "detail": f"effective {eff} > as_of {as_of}"})
                continue
        keep.append(r)

    # Version selection among dated rules of the same kind and subject set.
    groups: dict[tuple, list[Rule]] = {}
    for r in keep:
        if r.kind not in VERSIONED_KINDS:
            continue
        eff, pub = _version_dates(r)
        if not (eff or pub):
            continue
        ids = frozenset(s for s in r.subjects if _is_id(s)) or frozenset(r.subjects)
        groups.setdefault((r.kind, ids), []).append(r)
    # A subject-less version joins the only same-kind group from the same source.
    for gk in [k for k in groups if not k[1]]:
        members = groups[gk]
        others = [k for k in groups if k[0] == gk[0] and k[1] and any(m.source_id == members[0].source_id for m in groups[k])]
        if len(others) == 1:
            groups[others[0]].extend(members)
            del groups[gk]

    drop: dict[str, dict] = {}
    replace: dict[str, Rule] = {}
    for (kind, ids), members in groups.items():
        if len(members) < 2:
            continue

        def vkey(r: Rule) -> tuple[str, str]:
            eff, pub = _version_dates(r)
            return (eff or pub, pub or eff)

        newest = max(vkey(m) for m in members)
        winners = [m for m in members if vkey(m) == newest]
        for m in members:
            if vkey(m) != newest:
                w = winners[0]
                drop[m.rule_id] = {"rule": m, "reason": "superseded_version",
                                   "detail": f"replaced by {w.rule_id} effective {newest[0]}"}
        amounts = {w.val("amount_usd") for w in winners}
        if len(winners) > 1 and len(amounts) > 1:
            for w in winners:
                replace[w.rule_id] = dataclasses.replace(
                    w, notes=w.notes + (f"conflicting same-date versions: {', '.join(x.rule_id for x in winners)}",))
    active_rules: list[Rule] = []
    for r in keep:
        if r.rule_id in drop:
            inactive.append(drop[r.rule_id])
        else:
            active_rules.append(replace.get(r.rule_id, r))
    return active_rules, inactive
