"""Live NVIDIA pilot with synthetic inputs only (no campaign data is sent).

1. Text probe: strict JSON schema, exact-quote extraction, usage recorded.
2. Vision probe: a generated image with a known visible cue.
3. Throughput probe: N concurrent text probes; latency p50/p95 and completions/min.

Results go to .runs/<run-id>/pilot.json and usage.jsonl. Pilot usage is kept
separate from scored runs.
"""
from __future__ import annotations

import base64
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import config
from nemotron import NemotronClient, NemotronError, load_api_key
from usage import UsageRecorder

CAP_SCHEMA = {
    "type": "object",
    "properties": {"quote": {"type": "string"}},
    "required": ["quote"],
    "additionalProperties": False,
}

CAP_MESSAGES = [
    {"role": "system", "content": "Return the exact sentence imposing the current cap, including punctuation."},
    {"role": "user", "content": "The draft allowed $80. The signed cap is $55."},
]

VISION_SCHEMA = {
    "type": "object",
    "properties": {
        "visible_text": {"type": "string"},
        "text_color": {"type": "string"},
        "shape": {"type": "string"},
    },
    "required": ["visible_text", "text_color", "shape"],
    "additionalProperties": False,
}


def synthetic_image_b64() -> str:
    import cv2
    import numpy as np

    img = np.full((360, 640, 3), 255, dtype=np.uint8)
    cv2.rectangle(img, (60, 220), (260, 320), (255, 0, 0), thickness=-1)  # blue (BGR) filled rectangle
    cv2.putText(img, "PICKUP 5PM", (60, 140), cv2.FONT_HERSHEY_SIMPLEX, 2.2, (0, 0, 255), 6, cv2.LINE_AA)  # red text
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return base64.b64encode(buf.tobytes()).decode("ascii")


def run_pilot(run_dir: Path, concurrency: int = 6, burst: int = 12, budget: Any = None) -> dict[str, Any]:
    run_dir.mkdir(parents=True, exist_ok=True)
    recorder = UsageRecorder(run_dir / "usage.jsonl", run_id=run_dir.name)
    key = load_api_key()
    result: dict[str, Any] = {"run_id": run_dir.name, "model": config.MODEL, "key_visible": bool(key), "checks": {}}
    if not key:
        result["error"] = "NVIDIA_API_KEY missing"
        (run_dir / "pilot.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        return result
    client = NemotronClient(key, recorder=recorder, run_id=run_dir.name, budget=budget)  # budget required: default ledger refuses

    # 1. text probe
    t0 = time.monotonic()
    try:
        comp = client.complete_json("pilot", CAP_MESSAGES, CAP_SCHEMA, schema_name="cap_probe", max_tokens=256, allow_repair=False)
        quote = comp.parsed.get("quote")
        result["checks"]["text_probe"] = {
            "ok": quote == "The signed cap is $55.",
            "quote": quote,
            "finish_reason": comp.finish_reason,
            "prompt_tokens": comp.prompt_tokens,
            "completion_tokens": comp.completion_tokens,
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "polls": comp.polls,
        }
    except NemotronError as exc:
        result["checks"]["text_probe"] = {"ok": False, "error": type(exc).__name__, "http_status": exc.http_status, "message": str(exc)}
        (run_dir / "pilot.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        return result

    # 2. vision probe
    img = synthetic_image_b64()
    vis_messages = [
        {"role": "system", "content": "You inspect images. Report only what is visibly present."},
        {"role": "user", "content": [
            {"type": "text", "text": "Read the large text in this image exactly, give its color, and name the filled shape below it."},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img}"}},
        ]},
    ]
    t0 = time.monotonic()
    try:
        comp = client.complete_json("pilot.vision", vis_messages, VISION_SCHEMA, schema_name="vision_probe", max_tokens=200, allow_repair=False)
        p = comp.parsed
        result["checks"]["vision_probe"] = {
            "ok": "PICKUP 5PM" in (p.get("visible_text") or "").upper() and "red" in (p.get("text_color") or "").lower(),
            "parsed": p,
            "prompt_tokens": comp.prompt_tokens,
            "completion_tokens": comp.completion_tokens,
            "latency_ms": int((time.monotonic() - t0) * 1000),
        }
    except NemotronError as exc:
        result["checks"]["vision_probe"] = {"ok": False, "error": type(exc).__name__, "http_status": exc.http_status, "message": str(exc)}

    # 3. throughput probe
    def one(i: int) -> tuple[bool, int]:
        msgs = [CAP_MESSAGES[0], {"role": "user", "content": f"Draft {i}: the draft allowed ${80 + i}. The signed cap is ${40 + i}."}]
        s = time.monotonic()
        try:
            c = client.complete_json("pilot.burst", msgs, CAP_SCHEMA, schema_name="cap_probe", max_tokens=256, allow_repair=False)
            return c.parsed.get("quote") == f"The signed cap is ${40 + i}.", int((time.monotonic() - s) * 1000)
        except NemotronError:
            return False, int((time.monotonic() - s) * 1000)

    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        outs = list(pool.map(one, range(burst)))
    elapsed = time.monotonic() - t0
    lat = sorted(ms for _, ms in outs)
    result["checks"]["throughput_probe"] = {
        "ok": all(ok for ok, _ in outs),
        "requests": burst,
        "concurrency": concurrency,
        "exact_quotes": sum(1 for ok, _ in outs if ok),
        "elapsed_s": round(elapsed, 2),
        "completions_per_min": round(burst / elapsed * 60, 1) if elapsed else None,
        "latency_p50_ms": lat[len(lat) // 2],
        "latency_p95_ms": lat[min(len(lat) - 1, int(round(0.95 * (len(lat) - 1))))],
    }
    result["usage"] = recorder.summary()["total"]
    (run_dir / "pilot.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result
