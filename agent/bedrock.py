"""Amazon Bedrock clients (Nova 2 Lite via Converse, Ergo 1.0 via Chat Completions).

Both reuse ``nemotron.NemotronClient`` for budget reservation, retries,
rate limiting, usage recording, truncation rejection and the single
validated repair. Requests are SigV4-signed with botocore's signer and sent
with plain httpx, so there are no hidden SDK retries. Credentials come from
the configured AWS profile (IAM Identity Center); they are never logged.

Nova 2 Lite on bedrock-runtime supports Converse/InvokeModel but not
Chat Completions or structured outputs, so the JSON schema is placed in the
system prompt and the reply (fenced or not) is validated locally with
jsonschema plus the caller's semantic checks. Extended thinking stays off
(no reasoningConfig is sent).
"""
from __future__ import annotations

import base64
import json
import re
import threading
import time
from typing import Any, Optional
from urllib.parse import quote

import config
from nemotron import CredentialError, NemotronClient, TransientError, TransportResponse


class SigV4Transport:
    """httpx transport that signs each request for the ``bedrock`` service. No automatic retries."""

    def __init__(self, profile: str = config.AWS_PROFILE, region: str = config.AWS_REGION,
                 timeout_s: float = config.REQUEST_TIMEOUT_S, session: Any = None) -> None:
        import boto3
        import httpx
        from botocore.auth import SigV4Auth
        from botocore.awsrequest import AWSRequest

        self._httpx = httpx
        self._SigV4Auth = SigV4Auth
        self._AWSRequest = AWSRequest
        self.region = region
        self._session = session or boto3.Session(profile_name=profile, region_name=region)
        self._client = httpx.Client(timeout=httpx.Timeout(timeout_s, connect=20.0), follow_redirects=False)

    # One lock per process: botocore refreshes SSO role credentials by rewriting files under ~/.aws/sso/cache,
    # and on Windows a concurrent read of that file makes the replace fail (errors_and_fixes.md #97).
    _cred_lock = threading.Lock()
    CRED_ATTEMPTS = 3

    def frozen_credentials(self, sleep: Any = time.sleep) -> Any:
        """Current credentials, refreshed under the process lock. Raises CredentialError (nothing is sent)."""
        last = "no AWS credentials available for the configured profile"
        for attempt in range(1, self.CRED_ATTEMPTS + 1):
            with self._cred_lock:
                try:
                    creds = self._session.get_credentials()
                    if creds is not None:
                        return creds.get_frozen_credentials()
                except Exception as exc:  # botocore token/refresh errors, OSError on the cache file
                    last = f"{type(exc).__name__} while loading AWS credentials"
            if attempt < self.CRED_ATTEMPTS:
                sleep(attempt)
        raise CredentialError(last + "; sign in again (aws sso login) and rerun with --resume")

    def _signed(self, method: str, url: str, headers: dict[str, str], data: Optional[bytes]) -> dict[str, str]:
        frozen = self.frozen_credentials()
        req = self._AWSRequest(method=method, url=url, data=data or b"", headers=dict(headers))
        try:
            self._SigV4Auth(frozen, "bedrock", self.region).add_auth(req)
        except Exception as exc:
            raise CredentialError(f"request signing failed ({type(exc).__name__})") from None
        return dict(req.headers.items())

    def post(self, url: str, headers: dict[str, str], body: dict) -> TransportResponse:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        signed = self._signed("POST", url, headers, data)       # CredentialError here means nothing was sent
        try:
            resp = self._client.post(url, content=data, headers=signed)
        except self._httpx.TimeoutException:  # pragma: no cover - network
            raise TransientError("request timed out") from None
        except self._httpx.TransportError:  # pragma: no cover - network
            raise TransientError("network error") from None
        return TransportResponse(status=resp.status_code, headers={k.lower(): v for k, v in resp.headers.items()}, body=resp.content)

    def get(self, url: str, headers: dict[str, str]) -> TransportResponse:  # pragma: no cover - not used by Bedrock
        raise TransientError("GET polling is not used with Bedrock")


class _BedrockBase(NemotronClient):
    """Shared Bedrock behaviour: no API key, SigV4 transport, per-provider settings."""

    provider_key = ""

    def __init__(self, *, transport: Any = None, profile: str = config.AWS_PROFILE, region: str = config.AWS_REGION, **kw: Any) -> None:
        spec = config.PROVIDERS[self.provider_key]
        kw.setdefault("model", spec["model"])
        super().__init__(None, transport=transport, **kw)
        if region != "ap-south-1":
            raise ValueError("only Mumbai has a verified Bedrock rate")
        self.region = region
        self.profile = profile
        self.spec = spec
        self.provider = self.provider_key
        self.tier = self.budget.nova_tier if self.provider == "nova" else "standard"

    @property
    def settings(self) -> dict:
        return {"provider": self.provider, "api": self.spec["api"], "region": self.region, "tier": self.tier, **self.spec["settings"]}

    def max_tokens_for(self, task: str) -> int:
        caps = config.MAX_TOKENS_BY_PROVIDER.get(self.provider, {})
        return caps.get(task) or caps.get(task.split(".repair")[0]) or config.MAX_TOKENS.get(task, 1024)

    def cache_identity(self, task: str) -> dict:
        # Provider, model, settings and token cap are part of every key: a result from one
        # provider can never be read back as another provider's.
        return {"provider": self.provider, "model": self.model, "settings": self.settings,
                "max_tokens": self.max_tokens_for(task)}

    def _headers(self) -> dict[str, str]:
        return {"Accept": "application/json", "Content-Type": "application/json"}

    def _transport(self):
        if self.transport is None:
            self.transport = SigV4Transport(self.profile, self.region)
        return self.transport

    def _base(self) -> str:
        return config.BEDROCK_RUNTIME_URL.format(region=self.region)


class ErgoClient(_BedrockBase):
    """Amazon Ergo 1.0 through the OpenAI-compatible Chat Completions path (text only)."""

    provider_key = "ergo"

    def _url(self) -> str:
        return self._base() + "/openai/v1/chat/completions"

    def build_body(self, messages: list[dict], *, max_tokens: int, schema: Optional[dict] = None, schema_name: str = "result") -> dict:
        for m in messages:
            if isinstance(m.get("content"), list) and any(p.get("type") != "text" for p in m["content"]):
                raise ValueError("Ergo 1.0 accepts text only; route image or video inputs to Nova 2 Lite")
        s = self.spec["settings"]
        body: dict[str, Any] = {
            "model": self.model,
            "stream": False,
            "reasoning_effort": s["reasoning_effort"],
            "temperature": s["temperature"],
            "seed": s["seed"],
            "max_completion_tokens": int(max_tokens),
            "messages": messages,
        }
        if schema is not None:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": schema_name, "strict": True, "schema": schema}}
        return body


_DATA_URL_RE = re.compile(r"^data:image/(png|jpe?g|gif|webp);base64,(.*)$", re.S)
_STOP_MAP = {"end_turn": "stop", "stop_sequence": "stop", "max_tokens": "length", "tool_use": "tool_calls",
             "content_filtered": "content_filter", "guardrail_intervened": "content_filter",
             "model_context_window_exceeded": "length"}


THINKING_LEVELS = ("off", "low", "medium", "high")
# Output allowance (reasoning plus answer) when extended thinking is on. Reasoning tokens are billed and reported
# inside outputTokens. With "high", Nova requires maxTokens, temperature and topP to be unset; the documentation
# reports outputs above 65K and up to 128K tokens, so the reservation assumes 131,072 output tokens.
THINKING_OUTPUT_CAP = {"low": 8192, "medium": 16384}
THINKING_HIGH_RESERVE = 131072


class NovaClient(_BedrockBase):
    """Amazon Nova 2 Lite through the Converse API (text and images).

    ``thinking`` selects extended thinking: "off" (default, no reasoningConfig sent), "low", "medium" or "high"
    (Converse ``additionalModelRequestFields.reasoningConfig``). The level is part of the cache identity, so
    results with different thinking levels never share a cache entry; "off" keeps the original identity.
    """

    provider_key = "nova"

    def __init__(self, *, thinking: str = "off", **kw: Any) -> None:
        if thinking not in THINKING_LEVELS:
            raise ValueError(f"thinking must be one of {THINKING_LEVELS}")
        self.thinking = thinking
        super().__init__(**kw)

    @property
    def settings(self) -> dict:
        s = super().settings
        if self.thinking != "off":
            s = {**s, "thinking": self.thinking}
        return s

    def max_tokens_for(self, task: str) -> int:
        base = super().max_tokens_for(task)
        if self.thinking == "high":
            return THINKING_HIGH_RESERVE           # reservation bound only; no maxTokens is sent
        if self.thinking in THINKING_OUTPUT_CAP:
            return max(base, THINKING_OUTPUT_CAP[self.thinking])
        return base

    def _thinking_cap(self, max_tokens: Optional[int]) -> Optional[int]:
        """A caller's answer-sized cap cannot bound reasoning: reserve the thinking allowance instead."""
        if self.thinking == "high":
            return THINKING_HIGH_RESERVE
        if self.thinking in THINKING_OUTPUT_CAP:
            return max(int(max_tokens or 0), THINKING_OUTPUT_CAP[self.thinking])
        return max_tokens

    def complete(self, task: str, messages: list[dict], *, max_tokens: Optional[int] = None, **kw: Any):
        return super().complete(task, messages, max_tokens=self._thinking_cap(max_tokens), **kw)

    def complete_json(self, task: str, messages: list[dict], schema: dict, *, max_tokens: Optional[int] = None, **kw: Any):
        return super().complete_json(task, messages, schema, max_tokens=self._thinking_cap(max_tokens), **kw)

    def _url(self) -> str:
        return self._base() + "/model/" + quote(self.model, safe="") + "/converse"

    @staticmethod
    def _blocks(content: Any) -> list[dict]:
        if isinstance(content, str):
            return [{"text": content}]
        out: list[dict] = []
        for part in content:
            if part.get("type") == "text":
                out.append({"text": part.get("text", "")})
            elif part.get("type") == "image_url":
                m = _DATA_URL_RE.match(part["image_url"]["url"])
                if not m:
                    raise ValueError("Nova image parts must be base64 data URLs")
                fmt = "jpeg" if m.group(1).startswith("jp") else m.group(1)
                base64.b64decode(m.group(2), validate=True)     # reject malformed data before sending
                out.append({"image": {"format": fmt, "source": {"bytes": m.group(2)}}})
            else:
                raise ValueError(f"unsupported content part {part.get('type')!r}")
        return out

    @staticmethod
    def schema_instruction(schema: dict, schema_name: str) -> str:
        return ("Reply with one JSON object only (no prose, no code fences) that validates against this "
                f"JSON Schema named {schema_name}:\n" + json.dumps(schema, separators=(",", ":")))

    def reserve_messages(self, messages: list[dict], schema: Optional[dict] = None, schema_name: str = "result") -> list[dict]:
        # The schema is sent as system text, so the bound counts exactly that text.
        if schema is None:
            return messages
        return list(messages) + [{"role": "system", "content": self.schema_instruction(schema, schema_name)}]

    def build_body(self, messages: list[dict], *, max_tokens: int, schema: Optional[dict] = None, schema_name: str = "result") -> dict:
        system: list[dict] = []
        conv: list[dict] = []
        for m in messages:
            if m["role"] == "system":
                system.append({"text": m["content"] if isinstance(m["content"], str) else
                               "\n".join(p.get("text", "") for p in m["content"])})
            else:
                conv.append({"role": m["role"], "content": self._blocks(m["content"])})
        if schema is not None:
            system.append({"text": self.schema_instruction(schema, schema_name)})
        body: dict[str, Any] = {"messages": conv,
                                "serviceTier": {"type": "flex" if self.tier == "flex" else "default"},
                                "inferenceConfig": {"maxTokens": int(max_tokens), "temperature": self.spec["settings"]["temperature"]}}
        if self.thinking != "off":
            body["additionalModelRequestFields"] = {"reasoningConfig": {"type": "enabled", "maxReasoningEffort": self.thinking}}
            if self.thinking == "high":
                body.pop("inferenceConfig")          # high effort: maxTokens, temperature and topP must be unset
            else:
                body["inferenceConfig"]["maxTokens"] = max(int(max_tokens), THINKING_OUTPUT_CAP[self.thinking])
        if system:
            body["system"] = system
        return body

    def _parse_success(self, resp: TransportResponse) -> tuple[str, Optional[str], Optional[dict]]:
        try:
            data = json.loads(resp.body.decode("utf-8"))
            parts = data["output"]["message"]["content"]
            content = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
            finish = _STOP_MAP.get(data.get("stopReason"), data.get("stopReason"))
        except (ValueError, KeyError, IndexError, TypeError, UnicodeDecodeError):
            raise TransientError("malformed Converse body", http_status=resp.status) from None
        u = data.get("usage") or {}
        if not isinstance(u, dict):
            u = {}
        usage = None
        if u.get("inputTokens") is not None or u.get("outputTokens") is not None:
            route = data.get("serviceTier")
            served = route.get("type") if isinstance(route, dict) else None
            # Converse reports fresh input separately from cache reads and writes.
            # Our normalized usage always includes all three in prompt_tokens.
            fresh, read, write = (u.get("inputTokens"), u.get("cacheReadInputTokens", 0),
                                  u.get("cacheWriteInputTokens", 0))
            output = u.get("outputTokens")
            if any(type(n) is not int or n < 0 for n in (fresh, read, write, output)):
                return content, finish, None
            usage = {"served_tier": served if isinstance(served, str) else None,
                     "prompt_tokens": fresh + read + write, "completion_tokens": output,
                     "prompt_tokens_details": {"cached_tokens": u.get("cacheReadInputTokens"),
                                               "cache_write_tokens": u.get("cacheWriteInputTokens")}}
        return content, finish, usage


class ConverseClient(NovaClient):
    """Another Bedrock vision model through the same Converse request and validation path (experimental routes in
    config.PROVIDERS: qwen_vl, kimi_k25, kimi_k3). Standard tier; no Nova-specific reasoning fields are sent."""

    def __init__(self, provider_key: str, **kw: Any) -> None:
        if provider_key not in config.PROVIDERS or config.PROVIDERS[provider_key].get("api") != "converse":
            raise ValueError(f"{provider_key} is not a Converse route")
        self.provider_key = provider_key
        super().__init__(thinking="off", **kw)