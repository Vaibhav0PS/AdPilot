"""Shared helpers for the independent evaluator (standard library only).

Nothing here imports the production agent. Money is integer cents, ratios are
``fractions.Fraction`` and rate checks use integer cross-multiplication.
"""
from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import Any, Iterable, Optional

EVALUATOR_VERSION = "ev-1.5.0"

OUTPUT_HEADER = [
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
]
JSON_COLUMNS = [c for c in OUTPUT_HEADER if c.endswith("_json")]

# Check statuses, from best to worst. "skip" never affects a verdict.
PASS, WARN, REVIEW, FAIL, SKIP, INFO = "pass", "warn", "review", "fail", "skip", "info"
VERDICTS = ("pass", "pass_with_warnings", "needs_review", "fail")

ID_RE = re.compile(
    r"\b(?:ad-limit|outcome-report|secondary-report|video-segment|ab-test|ad|delivery|scope|case|campaign|arm)_\d+\b"
)


def num_key(identifier: str) -> tuple:
    """Sort key for IDs like ``outcome-report_12`` (prefix, number)."""
    m = re.search(r"(\d+)$", identifier or "")
    return ((identifier or "").rsplit("_", 1)[0], int(m.group(1)) if m else -1)


def id_prefix(identifier: str) -> str:
    return (identifier or "").rsplit("_", 1)[0]


# ---------------------------------------------------------------------------
# Money and numbers
# ---------------------------------------------------------------------------

def decimal_of(value: Any) -> Optional[Decimal]:
    """Exact decimal for an int, float (via its shortest repr), Decimal or numeric string."""
    if value is None or isinstance(value, bool):
        return None
    try:
        if isinstance(value, Decimal):
            d = value
        elif isinstance(value, int):
            d = Decimal(value)
        elif isinstance(value, float):
            d = Decimal(repr(value))
        elif isinstance(value, str):
            s = value.strip().replace(",", "")
            if s.startswith("$"):
                s = s[1:]
            if not s:
                return None
            d = Decimal(s)
        else:
            return None
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite():
        return None
    return d


def cents_of(value: Any) -> tuple[Optional[int], str]:
    """(cents, problem). problem is '' when the value is an exact amount of cents."""
    d = decimal_of(value)
    if d is None:
        return None, "not a finite number"
    c = d * 100
    if c != c.to_integral_value():
        return int(c), "more than two decimal places"
    return int(c), ""


def usd(cents: Optional[int]) -> str:
    if cents is None:
        return "n/a"
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}${cents // 100}.{cents % 100:02d}"


def fraction_of(value: Any) -> Optional[Fraction]:
    d = decimal_of(value)
    return None if d is None else Fraction(d)


def pct(numerator: int, denominator: int) -> Fraction:
    return Fraction(100 * numerator, denominator)


def meets_limit(numerator: Optional[int], denominator: Optional[int], operator: str, limit_pct: Fraction) -> Optional[bool]:
    """Inclusive limit check by integer cross-multiplication.

    numerator/denominator <= p/(100q)  <=>  100*q*numerator <= p*denominator
    """
    if numerator is None or denominator is None or denominator <= 0:
        return None
    p, q = limit_pct.numerator, limit_pct.denominator
    lhs, rhs = 100 * q * numerator, p * denominator
    op = (operator or "").strip()
    if op in ("<=", "≤"):
        return lhs <= rhs
    if op in (">=", "≥"):
        return lhs >= rhs
    if op == "<":
        return lhs < rhs
    if op == ">":
        return lhs > rhs
    return None


def close_to(reported: Any, exact: Fraction, tol: Fraction = Fraction(1, 200)) -> bool:
    """True when a reported display value is within half a cent/point of the exact value."""
    f = fraction_of(reported)
    return f is not None and abs(f - exact) <= tol


def is_two_dp(reported: Any) -> bool:
    d = decimal_of(reported)
    return d is not None and (d * 100) == (d * 100).to_integral_value()


def fmt_frac(x: Optional[Fraction], places: int = 4) -> str:
    if x is None:
        return "null"
    if x.denominator == 1:
        return str(x.numerator)
    return f"{x.numerator}/{x.denominator}≈{float(x):.{places}f}"


# ---------------------------------------------------------------------------
# JSON / hashing
# ---------------------------------------------------------------------------

def _reject_constant(name: str):
    raise ValueError(f"non-standard JSON constant {name}")


def strict_json_loads(text: str) -> Any:
    return json.loads(text, parse_constant=_reject_constant)


def compact_dumps(obj: Any, ensure_ascii: bool = False, sort_keys: bool = False) -> str:
    return json.dumps(obj, ensure_ascii=ensure_ascii, separators=(",", ":"), sort_keys=sort_keys, allow_nan=False)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def jsonable(obj: Any) -> Any:
    """Make evaluator results JSON-safe (Fractions become 'n/d' strings)."""
    if isinstance(obj, Fraction):
        return f"{obj.numerator}/{obj.denominator}" if obj.denominator != 1 else obj.numerator
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [jsonable(v) for v in obj]
    return obj


# ---------------------------------------------------------------------------
# Timestamps in creative references ("00:03–00:04", "00:04–00:07.8", "3–4s", "2.03 s")
# ---------------------------------------------------------------------------

_DASH = r"\s*(?:–|—|-|to)\s*"
_MMSS = r"(\d{1,2}):(\d{2}(?:\.\d+)?)"
_SECS = r"(\d+(?:\.\d+)?)"
RANGE_MMSS_RE = re.compile(_MMSS + _DASH + _MMSS)
RANGE_SECS_RE = re.compile(r"(?<![\d:.])" + _SECS + _DASH + _SECS + r"\s*(?:s|sec|secs|seconds)\b")
POINT_MMSS_RE = re.compile(r"(?<![\d:])" + _MMSS + r"(?![\d:])")
POINT_SECS_RE = re.compile(r"(?<![\d:.])" + _SECS + r"\s*(?:s|sec|secs|seconds)\b")


def _ms(minutes: str, seconds: str) -> int:
    return int(round((int(minutes) * 60 + float(seconds)) * 1000))


def time_ranges(text: str) -> list[tuple[int, int, str]]:
    """Time ranges (start_ms, end_ms, literal) mentioned in a creative reference."""
    out: list[tuple[int, int, str]] = []
    if not text:
        return out
    taken: list[tuple[int, int]] = []
    for m in RANGE_MMSS_RE.finditer(text):
        out.append((_ms(m.group(1), m.group(2)), _ms(m.group(3), m.group(4)), m.group(0)))
        taken.append(m.span())
    for m in RANGE_SECS_RE.finditer(text):
        if any(a <= m.start() < b for a, b in taken):
            continue
        out.append((int(round(float(m.group(1)) * 1000)), int(round(float(m.group(2)) * 1000)), m.group(0)))
        taken.append(m.span())
    for m in POINT_MMSS_RE.finditer(text):
        if any(a <= m.start() < b for a, b in taken):
            continue
        t = _ms(m.group(1), m.group(2))
        out.append((t, t, m.group(0)))
    for m in POINT_SECS_RE.finditer(text):
        if any(a <= m.start() < b for a, b in taken):
            continue
        t = int(round(float(m.group(1)) * 1000))
        out.append((t, t, m.group(0)))
    return out


def iter_strings(obj: Any) -> Iterable[str]:
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from iter_strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from iter_strings(v)


def result(check: str, area: str, status: str, reason: str, recomputed: Any = None, **extra: Any) -> dict:
    """One executed check. ``area`` is evidence | reasoning | decision | format | trace."""
    out = {"check": check, "area": area, "status": status, "reason": reason}
    if recomputed is not None:
        out["recomputed"] = jsonable(recomputed)
    for k, v in extra.items():
        out[k] = jsonable(v)
    return out
