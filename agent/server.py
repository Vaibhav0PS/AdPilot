"""Local API for the AdPilot campaign agent.

    python agent/server.py            # http://127.0.0.1:8787

Serves the demo cases, streams each agent step as it finishes (one JSON object
per line) and serves the creative files. Locally it answers only to localhost
and signs in with your AWS profile. On Lambda (see deploy/) it is public, uses
the function's role and enforces a daily limit on model calls.
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

AGENT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(AGENT_DIR))

import config  # noqa: E402
import main as agent  # noqa: E402
import media  # noqa: E402
import metrics  # noqa: E402
from models import to_jsonable  # noqa: E402
from repository import Repository  # noqa: E402
import video_review  # noqa: E402

ROOT = AGENT_DIR.parent
DIST = ROOT / "dist"
FILM = ROOT / "demo" / "AdPilot-Iceberg.mp4"
# Below the 6 MB that Lambda streams at full speed, so playback and seeking start at once.
FILM_CHUNK = 4 * 1024 * 1024
PORT = int(os.environ.get("PORT") or 8787)
PROVIDER = "nova"
# Hard ceiling for one run. The agent's own ledger stops before exceeding it.
RUN_BUDGET_USD = 0.20
RUN_MAX_CALLS = 80
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
PUBLIC = os.environ.get("ADPILOT_PUBLIC") == "1"
LIMIT_TABLE = os.environ.get("ADPILOT_LIMIT_TABLE")
DAILY_CALLS = int(os.environ.get("ADPILOT_DAILY_CALLS") or 600)
CACHE_NAME = "adpilot-demo"

# Judge creative requirements from the served frames themselves.
media.DIRECT_VISUAL = True
RUN_LOCK = threading.Lock()


def llm_status() -> dict:
    spec = config.PROVIDERS[PROVIDER]
    status = {"provider": "Amazon Bedrock", "model": "Amazon Nova 2 Lite", "modelId": spec["model"],
              "region": config.AWS_REGION, "ready": False, "hint": ""}
    try:
        import boto3

        session = boto3.Session(profile_name=config.AWS_PROFILE, region_name=config.AWS_REGION)
        session.get_credentials().get_frozen_credentials()
        status["ready"] = True
    except Exception:  # expired token, missing profile, no network
        status["hint"] = f"Run: aws sso login --profile {config.AWS_PROFILE}"
    return status


def ensure_dataset() -> None:
    """The demo data is generated, not committed."""
    if not (config.DATASET_DIR / "stories.json").exists():
        sys.path.insert(0, str(ROOT / "scripts"))
        import demo_data

        demo_data.main()


def frame_jpeg(relative: str, seconds: float) -> bytes:
    """One frame of a demo creative, so the screen shows exactly what was judged."""
    import cv2

    root = (config.DATASET_DIR / "media").resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise FileNotFoundError(relative)
    capture = cv2.VideoCapture(str(path))
    try:
        capture.set(cv2.CAP_PROP_POS_MSEC, min(max(seconds, 0.0), 600.0) * 1000)
        ok, image = capture.read()
    finally:
        capture.release()
    if not ok:
        raise FileNotFoundError(relative)
    height, width = image.shape[:2]
    image = cv2.resize(image, (480, round(480 * height / width)), interpolation=cv2.INTER_AREA)
    return cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 86])[1].tobytes()


def calls_today(add: int = 0) -> int:
    """Model calls made by the public copy today, optionally adding some."""
    import boto3

    table = boto3.resource("dynamodb").Table(LIMIT_TABLE)
    day = time.strftime("%Y-%m-%d", time.gmtime())
    updated = table.update_item(
        Key={"day": day}, UpdateExpression="ADD calls :n", ExpressionAttributeValues={":n": add},
        ReturnValues="ALL_NEW")
    return int(updated["Attributes"]["calls"])


def demo_requests() -> dict:
    return {r.case_id: r for r in Repository().load_requests("scored")}


def case_context(repo: Repository, request) -> dict:
    """Everything the screen needs to label IDs: brief, placements, creatives."""
    ev = repo.gather(request)
    brief = ev.brief
    scopes = {s.scope_id: {"region": s.region or s.country, "platform": s.platform, "channel": s.channel,
                           "cap": None if s.max_spend_cents is None else s.max_spend_cents / 100}
              for s in ev.scopes}
    ads = {a.ad_id: {"copy": a.ad_copy, "cta": a.cta, "media": a.media_path or None, "brand": a.brand}
           for a in ev.ads.values()}
    measured = metrics.delivery_metrics(ev, None)
    deliveries = {d.delivery_id: {"ad": d.ad_id, "scope": d.scope_id, "spend": d.spend_cents / 100,
                                  "clicks": d.clicks, "date": d.delivery_date,
                                  "orders": measured[d.delivery_id].outcome_count,
                                  "bad": measured[d.delivery_id].secondary_numerator,
                                  "of": measured[d.delivery_id].secondary_denominator}
                  for d in ev.deliveries}
    stories = json.loads((config.DATASET_DIR / "stories.json").read_text(encoding="utf-8"))
    return {"brand": brief.brand, "title": brief.text.splitlines()[0].lstrip("# "), "brief": brief.text,
            "request": dict(request.raw), "scopes": scopes, "ads": ads, "deliveries": deliveries,
            "story": stories[request.case_id]}


def money_text(value: float) -> str:
    return f"${value:,.0f}" if float(value).is_integer() else f"${value:,.2f}"


def build_request(params: dict):
    """A demo case with the judge's changes applied. Raises ValueError on bad input."""
    base = demo_requests().get(str(params.get("case_id", "")))
    if base is None:
        raise ValueError("unknown case")
    row = dict(base.raw)
    budget = float(params.get("budget", row["budget_usd"]))
    limit = float(params.get("limit", row["secondary_limit_pct"]))
    as_of = str(params.get("as_of", row["as_of"]))
    if not 0 < budget <= 100_000 or not 0 <= limit <= 100:
        raise ValueError("budget or limit out of range")
    if not re.fullmatch(r"2026-12-\d{2}", as_of):
        raise ValueError("cutoff must be a December 2026 date")
    # Only the controls change the sentence. Free text is never accepted from callers.
    question = row["question"]
    # Keep the sentence in step with the changed controls.
    question = question.replace(money_text(float(row["budget_usd"])), money_text(budget))
    question = re.sub(rf"\b{float(row['secondary_limit_pct']):g}%", f"{limit:g}%", question)
    row.update(budget_usd=f"{budget:g}", secondary_limit_pct=f"{limit:g}", as_of=as_of, question=question)
    return Repository.parse_request(row, "demo")


def run_events(params: dict, emit) -> None:
    """Plan one request, reporting each step through ``emit(event_dict)``."""
    request = build_request(params)
    live = params.get("mode", "live") == "live"
    if live and LIMIT_TABLE and calls_today() >= DAILY_CALLS:
        emit({"type": "error", "message": "Today's model limit for this public demo is used up. "
                                          "Run without the model, or come back tomorrow."})
        return
    run_id = f"ui-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 1000:03d}"
    started = time.time()
    options = {}
    if live:
        options = dict(mode="live", text_provider=PROVIDER, vision_provider=PROVIDER, budget_usd=RUN_BUDGET_USD,
                       max_calls=RUN_MAX_CALLS, cache_namespace=CACHE_NAME)
    else:
        options = dict(mode="offline", cache_namespace="adpilot-offline")
    try:
        tools = agent.make_tools(run_id, **options)
        if live:
            agent._preflight_credentials(tools.client)
    except SystemExit as exc:  # the agent refuses to start, e.g. an expired sign-in
        emit({"type": "error", "message": str(exc)})
        return
    emit({"type": "case", "run_id": run_id, "live": live, "context": case_context(tools.repo, request)})
    row, trace = agent.plan_case(
        request, tools, on_step=lambda step: emit({"type": "step", "at": round(time.time() - started, 2),
                                                   "step": to_jsonable(step)}))
    calls = [r for r in tools.recorder.records if r.kind == "generation"]
    ledger = tools.budget.snapshot() if tools.budget else {}
    if live and LIMIT_TABLE and calls:
        calls_today(len(calls))
    emit({"type": "done", "flags": trace["flags"], "row": row, "seconds": round(time.time() - started, 1),
          "usage": {"calls": len(calls), "cached": sum(r.kind == "cache_hit" for r in tools.recorder.records),
                    "input_tokens": sum(r.prompt_tokens or 0 for r in calls),
                    "output_tokens": sum(r.completion_tokens or 0 for r in calls),
                    "ledger": ledger}})


class Handler(BaseHTTPRequestHandler):
    server_version = "AdPilot"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.command, self.path.split("?")[0]))

    def local_only(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        if PUBLIC or host in ALLOWED_HOSTS:
            return True
        self.send_error(403, "localhost only")
        return False

    def send_json(self, payload, status=200):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_file(self, root: Path, relative: str, cache: str = "no-cache", chunk_limit: int = 0):
        path = (root / relative).resolve()
        if not path.is_relative_to(root.resolve()) or not path.is_file():
            self.send_error(404)
            return
        size = path.stat().st_size
        start, end = 0, size - 1
        match = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        if match and any(match.groups()):
            if match[1]:
                start = int(match[1])
                end = min(int(match[2]) if match[2] else end, end)
            else:
                start = max(0, size - int(match[2]))
            if start > end:
                self.send_error(416)
                return
            if chunk_limit:  # the player asks for the next part when it needs it
                end = min(end, start + chunk_limit - 1)
        self.send_response(206 if match else 200)
        self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", cache)
        self.send_header("Content-Length", str(end - start + 1))
        if match:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as fh:
            fh.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                chunk = fh.read(min(1 << 16, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionError):
                    return
                remaining -= len(chunk)

    def do_HEAD(self):
        # Link checkers ask for headers only; the body is skipped where it is written.
        self.do_GET()

    def do_GET(self):
        if not self.local_only():
            return
        path = unquote(urlparse(self.path).path)
        if path == "/api/health":
            self.send_json({"ok": True})
        elif path == "/api/status":
            self.send_json({"llm": llm_status(), "runBudgetUsd": RUN_BUDGET_USD})
        elif path == "/api/cases":
            repo = Repository()
            self.send_json([case_context(repo, r) | {"case_id": key} for key, r in demo_requests().items()])
        elif path.startswith("/api/frame/"):
            try:
                query = urlparse(self.path).query
                seconds = float(query.removeprefix("t=") or 0) if query.startswith("t=") else 0.0
                body = frame_jpeg(path.removeprefix("/api/frame/"), seconds)
            except (FileNotFoundError, ValueError):
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Cache-Control", "public, max-age=3600")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        elif path == "/api/film":
            self.send_file(FILM.parent, FILM.name, "public, max-age=300", chunk_limit=FILM_CHUNK)
        elif path.startswith("/api/media/"):
            self.send_file(config.DATASET_DIR / "media", path.removeprefix("/api/media/"), "public, max-age=3600")
        elif DIST.is_dir():
            relative = path.lstrip("/") or "index.html"
            # Built assets carry a content hash in their names; everything else is rechecked.
            hashed = relative.startswith("assets/")
            self.send_file(DIST, relative, "public, max-age=31536000, immutable" if hashed else "no-cache")
        else:
            self.send_error(404, "Run npm run build, or use npm run dev")

    def review_video(self):
        """Nova watches frames of a video the visitor chose."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= 1_600_000:
                raise ValueError("request body size")
            duration, frames = video_review.parse_request(json.loads(self.rfile.read(length)))
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            self.send_json({"error": str(exc)}, 400)
            return
        try:
            if LIMIT_TABLE and calls_today() >= DAILY_CALLS:
                self.send_json({"error": "Today's model limit for this public demo is used up."}, 429)
                return
            if LIMIT_TABLE:
                calls_today(1)
            self.send_json(video_review.watch(duration, frames))
        except Exception as exc:  # expired sign-in, throttling, unreadable reply
            sys.excepthook(type(exc), exc, exc.__traceback__)
            hint = "" if PUBLIC else " " + llm_status()["hint"]
            self.send_json({"error": "Nova could not review this video just now." + hint}, 502)

    def do_POST(self):
        if not self.local_only():
            return
        if urlparse(self.path).path == "/api/review-video" and (
                self.headers.get("Content-Type") or "").startswith("application/json"):
            self.review_video()
            return
        # A JSON content type cannot be sent cross-site without a preflight this server never grants.
        if urlparse(self.path).path != "/api/run" or not (self.headers.get("Content-Type") or "").startswith(
                "application/json"):
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= 10_000:
                raise ValueError("request body size")
            params = json.loads(self.rfile.read(length))
            build_request(params)  # validate before the stream starts
        except (ValueError, TypeError, AttributeError) as exc:
            self.send_json({"error": str(exc)}, 400)
            return
        if not RUN_LOCK.acquire(blocking=False):
            self.send_json({"error": "The agent is already running a plan."}, 409)
            return
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()

            def emit(event):
                self.wfile.write((json.dumps(event) + "\n").encode("utf-8"))
                self.wfile.flush()

            try:
                run_events(params, emit)
            except (BrokenPipeError, ConnectionError):
                pass
            except Exception as exc:  # report, keep the server up
                sys.excepthook(type(exc), exc, exc.__traceback__)
                emit({"type": "error", "message": f"{type(exc).__name__}: {exc}"[:300]})
        finally:
            RUN_LOCK.release()


if __name__ == "__main__":
    ensure_dataset()
    # Answers recorded at build time, so unchanged demo requests need no new model call.
    seed, cache = ROOT / "seed-cache", config.RUNS_DIR / "cache" / CACHE_NAME
    if seed.is_dir() and not cache.exists():
        shutil.copytree(seed, cache)
    server = ThreadingHTTPServer((os.environ.get("ADPILOT_BIND") or "127.0.0.1", PORT), Handler)
    print(f"AdPilot agent API on http://127.0.0.1:{PORT}")
    server.serve_forever()
