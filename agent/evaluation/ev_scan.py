"""Omission scan: find literals and decision clauses the agent never accounted for.

For each source text available to a case (question, current limit reasons,
selected measurement definitions, A/B notes) record every occurrence of money,
percentages, ISO and month-name dates, IDs, quantities, durations, number
words and decision clauses with its source id, field and start/end offsets.

An occurrence is covered when

1. a trace rule (or required-answer) quote span of the same source contains it
   and the quoted text really occurs at that span (or uniquely elsewhere);
2. it is a verified fact used in the output row (same ID, date, amount or
   number appears in the row); decision clauses never qualify here; or
3. the trace lists a specific exclusion for it ("ignored" entry whose span or
   text contains it, with a non-blanket reason).

Everything else is "unaccounted" and sends the case to needs_review. A clean
scan cannot establish semantic completeness; it only shows nothing literal was
silently dropped.
"""
from __future__ import annotations

import re
from typing import Any, Optional

from ev_common import ID_RE, compact_dumps, decimal_of, iter_strings
from ev_data import NUMBER_WORDS
from ev_trace import ignored_entries, iter_quotes, iter_rules, rule_source, step, text_items

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4, "may": 5,
    "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
_NUMWORD = r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|single|once|twice|half|double)"
_UNIT = r"(?:days?|hours?|hrs?|weeks?|minutes?|mins?|seconds?|secs?|ms|months?)"

DECISION_CLAUSES = (
    "only if", "both", "at most", "at least", "unless", "cannot be prorated", "no partial", "not approved",
    "supersede", "supersedes", "superseded", "neither", "no more than", "exactly", "do not", "mutually exclusive",
)

PATTERNS: list[tuple[str, re.Pattern]] = [
    ("id", ID_RE),
    ("date", re.compile(r"\b\d{4}-\d{2}-\d{2}\b")),
    ("date", re.compile(r"\b" + _MONTH + r"\.?\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?\b")),
    ("date", re.compile(r"\b\d{1,2}(?:st|nd|rd|th)?\s+" + _MONTH + r"(?:,?\s+\d{4})?\b")),
    ("money", re.compile(r"[$₹£€]\s?\d[\d,]*(?:\.\d+)?")),
    ("percent", re.compile(r"\b\d+(?:\.\d+)?\s?(?:%|percent\b|percentage points?\b)")),
    ("timestamp", re.compile(r"\b\d{1,2}:\d{2}(?:\.\d+)?\b")),
    ("duration", re.compile(r"\b\d+(?:\.\d+)?(?:\s|-)?" + _UNIT + r"\b", re.I)),
    ("duration", re.compile(r"\b" + _NUMWORD + r"(?:\s|-)" + _UNIT + r"\b", re.I)),
    ("quantity", re.compile(r"(?<![\w.$₹£€-])\d[\d,]*(?:\.\d+)?(?![\w%])")),
    ("number_word", re.compile(r"\b" + _NUMWORD + r"\b", re.I)),
    ("clause", re.compile(r"\b(?:" + "|".join(re.escape(c) for c in sorted(DECISION_CLAUSES, key=len, reverse=True)) + r")\b", re.I)),
]

BLANKET_REASONS = {"", "irrelevant", "not relevant", "ignored", "ignore", "n/a", "na", "none", "unused",
                   "not needed", "no", "skip", "skipped", "other", "context", "boilerplate"}


def literal_spans(text: str) -> list[dict]:
    """Non-overlapping literal occurrences in priority order (earlier kinds win)."""
    taken: list[tuple[int, int]] = []
    out: list[dict] = []
    for kind, rx in PATTERNS:
        for m in rx.finditer(text or ""):
            s, e = m.span()
            if s == e:
                continue
            if kind != "clause" and any(a < e and s < b for a, b in taken):
                continue
            if kind == "clause" and any(a <= s and e <= b for a, b in taken):
                continue
            taken.append((s, e))
            out.append({"kind": kind, "text": m.group(0), "start": s, "end": e})
    out.sort(key=lambda x: (x["start"], x["end"]))
    return out


def _iso_from_month(text: str, year_hint: str) -> Optional[str]:
    m = re.search(r"(" + _MONTH + r")\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?", text)
    if m:
        mon, day, year = m.group(1), m.group(2), m.group(3)
    else:
        m = re.search(r"(\d{1,2})(?:st|nd|rd|th)?\s+(" + _MONTH + r")(?:,?\s+(\d{4}))?", text)
        if not m:
            return None
        day, mon, year = m.group(1), m.group(2), m.group(3)
    mm = MONTHS.get(mon.lower().rstrip("."))
    if not mm:
        return None
    return f"{year or year_hint}-{mm:02d}-{int(day):02d}"


class RowFacts:
    """Literal facts present in one output row (numbers, IDs, dates, words)."""

    def __init__(self, row_cells: dict, parsed: dict, year_hint: str):
        self.strings: list[str] = []
        self.numbers: set = set()
        for col, val in parsed.items():
            if val is None:
                continue
            for s in iter_strings(val):
                self.strings.append(s)
            self._numbers(val)
        for col in ("unallocated_budget_usd", "rationale"):
            v = row_cells.get(col) or ""
            self.strings.append(v)
        d = decimal_of(row_cells.get("unallocated_budget_usd"))
        if d is not None:
            self.numbers.add(d.normalize())
        blob = "\n".join(self.strings)
        self.blob = blob
        self.blob_low = blob.lower()
        self.ids = set(ID_RE.findall(blob))
        for col, val in parsed.items():
            if val is not None:
                self.ids.update(ID_RE.findall(compact_dumps(val)))
        self.dates = set(re.findall(r"\b\d{4}-\d{2}-\d{2}\b", blob))
        for m in re.finditer(r"\b" + _MONTH + r"\.?\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?\b|\b\d{1,2}(?:st|nd|rd|th)?\s+" + _MONTH + r"\b", blob):
            iso = _iso_from_month(m.group(0), year_hint)
            if iso:
                self.dates.add(iso)
        for m in re.finditer(r"\d[\d,]*(?:\.\d+)?", blob):
            d = decimal_of(m.group(0))
            if d is not None:
                self.numbers.add(d.normalize())

    def _numbers(self, obj: Any) -> None:
        if isinstance(obj, bool) or obj is None:
            return
        if isinstance(obj, (int, float)):
            d = decimal_of(obj)
            if d is not None:
                self.numbers.add(d.normalize())
        elif isinstance(obj, dict):
            for v in obj.values():
                self._numbers(v)
        elif isinstance(obj, list):
            for v in obj:
                self._numbers(v)

    def has_number(self, text: str) -> bool:
        m = re.search(r"\d[\d,]*(?:\.\d+)?", text)
        if not m:
            word = text.strip().lower()
            if word in NUMBER_WORDS:
                return re.search(r"\b" + re.escape(word) + r"\b", self.blob_low) is not None or \
                    decimal_of(NUMBER_WORDS[word]).normalize() in self.numbers
            return False
        d = decimal_of(m.group(0))
        return d is not None and d.normalize() in self.numbers

    def covers(self, occ: dict, year_hint: str) -> bool:
        kind, text = occ["kind"], occ["text"]
        if kind == "id":
            return text in self.ids
        if kind == "date":
            iso = text if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) else _iso_from_month(text, year_hint)
            return bool(iso) and iso in self.dates
        if kind in ("money", "percent", "quantity", "timestamp"):
            if kind == "timestamp":
                return text in self.blob
            return self.has_number(text)
        if kind == "duration":
            return text.lower() in self.blob_low
        if kind == "number_word":
            w = text.lower()
            if w in NUMBER_WORDS:
                return re.search(r"\b" + re.escape(w) + r"\b", self.blob_low) is not None
            return False
        return False


def _quote_span(source: str, q: dict) -> tuple[Optional[tuple[int, int]], str]:
    """Verified (start, end) span of a quote in its source, with a status note."""
    text = q.get("text") or ""
    if not text:
        return None, "empty quote"
    s, e = q.get("start"), q.get("end")
    if isinstance(s, int) and isinstance(e, int) and 0 <= s <= e <= len(source) and source[s:e] == text:
        return (s, e), "exact"
    n = source.count(text)
    if n == 1:
        i = source.find(text)
        return (i, i + len(text)), "offset_mismatch" if isinstance(s, int) else "located"
    if n > 1:
        i = source.find(text)
        return (i, i + len(text)), "ambiguous"
    return None, "not_in_source"


def _specific(reason: Any) -> bool:
    r = str(reason or "").strip().lower().rstrip(".")
    return r not in BLANKET_REASONS and len(r.split()) >= 2


def scan_case(ds, case, trace: Optional[dict], row_cells: dict, parsed: dict, texts: list[tuple[str, str, str]]) -> dict:
    """Run the omission scan for one case. Returns {status, occurrences, unaccounted, quote_issues}."""
    year_hint = case.as_of[:4]
    facts = RowFacts(row_cells, parsed, year_hint)
    # Collect coverage spans per (source_id, field)
    spans: dict[str, list[tuple[int, int, str]]] = {}
    ignored: dict[str, list[tuple[Optional[tuple[int, int]], str, str]]] = {}
    quote_issues: list[dict] = []
    src_by_key: dict[str, str] = {}
    for sid, fld, text in texts:
        src_by_key[f"{sid}|{fld}"] = text

    def keys_for(sid: str, fld: str) -> list[str]:
        out = []
        for k in src_by_key:
            ksid, kfld = k.split("|", 1)
            if fld and kfld != fld and not (fld == "question" and kfld == "question"):
                continue
            if ksid == sid or (sid and (ksid.startswith(sid + "/") or sid.startswith(ksid + "/"))):
                out.append(k)
            elif sid == "" and kfld == fld:
                out.append(k)
        return out

    for rule, item in iter_rules(trace):
        sid, fld = rule_source(rule, item)
        for k in keys_for(sid, fld):
            source = src_by_key[k]
            for q in iter_quotes(rule):
                span, note = _quote_span(source, q)
                if span is None:
                    quote_issues.append({"source": k, "rule_id": rule.get("rule_id"), "quote": q.get("text"), "issue": note})
                    continue
                if note in ("offset_mismatch", "ambiguous"):
                    quote_issues.append({"source": k, "rule_id": rule.get("rule_id"), "quote": q.get("text"), "issue": note,
                                         "claimed": [q.get("start"), q.get("end")], "actual": list(span)})
                spans.setdefault(k, []).append((span[0], span[1], f"rule:{rule.get('rule_id') or '?'}"))
    ext = step(trace, "extract") or {}
    for ans in ext.get("required_answers") or []:
        if not isinstance(ans, dict):
            continue
        q = ans.get("quote")
        if not isinstance(q, dict):
            continue
        k = f"{case.case_id}|question"
        if k not in src_by_key:
            continue
        span, note = _quote_span(src_by_key[k], q)
        if span is None:
            quote_issues.append({"source": k, "answer_id": ans.get("answer_id"), "quote": q.get("text"), "issue": note})
            continue
        if note in ("offset_mismatch", "ambiguous"):
            quote_issues.append({"source": k, "answer_id": ans.get("answer_id"), "quote": q.get("text"), "issue": note,
                                 "claimed": [q.get("start"), q.get("end")], "actual": list(span)})
        spans.setdefault(k, []).append((span[0], span[1], f"answer:{ans.get('answer_id') or '?'}"))
    for item in text_items(trace):
        sid, fld = str(item.get("source_id") or ""), str(item.get("field") or "")
        for k in keys_for(sid, fld):
            source = src_by_key[k]
            for ig in ignored_entries(item):
                reason = ig.get("reason") or ig.get("why") or ""
                qtext = ig.get("text") or ig.get("quote") or ""
                if isinstance(qtext, dict):
                    qtext = qtext.get("text") or ""
                span = None
                if qtext:
                    span, _ = _quote_span(source, {"text": qtext, "start": ig.get("start"), "end": ig.get("end")})
                elif isinstance(ig.get("start"), int) and isinstance(ig.get("end"), int):
                    span = (ig["start"], ig["end"])
                ignored.setdefault(k, []).append((span, str(reason), str(qtext)))
    occurrences: list[dict] = []
    for sid, fld, text in texts:
        k = f"{sid}|{fld}"
        for occ in literal_spans(text):
            occ = dict(occ, source_id=sid, field=fld)
            cov = None
            for a, b, label in spans.get(k, []):
                if a <= occ["start"] and occ["end"] <= b:
                    cov = label
                    break
            if cov is None and occ["kind"] != "clause" and facts.covers(occ, year_hint):
                cov = "row_fact"
            if cov is None:
                for span, reason, qtext in ignored.get(k, []):
                    inside = span is not None and span[0] <= occ["start"] and occ["end"] <= span[1]
                    if inside and _specific(reason):
                        cov = f"exclusion:{reason[:60]}"
                        break
                    if inside and not _specific(reason):
                        occ["blanket_exclusion"] = reason or "(no reason)"
            occ["covered_by"] = cov
            occurrences.append(occ)
    unaccounted = [o for o in occurrences if not o["covered_by"]]
    return {"occurrences": occurrences, "unaccounted": unaccounted, "quote_issues": quote_issues,
            "sources": len(texts)}
