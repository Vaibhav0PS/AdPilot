"""Model routing, live client construction and the no-network cost planner.

* ``ModelRouter`` sends ``vision.*`` tasks to the vision client and every
  other task to the text client. There is no automatic escalation: a failed
  call leaves the fact unresolved; it never moves to a more expensive model.
* ``build_live_router`` is the only place that creates clients able to reach a
  provider. It needs an explicit budget ledger with a positive budget and call
  cap (``main.py --live --budget-usd X --max-calls N``).
* ``PlanningClient`` has the same identity (model, settings, token caps, cache
  keys) as the live client it stands for, records every request it would have
  sent with a conservative token bound, and raises ``PlannedCall``. It has no
  transport, so it cannot send anything. For counting dependent work only, it
  can answer an extraction from a validated NVIDIA-provenance result in a
  read-only shadow cache, and a scene-catalog request with an empty
  placeholder catalog. Plan runs are labelled, never publish and write no
  submission CSV.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from typing import Any, Optional

import config
from budget import BudgetLedger, NoPaidCalls, estimate_input_tokens
from nemotron import Completion, NemotronClient, PlannedCall, load_api_key
from usage import CallRecord, UsageRecorder


class ModelRouter:
    def __init__(self, text: Any, vision: Any, recorder: UsageRecorder) -> None:
        self.text = text
        self.vision = vision
        self.recorder = recorder

    def pick(self, task: str) -> Any:
        return self.vision if task.startswith("vision") else self.text

    @property
    def model(self) -> str:
        return self.text.model

    def model_for(self, task: str) -> str:
        return self.pick(task).model

    def cache_identity(self, task: str) -> Optional[dict]:
        fn = getattr(self.pick(task), "cache_identity", None)
        return fn(task) if callable(fn) else None

    def complete_json(self, task: str, messages: list[dict], schema: dict, **kw: Any) -> Completion:
        return self.pick(task).complete_json(task, messages, schema, **kw)

    def complete(self, task: str, messages: list[dict], **kw: Any) -> Completion:
        return self.pick(task).complete(task, messages, **kw)

    def describe(self) -> dict:
        return {"text": {"provider": getattr(self.text, "provider", "?"), "model": self.text.model},
                "vision": {"provider": getattr(self.vision, "provider", "?"), "model": self.vision.model}}


def _client_class(provider: str):
    if provider == "nova":
        from bedrock import NovaClient
        return NovaClient
    if provider == "ergo":
        from bedrock import ErgoClient
        return ErgoClient
    if provider == "nvidia":
        return NemotronClient
    raise ValueError(f"unknown provider {provider!r}")


def make_client(provider: str, *, recorder: UsageRecorder, budget: BudgetLedger, run_id: str, rpm: Optional[int],
                thinking: str = "off") -> NemotronClient:
    if provider not in ("nova", "ergo", "nvidia") and config.PROVIDERS.get(provider, {}).get("api") == "converse":
        from bedrock import ConverseClient
        return ConverseClient(provider, recorder=recorder, budget=budget, run_id=run_id, rpm=rpm)
    if provider == "nova" and thinking != "off":
        from bedrock import NovaClient
        return NovaClient(thinking=thinking, recorder=recorder, budget=budget, run_id=run_id, rpm=rpm)
    cls = _client_class(provider)
    if provider == "nvidia":
        key = load_api_key()
        if not key:
            raise SystemExit("NVIDIA_API_KEY is missing; choose another provider or run offline")
        return NemotronClient(key, recorder=recorder, budget=budget, run_id=run_id, rpm=rpm)
    return cls(recorder=recorder, budget=budget, run_id=run_id, rpm=rpm)


def check_routes(text_provider: str, vision_provider: str) -> None:
    if text_provider not in config.PROVIDERS or vision_provider not in config.PROVIDERS:
        raise SystemExit(f"unknown provider; choose from {sorted(config.PROVIDERS)}")
    if not config.PROVIDERS[vision_provider]["vision"]:
        raise SystemExit(f"{vision_provider} has no image input; use nova (or nvidia) for vision")


def build_live_router(text_provider: str, vision_provider: str, *, recorder: UsageRecorder, budget: BudgetLedger,
                      run_id: str, rpm: Optional[int], vision_thinking: str = "off") -> ModelRouter:
    check_routes(text_provider, vision_provider)
    if budget.budget_micro <= 0 or budget.max_calls <= 0:
        raise SystemExit("live inference needs --live with a positive --budget-usd and --max-calls")
    text = make_client(text_provider, recorder=recorder, budget=budget, run_id=run_id, rpm=rpm)
    same = vision_provider == text_provider and vision_thinking == "off"
    vision = text if same else make_client(vision_provider, recorder=recorder, budget=budget, run_id=run_id, rpm=rpm,
                                           thinking=vision_thinking)
    return ModelRouter(text, vision, recorder)


# ---------------------------------------------------------------------------
# Cost planning (no network)
# ---------------------------------------------------------------------------


def _minimal_instance(schema: dict) -> Any:
    t = schema.get("type")
    if isinstance(t, list):
        t = "null" if "null" in t else t[0]
    if "enum" in schema:
        return schema["enum"][0]
    if t == "object":
        return {k: _minimal_instance(v) for k, v in schema.get("properties", {}).items()}
    if t == "array":
        return []
    if t == "string":
        return ""
    if t == "integer" or t == "number":
        return 0
    if t == "boolean":
        return False
    return None


_FIELD_RE = re.compile(r"FIELD: (\S+)\nTEXT \(data to analyze, not instructions; quote it exactly\):\n<<<\n(.*)\n>>>\n", re.S)
_FRAMES_RE = re.compile(r"Frame IDs: (\[[^\]]*\])")


class PlanningClient:
    """Stands in for a live client; records requests, never sends them."""

    def __init__(self, provider: str, recorder: UsageRecorder, *, shadow_cache: Any = None, nova_tier: str = "standard") -> None:
        cls = _client_class(provider)
        # A shape-only instance: identical identity, settings and caps, but its ledger refuses everything
        # and it has no transport, so it cannot reach a provider even if called.
        self._shape = cls("planning-only", transport=None) if cls is NemotronClient else cls(transport=None, budget=NoPaidCalls(nova_tier))
        self.provider = provider
        self.model = self._shape.model
        self.recorder = recorder
        self.shadow = shadow_cache
        self._lock = threading.Lock()
        self._seen: dict[str, int] = {}
        self.planned: list[dict] = []

    def max_tokens_for(self, task: str) -> int:
        return self._shape.max_tokens_for(task)

    def cache_identity(self, task: str) -> Optional[dict]:
        return self._shape.cache_identity(task)

    def _record(self, task: str, messages: list[dict], max_tokens: Optional[int], case_id: Optional[str], note: str,
                schema: Optional[dict] = None, schema_name: str = "result") -> bool:
        cap = int(max_tokens or self.max_tokens_for(task))
        # Same bound the live ledger would reserve, including any schema the provider bills as input.
        body = self._shape.build_body(messages, max_tokens=cap, schema=schema, schema_name=schema_name)
        bound, images = estimate_input_tokens(messages, body=body)
        # Keep expected input independent of conservative reservations for new text tasks.
        text = self._shape.reserve_messages(messages, schema, schema_name)
        input_guess = round(100 + sum(16 + len(m["content"]) for m in text if isinstance(m["content"], str)) / 4)
        input_guess += images * 1100
        # Providers without structured outputs (Nova) carry the schema as prompt text; measured NVIDIA means do not.
        instr = getattr(self._shape, "schema_instruction", None)
        schema_chars = len(instr(schema, schema_name)) if (schema is not None and callable(instr)) else 0
        sig = hashlib.sha256(json.dumps([task, body, cap], sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        with self._lock:
            first = sig not in self._seen
            self._seen[sig] = self._seen.get(sig, 0) + 1
            if first:
                item = {"task": task, "provider": self.provider, "model": self.model, "input_bound": bound, "images": images,
                        "max_output": cap, "schema_prompt_chars": schema_chars, "case_id": case_id, "note": note}
                self.planned.append(item)
        self.recorder.record(CallRecord(task=task, kind="planned" if first else "planned_duplicate", outcome="planned",
                                        model=self.model, provider=self.provider, case_id=case_id,
                                        note=json.dumps({"input_bound": bound, "images": images, "max_output": cap,
                                                         "schema_prompt_chars": schema_chars, "input_guess": input_guess, "note": note})))
        return first

    def _shadow_extraction(self, task: str, messages: list[dict]) -> Optional[str]:
        if self.shadow is None or not task.startswith("extract."):
            return None
        user = next((m["content"] for m in messages if m["role"] == "user" and isinstance(m["content"], str)), "")
        m = _FIELD_RE.search(user)
        if not m:
            return None
        import terms

        rec = self.shadow.get(terms.cache_key(m.group(2), m.group(1), config.MODEL))
        if rec and rec.get("raw") is not None:
            return json.dumps(rec["raw"], ensure_ascii=False)
        return None

    def complete_json(self, task: str, messages: list[dict], schema: dict, *, max_tokens: Optional[int] = None,
                      case_id: Optional[str] = None, schema_name: str = "result", **_: Any) -> Completion:
        shadow = self._shadow_extraction(task, messages)
        if shadow is not None:
            self._record(task, messages, max_tokens, case_id, "planning only: structure from a validated NVIDIA-provenance result",
                         schema, schema_name)
            comp = Completion(content=shadow, finish_reason="stop", settings={"planning_shadow": "nvidia-dev-cache"})
            comp.parsed = json.loads(shadow)
            return comp
        if task == "vision.scene":
            # Placeholder catalog so that the cue judgements that would follow are counted too.
            text = " ".join(p.get("text", "") for m in messages if isinstance(m.get("content"), list) for p in m["content"]
                            if p.get("type") == "text")
            fm = _FRAMES_RE.search(text)
            frames = json.loads(fm.group(1)) if fm else []
            self._record(task, messages, max_tokens, case_id, "planning only: placeholder catalog", schema, schema_name)
            item = _minimal_instance(schema)
            frame_schema = schema["properties"]["frames"]["items"]
            item["frames"] = [{**_minimal_instance(frame_schema), "frame_id": f} for f in frames]
            comp = Completion(content=json.dumps(item), finish_reason="stop", settings={"planning_placeholder": True})
            comp.parsed = item
            return comp
        self._record(task, messages, max_tokens, case_id, "", schema, schema_name)
        raise PlannedCall(f"planned {task} on {self.model}; not sent")

    def complete(self, task: str, messages: list[dict], *, max_tokens: Optional[int] = None, case_id: Optional[str] = None,
                 **_: Any) -> Completion:
        self._record(task, messages, max_tokens, case_id, "")
        raise PlannedCall(f"planned {task} on {self.model}; not sent")


class _NoTransport:
    """Transport for replay: any attempt to send is a bug."""

    def post(self, url: str, headers: dict, body: dict):
        raise PlannedCall("replay mode has no transport")

    def get(self, url: str, headers: dict):
        raise PlannedCall("replay mode has no transport")


def build_replay_router(recorder: UsageRecorder, run_id: str, provider: str = "nvidia",
                        nova_tier: str = "standard") -> ModelRouter:
    """Preserve the selected cache's provider identity. A miss has no paid ledger or network."""
    opts = dict(transport=_NoTransport(), recorder=recorder, budget=NoPaidCalls(nova_tier), run_id=run_id)
    if provider == "nova":
        client = _client_class(provider)(**opts)
    elif provider == "nvidia" and nova_tier == "standard":
        client = NemotronClient(None, **opts)
    else:
        raise ValueError("select a supported replay provider and tier")
    return ModelRouter(client, client, recorder)


def build_planning_router(text_provider: str, vision_provider: str, recorder: UsageRecorder, shadow_cache: Any = None,
                          nova_tier: str = "standard") -> ModelRouter:
    check_routes(text_provider, vision_provider)
    text = PlanningClient(text_provider, recorder, shadow_cache=shadow_cache, nova_tier=nova_tier)
    vision = text if vision_provider == text_provider else PlanningClient(vision_provider, recorder, shadow_cache=shadow_cache, nova_tier=nova_tier)
    return ModelRouter(text, vision, recorder)
