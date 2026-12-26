"""Shared paths, model settings and version identifiers.

Every module reads its settings from here so a run manifest can record one
consistent set of versions. Nothing in this file is secret.
"""
from __future__ import annotations

import os
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent
REPO_ROOT = CODE_DIR.parent
DATASET_DIR = REPO_ROOT / "dataset"
# Lambda's code directory is read-only, so a hosted copy points this at /tmp.
RUNS_DIR = Path(os.environ.get("ADPILOT_RUNS_DIR") or REPO_ROOT / ".runs")
PROMPTS_DIR = CODE_DIR / "prompts"
ENV_FILE = REPO_ROOT / ".env"

SCORED_REQUESTS = DATASET_DIR / "marketing_requests.csv"
SAMPLE_REQUESTS = DATASET_DIR / "sample_marketing_requests.csv"
SAMPLE_OUTPUT = DATASET_DIR / "sample_output.csv"
OUTPUT_TEMPLATE = DATASET_DIR / "output.csv"
ROOT_OUTPUT = REPO_ROOT / "output.csv"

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

# ---------------------------------------------------------------------------
# Model settings. One NVIDIA model handles quoted term extraction, visual
# evidence and grounded writing. Defaults on the hosted API are stream=true,
# reasoning_effort=high, temperature=1 and max_tokens=16384, so every request
# sets these fields explicitly.
# ---------------------------------------------------------------------------
PROVIDER = "NVIDIA API Catalog (integrate.api.nvidia.com)"
MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
BASE_URL = "https://integrate.api.nvidia.com/v1"
CHAT_PATH = "/chat/completions"
# NVCF polling route for HTTP 202 (pending) invocations.
STATUS_URL = "https://api.nvcf.nvidia.com/v2/nvcf/pexec/status/{request_id}"

GENERATION_DEFAULTS = {
    "stream": False,
    "reasoning_effort": "none",
    "temperature": 0,
    "seed": 42,
}

# Per-task output caps (tokens). Tuned from pilot measurements; see
# code/README.md "Model settings". A truncated answer is always rejected.
MAX_TOKENS = {
    "pilot": 256,
    "extract.question": 3000,
    "extract.ad_limits.reason": 1500,
    "extract.measurement_definition": 700,
    "extract.ab_tests": 1500,
    "vision": 900,
    "vision.scene": 1400,
    "vision.requirement": 900,
    "write": 2200,
    "write.copy": 200,
}

REQUEST_TIMEOUT_S = 120.0
MAX_TRANSPORT_RETRIES = 2          # at most two retries for 429 / transient 5xx
# The trial endpoint served bursts of several hundred requests, then answered
# 429 (no Retry-After header) for 15 minutes while workers kept retrying.
# Batch runs therefore pace request starts and pause every worker after a 429.
DEFAULT_RPM = 35
RATE_LIMIT_BACKOFF_S = 30.0        # first 429 waits 30-60 s, the second 60-120 s
DEFERRED_PASS_COOLDOWN_S = 90.0    # pause before re-running texts/cases that failed only on throttling
POLL_INTERVAL_S = 2.0
POLL_TIMEOUT_S = 180.0
DEFAULT_CONCURRENCY = 6

# Version identifiers recorded in manifests, caches and traces.
CODE_VERSION = "1.0.0"
PROMPT_VERSIONS = {
    "extract.question": "q-3",
    "extract.ad_limits.reason": "l-1",
    "extract.measurement_definition": "m-1",
    "extract.ab_tests": "ab-1",
    "vision": "v-1",
    "write": "w-4",
}
SCHEMA_VERSIONS = {
    "extract": "terms-1",
    "vision": "obs-1",
    "write": "draft-1",
}

# ---------------------------------------------------------------------------
# Providers. Live inference is opt-in (--live with --budget-usd and
# --max-calls); without it no client that can reach a provider is created.
# Routine text and all vision go to Nova 2 Lite (Converse, extended thinking
# off). Ergo 1.0 is opt-in for difficult text. NVIDIA stays optional.
# ---------------------------------------------------------------------------
# A named local sign-in, or the execution role's credentials inside Lambda.
AWS_PROFILE = None if os.environ.get("AWS_LAMBDA_FUNCTION_NAME") else "dev-aws"
AWS_REGION = "ap-south-1"
BEDROCK_RUNTIME_URL = "https://bedrock-runtime.{region}.amazonaws.com"

PROVIDERS = {
    "nova": {
        "provider": "Amazon Bedrock (bedrock-runtime Converse, global CRIS)",
        "model": "global.amazon.nova-2-lite-v1:0",
        "api": "converse",
        "vision": True,
        # Extended thinking stays off: no reasoningConfig is sent.
        "settings": {"temperature": 0, "reasoning": "off"},
    },
    "ergo": {
        "provider": "Amazon Bedrock (bedrock-runtime OpenAI-compatible Chat Completions, global CRIS)",
        "model": "global.amazon.ergo-1.0",
        "api": "chat",
        "vision": False,
        # Ergo accepts temperature only at 1 (HTTP 400 otherwise, errors_and_fixes.md #17).
        "settings": {"temperature": 1, "seed": 42, "reasoning_effort": "low"},
    },
    "nvidia": {
        "provider": PROVIDER,
        "model": MODEL,
        "api": "nvidia",
        "vision": True,
        "settings": dict(GENERATION_DEFAULTS),
    },
}
# Experimental vision routes (quality experiment of 2026-12-13). Standard tier on bedrock-runtime Converse:
# their Flex prices in the Mumbai price list apply to the bedrock-mantle endpoint, which this client does not use.
for _key, _model, _where in (("qwen_vl", "qwen.qwen3-vl-235b-a22b", "in-Region ap-south-1"),
                             ("kimi_k25", "moonshotai.kimi-k2.5", "in-Region ap-south-1"),
                             ("kimi_k3", "in.moonshotai.kimi-k3", "India geo profile")):
    PROVIDERS[_key] = {"provider": f"Amazon Bedrock (bedrock-runtime Converse, {_where})", "model": _model,
                       "api": "converse", "vision": True, "settings": {"temperature": 0}}
DEFAULT_TEXT_PROVIDER = "nova"
DEFAULT_VISION_PROVIDER = "nova"

# Per-provider output caps (completion tokens; Ergo's include reasoning).
# Truncation is rejected and never retried with a larger cap.
MAX_TOKENS_BY_PROVIDER = {
    "ergo": {"extract.question": 8192, "extract.ad_limits.reason": 6144, "extract.measurement_definition": 4096,
             "extract.ab_tests": 4096, "write": 6144, "write.answers": 4096, "write.copy": 2048},
}

# Global Bedrock Runtime requests originating in Mumbai. USD per million tokens.
NOVA_MODEL = PROVIDERS["nova"]["model"]
AWS_RATE_VERSION = "20261211204013"
AWS_RATE_SOURCE = ("https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonBedrock/"
                   + AWS_RATE_VERSION + "/ap-south-1/index.json")


def nova_rate(tier, input_rate, output_rate, cache_read):
    return {"input": input_rate, "output": output_rate, "cache_read": cache_read, "cache_write": 0.0,
            "tier": tier, "region": "ap-south-1", "units": "USD per million tokens", "version": AWS_RATE_VERSION,
            "source": AWS_RATE_SOURCE, "checked_on": "2026-12-13"}


NOVA_RATES = {"standard": nova_rate("standard", 0.35, 2.95, 0.0875),
              "flex": nova_rate("flex", 0.175, 1.475, 0.04375)}
PRICES = {
    "global.amazon.ergo-1.0": {
        "input": 1.00, "output": 3.00, "cache_read": 0.03, "cache_write": 1.25,
        "source": "Amazon Ergo-1.0 model card, Global CRIS Standard tier "
                  "(docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-ergo-1-0.html); "
                  "planning rate also given in KIRO_COST_CONTROL.md (aws.amazon.com/products/ergo/pricing/)",
        "checked_on": "2026-12-12",
    },
    NOVA_MODEL: NOVA_RATES["standard"],
    # Mumbai price list (AWS_RATE_SOURCE) Standard on-demand rates; checked 2026-12-13.
    "qwen.qwen3-vl-235b-a22b": {**nova_rate("standard", 0.62, 3.13, 0.0), "model": "Qwen3 VL 235B A22B"},
    "moonshotai.kimi-k2.5": {**nova_rate("standard", 0.72, 3.60, 0.0), "model": "Kimi K2.5"},
    "in.moonshotai.kimi-k3": {**nova_rate("standard", 3.30, 16.50, 0.0), "model": "Kimi K3 (in-Region rate)"},
    MODEL: {
        "input": 0.0, "output": 0.0, "cache_read": 0.0, "cache_write": 0.0,
        "source": "NVIDIA API Catalog trial endpoint (no per-token charge)",
        "checked_on": "2026-12-12",
    },
}

# Reserve one token per UTF-8 byte plus envelope and visual margins.
RESERVE_CHARS_PER_TOKEN = 1.0
RESERVE_TOKENS_PER_IMAGE = 3000  # minimum per image, raised for larger aspect ratios
RESERVE_REQUEST_OVERHEAD_TOKENS = 1024

# Price basis for the usage report. The hosted trial endpoint publishes no
# per-token price for this model; the report states the assumption used and
# marks it as an estimate. Values are USD per one million tokens.
PRICE_BASIS = {
    "model": MODEL,
    "input_per_million_usd": None,      # the trial endpoint used for the run bills no per-token price
    "output_per_million_usd": None,
    "source": "NVIDIA API Catalog trial endpoint integrate.api.nvidia.com (build.nvidia.com model page; no per-token charge)",
    "checked_on": "2026-12-12",
    "estimate": {
        "input_per_million_usd": 0.20,
        "output_per_million_usd": 0.50,
        "source": "Baseten list price for nvidia/nemotron-3.5-super-vl-120b-a12b as reported by the Bifrost LLM cost calculator "
                  "(https://www.getmaxim.ai/bifrost/llm-cost-calculator/provider/wandb/model/nvidia-nemotron-3.5-super-vl-120b-a12b), "
                  "dated 2026-12-05; other listed hosts range from $0.10 to $0.57 input and $0.40 to $1.44 output",
        "assumption": "same token counts on a paid host at that rate; provider-side prompt caching discounts are not applied",
    },
}
