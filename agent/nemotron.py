"""Single injectable adapter for the NVIDIA Nemotron chat-completions API.

Design rules (see KIRO_BUILD.md section 1):
* Every generation setting is explicit (the hosted defaults stream, reason at
  high effort and sample at temperature 1).
* The transport returns the HTTP status before anything is parsed.
* HTTP 202 is polled on the NVCF status route with the provider request ID.
  A pending invocation is never re-POSTed.
* 429 and transient 5xx responses are retried at most twice, honouring
  Retry-After, with jittered exponential backoff. 401/403 and 400/404/422 fail
  fast.
* A truncated completion (finish_reason == "length") is rejected.
* Usage is recorded for every attempt; missing usage stays unknown (None).
* Credentials, request headers and raw provider bodies are never logged or
  placed in exception messages.
"""
from __future__ import annotations

import json
import os
import random
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Protocol

import config
from budget import BudgetError, BudgetLedger, NoPaidCalls
from usage import CallRecord, UsageRecorder

# ---------------------------------------------------------------------------
# Errors (messages never contain provider bodies or credentials)
# ---------------------------------------------------------------------------


class NemotronError(Exception):
    code = "error"

    def __init__(self, message: str, *, http_status: Optional[int] = None) -> None:
        super().__init__(message)
        self.http_status = http_status


class MissingKeyError(NemotronError):
    code = "missing_key"


class AuthError(NemotronError):
    code = "auth_error"


class PayloadError(NemotronError):
    code = "payload_error"


class PendingError(NemotronError):
    code = "pending"


class TransientError(NemotronError):
    code = "transient"


class TruncatedError(NemotronError):
    code = "truncated"


class SchemaError(NemotronError):
    code = "schema_error"


class CredentialError(NemotronError):
    """Credentials could not be loaded or refreshed, so the request was never sent. Not retried: dispatch stops
    and the run can be resumed after signing in again."""
    code = "credentials"


class BudgetStop(NemotronError):
    """The budget ledger refused the attempt; nothing was sent."""
    code = "budget_stop"


class PlannedCall(NemotronError):
    """Cost-planning mode: the call was recorded, never sent."""
    code = "planned"


# ---------------------------------------------------------------------------
# Transport
# ---------------------------------------------------------------------------


@dataclass
class TransportResponse:
    status: int
    headers: dict[str, str]          # lower-case keys
    body: bytes


class Transport(Protocol):
    def post(self, url: str, headers: dict[str, str], body: dict) -> TransportResponse: ...
    def get(self, url: str, headers: dict[str, str]) -> TransportResponse: ...


class HttpxTransport:
    """Plain httpx transport with no hidden retries."""

    def __init__(self, timeout_s: float = config.REQUEST_TIMEOUT_S) -> None:
        import httpx

        self._httpx = httpx
        self._client = httpx.Client(timeout=httpx.Timeout(timeout_s, connect=20.0), follow_redirects=False)

    def _wrap(self, resp: Any) -> TransportResponse:
        return TransportResponse(status=resp.status_code, headers={k.lower(): v for k, v in resp.headers.items()}, body=resp.content)

    def post(self, url: str, headers: dict[str, str], body: dict) -> TransportResponse:
        try:
            resp = self._client.post(url, headers=headers, content=json.dumps(body, ensure_ascii=False).encode("utf-8"))
        except self._httpx.TimeoutException as exc:  # pragma: no cover - network
            raise TransientError("request timed out") from None
        except self._httpx.TransportError:  # pragma: no cover - network
            raise TransientError("network error") from None
        return self._wrap(resp)

    def get(self, url: str, headers: dict[str, str]) -> TransportResponse:
        try:
            resp = self._client.get(url, headers=headers)
        except self._httpx.TimeoutException:  # pragma: no cover - network
            raise TransientError("poll timed out") from None
        except self._httpx.TransportError:  # pragma: no cover - network
            raise TransientError("network error during poll") from None
        return self._wrap(resp)


# ---------------------------------------------------------------------------
# Credentials
# ---------------------------------------------------------------------------


def load_api_key() -> Optional[str]:
    """Prefer a nonempty process variable, then the ignored root .env file."""
    key = (os.environ.get("NVIDIA_API_KEY") or "").strip()
    if key:
        return key
    if config.ENV_FILE.exists():
        import logging

        from dotenv import dotenv_values

        prev = logging.root.manager.disable
        logging.disable(logging.CRITICAL)
        try:
            vals = dotenv_values(config.ENV_FILE, encoding="utf-8-sig", interpolate=False)
        finally:
            logging.disable(prev)
        key = (vals.get("NVIDIA_API_KEY") or "").strip()
        return key or None
    return None


# ---------------------------------------------------------------------------
# Rate limiting
# ---------------------------------------------------------------------------


class RateLimiter:
    """Sliding-window limiter on request starts per minute, plus a shared cooldown.

    When any thread receives HTTP 429, ``cooldown`` pauses every thread's next
    request start so the client backs off as a whole instead of each worker
    retrying into the same limit.
    """

    def __init__(self, rpm: Optional[int], clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep) -> None:
        self.rpm = rpm
        self.clock = clock
        self.sleep = sleep
        self._starts: list[float] = []
        self._blocked_until = 0.0
        self.cooldowns = 0
        self._lock = threading.Lock()

    def cooldown(self, seconds: float) -> None:
        with self._lock:
            until = self.clock() + max(0.0, seconds)
            if until > self._blocked_until:
                self._blocked_until = until
                self.cooldowns += 1

    def acquire(self) -> None:
        while True:
            with self._lock:
                now = self.clock()
                if now < self._blocked_until:
                    wait = self._blocked_until - now
                elif not self.rpm:
                    return
                else:
                    self._starts = [t for t in self._starts if now - t < 60.0]
                    if len(self._starts) < self.rpm:
                        self._starts.append(now)
                        return
                    wait = 60.0 - (now - self._starts[0]) + 0.05
            self.sleep(max(wait, 0.05))


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


@dataclass
class Completion:
    content: str
    parsed: Any = None
    finish_reason: Optional[str] = None
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    attempts: int = 1
    polls: int = 0
    latency_ms: int = 0
    repaired: bool = False
    settings: dict = field(default_factory=dict)

    @property
    def planning_only(self) -> bool:
        """True for planning-mode stand-ins (shadow NVIDIA results, placeholder catalogs). Never cache these."""
        return bool(self.settings.get("planning_shadow") or self.settings.get("planning_placeholder"))


_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.S)


def parse_json_content(content: str) -> Any:
    text = content.strip()
    m = _FENCE_RE.match(text)
    if m:
        text = m.group(1)
    return json.loads(text)


class NemotronClient:
    """Chat-completions client. Inject ``transport`` and ``sleep`` in tests."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        transport: Optional[Transport] = None,
        recorder: Optional[UsageRecorder] = None,
        model: str = config.MODEL,
        base_url: str = config.BASE_URL,
        status_url: str = config.STATUS_URL,
        max_retries: int = config.MAX_TRANSPORT_RETRIES,
        poll_interval_s: float = config.POLL_INTERVAL_S,
        poll_timeout_s: float = config.POLL_TIMEOUT_S,
        rpm: Optional[int] = None,
        rate_limit_backoff_s: float = config.RATE_LIMIT_BACKOFF_S,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        rng: Optional[random.Random] = None,
        run_id: str = "",
        budget: Optional[BudgetLedger] = None,
    ) -> None:
        # Without an explicit ledger the client can send nothing (default: zero paid calls).
        self.budget = budget if budget is not None else NoPaidCalls()
        self._api_key = api_key
        self.transport = transport
        self.recorder = recorder or UsageRecorder(None, run_id)
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.status_url = status_url
        self.max_retries = max_retries
        self.poll_interval_s = poll_interval_s
        self.poll_timeout_s = poll_timeout_s
        self.sleep = sleep
        self.clock = clock
        self.rng = rng or random.Random(12345)
        self.limiter = RateLimiter(rpm, clock=clock, sleep=sleep)
        self.rate_limit_backoff_s = rate_limit_backoff_s
        self.run_id = run_id

    # -- provider hooks (overridden by the Bedrock clients in bedrock.py) -----
    provider = "nvidia"

    @property
    def settings(self) -> dict:
        """Generation settings that change outputs; part of every cache key."""
        return {"provider": self.provider, **config.GENERATION_DEFAULTS}

    def max_tokens_for(self, task: str) -> int:
        return config.MAX_TOKENS.get(task, 1024)

    def cache_identity(self, task: str) -> Optional[dict]:
        """Provider identity for cache keys. None keeps the legacy NVIDIA identity (and its provenance)."""
        return None

    def _url(self) -> str:
        return self.base_url + config.CHAT_PATH

    # -- plumbing -----------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        if not self._api_key:
            raise MissingKeyError("NVIDIA_API_KEY is not set")
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _transport(self) -> Transport:
        if self.transport is None:
            self.transport = HttpxTransport()
        return self.transport

    def build_body(self, messages: list[dict], *, max_tokens: int, schema: Optional[dict] = None, schema_name: str = "result") -> dict:
        body: dict[str, Any] = {
            "model": self.model,
            **config.GENERATION_DEFAULTS,
            "max_tokens": int(max_tokens),
            "messages": messages,
        }
        if schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "strict": True, "schema": schema},
            }
        return body

    def reserve_messages(self, messages: list[dict], schema: Optional[dict] = None, schema_name: str = "result") -> list[dict]:
        """Messages as counted for the reservation bound. A response schema can be billed as input, so it is
        always included (conservative); providers that put it in the prompt override this with the exact text."""
        if schema is None:
            return messages
        return list(messages) + [{"role": "system", "content": json.dumps(schema, separators=(",", ":"))}]

    @staticmethod
    def normalize_usage(usage: Optional[dict]) -> Optional[dict]:
        """OpenAI-style usage -> {prompt_tokens, completion_tokens, reasoning_tokens, cached_tokens, cache_write_tokens}.

        Reasoning tokens are reported inside completion_tokens; they are kept for
        reporting and never added a second time.
        """
        if not usage:
            return None
        pdet = usage.get("prompt_tokens_details") or {}
        cdet = usage.get("completion_tokens_details") or {}
        return {
            "served_tier": usage.get("served_tier"),
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "reasoning_tokens": cdet.get("reasoning_tokens") if isinstance(cdet, dict) else None,
            "cached_tokens": pdet.get("cached_tokens") if isinstance(pdet, dict) else None,
            "cache_write_tokens": pdet.get("cache_write_tokens") if isinstance(pdet, dict) else None,
        }

    def _record(self, task: str, kind: str, outcome: str, *, status: Optional[int], attempt: int,
                usage: Optional[dict] = None, latency_ms: Optional[int] = None, case_id: Optional[str] = None, note: str = "") -> None:
        u = self.normalize_usage(usage) or {}
        self.recorder.record(CallRecord(task=task, kind=kind, outcome=outcome, model=self.model, http_status=status,
                                        attempt=attempt, prompt_tokens=u.get("prompt_tokens"), completion_tokens=u.get("completion_tokens"),
                                        cached_prompt_tokens=u.get("cached_tokens"), reasoning_tokens=u.get("reasoning_tokens"),
                                        cache_write_tokens=u.get("cache_write_tokens"), requested_tier=getattr(self, "tier", None),
                                        served_tier=u.get("served_tier"),
                                        provider=self.provider, latency_ms=latency_ms, run_id=self.run_id, case_id=case_id, note=note))

    def _reserve(self, task: str, body: dict, max_tokens: int, case_id: Optional[str]):
        try:
            return self.budget.reserve(self.provider, self.model, task, body.get("messages") or [], max_tokens, body=body)
        except BudgetError as exc:
            self._record(task, "refused", exc.code, status=None, attempt=0, case_id=case_id, note=str(exc))
            raise BudgetStop(str(exc)) from None

    def _settle(self, res, status: Optional[int], usage: Optional[dict]) -> None:
        if res is not None:
            self.budget.settle(res, http_status=status, usage=self.normalize_usage(usage))

    def _backoff(self, attempt: int, retry_after: Optional[str], rate_limited: bool = False) -> float:
        if retry_after:
            try:
                return min(float(retry_after), 120.0)
            except ValueError:
                pass
        base = (self.rate_limit_backoff_s if rate_limited else 2.0) * (2 ** (attempt - 1))
        return base + self.rng.uniform(0, base)

    def _parse_success(self, resp: TransportResponse) -> tuple[str, Optional[str], Optional[dict]]:
        try:
            data = json.loads(resp.body.decode("utf-8"))
            choice = data["choices"][0]
            content = choice["message"].get("content")
            finish = choice.get("finish_reason")
        except (ValueError, KeyError, IndexError, TypeError, UnicodeDecodeError):
            raise TransientError("malformed completion body", http_status=resp.status) from None
        if content is None:
            content = ""
        usage = data.get("usage") if isinstance(data, dict) else None
        return content, finish, usage if isinstance(usage, dict) else None

    def _poll(self, task: str, request_id: str, attempt: int, case_id: Optional[str]) -> tuple[TransportResponse, int]:
        url = self.status_url.format(request_id=request_id)
        deadline = self.clock() + self.poll_timeout_s
        polls = 0
        while True:
            if self.clock() > deadline:
                raise PendingError("pending invocation did not complete before the poll timeout", http_status=202)
            self.sleep(self.poll_interval_s)
            t0 = self.clock()
            resp = self._transport().get(url, {**self._headers(), "NVCF-POLL-SECONDS": "5"})
            polls += 1
            if resp.status == 202:
                self._record(task, "poll", "pending", status=202, attempt=attempt, latency_ms=int((self.clock() - t0) * 1000), case_id=case_id)
                continue
            self._record(task, "poll", "ok" if resp.status == 200 else "error", status=resp.status, attempt=attempt,
                         latency_ms=int((self.clock() - t0) * 1000), case_id=case_id)
            return resp, polls

    # -- public API ---------------------------------------------------------
    def complete(self, task: str, messages: list[dict], *, max_tokens: Optional[int] = None, schema: Optional[dict] = None,
                 schema_name: str = "result", case_id: Optional[str] = None) -> Completion:
        """One logical request. Every POST attempt (including transport retries) reserves budget first."""
        max_tokens = int(max_tokens or self.max_tokens_for(task))
        body = self.build_body(messages, max_tokens=max_tokens, schema=schema, schema_name=schema_name)
        url = self._url()
        attempt = 0
        polls_total = 0
        settings = {k: v for k, v in body.items() if k not in ("messages", "system")}
        while True:
            attempt += 1
            # Check the latest budget after any rate-limit wait, immediately before the POST.
            self.limiter.acquire()
            res = self._reserve(task, body, max_tokens, case_id)
            t0 = self.clock()
            try:
                resp = self._transport().post(url, self._headers(), body)
            except CredentialError as exc:
                # Signing failed before anything was sent: no charge, and a resumable stop for every worker.
                if res is not None:
                    self.budget.settle(res, http_status=None, usage=None, sent=False, stop="credentials_unavailable")
                self._record(task, "not_sent", "credentials", status=None, attempt=attempt,
                             latency_ms=int((self.clock() - t0) * 1000), case_id=case_id, note=f"not sent: {exc}")
                raise
            except TransientError as exc:
                self._settle(res, None, None)        # sent, no response: stays charged at its bound
                self._record(task, "generation", "retry" if attempt <= self.max_retries else "error", status=None, attempt=attempt,
                             latency_ms=int((self.clock() - t0) * 1000), case_id=case_id, note=str(exc))
                if attempt <= self.max_retries:
                    self.sleep(self._backoff(attempt, None))
                    continue
                raise
            latency = int((self.clock() - t0) * 1000)
            status = resp.status
            if status == 202:
                request_id = resp.headers.get("nvcf-reqid")
                self._record(task, "generation", "pending", status=202, attempt=attempt, latency_ms=latency, case_id=case_id)
                if not request_id:
                    self._settle(res, None, None)
                    raise PendingError("HTTP 202 without a provider request ID; not re-posting", http_status=202)
                try:
                    resp, polls = self._poll(task, request_id, attempt, case_id)
                except NemotronError:
                    self._settle(res, None, None)
                    raise
                polls_total += polls
                status = resp.status
                latency = int((self.clock() - t0) * 1000)
                if status == 200:
                    try:
                        content, finish, usage = self._parse_success(resp)
                    except TransientError:
                        self._settle(res, 200, None)
                        raise
                    self._settle(res, 200, usage)
                    self._record(task, "generation", "ok" if finish != "length" else "truncated", status=200, attempt=attempt,
                                 usage=usage, latency_ms=latency, case_id=case_id, note="result via poll")
                    if finish == "length":
                        raise TruncatedError("completion truncated at max_tokens", http_status=200)
                    return self._completion(content, finish, usage, attempt, polls_total, latency, settings)
                self._settle(res, status, None)
                # A pending invocation is never re-posted.
                raise PendingError(f"poll ended with HTTP {status}; not re-posting", http_status=status)
            if status == 200:
                try:
                    content, finish, usage = self._parse_success(resp)
                except TransientError:
                    self._settle(res, 200, None)
                    self._record(task, "generation", "retry" if attempt <= self.max_retries else "error", status=200, attempt=attempt,
                                 latency_ms=latency, case_id=case_id, note="malformed body")
                    if attempt <= self.max_retries:
                        self.sleep(self._backoff(attempt, None))
                        continue
                    raise
                self._settle(res, 200, usage)
                if self.budget.stopped_reason in {"tier_unverified", "reservation_exceeded", "budget_exceeded", "usage_unknown"}:
                    reason = self.budget.stopped_reason
                    self._record(task, "generation", "error", status=200, attempt=attempt, usage=usage, latency_ms=latency,
                                 case_id=case_id, note=reason)
                    raise BudgetStop(f"accounting stopped dispatch: {reason}")
                if finish == "length":
                    self._record(task, "generation", "truncated", status=200, attempt=attempt, usage=usage, latency_ms=latency, case_id=case_id)
                    raise TruncatedError("completion truncated at max_tokens", http_status=200)
                self._record(task, "generation", "ok", status=200, attempt=attempt, usage=usage, latency_ms=latency, case_id=case_id,
                             note="" if usage else "usage missing")
                return self._completion(content, finish, usage, attempt, polls_total, latency, settings)
            self._settle(res, status, None)
            if status in (401, 403):
                self._record(task, "generation", "auth_error", status=status, attempt=attempt, latency_ms=latency, case_id=case_id)
                raise AuthError(f"provider rejected credentials (HTTP {status})", http_status=status)
            if status in (400, 404, 413, 422, 424):
                self._record(task, "generation", "payload_error", status=status, attempt=attempt, latency_ms=latency, case_id=case_id)
                raise PayloadError(f"provider rejected the request payload (HTTP {status})", http_status=status)
            if status == 429 or 500 <= status < 600:
                retryable = attempt <= self.max_retries
                self._record(task, "generation", "retry" if retryable else "error", status=status, attempt=attempt, latency_ms=latency, case_id=case_id)
                wait = self._backoff(attempt, resp.headers.get("retry-after"), rate_limited=status == 429)
                if status == 429:
                    self.limiter.cooldown(wait)     # every worker pauses, not just this one
                if retryable:
                    self.sleep(wait)
                    continue
                raise TransientError(f"provider unavailable after retries (HTTP {status})", http_status=status)
            self._record(task, "generation", "error", status=status, attempt=attempt, latency_ms=latency, case_id=case_id)
            raise NemotronError(f"unexpected HTTP {status}", http_status=status)

    def _completion(self, content: str, finish: Optional[str], usage: Optional[dict], attempts: int, polls: int, latency: int,
                    settings: dict) -> Completion:
        u = self.normalize_usage(usage) or {}
        return Completion(content=content, finish_reason=finish, prompt_tokens=u.get("prompt_tokens"),
                          completion_tokens=u.get("completion_tokens"), attempts=attempts, polls=polls, latency_ms=latency,
                          settings=settings)

    def complete_json(self, task: str, messages: list[dict], schema: dict, *, schema_name: str = "result",
                      max_tokens: Optional[int] = None, validate: Optional[Callable[[Any], list[str]]] = None,
                      case_id: Optional[str] = None, allow_repair: bool = True) -> Completion:
        """Structured call with JSON Schema validation and at most one targeted repair.

        ``validate`` may return extra semantic errors (e.g. quotes missing from
        the source). The repair turn sends only the error list back. A truncated
        answer is rejected; the token cap is never raised automatically.
        """
        import jsonschema

        max_tokens = int(max_tokens or self.max_tokens_for(task))
        comp = self.complete(task, messages, max_tokens=max_tokens, schema=schema, schema_name=schema_name, case_id=case_id)
        errors = self._check(comp, schema, validate, jsonschema)
        if not errors:
            return comp
        if not allow_repair:
            raise SchemaError("; ".join(errors[:5]))
        repair_messages = list(messages) + [
            {"role": "assistant", "content": comp.content},
            {"role": "user", "content": "Your JSON failed validation. Fix only these problems and return the complete corrected JSON:\n- " + "\n- ".join(errors[:12])},
        ]
        comp2 = self.complete(task + ".repair", repair_messages, max_tokens=max_tokens, schema=schema, schema_name=schema_name, case_id=case_id)
        comp2.repaired = True
        errors2 = self._check(comp2, schema, validate, jsonschema)
        if errors2:
            raise SchemaError("; ".join(errors2[:5]))
        return comp2

    @staticmethod
    def _check(comp: Completion, schema: dict, validate: Optional[Callable[[Any], list[str]]], jsonschema: Any) -> list[str]:
        try:
            parsed = parse_json_content(comp.content)
        except ValueError:
            return ["response was not valid JSON"]
        errs = [f"{'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}" for e in jsonschema.Draft202012Validator(schema).iter_errors(parsed)]
        if errs:
            return errs
        comp.parsed = parsed
        if validate:
            return list(validate(parsed))
        return []
