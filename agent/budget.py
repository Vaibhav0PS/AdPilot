"""Durable per-run inference ledger. Reserve at Standard before dispatch.

A local estimate is a spending guard, not a guarantee of the provider invoice.
"""
from __future__ import annotations

import base64
import io
import json
import math
import os
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

import config


class BudgetError(Exception):
    """Base class; never retried."""
    code = "budget"


class BudgetExhausted(BudgetError):
    code = "budget_exhausted"


class CallCapReached(BudgetError):
    code = "call_cap_reached"


class PriceUnknown(BudgetError):
    code = "price_unknown"


class LiveNotAuthorized(BudgetError):
    code = "live_not_authorized"


class UnsafeInput(BudgetError):
    code = "unbounded_input"


def micro_usd(x: float) -> int:
    return int(math.ceil(round(x * 1_000_000, 6)))


@dataclass(frozen=True)
class Reservation:
    rid: str
    provider: str
    model: str
    task: str
    reserved_micro: int
    input_tokens_bound: int
    output_tokens_bound: int
    images: int


def _image_allowance(data: str) -> int:
    """Only inline single-frame input within the project's image limits is supported."""
    from PIL import Image
    try:
        raw = base64.b64decode(data, validate=True)
        with Image.open(io.BytesIO(raw)) as img:
            w, h = img.size
            if (max(w, h) > 1024 or min(w, h) < 1 or max(w, h) > 9 * min(w, h)
                    or getattr(img, "n_frames", 1) != 1 or img.format not in {"JPEG", "PNG", "WEBP", "GIF"}):
                raise UnsafeInput("unsupported image geometry or format")
            img.verify()
    except (ValueError, OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise UnsafeInput("invalid image, cannot estimate token cost") from exc
    # Nova 2 image guide uses a short side of at least 896 and ~1 token/784 px.
    # Reserve ~2x that density after resizing, with a minimum and framing margin.
    side = max(896, min(w, h))
    pixels = side * side * max(w, h) / min(w, h)
    return max(config.RESERVE_TOKENS_PER_IMAGE, math.ceil(pixels / 384) + 256)


def estimate_input_tokens(messages: list[dict], *, body: Optional[dict] = None) -> tuple[int, int]:
    """Price UTF-8 wire text including schema, instructions and repair history.

    Encoded image bytes are replaced by visual token allowances. Rounding up
    to 512 tokens gives extra room for chat framing and small payload changes.
    """
    images = visual = 0

    def strip(value):
        nonlocal images, visual
        if isinstance(value, list):
            return [strip(item) for item in value]
        if not isinstance(value, dict):
            return value
        if "image" in value and isinstance(value["image"], dict) and "source" in value["image"]:
            data = value["image"]["source"].get("bytes", "")
        elif value.get("type") == "image_url" and "image_url" in value:
            url = value["image_url"]["url"]
            if not url.startswith("data:image/") or ";base64," not in url:
                raise UnsafeInput("only inline images can be bounded")
            data = url.split(";base64,", 1)[1]
        else:
            return {k: strip(v) for k, v in value.items()}
        visual += _image_allowance(data)
        images += 1
        return {"image": ""}

    wire = strip(body if body is not None else {"messages": messages})
    text_bytes = len(json.dumps(wire, ensure_ascii=False).encode("utf-8"))
    return 512 * math.ceil(text_bytes / 512) + config.RESERVE_REQUEST_OVERHEAD_TOKENS + visual, images


def price_for(model: str, tier: str = "standard", region: str = config.AWS_REGION) -> dict:
    if model != config.MODEL and region != "ap-south-1":
        raise PriceUnknown(f"unpriced source region {region}")
    if tier == "standard":
        p = config.PRICES.get(model)
    else:
        p = config.NOVA_RATES.get(tier) if model == config.NOVA_MODEL else None
    if not p or p.get("input") is None or p.get("output") is None:
        raise PriceUnknown(f"no {tier} rate for {model}")
    return p


def upper_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    p = price_for(model)
    in_rate = max(p["input"], p.get("cache_write") or 0.0)
    return (input_tokens * in_rate + output_tokens * p["output"]) / 1_000_000


def actual_cost_usd(model: str, prompt_tokens: int, completion_tokens: int, cached_tokens: int = 0,
                    cache_write_tokens: int = 0, *, tier: str = "standard", rate: Optional[dict] = None) -> float:
    """Reasoning tokens are included in completion_tokens. Historical runs use the saved rate."""
    p = rate if rate is not None else price_for(model, tier)
    cached = max(0, min(cached_tokens or 0, prompt_tokens))
    writes = max(0, min(cache_write_tokens or 0, prompt_tokens - cached))
    fresh = prompt_tokens - cached - writes
    return (fresh * p["input"] + cached * (p.get("cache_read") or 0.0) + writes * (p.get("cache_write") or 0.0)
            + completion_tokens * p["output"]) / 1_000_000


@contextmanager
def _file_lock(path):
    """Serialize the short read-check-append transaction across processes."""
    if path is None:
        yield
        return
    with open(str(path) + ".lock", "a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        # Closing the handle releases the OS lock, including on exceptions.
        yield


RESUMABLE_STOPS = frozenset({"credentials_unavailable"})


class BudgetLedger:
    def __init__(self, path: Optional[Path], budget_usd: float = 0.0, max_calls: int = 0, *,
                 nova_tier: str = "standard") -> None:
        self.path = Path(path) if path else None
        if nova_tier not in config.NOVA_RATES or not math.isfinite(budget_usd):
            raise LiveNotAuthorized("invalid tier or budget")
        self.nova_tier = nova_tier
        self.budget_micro = max(0, int(Decimal(str(budget_usd)) * 1_000_000))
        self.max_calls = int(max_calls or 0)
        self._lock = threading.Lock()
        self._offset = 0
        self._open: dict[str, Reservation] = {}
        self.calls = self.spent_micro = self.unknown_usage = 0
        self.refusals: dict[str, int] = {}
        self.stopped_reason: Optional[str] = None
        self.served_tiers: dict[str, int] = {}
        self._policy = {"budget_micro": self.budget_micro, "max_calls": self.max_calls, "nova_tier": nova_tier,
                        "rate_version": config.AWS_RATE_VERSION}
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._transaction():
                if not self._offset:
                    self._append({"event": "authorization", **self._policy})

    @contextmanager
    def _transaction(self):
        with self._lock, _file_lock(self.path):
            if self.path and self.path.exists():
                with self.path.open("rb") as f:
                    if os.fstat(f.fileno()).st_size < self._offset:
                        raise BudgetError("ledger truncated")
                    f.seek(self._offset)
                    for line in f:
                        if not line.endswith(b"\n"):
                            raise BudgetError("incomplete ledger event")
                        event = json.loads(line)
                        if self._offset == 0 and event["event"] != "authorization":
                            raise BudgetError("legacy ledger without pinned authorization cannot resume")
                        self._apply(event)
                        self._offset = f.tell()
            elif self._offset:
                raise BudgetError("ledger missing")
            yield

    def _append(self, event: dict) -> None:
        if self.path:
            data = (json.dumps(dict(event, ts=time.time()), sort_keys=True) + "\n").encode()
            with self.path.open("ab") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
                self._offset = f.tell()
        self._apply(event)

    def _apply(self, e):
        kind = e["event"]
        if kind == "authorization":
            if any(e.get(k) != v for k, v in self._policy.items()):
                raise LiveNotAuthorized("run limits, tier or price version changed. Use a separately authorized run")
        elif kind == "reserve":
            self.calls += 1
            self._open[e["rid"]] = Reservation(**{k: e[k] for k in Reservation.__dataclass_fields__})
        elif kind == "settle":
            self._open.pop(e["rid"])
            self.spent_micro += e["actual_micro"]
            self.unknown_usage += int(e["usage_unknown"])
            if e.get("served_tier"):
                t = e["served_tier"]
                self.served_tiers[t] = self.served_tiers.get(t, 0) + 1
        elif kind == "stop":
            why = e["stop"]
            self.refusals[why] = self.refusals.get(why, 0) + 1
        elif kind == "resume":
            # Only stops that do not concern spending (credentials) can be lifted, and only by an explicit resume.
            if self.stopped_reason in RESUMABLE_STOPS:
                self.stopped_reason = None
            return
        else:
            raise BudgetError("unknown ledger event")
        self.stopped_reason = self.stopped_reason or e.get("stop")

    def resume(self) -> Optional[str]:
        """Lift a resumable stop (``--resume`` after signing in again). Returns the stop that was lifted."""
        with self._transaction():
            why = self.stopped_reason
            if why in RESUMABLE_STOPS:
                self._append({"event": "resume", "cleared": why})
                return why
            return None

    def open_reservations(self) -> list[Reservation]:
        with self._transaction():
            return list(self._open.values())

    @property
    def open_micro(self) -> int:
        return sum(r.reserved_micro for r in self._open.values())

    def committed_usd(self) -> float:
        return self.snapshot()["committed_usd"]

    def snapshot(self) -> dict[str, Any]:
        with self._transaction():
            committed = self.spent_micro + self.open_micro
            return {"budget_usd": self.budget_micro / 1e6, "max_calls": self.max_calls, "calls": self.calls,
                    "spent_usd": self.spent_micro / 1e6, "open_reservations": len(self._open),
                    "open_reserved_usd": self.open_micro / 1e6, "committed_usd": committed / 1e6,
                    "remaining_usd": max(0, self.budget_micro - committed) / 1e6,
                    "usage_unknown": self.unknown_usage, "refusals": dict(self.refusals),
                    "nova_tier": self.nova_tier, "served_tiers": dict(self.served_tiers),
                    "stopped_reason": self.stopped_reason}

    def reserve(self, provider: str, model: str, task: str, messages: list[dict], max_output_tokens: int,
                *, body: Optional[dict] = None) -> Reservation:
        with self._transaction():
            if self.stopped_reason:
                error = {"budget_exhausted": BudgetExhausted, "call_cap_reached": CallCapReached}
                raise error.get(self.stopped_reason, BudgetError)(f"dispatch stopped: {self.stopped_reason}")
            if self.budget_micro <= 0 or self.max_calls <= 0:
                raise LiveNotAuthorized("live inference needs a positive --budget-usd and --max-calls")
            try:
                if self.calls >= self.max_calls:
                    raise CallCapReached(f"call cap {self.max_calls} reached")
                if max_output_tokens < 0:
                    raise UnsafeInput("negative completion limit")
                in_tok, images = estimate_input_tokens(messages, body=body)
                cost = micro_usd(upper_cost_usd(model, in_tok, int(max_output_tokens)))
                if self.spent_micro + self.open_micro + cost > self.budget_micro:
                    raise BudgetExhausted(f"reserving ${cost / 1e6:.6f} would exceed the ${self.budget_micro / 1e6:.6f} budget")
            except BudgetError as exc:
                self._append({"event": "stop", "stop": exc.code})
                raise
            r = Reservation(uuid.uuid4().hex, provider, model, task, cost, in_tok, int(max_output_tokens), images)
            self._append({"event": "reserve", **asdict(r)})
            return r

    def settle(self, r: Reservation, *, http_status: Optional[int], usage: Optional[dict], sent: bool = True,
               stop: Optional[str] = None, note: Optional[str] = None) -> int:
        """Only the original in-flight reservation can be settled, even after a stop.

        ``sent=False`` is for an attempt that failed before any byte reached the provider (for example request
        signing); it costs nothing. ``stop`` records a dispatch stop with the settlement.
        """
        with self._transaction():
            if r.rid not in self._open:
                return 0
            r = self._open[r.rid]
            if not sent:
                self._append({"event": "settle", "rid": r.rid, "http_status": None, "actual_micro": 0,
                              "usage_unknown": False, "served_tier": None, "stop": stop, "sent": False,
                              "note": note, "usage": None})
                return 0
            u = usage or {}
            unknown = False
            served = None
            cost = 0
            if http_status == 200:
                required = (u.get("prompt_tokens"), u.get("completion_tokens"))
                counts = required + (u.get("cached_tokens") or 0, u.get("cache_write_tokens") or 0)
                if all(type(x) is int and x >= 0 for x in counts) and sum(counts[2:]) <= counts[0]:
                    tier = "standard"
                    if r.model == config.NOVA_MODEL:
                        served = u.get("served_tier", "default" if self.nova_tier == "standard" else None)
                        expected = "flex" if self.nova_tier == "flex" else "default"
                        if served != expected:
                            stop, unknown = "tier_unverified", True
                        else:
                            tier = self.nova_tier
                    cost = micro_usd(actual_cost_usd(r.model, *counts, tier=tier))
                    if cost > r.reserved_micro:
                        stop = stop or "reservation_exceeded"
                    if unknown:
                        cost = max(cost, r.reserved_micro)
                else:
                    cost, unknown = r.reserved_micro, True
                    if r.model == config.NOVA_MODEL and self.nova_tier == "flex":
                        stop = "tier_unverified" if not u.get("served_tier") else "usage_unknown"
            elif http_status is None or http_status == 202:
                cost, unknown = r.reserved_micro, True
            elif r.model == config.NOVA_MODEL and http_status in (400, 401, 403, 404, 422):
                stop = "route_rejected"
            if self.spent_micro + self.open_micro - r.reserved_micro + cost > self.budget_micro:
                stop = stop or "budget_exceeded"
            self._append({"event": "settle", "rid": r.rid, "http_status": http_status, "actual_micro": cost,
                          "usage_unknown": unknown, "served_tier": served, "stop": stop, "note": note,
                          "usage": {k: u.get(k) for k in ("prompt_tokens", "completion_tokens", "reasoning_tokens",
                                                          "cached_tokens", "cache_write_tokens")} if usage else None})
            return cost


class NoPaidCalls(BudgetLedger):
    """Ledger used whenever live inference was not explicitly authorized."""

    def __init__(self, nova_tier: str = "standard") -> None:
        super().__init__(None, 0.0, 0, nova_tier=nova_tier)
