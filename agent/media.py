"""Creative inspection: what viewers actually saw in each placement.

* ``video_scenes(path)`` decodes the original video with OpenCV, measures the
  change between adjacent frames and returns hard cuts and soft change points
  (text overlays or interface panels appearing). Every position is a frame
  index and milliseconds from the start of the ORIGINAL video.
* ``served_window(ev, delivery_id)`` is the played portion from the delivery's
  video segment rows (min start, max end, in original-video ms).
* Image helpers crop by a fraction of the height and encode frames or crops as
  JPEG base64 with frame IDs for the vision model.
* ``scene_catalog`` asks the model to describe labelled keyframes (one call per
  scene keyframe set). Python checks that every returned frame ID was sent.
* ``check_requirements`` evaluates creative_requirement rules for each
  (ad, scope) with a delivery: deterministic checks first (played duration,
  text-only, crop geometry, copy language), then a model judgement over the
  catalog limited to frames inside the served window.
* ``creative_recommendations`` turns verified observations and the proposed
  test into keep / edit / brief items with exact references.

Nothing here decides spend. Model-only facts are ``None`` when the client is
unavailable or the answer cannot be validated.
"""
from __future__ import annotations

import base64
import json
import math
import re
import statistics
import threading
import unicodedata
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

import cv2
import numpy as np

import config
import evidence_route
from cache import make_key, text_hash
from models import (
    Ad,
    AllocationResult,
    CaseEvidence,
    Comparison,
    CreativeRecommendation,
    Observation,
    RequiredAnswer,
    RequirementCheck,
    Rule,
)
from repository import sha256_file

# ---------------------------------------------------------------------------
# Versions and detector settings (recorded in cache keys)
# ---------------------------------------------------------------------------

DETECTOR_VERSION = "scenes-1"
ANALYSIS_WIDTH = 160          # frames are compared on a 160-px-wide grayscale copy
PIXEL_DELTA = 30              # a pixel "changed" when it moved by more than 30 grey levels
CUT_MIN_FRAC = 0.15           # hard cut: at least 15% of pixels changed ...
CUT_MIN_MAD = 8.0             # ... with mean absolute difference of at least 8 levels ...
CUT_NEIGHBOR_RATIO = 2.5      # ... and 2.5x the change of either neighbouring frame pair
SOFT_MIN_FRAC = 0.0035        # soft change: at least 0.35% of pixels changed ...
SOFT_BASELINE_RATIO = 4.0     # ... and 4x the local median change (motion-adaptive)
SOFT_BASELINE_RADIUS = 8
SOFT_MERGE_GAP = 3            # change frames closer than this form one event (onset = first frame)
MIN_SCENE_S = 0.3             # "cuts" closer than this are held-frame animation or flashes, not scenes
SAMPLE_MS = 1000              # keyframe spacing inside animated scenes (content changes without a cut)
MAX_KEYFRAMES = 8             # per catalog call (consecutive scenes are grouped up to this many frames)
FRAME_MAX_SIDE = 512          # longest side of frames sent to the model
JPEG_QUALITY = 85

VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".webm", ".avi"}
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

PROMPTS_DIR = config.PROMPTS_DIR
_lock = threading.Lock()
_scene_memo: dict[str, dict] = {}
_hash_memo: dict[tuple[str, int, int], str] = {}


class MediaError(Exception):
    pass


# ---------------------------------------------------------------------------
# Time formatting (original-video milliseconds)
# ---------------------------------------------------------------------------


def _fps_fraction(fps: float) -> Fraction:
    return Fraction(fps).limit_denominator(1001)


def frame_ms(frame: int, fps: float) -> int:
    """Start time of a frame in ms from the start of the original video (half-up)."""
    exact = Fraction(frame * 1000) / _fps_fraction(fps)
    return int((Decimal(exact.numerator) / Decimal(exact.denominator)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def window_frames(window_ms: tuple[int, int], fps: float, frame_count: int) -> tuple[int, int]:
    """Frames whose start time lies in [start_ms, end_ms): returns (first, end_exclusive)."""
    f = _fps_fraction(fps)
    first = math.ceil(Fraction(window_ms[0]) * f / 1000)
    end = math.ceil(Fraction(window_ms[1]) * f / 1000)
    return max(0, first), max(0, min(frame_count, end))


def fmt_ts(ms: int, precise: bool = False) -> str:
    """'00:02.37' (centiseconds, half up). ``precise`` keeps exact ms such as 00:10.005."""
    if precise and ms % 10:
        sec, rem = divmod(ms, 1000)
        m, s = divmod(sec, 60)
        return f"{m:02d}:{s:02d}.{rem:03d}"
    cs = (ms + 5) // 10
    m, rest = divmod(cs, 6000)
    s, c = divmod(rest, 100)
    return f"{m:02d}:{s:02d}.{c:02d}"


def fmt_ts_short(ms: int, precise: bool = False) -> str:
    """Reference style used in the worked samples: 00:03, 00:07.8, 00:02.37."""
    t = fmt_ts(ms, precise)
    if "." in t:
        t = t.rstrip("0").rstrip(".")
    return t


def fmt_range(start_ms: int, end_ms: int, *, precise_end: bool = False, short: bool = False) -> str:
    f = fmt_ts_short if short else fmt_ts
    return f"{f(start_ms)}\u2013{f(end_ms, precise_end)}"


def fmt_seconds(ms: int) -> str:
    """3900 -> '3.9 s', 10005 -> '10.005 s', 4000 -> '4 s'."""
    d = (Decimal(ms) / Decimal(1000)).normalize()
    text = format(d, "f")
    return f"{text} s"


# ---------------------------------------------------------------------------
# Asset identity
# ---------------------------------------------------------------------------


def asset_sha256(path: Path | str) -> str:
    p = Path(path)
    st = p.stat()
    k = (str(p.resolve()), st.st_size, int(st.st_mtime_ns))
    with _lock:
        if k in _hash_memo:
            return _hash_memo[k]
    h = sha256_file(p)
    with _lock:
        _hash_memo[k] = h
    return h


def asset_kind(path: Path | str | None) -> Optional[str]:
    if not path:
        return None
    suf = Path(path).suffix.lower()
    if suf in VIDEO_SUFFIXES:
        return "video"
    if suf in IMAGE_SUFFIXES:
        return "image"
    return None


def gallery_paths(ad: Ad, dataset_dir: Path | str = config.DATASET_DIR) -> Optional[list[Path]]:
    """Ordered card images of a multi-asset ad (one path per line), or None if not a gallery or a card is missing."""
    if not ad.media_path or not ("\n" in ad.media_path or "\r" in ad.media_path):
        return None
    paths = [Path(dataset_dir) / p.strip() for p in ad.media_path.splitlines() if p.strip()]
    if not paths or not all(p.is_file() and asset_kind(p) == "image" for p in paths):
        return None
    return paths


def asset_path(ad: Ad, dataset_dir: Path | str = config.DATASET_DIR) -> Optional[Path]:
    if not ad.media_path:
        return None
    if "\n" in ad.media_path or "\r" in ad.media_path:
        return None  # ordered gallery: see gallery_paths(); single-asset checks cannot use it
    p = Path(dataset_dir) / ad.media_path
    return p if p.exists() else None


# ---------------------------------------------------------------------------
# Video scenes
# ---------------------------------------------------------------------------


def _read_change_profile(path: Path) -> tuple[float, int, int, int, list[float], list[float]]:
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise MediaError(f"cannot open video {path.name}")
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    mad: list[float] = [0.0]
    frac: list[float] = [0.0]
    prev = None
    n = 0
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            h, w = g.shape[:2]
            sh = max(1, int(round(ANALYSIS_WIDTH * h / max(w, 1))))
            small = cv2.resize(g, (ANALYSIS_WIDTH, sh), interpolation=cv2.INTER_AREA).astype(np.int16)
            if prev is not None:
                d = np.abs(small - prev)
                mad.append(float(d.mean()))
                frac.append(float((d > PIXEL_DELTA).mean()))
            prev = small
            n += 1
    finally:
        cap.release()
    if n == 0 or fps <= 0:
        raise MediaError(f"no decodable frames in {path.name}")
    return fps, n, width, height, mad[:n], frac[:n]


def _detect(fps: float, n: int, mad: list[float], frac: list[float]) -> tuple[list[int], list[dict], list[int]]:
    """Hard cuts, soft change events and rejected rapid 'cuts' (held-frame animation, flashes)."""
    cand: list[int] = []
    for i in range(1, n):
        nb = max(frac[i - 1] if i - 1 >= 1 else 0.0, frac[i + 1] if i + 1 < n else 0.0)
        if frac[i] >= CUT_MIN_FRAC and mad[i] >= CUT_MIN_MAD and frac[i] >= CUT_NEIGHBOR_RATIO * nb:
            cand.append(i)
    # A scene shorter than MIN_SCENE_S is not a scene: drawings held for two frames,
    # strobes and one-frame flashes change most pixels without cutting to a new shot.
    gap = max(3, int(round(fps * MIN_SCENE_S)))
    cuts: list[int] = []
    rapid: list[int] = []
    last = 0
    for j, c in enumerate(cand):
        nxt = cand[j + 1] if j + 1 < len(cand) else n
        if c - last >= gap and nxt - c >= gap:
            cuts.append(c)
            last = c
        else:
            rapid.append(c)
    cutset = set(cand)
    above: list[int] = []
    for i in range(1, n):
        if i in cutset or any(0 < i - c < SOFT_MERGE_GAP for c in cand):
            continue
        lo, hi = max(1, i - SOFT_BASELINE_RADIUS), min(n, i + SOFT_BASELINE_RADIUS + 1)
        neigh = [frac[j] for j in range(lo, hi) if j != i and j not in cutset]
        base = statistics.median(neigh) if neigh else 0.0
        if frac[i] >= max(SOFT_MIN_FRAC, SOFT_BASELINE_RATIO * base):
            above.append(i)
    events: list[dict] = []
    cluster: list[int] = []
    for i in above + [None]:  # type: ignore[list-item]
        if i is not None and cluster and i - cluster[-1] < SOFT_MERGE_GAP:
            cluster.append(i)
            continue
        if cluster:
            peak = max(cluster, key=lambda j: frac[j])
            events.append({"frame": cluster[0], "ms": frame_ms(cluster[0], fps), "peak_frame": peak,
                           "end_frame": cluster[-1], "strength": round(frac[peak], 4)})
        cluster = [i] if i is not None else []
    return cuts, events, rapid


def video_scenes(path: Path | str, cache: Any = None) -> dict:
    """Scene structure of one video, cached in-process and optionally in a JsonCache.

    Returns ``{asset_sha256, fps, frame_count, duration_ms, width, height,
    cuts: [{frame, ms}], soft_changes: [{frame, ms, peak_frame, end_frame, strength}],
    scenes: [{index, start_frame, end_frame, start_ms, end_ms}], detector}``.
    ``end_frame`` is exclusive. A cut at frame 61 means frame 61 is the first
    frame of the new scene. All times are ms from the start of the original video.
    """
    p = Path(path)
    sha = asset_sha256(p)
    memo_key = f"{sha}:{DETECTOR_VERSION}"
    with _lock:
        if memo_key in _scene_memo:
            return _scene_memo[memo_key]
    params = {"analysis_width": ANALYSIS_WIDTH, "pixel_delta": PIXEL_DELTA, "cut": [CUT_MIN_FRAC, CUT_MIN_MAD, CUT_NEIGHBOR_RATIO],
              "soft": [SOFT_MIN_FRAC, SOFT_BASELINE_RATIO, SOFT_BASELINE_RADIUS, SOFT_MERGE_GAP],
              "min_scene_s": MIN_SCENE_S, "sample_ms": SAMPLE_MS, "max_keyframes": MAX_KEYFRAMES}
    key = make_key({"task": "video_scenes", "asset_sha256": sha, "detector": DETECTOR_VERSION, "params": params})
    result = cache.get(key) if cache is not None else None
    if result is None:
        fps, n, width, height, mad, frac = _read_change_profile(p)
        cuts, soft, rapid = _detect(fps, n, mad, frac)
        bounds = [0] + cuts + [n]
        scenes = []
        for k in range(len(bounds) - 1):
            a, b = bounds[k], bounds[k + 1]
            r = [c for c in rapid if a < c < b]
            scenes.append({"index": k, "start_frame": a, "end_frame": b, "start_ms": frame_ms(a, fps), "end_ms": frame_ms(b, fps),
                           "rapid_changes": len(r), "animated": len(r) >= 2})
        result = {
            "asset_sha256": sha,
            "file": p.name,
            "fps": fps,
            "frame_count": n,
            "duration_ms": frame_ms(n, fps),
            "width": width,
            "height": height,
            "cuts": [{"frame": c, "ms": frame_ms(c, fps)} for c in cuts],
            "soft_changes": soft,
            "rapid_changes": [{"frame": c, "ms": frame_ms(c, fps)} for c in rapid],
            "scenes": scenes,
            "detector": {"version": DETECTOR_VERSION, **params},
        }
        if cache is not None:
            cache.put(key, result)
    with _lock:
        _scene_memo[memo_key] = result
    return result


def scene_of(scenes: dict, frame: int) -> Optional[dict]:
    return next((s for s in scenes["scenes"] if s["start_frame"] <= frame < s["end_frame"]), None)


def scene_keyframes(scenes: dict, scene: dict) -> list[int]:
    """Scene start plus soft-change onsets (strongest first when capped), sorted.

    Content is stable between consecutive keyframes (no detected change), so a
    keyframe stands for the interval up to the next keyframe or the scene end.
    Animated scenes (rapid full-frame changes without a cut) are also sampled
    every SAMPLE_MS.
    """
    a, b = scene["start_frame"], scene["end_frame"]
    onsets = [e["frame"] for e in sorted((e for e in scenes["soft_changes"] if a < e["frame"] < b),
                                         key=lambda e: (-e["strength"], e["frame"]))]
    if scene.get("animated"):
        step = max(1, int(round(scenes["fps"] * SAMPLE_MS / 1000)))
        onsets = list(range(a + step, b, step)) + onsets
    picked: list[int] = []
    for f in onsets:
        if f not in picked and len(picked) < MAX_KEYFRAMES - 1:
            picked.append(f)
    return sorted({a, *picked})


def catalog_groups(scenes: dict) -> list[list[int]]:
    """Keyframes of consecutive scenes packed into calls of at most MAX_KEYFRAMES frames.

    Groups depend only on the asset, so every served window reuses the same
    cached calls; Python later keeps only the frames inside the window.
    """
    groups: list[list[int]] = []
    cur: list[int] = []
    for scene in scenes["scenes"]:
        kfs = scene_keyframes(scenes, scene)
        if cur and len(cur) + len(kfs) > MAX_KEYFRAMES:
            groups.append(cur)
            cur = []
        cur = cur + kfs
    if cur:
        groups.append(cur)
    return groups


# ---------------------------------------------------------------------------
# Frames, images and crops
# ---------------------------------------------------------------------------


def load_image(path: Path | str) -> np.ndarray:
    data = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise MediaError(f"cannot decode image {Path(path).name}")
    return img


def image_size(path: Path | str) -> tuple[int, int]:
    """(width, height) in pixels."""
    from PIL import Image

    with Image.open(str(path)) as im:
        return int(im.size[0]), int(im.size[1])


def crop_rows(height_px: int, fraction: Fraction | float | str) -> int:
    """Rows kept by 'the top <fraction> of the height' (floor, never exceeds the authorised part)."""
    f = fraction if isinstance(fraction, Fraction) else Fraction(str(fraction))
    if f <= 0 or f > 1:
        raise ValueError(f"crop fraction out of range: {f}")
    return math.floor(height_px * f)


def crop_spec(width: int, height: int, fraction: Fraction, side: str = "top") -> dict:
    """Crop description used in observations and cache keys."""
    if side in ("top", "bottom"):
        kept = crop_rows(height, fraction)
        top = 0 if side == "top" else height - kept
        return {"side": side, "top": top, "height_px": kept, "of_px": height, "left": 0, "width_px": width,
                "fraction": _pct_label(fraction)}
    kept = crop_rows(width, fraction)
    left = 0 if side == "left" else width - kept
    return {"side": side, "top": 0, "height_px": height, "of_px": width, "left": left, "width_px": kept,
            "fraction": _pct_label(fraction)}


def _pct_label(fraction: Fraction) -> str:
    """76/100 -> '76%' (exact; up to two decimals)."""
    d = (Decimal(fraction.numerator) * 100 / Decimal(fraction.denominator)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return format(d.normalize(), "f") + "%"


def _apply_box(img: np.ndarray, box: Optional[dict]) -> np.ndarray:
    if not box:
        return img
    return img[box["top"]: box["top"] + box["height_px"], box["left"]: box["left"] + box["width_px"]]


def removed_box(spec: dict, width: int, height: int) -> Optional[dict]:
    """The part of the image a crop removes (single rectangle for top/bottom/left/right crops)."""
    side = spec["side"]
    if side == "top" and spec["height_px"] < height:
        return {"top": spec["height_px"], "height_px": height - spec["height_px"], "left": 0, "width_px": width}
    if side == "bottom" and spec["top"] > 0:
        return {"top": 0, "height_px": spec["top"], "left": 0, "width_px": width}
    if side == "left" and spec["width_px"] < width:
        return {"top": 0, "height_px": height, "left": spec["width_px"], "width_px": width - spec["width_px"]}
    if side == "right" and spec["left"] > 0:
        return {"top": 0, "height_px": height, "left": 0, "width_px": spec["left"]}
    return None


def encode_jpeg_b64(img: np.ndarray, max_side: int = FRAME_MAX_SIDE) -> str:
    h, w = img.shape[:2]
    scale = min(1.0, max_side / max(h, w))
    if scale < 1.0:
        img = cv2.resize(img, (max(1, int(round(w * scale))), max(1, int(round(h * scale)))), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_QUALITY])
    if not ok:
        raise MediaError("JPEG encoding failed")
    return base64.b64encode(buf.tobytes()).decode("ascii")


def read_frames(path: Path | str, frame_ids: Iterable[int]) -> dict[int, np.ndarray]:
    """Decode the requested frames by sequential read (exact frame indices, no seeking)."""
    want = sorted(set(int(f) for f in frame_ids))
    out: dict[int, np.ndarray] = {}
    if not want:
        return out
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise MediaError(f"cannot open video {Path(path).name}")
    i = 0
    try:
        while i <= want[-1]:
            ok, frame = cap.read()
            if not ok:
                break
            if i in want:
                out[i] = frame
            i += 1
    finally:
        cap.release()
    missing = [f for f in want if f not in out]
    if missing:
        raise MediaError(f"frames not decodable: {missing}")
    return out


def extract_frames_b64(path: Path | str, frame_ids: Iterable[int], *, box: Optional[dict] = None,
                       max_side: int = FRAME_MAX_SIDE) -> dict[int, str]:
    """{frame_id: base64 JPEG} for the given original-video frame indices (optionally cropped)."""
    frames = read_frames(path, frame_ids)
    return {fid: encode_jpeg_b64(_apply_box(img, box), max_side) for fid, img in frames.items()}


def image_part(b64: str) -> dict:
    return {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64}}


def light_text_rows(img: np.ndarray, *, min_pixels: int = 3) -> list[tuple[int, int]]:
    """Row bands (inclusive) containing near-white pixels: a cheap locator for light text on colour."""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    white = (hsv[:, :, 1] < 60) & (hsv[:, :, 2] > 200)
    counts = white.sum(axis=1)
    bands: list[tuple[int, int]] = []
    start = None
    for y, c in enumerate(counts):
        if c >= min_pixels and start is None:
            start = y
        elif c < min_pixels and start is not None:
            bands.append((start, y - 1))
            start = None
    if start is not None:
        bands.append((start, len(counts) - 1))
    return bands


# ---------------------------------------------------------------------------
# Served windows
# ---------------------------------------------------------------------------


def served_window(ev: CaseEvidence, delivery_id: str) -> Optional[tuple[int, int]]:
    """(min segment start, max segment end) in original-video ms, or None without segment rows."""
    segs = ev.segments.get(delivery_id) or []
    if not segs:
        return None
    return min(s.segment_start_ms for s in segs), max(s.segment_end_ms for s in segs)


def segment_at(ev: CaseEvidence, delivery_id: str, ms: int) -> Optional[str]:
    """Segment report ID whose [start, end) range contains ``ms``."""
    for s in ev.segments.get(delivery_id) or []:
        if s.segment_start_ms <= ms < s.segment_end_ms:
            return s.segment_report_id
    return None


def intersect(a: tuple[int, int], b: Optional[tuple[int, int]]) -> Optional[tuple[int, int]]:
    if b is None:
        return a
    lo, hi = max(a[0], b[0]), min(a[1], b[1])
    return (lo, hi) if lo < hi else None


# ---------------------------------------------------------------------------
# Prompts, schemas and model settings
# ---------------------------------------------------------------------------


def _prompt(name: str) -> str:
    return (PROMPTS_DIR / name).read_text(encoding="utf-8")


def _schemas() -> dict:
    return json.loads((PROMPTS_DIR / "vision_schema.json").read_text(encoding="utf-8"))


def prompt_version(name: str) -> str:
    return f"{config.PROMPT_VERSIONS.get('vision', 'v-1')}:{text_hash(_prompt(name))[:12]}"


def _model_id(client: Any) -> str:
    return getattr(client, "model", None) or config.MODEL


def _identity(client: Any, task: str) -> dict:
    """Cache-key identity: the client's provider identity when it has one, else the legacy NVIDIA identity."""
    fn = getattr(client, "cache_identity", None)
    ident = fn(task) if callable(fn) else None
    return ident or {"model": _model_id(client), "settings": config.GENERATION_DEFAULTS}


def _record_hit(client: Any, task: str, key: str, case_id: Optional[str]) -> None:
    rec = getattr(client, "recorder", None)
    if rec is None:
        return
    from usage import CallRecord

    model_for = getattr(client, "model_for", None)
    model = model_for(task) if callable(model_for) else _model_id(client)
    rec.record(CallRecord(task=task, kind="cache_hit", outcome="ok", model=model, cache_key=key, case_id=case_id))


def _cached_call(cache: Any, key: str, compute: Callable[[], tuple[Any, bool]]) -> tuple[Any, bool]:
    if cache is None:
        value, _ = compute()
        return value, False
    return cache.get_or_compute(key, compute)


# ---------------------------------------------------------------------------
# Scene catalog (model)
# ---------------------------------------------------------------------------

_CATALOG_FIELDS = ("visible_text", "people", "objects", "product", "ui_elements", "layout", "text_legible")


def _catalog_validator(sent: list[int]) -> Callable[[Any], list[str]]:
    def validate(parsed: Any) -> list[str]:
        errs: list[str] = []
        got = [f.get("frame_id") for f in parsed.get("frames", [])]
        unknown = sorted({g for g in got if g not in sent})
        dup = sorted({g for g in got if got.count(g) > 1})
        missing = [s for s in sent if s not in got]
        if unknown:
            errs.append(f"frame_ids {unknown} were not sent; use only {sent}")
        if dup:
            errs.append(f"frame_ids {dup} appear more than once")
        if missing:
            errs.append(f"describe every frame; missing frame_ids {missing}")
        return errs
    return validate


def catalog_call(client: Any, cache: Any, *, asset_sha: str, kind: str, items: list[tuple[int, str]],
                 build_images: Callable[[], dict[int, str]], crop: Optional[dict], header: str,
                 case_id: Optional[str] = None, errors: Optional[list[str]] = None) -> Optional[dict[int, dict]]:
    """One catalog call for labelled frames/regions. Returns {frame_id: description} or None.

    ``items`` are (frame_id, label) pairs; images are built only on a cache miss.
    Cache key: asset hash, frame IDs, crop, model, settings, prompt and schema versions.
    """
    frame_ids = [fid for fid, _ in items]
    if DIRECT_VISUAL:
        # No description call: the judge will see the served images directly.
        return {fid: dict(_EMPTY_DESC) for fid in frame_ids}
    key = make_key({"task": "vision.scene", **_identity(client, "vision.scene"),
                    "prompt_version": prompt_version("vision_scene.md"), "schema_version": config.SCHEMA_VERSIONS.get("vision"),
                    "asset_sha256": asset_sha, "kind": kind, "frame_ids": frame_ids, "crop": crop, "max_side": FRAME_MAX_SIDE})

    def compute() -> tuple[Any, bool]:
        if client is None:
            return None, False
        from nemotron import NemotronError

        try:
            images = build_images()
        except MediaError as exc:
            if errors is not None:
                errors.append(str(exc))
            return None, False
        content: list[dict] = [{"type": "text", "text": header + "\nFrame IDs: " + json.dumps(frame_ids)}]
        for fid, label in items:
            content.append({"type": "text", "text": label})
            content.append(image_part(images[fid]))
        messages = [{"role": "system", "content": _prompt("vision_scene.md")}, {"role": "user", "content": content}]
        from nemotron import TruncatedError

        try:
            comp = client.complete_json("vision.scene", messages, _schemas()["scene_catalog"], schema_name="scene_catalog",
                                        max_tokens=260 * len(items) + 200, validate=_catalog_validator(frame_ids), case_id=case_id)
        except TruncatedError:
            if len(items) > 1:
                return {"split": True}, False      # describe the batch in two smaller calls (not cached)
            if errors is not None:
                errors.append("scene catalog call failed (truncated on a single frame)")
            return None, False
        except NemotronError as exc:
            if errors is not None:
                errors.append(f"scene catalog call failed ({exc.code})")
            return None, False
        out = {str(f["frame_id"]): {k: f[k] for k in _CATALOG_FIELDS} for f in comp.parsed["frames"]}
        return {"frames": out, "scene_summary": comp.parsed.get("scene_summary", "")}, not comp.planning_only

    value, hit = _cached_call(cache, key, compute)
    if value is not None and value.get("split"):
        # The answer ran out of output tokens: smaller batches, each with its own cache key and token cap.
        half = (len(items) + 1) // 2
        merged: dict[int, dict] = {}
        for part in (items[:half], items[half:]):
            ids = {fid for fid, _ in part}
            got = catalog_call(client, cache, asset_sha=asset_sha, kind=kind, items=part,
                               build_images=lambda ids=ids: {k: v for k, v in build_images().items() if k in ids},
                               crop=crop, header=header, case_id=case_id, errors=errors)
            if got is None:
                return None
            merged.update(got)
        return merged
    if value is None:
        return None
    if hit:
        _record_hit(client, "vision.scene", key, case_id)
    return {int(k): v for k, v in value["frames"].items()}


def scene_catalog(path: Path | str, client: Any, cache: Any, *, window_ms: Optional[tuple[int, int]] = None,
                  crop: Optional[dict] = None, case_id: Optional[str] = None, errors: Optional[list[str]] = None,
                  scenes_filter: Optional[Callable[[dict], bool]] = None) -> Optional[list[dict]]:
    """Catalog entries for the keyframes of every scene that intersects ``window_ms``.

    Each entry: frame_id, scene, start_frame, end_frame (exclusive), start_ms,
    end_ms (clipped to the window), plus the model description fields. Video
    keyframes are chosen per full scene and then clipped, so one cached call
    serves every window that covers the same keyframes. Returns None when any
    needed call is unavailable.
    """
    p = Path(path)
    kind = asset_kind(p)
    sha = asset_sha256(p)
    if kind == "image":
        return image_catalog(p, client, cache, crop=crop, case_id=case_id, errors=errors)
    sc = video_scenes(p)
    fps, n = sc["fps"], sc["frame_count"]
    win = window_ms or (0, sc["duration_ms"])
    f0, f1 = window_frames(win, fps, n)
    # Keyframe intervals inside the window: (scene, keyframe, interval end frame).
    needed: list[tuple[dict, int, int]] = []
    for scene in sc["scenes"]:
        if scenes_filter is not None and not scenes_filter(scene):
            continue
        cs, ce = max(scene["start_frame"], f0), min(scene["end_frame"], f1)
        if cs >= ce:
            continue
        kfs = scene_keyframes(sc, scene)
        for j, k in enumerate(kfs):
            nxt = kfs[j + 1] if j + 1 < len(kfs) else scene["end_frame"]
            if k < ce and nxt > cs:
                needed.append((scene, k, nxt))
    desc: dict[int, dict] = {}
    cut_frames = [c["frame"] for c in sc["cuts"]]
    for group in catalog_groups(sc):
        if not any(k in group for _, k, _ in needed):
            continue
        scenes_in = sorted({s["index"] + 1 for s in sc["scenes"] if any(s["start_frame"] <= k < s["end_frame"] for k in group)})
        header = (f"Asset: video, {sc['width']}x{sc['height']}, {sc['fps']:g} fps, {fmt_ts(sc['duration_ms'])} long, "
                  f"{len(sc['scenes'])} scene(s); hard cuts at frames {cut_frames}. These frames come from scene(s) "
                  f"{scenes_in}. Describe each labelled frame.")
        items = [(k, f"frame_id={k} time={fmt_ts(frame_ms(k, fps))}") for k in group]
        box = crop if crop else None
        got = catalog_call(client, cache, asset_sha=sha, kind="video", items=items,
                           build_images=lambda g=group: extract_frames_b64(p, g, box=box),
                           crop=crop, header=header, case_id=case_id, errors=errors)
        if got is None:
            return None
        desc.update(got)
    entries: list[dict] = []
    for scene, k, nxt in needed:
        start = max(frame_ms(k, fps), win[0])
        end = min(frame_ms(nxt, fps), win[1])
        if start >= end:
            continue
        entries.append({"frame_id": k, "scene": scene["index"], "start_frame": k, "end_frame": nxt,
                        "start_ms": start, "end_ms": end, **desc[k]})
    return entries


def image_catalog(path: Path, client: Any, cache: Any, *, crop: Optional[dict] = None, case_id: Optional[str] = None,
                  errors: Optional[list[str]] = None) -> Optional[list[dict]]:
    """Regions of a still: 0 = full image; with a crop, 1 = kept region and 2 = removed region."""
    sha = asset_sha256(path)
    w, h = image_size(path)
    full = {"top": 0, "height_px": h, "left": 0, "width_px": w}
    if crop:
        regions = [(1, "kept", {k: crop[k] for k in ("top", "height_px", "left", "width_px")})]
        rem = removed_box(crop, w, h)
        if rem:
            regions.append((2, "removed", rem))
    else:
        regions = [(0, "full", full)]
    header = f"Asset: still image, {w}x{h} px. " + (
        "Region 'kept' is what the approved crop shows; region 'removed' is the part the crop cuts off." if crop else
        "Describe the whole image.")
    items = [(rid, f"frame_id={rid} region={name} rows {b['top']}-{b['top'] + b['height_px'] - 1} of {h}") for rid, name, b in regions]

    def build() -> dict[int, str]:
        img = load_image(path)
        return {rid: encode_jpeg_b64(_apply_box(img, b)) for rid, _, b in regions}

    desc = catalog_call(client, cache, asset_sha=sha, kind="image", items=items, build_images=build, crop=crop,
                        header=header, case_id=case_id, errors=errors)
    if desc is None:
        return None
    return [{"frame_id": rid, "region": name, "box": b, **desc[rid]} for rid, name, b in regions]


# ---------------------------------------------------------------------------
# Requirement judgement (model over the catalog)
# ---------------------------------------------------------------------------


def _entry_for_prompt(e: dict, kind: str) -> dict:
    out = {"frame_id": e["frame_id"]}
    if kind == "video":
        out["time"] = f"{fmt_ts(e['start_ms'])} until {fmt_ts(e['end_ms'], True)}"
    else:
        b = e["box"]
        out["region"] = f"{e['region']} (rows {b['top']}-{b['top'] + b['height_px'] - 1})"
    for k in _CATALOG_FIELDS:
        out[k] = e.get(k)
    return out


def judge_cue(client: Any, cache: Any, *, asset_sha: str, kind: str, requirement: str, cue: str, check: str,
              render: str, entries: list[dict], case_id: Optional[str] = None,
              errors: Optional[list[str]] = None, path: Optional[Path] = None, crop: Optional[dict] = None) -> Optional[dict]:
    """Model verdict on one cue over served catalog entries. Cited frame IDs must be allowed.

    With DIRECT_VISUAL on and the asset path given, the judge sees the served images instead (judge_direct).
    """
    if DIRECT_VISUAL and path is not None:
        return judge_direct(client, cache, path=Path(path), asset_sha=asset_sha, kind=kind, requirement=requirement, cue=cue,
                            check=check, render=render, entries=entries, crop=crop if kind == "video" else None,
                            case_id=case_id, errors=errors)
    allowed = [e["frame_id"] for e in entries]
    payload = {"requirement": requirement, "cue": cue, "check": check, "asset_kind": kind, "render": render,
               "frames": [_entry_for_prompt(e, kind) for e in entries], "allowed_frame_ids": allowed}
    key = make_key({"task": "vision.requirement", **_identity(client, "vision.requirement"),
                    "prompt_version": prompt_version("vision_requirement.md"), "schema_version": config.SCHEMA_VERSIONS.get("vision"),
                    "asset_sha256": asset_sha, "payload": payload})

    def validate(parsed: Any) -> list[str]:
        errs = []
        bad = [f for f in parsed.get("frame_ids", []) if f not in allowed]
        if bad:
            errs.append(f"frame_ids {bad} are outside the served frames; cite only {allowed}")
        if parsed.get("verdict") == "shown" and not parsed.get("frame_ids"):
            errs.append("verdict shown needs at least one frame_id")
        if parsed.get("verdict") == "not_shown" and parsed.get("frame_ids"):
            errs.append("verdict not_shown must have frame_ids []")
        return errs

    def compute() -> tuple[Any, bool]:
        if client is None:
            return None, False
        from nemotron import NemotronError

        messages = [{"role": "system", "content": _prompt("vision_requirement.md")},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]
        try:
            comp = client.complete_json("vision.requirement", messages, _schemas()["requirement_check"],
                                        schema_name="requirement_check", max_tokens=400, validate=validate, case_id=case_id)
        except NemotronError as exc:
            if errors is not None:
                errors.append(f"requirement judgement rejected ({exc.code}): {exc}")
            return None, False
        return dict(comp.parsed), not comp.planning_only

    value, hit = _cached_call(cache, key, compute)
    if value is not None and hit:
        _record_hit(client, "vision.requirement", key, case_id)
    return value


# Direct visual judging: the judge sees the served frames or still (crop applied) instead of a text catalog.
# Off by default; main.py --direct-visual and the vision benchmark switch it on. Every model receives identical
# images, labels and requirement wording.
DIRECT_VISUAL = False
_EMPTY_DESC = {"visible_text": [], "people": [], "objects": [], "product": "", "ui_elements": [], "layout": "",
               "text_legible": False}


def _direct_images(path: Path, kind: str, entries: list[dict], crop: Optional[dict]) -> dict[int, str]:
    if kind == "video":
        return extract_frames_b64(path, [e["frame_id"] for e in entries], box=crop)
    img = load_image(path)
    return {e["frame_id"]: encode_jpeg_b64(_apply_box(img, e.get("box"))) for e in entries}


def judge_direct(client: Any, cache: Any, *, path: Path, asset_sha: str, kind: str, requirement: str, cue: str, check: str,
                 render: str, entries: list[dict], crop: Optional[dict] = None, case_id: Optional[str] = None,
                 errors: Optional[list[str]] = None) -> Optional[dict]:
    """Model verdict on one cue from the served images themselves. Cited frame IDs must be allowed."""
    allowed = [e["frame_id"] for e in entries]
    frames = []
    for e in entries:
        f = {"frame_id": e["frame_id"]}
        if kind == "video":
            f["time"] = f"{fmt_ts(e['start_ms'])} until {fmt_ts(e['end_ms'], True)}"
        else:
            b = e.get("box") or {}
            f["region"] = f"{e.get('region', 'full')} rows {b.get('top', 0)}-{b.get('top', 0) + b.get('height_px', 0) - 1}"
        frames.append(f)
    payload = {"requirement": requirement, "cue": cue, "check": check, "asset_kind": kind, "render": render,
               "frames": frames, "allowed_frame_ids": allowed}
    key = make_key({"task": "vision.direct", **_identity(client, "vision.direct"),
                    "prompt_version": prompt_version("vision_direct.md"), "schema_version": config.SCHEMA_VERSIONS.get("vision"),
                    "asset_sha256": asset_sha, "payload": payload, "crop": crop, "max_side": FRAME_MAX_SIDE})

    def validate(parsed: Any) -> list[str]:
        errs = []
        bad = [f for f in parsed.get("frame_ids", []) if f not in allowed]
        if bad:
            errs.append(f"frame_ids {bad} are outside the served frames; cite only {allowed}")
        if parsed.get("verdict") == "shown" and not parsed.get("frame_ids"):
            errs.append("verdict shown needs at least one frame_id")
        if parsed.get("verdict") == "not_shown" and parsed.get("frame_ids"):
            errs.append("verdict not_shown must have frame_ids []")
        return errs

    def compute() -> tuple[Any, bool]:
        if client is None:
            return None, False
        from nemotron import NemotronError

        try:
            images = _direct_images(path, kind, entries, crop)
        except MediaError as exc:
            if errors is not None:
                errors.append(str(exc))
            return None, False
        content: list[dict] = [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]
        for e in entries:
            content.append({"type": "text", "text": f"frame_id={e['frame_id']}"})
            content.append(image_part(images[e["frame_id"]]))
        messages = [{"role": "system", "content": _prompt("vision_direct.md")}, {"role": "user", "content": content}]
        try:
            comp = client.complete_json("vision.direct", messages, _schemas()["requirement_check"],
                                        schema_name="requirement_check", max_tokens=400, validate=validate, case_id=case_id)
        except NemotronError as exc:
            if errors is not None:
                errors.append(f"direct visual judgement rejected ({exc.code}): {exc}")
            return None, False
        return dict(comp.parsed), not comp.planning_only

    value, hit = _cached_call(cache, key, compute)
    if value is not None and hit:
        _record_hit(client, "vision.direct", key, case_id)
    return value


COPY_REQ_SCHEMA = {
    "type": "object",
    "properties": {"verdict": {"type": "string", "enum": ["shown", "not_shown", "uncertain"]},
                   "quote": {"type": "string"}, "evidence": {"type": "string"}},
    "required": ["verdict", "quote", "evidence"], "additionalProperties": False,
}


def judge_copy(client: Any, cache: Any, *, requirement: str, cue: str, check: str, ad: Ad, case_id: Optional[str] = None,
               errors: Optional[list[str]] = None) -> Optional[dict]:
    """Text-model verdict on a wording requirement. A 'shown' verdict must quote an exact span of the copy or CTA."""
    payload = {"requirement": requirement, "cue": cue, "check": check, "ad_copy": ad.ad_copy or "", "cta": ad.cta or "",
               "brand": ad.brand}
    text = "\n".join(x for x in (ad.ad_copy or "", ad.cta or "") if x)
    key = make_key({"task": "copy.requirement", **_identity(client, "copy.requirement"),
                    "prompt_version": prompt_version("copy_requirement.md"), "payload": payload})

    def validate(parsed: Any) -> list[str]:
        q = (parsed.get("quote") or "").strip()
        if parsed.get("verdict") == "shown":
            if not q:
                return ["verdict shown needs a quote copied exactly from ad_copy or cta"]
            if _norm(q) not in _norm(text):
                return [f"quote {q[:80]!r} is not an exact span of ad_copy or cta"]
        elif q:
            return ["quote must be \"\" unless the verdict is shown"]
        return []

    def compute() -> tuple[Any, bool]:
        if client is None:
            return None, False
        from nemotron import NemotronError

        messages = [{"role": "system", "content": _prompt("copy_requirement.md")},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]
        try:
            comp = client.complete_json("copy.requirement", messages, COPY_REQ_SCHEMA, schema_name="copy_check",
                                        max_tokens=300, validate=validate, case_id=case_id)
        except NemotronError as exc:
            if errors is not None:
                errors.append(f"copy judgement rejected ({exc.code}): {exc}")
            return None, False
        return dict(comp.parsed), not comp.planning_only

    value, hit = _cached_call(cache, key, compute)
    if value is not None and hit:
        _record_hit(client, "copy.requirement", key, case_id)
    return value


def frame_ranges(entries: list[dict], cited: Iterable[int]) -> list[tuple[int, int, list[int]]]:
    """Merge contiguous cited catalog intervals into (start_ms, end_ms, frame_ids)."""
    cited = set(cited)
    out: list[tuple[int, int, list[int]]] = []
    for e in sorted(entries, key=lambda x: x["start_ms"]):
        if e["frame_id"] not in cited:
            continue
        if out and out[-1][1] == e["start_ms"]:
            out[-1] = (out[-1][0], e["end_ms"], out[-1][2] + [e["frame_id"]])
        else:
            out.append((e["start_ms"], e["end_ms"], [e["frame_id"]]))
    return out


# ---------------------------------------------------------------------------
# Rule helpers (no dependency on rules.py)
# ---------------------------------------------------------------------------

ID_RE = re.compile(r"^(?:ad|delivery|scope|case|campaign|arm|ab-test|ad-limit|outcome-report|secondary-report|video-segment)_\d+$")
VISUAL_RE = re.compile(r"\b(video|footage|played|play|frame|image|artwork|render|photo|picture|visible|show|shows|shown|screen|still|scene|on-screen|display|displays|displayed|asset|crop)\b", re.I)
AUDIO_RE = re.compile(r"\b(audio|sound|voice|voiceover|voice-over|music|jingle|narrat\w*|hear|heard|spoken|says)\b", re.I)
MOTION_RE = re.compile(r"\b(working|works|animation|animated|moving|motion|tap|taps|tapping|swipe|scroll|interaction|interactive|click|clicks|opens|opening the)\b", re.I)
UNCHANGED_RE = re.compile(r"\b(unchanged|as delivered|delivered ad|associated asset|same asset|keep the copy|keep the cta)\b", re.I)
CTA_RE = re.compile(r"\b(CTA|call to action|button label|button)\b", re.I)
NEG_RE = re.compile(r"\b(must not|must never|no other|not show|excluded|exclude|without|never show|cannot show|removes?)\b", re.I)

LANG_NAMES = {"marathi": "mr", "hindi": "hi", "english": "en", "spanish": "es", "french": "fr", "german": "de",
              "portuguese": "pt", "tamil": "ta", "telugu": "te", "bengali": "bn", "gujarati": "gu", "kannada": "kn",
              "malayalam": "ml", "punjabi": "pa", "japanese": "ja", "korean": "ko", "chinese": "zh", "arabic": "ar"}
LANG_LABEL = {v: k.capitalize() for k, v in LANG_NAMES.items()}
SCRIPT_OF_LANG = {"mr": "Devanagari", "hi": "Devanagari", "ta": "Tamil", "te": "Telugu", "bn": "Bengali", "gu": "Gujarati",
                  "kn": "Kannada", "ml": "Malayalam", "pa": "Gurmukhi", "ja": "CJK", "ko": "Hangul", "zh": "CJK", "ar": "Arabic",
                  "en": "Latin", "es": "Latin", "fr": "Latin", "de": "Latin", "pt": "Latin"}
_EN_WORDS = {"the", "and", "your", "you", "in", "to", "a", "for", "of", "at", "with", "on", "get", "visit", "try", "order"}
_ES_WORDS = {"el", "la", "los", "las", "de", "y", "tu", "para", "con", "en", "una", "un"}


def rule_list(rules: Any) -> list[Rule]:
    if rules is None:
        return []
    items = getattr(rules, "rules", rules)
    return [r for r in items if getattr(r, "status", "accepted") == "accepted"]


def required_answers(rules: Any) -> list[RequiredAnswer]:
    return list(getattr(rules, "required_answers", []) or [])


def rule_text(rule: Rule) -> str:
    parts = [q.text for q in rule.quotes]
    if rule.condition and rule.condition not in parts:
        parts.append(rule.condition)
    return " ".join(parts)


def limit_sources(ev: CaseEvidence) -> dict[str, tuple[str, str, bool]]:
    """limit_id -> (scope_id, ad_id, is_current) for every valid limit row in the case."""
    out: dict[str, tuple[str, str, bool]] = {}
    for (scope_id, ad_id), rows in ev.limits.items():
        for i, lim in enumerate(rows):
            out[lim.limit_id] = (scope_id, ad_id, i == 0)
    return out


def rule_is_current(rule: Rule, ev: CaseEvidence, all_rules: Optional[list[Rule]] = None) -> bool:
    """Question rules are current; a limit-row rule is current only for the newest row of its key."""
    srcs = limit_sources(ev)
    if rule.source_id in srcs:
        if not srcs[rule.source_id][2]:
            return False
        for other in all_rules or []:
            if other.source_id == rule.source_id and other.kind == "limit_status" and \
                    set(other.flags) & {"superseded", "next_window", "not_approved"}:
                return False
        return True
    return True


def client_pairs(ev: CaseEvidence, eligible_only: bool = True) -> dict[tuple[str, str], list]:
    """(ad_id, scope_id) -> deliveries for client ads of this campaign in case scopes."""
    out: dict[tuple[str, str], list] = {}
    for d in ev.deliveries:
        scope = ev.scope(d.scope_id)
        ad = ev.ads.get(d.ad_id)
        if scope is None or ad is None:
            continue
        if eligible_only and not scope.eligible:
            continue
        if ad.ad_source != "campaign" or ad.campaign_id != ev.request.campaign_id:
            continue
        out.setdefault((d.ad_id, d.scope_id), []).append(d)
    return out


def detect_script(text: str) -> Optional[str]:
    counts: dict[str, int] = {}
    for ch in text or "":
        if not ch.isalpha():
            continue
        name = unicodedata.name(ch, "")
        if name.startswith("DEVANAGARI"):
            s = "Devanagari"
        elif name.startswith("LATIN"):
            s = "Latin"
        elif name.startswith(("CJK", "HIRAGANA", "KATAKANA")):
            s = "CJK"
        else:
            s = name.split(" ")[0].capitalize() if name else "Other"
        counts[s] = counts.get(s, 0) + 1
    if not counts:
        return None
    return max(counts.items(), key=lambda kv: kv[1])[0]


def copy_language(text: Optional[str], audience_lang: Optional[str] = None) -> dict:
    """Language evidence for ad copy: script, best language guess and confidence."""
    if not text:
        return {"script": None, "language": None, "label": None, "confidence": "low"}
    script = detect_script(text)
    lang = None
    conf = "medium"
    if script == "Latin":
        words = set(re.findall(r"[a-z]+", text.lower()))
        en, es = len(words & _EN_WORDS), len(words & _ES_WORDS)
        lang = "en" if en >= es else "es"
        conf = "high" if max(en, es) >= 2 else "low"
    elif script == "Devanagari":
        aud = (audience_lang or "").split("-")[0].lower()
        lang = aud if aud in ("mr", "hi") else "mr/hi"
        conf = "medium"
    elif script:
        lang = next((code for code, scr in SCRIPT_OF_LANG.items() if scr == script), None)
    label = LANG_LABEL.get(lang, lang) if lang else None
    return {"script": script, "language": lang, "label": label, "confidence": conf}


def target_language(rule_txt: str, scope: Any) -> Optional[str]:
    for name, code in LANG_NAMES.items():
        if re.search(rf"\b{name}\b", rule_txt, re.I):
            return code
    lang = getattr(scope, "language", None)
    return lang.split("-")[0].lower() if lang else None


def _ad_for_variant(ev: CaseEvidence, ad_id: Optional[str]) -> Optional[Ad]:
    return ev.ads.get(ad_id) if ad_id else None


# ---------------------------------------------------------------------------
# Requirement checks
# ---------------------------------------------------------------------------


class _Checker:
    def __init__(self, ev: CaseEvidence, rules: list[Rule], client: Any, cache: Any, dataset_dir: Path) -> None:
        self.ev = ev
        self.rules = rules
        self.client = client
        self.cache = cache
        self.dataset_dir = Path(dataset_dir)
        self.case_id = ev.request.case_id
        self.obs: dict[str, Observation] = {}
        self.errors: list[str] = []
        self.pairs = client_pairs(ev, eligible_only=True)
        self.opening: dict[str, float] = {}          # rule_id -> seconds from the start of the played window

    # -- observations ------------------------------------------------------
    def add(self, o: Observation) -> str:
        if o.obs_id not in self.obs:
            self.obs[o.obs_id] = o
        return o.obs_id

    def segment_ids(self, deliveries: list) -> list[str]:
        return [s.segment_report_id for d in deliveries for s in self.ev.segments.get(d.delivery_id, [])]

    def windows(self, deliveries: list) -> list[tuple[str, tuple[int, int]]]:
        out = []
        for d in deliveries:
            w = served_window(self.ev, d.delivery_id)
            if w is not None:
                out.append((d.delivery_id, w))
        return out

    def played(self, ad: Ad, deliveries: list, path: Optional[Path], widest: bool) -> tuple[Optional[tuple[int, int]], str, list[str]]:
        """Served window for (ad, scope): widest (duration / must_not_show) or narrowest (must_show)."""
        wins = self.windows(deliveries)
        segs = self.segment_ids(deliveries)
        if wins:
            pick = max(wins, key=lambda x: x[1][1] - x[1][0]) if widest else min(wins, key=lambda x: x[1][1] - x[1][0])
            return pick[1], "segments", segs + [pick[0]]
        if path is not None and asset_kind(path) == "video":
            sc = video_scenes(path, self.cache)
            return (0, sc["duration_ms"]), "asset_duration", [d.delivery_id for d in deliveries]
        return None, "none", [d.delivery_id for d in deliveries]

    def base_video_observations(self, ad: Ad, scope_id: str, deliveries: list) -> list[str]:
        """OpenCV scene observations clipped to what played (cheap, no model)."""
        path = asset_path(ad, self.dataset_dir)
        if path is None or asset_kind(path) != "video":
            return []
        try:
            sc = video_scenes(path, self.cache)
        except MediaError as exc:
            self.errors.append(str(exc))
            return []
        win, how, srcs = self.played(ad, deliveries, path, widest=True)
        ids = []
        precise = how == "segments"
        for s in sc["scenes"]:
            r = intersect((s["start_ms"], s["end_ms"]), win)
            if r is None:
                continue
            soft = [e for e in sc["soft_changes"] if s["start_frame"] < e["frame"] < s["end_frame"] and r[0] <= e["ms"] < r[1]]
            cut_note = f"cut at frame {s['start_frame']}" if s["start_frame"] > 0 else "opening frame 0"
            soft_txt = "; visual changes at " + ", ".join(f"frame {e['frame']} ({fmt_ts(e['ms'])})" for e in soft) if soft else ""
            clipped = " (clipped to the played window)" if r[1] < s["end_ms"] else ""
            ids.append(self.add(Observation(
                obs_id=f"obs:{ad.ad_id}:{scope_id}:scene:{s['index']}", ad_id=ad.ad_id, asset_path=ad.media_path, kind="scene",
                description=(f"Scene {s['index'] + 1} of {len(sc['scenes'])}: frames {s['start_frame']}-{s['end_frame'] - 1}, "
                             f"{fmt_range(r[0], r[1], precise_end=precise and r[1] == (win or r)[1])} ({cut_note}){soft_txt}{clipped}."),
                start_ms=r[0], end_ms=r[1], frame_ids=[s["start_frame"]] + [e["frame"] for e in soft],
                verified_by="opencv", confidence="high", source_ids=[ad.ad_id] + srcs)))
        return ids

    # -- aspects -------------------------------------------------------------
    def duration(self, rule: Rule, ad: Ad, scope_id: str, deliveries: list) -> tuple[Optional[bool], str, list[str]]:
        max_s = rule.val("max_duration_seconds")
        if max_s is None:
            opening = opening_window_seconds(rule)
            if opening is not None:
                # "During the first N seconds, show X" times the cue; it does not cap the cut's length.
                self.opening.setdefault(rule.rule_id, opening)
                return True, f"No maximum length is stated; the cues must appear in the first {fmt_seconds(int(opening * 1000))}.", []
            return None, "Maximum duration stated without a parsed number.", []
        max_ms = int(Fraction(max_s) * 1000)
        path = asset_path(ad, self.dataset_dir)
        if path is None or asset_kind(path) != "video":
            return None, f"{ad.ad_id} has no video asset, so a {fmt_seconds(max_ms)} video-slot limit cannot be checked.", []
        win, how, srcs = self.played(ad, deliveries, path, widest=True)
        length = win[1] - win[0]
        ok = length <= max_ms
        precise = how == "segments"
        where = "segment rows" if precise else "full asset duration (no segment rows)"
        oid = self.add(Observation(
            obs_id=f"obs:{ad.ad_id}:{scope_id}:window", ad_id=ad.ad_id, asset_path=ad.media_path, kind="duration",
            description=f"Played {fmt_range(win[0], win[1], precise_end=precise)} ({fmt_seconds(length)}) of the original video, from {where}.",
            start_ms=win[0], end_ms=win[1], verified_by="metadata", confidence="high" if precise else "medium", source_ids=srcs))
        verb = "fits" if ok else "exceeds"
        return ok, f"Played portion {fmt_range(win[0], win[1], precise_end=precise)} lasts {fmt_seconds(length)} and {verb} the {fmt_seconds(max_ms)} maximum.", [oid]

    def cardinality(self, rule: Rule, ad: Ad) -> tuple[Optional[bool], str, list[str]]:
        """Compare the number of delivered images, videos or assets with the counts the rule states."""
        counts = media_counts(ad)
        oid = self.add(Observation(
            obs_id=f"obs:{ad.ad_id}:media_count", ad_id=ad.ad_id, asset_path=ad.media_path or "", kind="media_count",
            description=(f"Delivered media: {counts['image']} image(s), {counts['video']} video(s), "
                         f"{counts['asset']} asset(s) in total."),
            verified_by="metadata", source_ids=[ad.ad_id]))
        ok_all, bits = True, []
        word = {"eq": "exactly", "le": "at most", "ge": "at least"}
        for op, n, counted, phrase in media_cardinality(rule):
            have = counts[counted]
            ok = have == n if op == "eq" else (have <= n if op == "le" else have >= n)
            ok_all &= ok
            bits.append(f"“{phrase}” needs {word[op]} {n} {counted}(s); {ad.ad_id} has {have}"
                        + ("." if ok else ", so it does not fit."))
        return ok_all, " ".join(bits), [oid]

    def text_only(self, rule: Rule, ad: Ad) -> tuple[Optional[bool], str, list[str]]:
        ok = not ad.media_path
        oid = self.add(Observation(obs_id=f"obs:{ad.ad_id}:media", ad_id=ad.ad_id, asset_path=ad.media_path, kind="copy",
                                   description=("Text-only ad (no media attached)." if ok else f"Media attached: {ad.media_path}."),
                                   verified_by="metadata", source_ids=[ad.ad_id]))
        return ok, ("Ad is text only." if ok else f"Ad has media attached ({Path(ad.media_path).name}), not text only."), [oid]

    def crop(self, rule: Rule, ad: Ad, scope_id: str, spec: Optional[dict]) -> tuple[Optional[bool], str, list[str]]:
        if spec is None:
            return None, "Crop stated without a usable fraction or asset.", []
        path = asset_path(ad, self.dataset_dir)
        removed_txt = ""
        if path is not None and asset_kind(path) == "image":
            try:
                img = load_image(path)
                bands = light_text_rows(img)
                cut = spec["top"] + spec["height_px"]
                below = [b for b in bands if b[0] >= cut] if spec["side"] == "top" else []
                straddle = [b for b in bands if b[0] < cut <= b[1]] if spec["side"] == "top" else []
                if below:
                    removed_txt = " Light text rows removed by the crop: " + ", ".join(f"{a}-{b}" for a, b in below) + "."
                if straddle:
                    removed_txt += " A text band straddles the crop line: " + ", ".join(f"{a}-{b}" for a, b in straddle) + "."
            except MediaError as exc:
                self.errors.append(str(exc))
        desc = (f"Approved crop keeps rows {spec['top']}-{spec['top'] + spec['height_px'] - 1} "
                f"({spec['height_px']} of {spec['of_px']} px, the {spec['side']} {spec['fraction']} of the height).{removed_txt}")
        oid = self.add(Observation(obs_id=f"obs:{ad.ad_id}:{scope_id}:crop", ad_id=ad.ad_id, asset_path=ad.media_path, kind="crop",
                                   description=desc, crop={"top": spec["top"], "height_px": spec["height_px"], "of_px": spec["of_px"]},
                                   verified_by="opencv", source_ids=[rule.source_id, ad.ad_id]))
        return True, desc, [oid]

    def language(self, rule: Rule, ad: Ad, scope_id: str) -> tuple[Optional[bool], str, list[str]]:
        scope = self.ev.scope(scope_id)
        target = target_language(rule_text(rule), scope)
        info = copy_language(ad.ad_copy, getattr(scope, "language", None))
        oid = self.add(Observation(obs_id=f"obs:{ad.ad_id}:language", ad_id=ad.ad_id, asset_path=ad.media_path, kind="language",
                                   description=f"Copy script {info['script']}; language {info['label'] or 'unknown'}; audience language setting {getattr(scope, 'language', None)}.",
                                   verified_by="copy_text", confidence=info["confidence"], source_ids=[ad.ad_id, scope_id]))
        if target is None or info["script"] is None:
            return None, "Copy language could not be compared with a target language.", [oid]
        want_script = SCRIPT_OF_LANG.get(target)
        if want_script and info["script"] != want_script:
            return False, f"Copy is in {info['script']} script; {LANG_LABEL.get(target, target)} needs {want_script}.", [oid]
        if info["language"] in (target, "mr/hi") or (want_script and want_script != "Latin"):
            return True, f"Copy script matches {LANG_LABEL.get(target, target)} ({info['script']}).", [oid]
        return (info["language"] == target), f"Copy reads as {info['label']}; target {LANG_LABEL.get(target, target)}.", [oid]

    def cue(self, rule: Rule, cue: str, polarity: str, ad: Ad, scope_id: str, deliveries: list,
            spec: Optional[dict]) -> tuple[Optional[bool], str, list[str]]:
        txt = rule_text(rule)
        if AUDIO_RE.search(cue):
            return None, f"“{cue}” depends on audio, which frames cannot establish.", []
        path = asset_path(ad, self.dataset_dir)
        kind = asset_kind(path)
        if CTA_RE.search(cue) or (ad.cta and _norm(ad.cta) in _norm(cue)):
            # The CTA label is a catalog field: compare it deterministically.
            label = CTA_RE.sub("", cue).strip(" :“”\"'") or cue
            hit = bool(ad.cta) and (_norm(label) == _norm(ad.cta) or _norm(ad.cta) in _norm(cue))
            oid = self.add(Observation(obs_id=f"obs:{ad.ad_id}:cta", ad_id=ad.ad_id, asset_path=ad.media_path, kind="cta",
                                       description=f"CTA label: “{ad.cta}”" if ad.cta else "No CTA label in the ad catalog.",
                                       verified_by="copy_text", source_ids=[ad.ad_id]))
            if hit or not VISUAL_RE.search(txt):
                ok = hit if polarity == "must_show" else not hit
                return ok, f"CTA label is “{ad.cta}”; requirement names “{label}”.", [oid]
        cards = gallery_paths(ad, self.dataset_dir)
        if cards:
            return self._gallery_cue(rule, cue, polarity, ad, scope_id, cards)
        copy_hit = bool(ad.ad_copy) and _norm(cue) in _norm(ad.ad_copy or "")
        visual = bool(VISUAL_RE.search(txt)) or "served_window" in rule.flags or spec is not None
        if copy_hit and not visual:
            oid = self.add(Observation(obs_id=f"obs:{ad.ad_id}:copy", ad_id=ad.ad_id, asset_path=ad.media_path, kind="copy",
                                       description=f"Ad copy: “{ad.ad_copy}”", verified_by="copy_text", source_ids=[ad.ad_id]))
            return (polarity == "must_show"), f"Copy contains “{cue}”.", [oid]
        if path is None or kind is None:
            if not ad.media_path:
                if copy_hit:
                    oid = self.add(Observation(obs_id=f"obs:{ad.ad_id}:copy", ad_id=ad.ad_id, asset_path="", kind="copy",
                                               description=f"Text-only ad copy: “{ad.ad_copy}”", verified_by="copy_text", source_ids=[ad.ad_id]))
                    return (polarity == "must_show"), f"Text-only ad: the copy contains “{cue}”.", [oid]
                return None, f"Text-only ad: “{cue}” is not in the copy verbatim, so the visual cue cannot be confirmed.", []
            return None, f"Asset {ad.media_path} is missing or unsupported.", []
        if kind == "image" and MOTION_RE.search(cue):
            oid = self.add(Observation(obs_id=f"obs:{ad.ad_id}:{scope_id}:still", ad_id=ad.ad_id, asset_path=ad.media_path,
                                       kind="still_limit", description="A still image cannot establish audio, motion or an interaction.",
                                       verified_by="metadata", source_ids=[ad.ad_id]))
            return None, f"“{cue}” needs motion or an interaction; a still cannot establish it.", [oid]
        sha = asset_sha256(path)
        if kind == "video":
            win, how, srcs = self.played(ad, deliveries, path, widest=(polarity == "must_not_show"))
            opening = getattr(self, "opening", {}).get(rule.rule_id)
            if opening is None:
                opening = cue_opening_seconds(rule, cue, len(_cue_phrases(rule, self.ev)) or 1)
            if win and opening is not None:
                win = (win[0], min(win[1], win[0] + int(opening * 1000)))
            entries = scene_catalog(path, self.client, self.cache, window_ms=win, crop=spec, case_id=self.case_id, errors=self.errors)
            precise = how == "segments"
            render = f"played window {fmt_range(win[0], win[1], precise_end=precise)} of the original video" + (" (cropped)" if spec else "")
        else:
            win, srcs, precise = None, [ad.ad_id], False
            cat = image_catalog(path, self.client, self.cache, crop=spec, case_id=self.case_id, errors=self.errors)
            entries = None if cat is None else [e for e in cat if e["region"] in ("kept", "full")]
            removed = None if cat is None else next((e for e in cat if e["region"] == "removed"), None)
            render = (f"approved crop: rows {spec['top']}-{spec['top'] + spec['height_px'] - 1} of {spec['of_px']}" if spec else "full image")
        if entries is None:
            return None, f"“{cue}” not verified: vision model unavailable or its catalog failed validation.", []
        if not entries:
            return (polarity == "must_not_show"), "Nothing of the asset played in this placement.", []
        if not DIRECT_VISUAL:
            self._catalog_obs(ad, scope_id, entries + ([removed] if kind == "image" and removed is not None else []), kind, srcs, spec)
        verdict = judge_cue(self.client, self.cache, asset_sha=sha, kind=kind, requirement=txt, cue=cue, check=polarity,
                            render=render, entries=entries, case_id=self.case_id, errors=self.errors, path=path, crop=spec)
        if verdict is None:
            last = self.errors[-1] if self.errors else "vision model unavailable"
            return None, f"“{cue}” not verified: {last}.", []
        if verdict.get("needs_motion_or_audio") and kind == "image":
            return None, f"“{cue}” needs motion, audio or an interaction; a still cannot establish it.", []
        if verdict["verdict"] == "uncertain":
            return None, f"Model could not establish “{cue}”: {verdict.get('evidence', '')}", []
        shown = verdict["verdict"] == "shown"
        ok = shown if polarity == "must_show" else not shown
        ids: list[str] = []
        if kind == "video":
            if shown:
                for n, (a, b, fids) in enumerate(frame_ranges(entries, verdict["frame_ids"])):
                    rng = fmt_range(a, b, precise_end=precise and b == win[1])
                    has_text = any(e.get("visible_text") for e in entries if e["frame_id"] in fids)
                    ids.append(self.add(Observation(
                        obs_id=f"obs:{ad.ad_id}:{scope_id}:cue:{rule.rule_id}:{n}", ad_id=ad.ad_id, asset_path=ad.media_path,
                        kind="text" if has_text else "scene",
                        description=f"“{cue}” visible {rng} (frames {', '.join(map(str, fids))}): {verdict.get('evidence', '')}".strip(),
                        start_ms=a, end_ms=b, frame_ids=fids, verified_by="model", confidence="medium", source_ids=[ad.ad_id] + srcs)))
                first = min(a for a, _, _ in frame_ranges(entries, verdict["frame_ids"]))
                detail = f"“{cue}” is visible from {fmt_ts(first)} inside the played window {fmt_range(win[0], win[1], precise_end=precise)}."
            else:
                ids.append(self.add(Observation(
                    obs_id=f"obs:{ad.ad_id}:{scope_id}:cue:{rule.rule_id}:absent", ad_id=ad.ad_id, asset_path=ad.media_path, kind="scene",
                    description=f"“{cue}” not visible in any frame of the played window {fmt_range(win[0], win[1], precise_end=precise)}: {verdict.get('evidence', '')}".strip(),
                    start_ms=win[0], end_ms=win[1], frame_ids=[e["frame_id"] for e in entries], verified_by="model", confidence="medium",
                    source_ids=[ad.ad_id] + srcs)))
                detail = f"“{cue}” does not appear in the played window {fmt_range(win[0], win[1], precise_end=precise)}."
                if polarity == "must_show":
                    detail += self._outside_window(rule, cue, polarity, ad, scope_id, path, sha, win, ids)
        else:
            crop_d = {"top": spec["top"], "height_px": spec["height_px"], "of_px": spec["of_px"]} if spec else None
            removed_txt = ""
            if spec and removed is not None and removed.get("visible_text"):
                removed_txt = " The crop removes: " + " / ".join(f"“{t}”" for t in removed["visible_text"]) + "."
            ids.append(self.add(Observation(
                obs_id=f"obs:{ad.ad_id}:{scope_id}:cue:{rule.rule_id}", ad_id=ad.ad_id, asset_path=ad.media_path,
                kind="crop" if spec else "scene",
                description=f"“{cue}” {'visible' if shown else 'not visible'} in the {render}: {verdict.get('evidence', '')}{removed_txt}".strip(),
                frame_ids=list(verdict["frame_ids"]) or [e["frame_id"] for e in entries], crop=crop_d, verified_by="model",
                confidence="medium", source_ids=[ad.ad_id] + ([rule.source_id] if spec else []))))
            detail = f"“{cue}” is {'visible' if shown else 'not visible'} in the {render}.{removed_txt}"
        return ok, detail, ids

    # -- evidence routing (evidence_route.classify) --------------------------------------------
    def routed_cue(self, rule: Rule, cue: str, polarity: str, ad: Ad, scope_id: str, deliveries: list,
                   spec: Optional[dict]) -> list[tuple[Optional[bool], str, list[str]]]:
        """Send each cue to the evidence that can establish it: pixels, ad text, or a source record."""
        if CTA_RE.search(cue) or AUDIO_RE.search(cue) or (ad.cta and _norm(ad.cta) in _norm(cue)):
            return [self.cue(rule, cue, polarity, ad, scope_id, deliveries, spec)]   # deterministic CTA / audio rule
        quotes = [q.text for q in rule.quotes] or [rule_text(rule)]
        kind, target = evidence_route.classify(cue, evidence_route.source_quote(cue, quotes))
        if kind == "component":
            return [(True, f"“{cue}” refers to the delivered ad's own component, which the placement keeps unchanged.", [])]
        if kind == "document":
            return [self.document(rule, cue, ad, scope_id)]
        if kind == "copy":
            return [self.copy_cue(rule, target, polarity, ad)]
        if kind == "visual":
            if not ad.media_path and not (_norm(target) and _norm(target) in _norm(ad.ad_copy or "")):
                ok = polarity == "must_not_show"
                return [(ok, f"Text-only ad: no image or video can show “{target}”.", [])]
            return [self.cue(rule, target, polarity, ad, scope_id, deliveries, spec)]
        if kind == "mixed_all":
            # "X wording and Y visual": the text part is judged first; the words the ad text already carries are not
            # asked of the pixels again, so the visual part judges the rest of the topic.
            quote: list[str] = []
            c = self.copy_cue(rule, target, polarity, ad, quote_out=quote)
            vis = visual_remainder(target, quote[0]) if (polarity == "must_show" and c[0] is True and quote) else target
            return [c, self.cue(rule, vis, polarity, ad, scope_id, deliveries, spec)]
        # Whole creative: either medium may establish it. The visual verdict is asked first (often already cached).
        if not ad.media_path:
            return [self.copy_cue(rule, target, polarity, ad)]
        v = self.cue(rule, target, polarity, ad, scope_id, deliveries, spec)
        if polarity == "must_show" and v[0] is True:
            return [v]
        c = self.copy_cue(rule, target, polarity, ad)
        ok = evidence_route.combine(polarity, [c[0], v[0]], "any")
        return [(ok, f"{c[1]} {v[1]}".strip(), c[2] + v[2])]

    def document(self, rule: Rule, cue: str, ad: Ad, scope_id: str) -> tuple[Optional[bool], str, list[str]]:
        """A documentary requirement holds when a current, signed source record covers this ad and placement."""
        srcs = limit_sources(self.ev)
        signed = sorted({r.source_id for r in self.rules
                         if r.kind == "limit_status" and "signed" in (r.flags or ()) and r.source_id in srcs
                         and srcs[r.source_id][0] == scope_id and srcs[r.source_id][1] == ad.ad_id and srcs[r.source_id][2]
                         and rule_is_current(r, self.ev, self.rules)})
        if not signed:
            return False, f"“{cue}”: no current signed record covers {ad.ad_id} in {scope_id}.", []
        oid = self.add(Observation(obs_id=f"obs:{ad.ad_id}:{scope_id}:record:{rule.rule_id}", ad_id=ad.ad_id,
                                   asset_path=ad.media_path or "", kind="record",
                                   description=f"“{cue}”: current signed record {', '.join(signed)} covers {ad.ad_id} in {scope_id}.",
                                   verified_by="metadata", source_ids=[rule.source_id, *signed]))
        return True, f"“{cue}” is on record: {', '.join(signed)} (current, signed).", [oid]

    def copy_cue(self, rule: Rule, cue: str, polarity: str, ad: Ad,
                 quote_out: Optional[list] = None) -> tuple[Optional[bool], str, list[str]]:
        """Judge a wording requirement against the ad's own copy and CTA (verbatim match first, then the text model,
        whose quote must be an exact span of that text). ``quote_out`` receives the matched span when shown."""
        text = "\n".join(x for x in (ad.ad_copy or "", ad.cta or "") if x)
        if not text.strip():
            ok = polarity == "must_not_show"
            return ok, f"The ad has no copy or CTA text for “{cue}”.", []
        if _norm(cue) and _norm(cue) in _norm(text):
            oid = self.add(Observation(obs_id=f"obs:{ad.ad_id}:copy", ad_id=ad.ad_id, asset_path=ad.media_path or "", kind="copy",
                                       description=f"Ad copy: “{ad.ad_copy}”", verified_by="copy_text", source_ids=[ad.ad_id]))
            if quote_out is not None:
                quote_out.append(cue)
            return (polarity == "must_show"), f"The ad copy contains “{cue}”.", [oid]
        verdict = judge_copy(self.client, self.cache, requirement=rule_text(rule), cue=cue, check=polarity, ad=ad,
                             case_id=self.case_id, errors=self.errors)
        if verdict is None:
            last = self.errors[-1] if self.errors else "text model unavailable"
            return None, f"“{cue}” in the ad text not verified: {last}.", []
        if verdict["verdict"] == "uncertain":
            return None, f"Ad text is ambiguous for “{cue}”: {verdict.get('evidence', '')}", []
        shown = verdict["verdict"] == "shown"
        oid = self.add(Observation(
            obs_id=f"obs:{ad.ad_id}:copycue:{rule.rule_id}:{text_hash(cue)[:8]}", ad_id=ad.ad_id, asset_path=ad.media_path or "",
            kind="copy", description=(f"Ad text {'conveys' if shown else 'does not convey'} “{cue}”"
                                      + (f": “{verdict['quote']}”" if shown else f": {verdict.get('evidence', '')}")).strip(),
            verified_by="model", confidence="medium", source_ids=[ad.ad_id]))
        ok = shown if polarity == "must_show" else not shown
        if shown and quote_out is not None and verdict.get("quote"):
            quote_out.append(verdict["quote"])
        return ok, (f"The ad text conveys “{cue}” (“{verdict['quote']}”)." if shown
                    else f"The ad text does not convey “{cue}”."), [oid]

    def _gallery_cue(self, rule: Rule, cue: str, polarity: str, ad: Ad, scope_id: str,
                     cards: list[Path]) -> tuple[Optional[bool], str, list[str]]:
        """Judge the cue on every ordered card with the vision model. must_show needs one card that shows it;
        must_not_show needs every card judged not to show it. Any unverified card leaves the check open."""
        txt = rule_text(rule)
        n = len(cards)
        shown_cards: list[int] = []
        ids: list[str] = []
        unknown: list[int] = []
        for i, path in enumerate(cards, 1):
            cat = image_catalog(path, self.client, self.cache, case_id=self.case_id, errors=self.errors)
            entries = None if cat is None else [e for e in cat if e["region"] in ("kept", "full")]
            if not entries:
                unknown.append(i)
                continue
            render = f"gallery card {i} of {n} (cards are shown in this order)"
            v = judge_cue(self.client, self.cache, asset_sha=asset_sha256(path), kind="image", requirement=txt, cue=cue, path=path,
                          check=polarity, render=render, entries=entries, case_id=self.case_id, errors=self.errors)
            if v is None or v.get("verdict") == "uncertain" or (v.get("needs_motion_or_audio")):
                unknown.append(i)
                continue
            shown = v["verdict"] == "shown"
            if shown:
                shown_cards.append(i)
            ids.append(self.add(Observation(
                obs_id=f"obs:{ad.ad_id}:{scope_id}:cue:{rule.rule_id}:card{i}", ad_id=ad.ad_id,
                asset_path=str(path.relative_to(self.dataset_dir)).replace("\\", "/"), kind="scene",
                description=f"Gallery card {i} of {n}: “{cue}” {'visible' if shown else 'not visible'}: {v.get('evidence', '')}".strip(),
                frame_ids=list(v.get("frame_ids") or []), verified_by="model", confidence="medium", source_ids=[ad.ad_id])))
        where = (f"cards {', '.join(map(str, shown_cards))} of {n}" if shown_cards else f"none of the {n} cards")
        if polarity == "must_show":
            if shown_cards:
                return True, f"“{cue}” is visible on gallery {where}.", ids
            if unknown:
                return None, f"“{cue}” not verified on gallery cards {', '.join(map(str, unknown))}.", ids
            return False, f"“{cue}” is visible on {where}.", ids
        if shown_cards:
            return False, f"“{cue}” is visible on gallery {where}.", ids
        if unknown:
            return None, f"“{cue}” not verified on gallery cards {', '.join(map(str, unknown))}.", ids
        return True, f"“{cue}” is visible on {where}.", ids

    def _outside_window(self, rule: Rule, cue: str, polarity: str, ad: Ad, scope_id: str, path: Path, sha: str,
                        win: tuple[int, int], ids: list[str]) -> str:
        """Locate a missing must-show cue in whole scenes after the played window (explanation only)."""
        sc = video_scenes(path, self.cache)
        if win[1] >= sc["duration_ms"]:
            return ""
        f_end = window_frames(win, sc["fps"], sc["frame_count"])[1]
        later = scene_catalog(path, self.client, self.cache, window_ms=(win[1], sc["duration_ms"]), case_id=self.case_id,
                              errors=self.errors, scenes_filter=lambda s: s["start_frame"] >= f_end)
        if not later:
            return ""
        v = judge_cue(self.client, self.cache, asset_sha=sha, kind="video", requirement=rule_text(rule), cue=cue, check=polarity, path=path,
                      render=f"part of the original video after the played window ({fmt_ts(win[1], True)} onward); this part never played",
                      entries=later, case_id=self.case_id, errors=self.errors)
        if not v or v.get("verdict") != "shown":
            return ""
        rngs = frame_ranges(later, v["frame_ids"])
        a, b = rngs[0][0], rngs[-1][1]
        ids.append(self.add(Observation(
            obs_id=f"obs:{ad.ad_id}:{scope_id}:cue:{rule.rule_id}:outside", ad_id=ad.ad_id, asset_path=ad.media_path, kind="scene",
            description=f"“{cue}” first appears at {fmt_ts(a)} in the original video ({fmt_range(a, b)}), after this placement's played window ends at {fmt_ts(win[1], True)}; viewers never saw it.",
            start_ms=a, end_ms=b, frame_ids=[f for _, _, fs in rngs for f in fs], verified_by="model", confidence="medium",
            source_ids=[ad.ad_id])))
        return f" In the original video it first appears at {fmt_ts(a)}, after the played window ends at {fmt_ts(win[1], True)}."

    def _catalog_obs(self, ad: Ad, scope_id: str, entries: list[dict], kind: str, srcs: list[str], spec: Optional[dict]) -> None:
        for e in entries:
            text = " / ".join(f"“{t}”" for t in e.get("visible_text") or []) or "no legible text"
            ui = ("; UI: " + ", ".join(e["ui_elements"])) if e.get("ui_elements") else ""
            people = ("; people: " + ", ".join(e["people"])) if e.get("people") else ""
            if kind == "video":
                self.add(Observation(
                    obs_id=f"obs:{ad.ad_id}:{scope_id}:frame:{e['frame_id']}", ad_id=ad.ad_id, asset_path=ad.media_path, kind="scene",
                    description=f"Frame {e['frame_id']} ({fmt_range(e['start_ms'], e['end_ms'])}): {text}{ui}{people}. {e.get('layout', '')}".strip(),
                    start_ms=e["start_ms"], end_ms=e["end_ms"], frame_ids=[e["frame_id"]], verified_by="model", confidence="medium",
                    source_ids=[ad.ad_id] + srcs))
            else:
                b = e["box"]
                self.add(Observation(
                    obs_id=f"obs:{ad.ad_id}:{scope_id}:region:{e['region']}", ad_id=ad.ad_id, asset_path=ad.media_path,
                    kind="crop" if spec else "scene",
                    description=(f"Image {'region removed by the crop' if e['region'] == 'removed' else e['region'] + ' region'}, rows "
                                 f"{b['top']}-{b['top'] + b['height_px'] - 1}: {text}{ui}{people}. {e.get('layout', '')}").strip(),
                    frame_ids=[e["frame_id"]], crop={"top": b["top"], "height_px": b["height_px"], "of_px": spec["of_px"] if spec else b["height_px"]},
                    verified_by="model", confidence="medium", source_ids=[ad.ad_id]))


def id_key(identifier: str) -> tuple:
    """Numeric-aware sort key: ad_71 before ad_188."""
    m = re.search(r"(\d+)$", identifier or "")
    return ((identifier or "").rsplit("_", 1)[0], int(m.group(1)) if m else 0)


def pair_key(pair: tuple[str, str]) -> tuple:
    return (id_key(pair[0]), id_key(pair[1]))


def _norm(s: str) -> str:
    return re.sub(r"[\s\u2019'’\-]+", " ", (s or "").lower()).strip()


def _subject_ids(rule: Rule) -> tuple[set[str], set[str]]:
    ads = {s for s in rule.subjects if s.startswith("ad_") and ID_RE.match(s)}
    scopes = {s for s in rule.subjects if s.startswith("scope_") and ID_RE.match(s)}
    return ads, scopes


def _markets(ev: CaseEvidence) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for s in ev.scopes:
        for name in (s.region, s.country):
            if name:
                out.setdefault(name.lower(), set()).add(s.scope_id)
    return out


def _cue_phrases(rule: Rule, ev: CaseEvidence) -> list[str]:
    markets = _markets(ev)
    return [s for s in rule.subjects if not ID_RE.match(s) and s.lower() not in markets]


def rule_targets(rule: Rule, ev: CaseEvidence, pairs: dict[tuple[str, str], list]) -> list[tuple[str, str]]:
    """(ad_id, scope_id) pairs with a delivery that a creative rule applies to."""
    srcs = limit_sources(ev)
    ads, scopes = _subject_ids(rule)
    if rule.source_id in srcs:
        scope_id, ad_id, current = srcs[rule.source_id]
        if not current or (ads and ad_id not in ads) or (scopes and scope_id not in scopes):
            return []
        return [(ad_id, scope_id)] if (ad_id, scope_id) in pairs else []
    markets = _markets(ev)
    market_scopes: set[str] = set()
    for s in rule.subjects:
        market_scopes |= markets.get(s.lower(), set())
    out = []
    for (ad_id, scope_id) in sorted(pairs, key=pair_key):
        if ads and ad_id not in ads:
            continue
        if scopes and scope_id not in scopes:
            continue
        if market_scopes and scope_id not in market_scopes:
            continue
        out.append((ad_id, scope_id))
    return out


_NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
              "ten": 10}
_OPENING_RE = re.compile(r"\b(?:during|within|in)\s+the\s+(?:first|opening)\s+(?:(\d+(?:\.\d+)?|one|two|three|four|five|six|ten)\s+)?"
                         r"seconds?\b", re.I)


def opening_window_seconds(rule: Rule) -> Optional[float]:
    """Seconds of an opening-window timing clause ("during the first second", "within the first 3 seconds")."""
    for q in rule.quotes:
        m = _OPENING_RE.search(q.text)
        if m:
            n = m.group(1)
            if n is None:
                return 1.0
            return float(_NUM_WORDS.get(n.lower(), n))
    return None


def _crop_side(rule: Rule) -> str:
    t = rule_text(rule).lower()
    for side in ("bottom", "left", "right"):
        if re.search(rf"\b{side}\b", t):
            return side
    return "top"


def _crop_for(ad: Ad, rule: Rule, dataset_dir: Path) -> Optional[dict]:
    frac = rule.val("crop_fraction")
    path = asset_path(ad, dataset_dir)
    if frac is None or path is None:
        return None
    frac = frac if isinstance(frac, Fraction) else Fraction(str(frac))
    if asset_kind(path) == "image":
        w, h = image_size(path)
    else:
        sc = video_scenes(path)
        w, h = sc["width"], sc["height"]
    return crop_spec(w, h, frac, _crop_side(rule))


def _aspects(rule: Rule, ev: CaseEvidence) -> list[str]:
    flags = set(rule.flags)
    out = ["cardinality"] if media_cardinality(rule) else []     # deterministic, so it runs first
    if rule.get("max_duration_seconds") is not None or "max_duration" in flags:
        out.append("duration")
    if "text_only" in flags:
        out.append("text_only")
    if rule.get("crop_fraction") is not None or "crop" in flags:
        out.append("crop")
    if "copy_language" in flags:
        out.append("language")
    if flags & {"must_show", "must_not_show"} or (_cue_phrases(rule, ev) and not UNCHANGED_RE.search(rule_text(rule))):
        out.append("cue")
    if not out and UNCHANGED_RE.search(rule_text(rule)):
        out.append("unchanged")
    if not out and "served_window" in flags:
        out.append("window_only")
    return out


def _polarity(rule: Rule) -> str:
    if "must_not_show" in rule.flags:
        return "must_not_show"
    if "must_show" in rule.flags:
        return "must_show"
    return "must_not_show" if NEG_RE.search(rule_text(rule)) else "must_show"


# Clause-level polarity for rules that state both what must appear and what must not.
_CLAUSE_NEG = re.compile(r"\b(?:must not|must never|should not|may not|cannot|can't|do not|does not|is not|are not|not|"
                         r"never|no|outside|exclud\w*|insufficient|prohibited|forbidden|disallowed)\b", re.I)
_CLAUSE_POS = re.compile(r"\b(?:must|show|shows|shown|showing|display|displays|displayed|requires?|required|needs?|"
                         r"keep|use|uses|visible|legible|readable|reserved for|feature|features|include|includes)\b", re.I)
_CLAUSE_SPLIT = re.compile(r"(?<=[.;!?])\s+|,?\s+\b(?:and|but)\s+(?=(?:must|should|may|cannot|can't|do not|does not|never)\b)",
                           re.I)
_WITHOUT = re.compile(r"\bwithout\b", re.I)


def _clauses(text: str) -> list[tuple[str, Optional[str]]]:
    """(clause, polarity or None) for each clause; "show X without Y" yields a positive and a negative part."""
    out: list[tuple[str, Optional[str]]] = []
    for c in _CLAUSE_SPLIT.split(text or ""):
        parts = _WITHOUT.split(c, maxsplit=1)
        if len(parts) == 2:
            out.append((parts[0], "must_not_show" if _CLAUSE_NEG.search(parts[0]) else
                        ("must_show" if _CLAUSE_POS.search(parts[0]) else None)))
            out.append((parts[1], "must_not_show"))
            continue
        out.append((c, "must_not_show" if _CLAUSE_NEG.search(c) else ("must_show" if _CLAUSE_POS.search(c) else None)))
    return out


def cue_polarity(rule: Rule, cue: str) -> str:
    """Polarity of one cue. A rule flagged with only one polarity keeps it. When a rule states both ("show the A
    ...; the B cannot be used"), each cue takes the polarity of the clauses that mention it; clauses that disagree,
    or a cue no clause mentions, fall back to the rule's polarity."""
    flags = set(rule.flags)
    if not ({"must_show", "must_not_show"} <= flags):
        return _polarity(rule)
    key = _norm(cue)
    seen = {pol for clause, pol in _clauses(rule_text(rule)) if pol and key and key in _norm(clause)}
    return seen.pop() if len(seen) == 1 else _polarity(rule)


def cue_opening_seconds(rule: Rule, cue: str, n_cues: int) -> Optional[float]:
    """Opening-window seconds that time this cue: the clause that states the window must mention the cue, or the
    rule has a single cue ("... a legible wrapper in the opening second")."""
    key = _norm(cue)
    for q in rule.quotes:
        for clause, _ in _clauses(q.text):
            m = _OPENING_RE.search(clause)
            if not m or not (n_cues == 1 or (key and key in _norm(clause))):
                continue
            n = m.group(1)
            return 1.0 if n is None else float(_NUM_WORDS.get(n.lower(), n))
    return None


_REMAINDER_STOP = {"the", "a", "an", "and", "or", "of", "with", "its", "their", "this", "that", "for", "in", "on", "at"}

# -- media cardinality ("accepts exactly one image", "at most two cards", "a multi-image carousel") ---------------
_CARD_NUM = r"(?P<n>\d+|one|two|three|four|five|six|seven|eight|nine|ten)"
_CARD_NOUN = (r"(?P<noun>images?|stills?|photos?|photographs?|pictures?|cards?|slides?|panels?|assets?|files?|"
              r"videos?|clips?)")
_CARD_GAP = r"(?:[\w-]+\s+){0,2}?"
_CARD_PATTERNS = [
    ("eq", re.compile(rf"\b(?:exactly|only|just)\s+{_CARD_NUM}\s+{_CARD_GAP}{_CARD_NOUN}\b", re.I)),
    ("eq", re.compile(rf"\b{_CARD_NUM}\s+{_CARD_GAP}{_CARD_NOUN}\s+only\b", re.I)),
    ("eq1", re.compile(rf"\b(?:a\s+)?single[\s-]+{_CARD_GAP}{_CARD_NOUN}\b", re.I)),
    ("le", re.compile(rf"\b(?:at most|no more than|not more than|up to|a maximum of|maximum of)\s+{_CARD_NUM}\s+"
                      rf"{_CARD_GAP}{_CARD_NOUN}\b", re.I)),
    ("ge", re.compile(rf"\b(?:at least|a minimum of|minimum of|no fewer than|not fewer than)\s+{_CARD_NUM}\s+"
                      rf"{_CARD_GAP}{_CARD_NOUN}\b", re.I)),
    ("multi", re.compile(r"\b(?:multi-image|multi-card|multi-photo|multiple (?:images|stills|photos|cards|slides)|"
                         r"several (?:images|stills|photos|cards|slides)|more than one (?:image|still|photo|card|slide)|"
                         r"carousel|gallery)\b", re.I)),
]
_VIDEO_NOUN = re.compile(r"^(?:videos?|clips?)$", re.I)
_ANY_NOUN = re.compile(r"^(?:assets?|files?)$", re.I)


def media_cardinality(rule: Rule) -> list[tuple[str, int, str, str]]:
    """Count terms a creative rule states about its media: (op, n, counted, phrase) with op in eq/le/ge and counted
    in image/video/asset. "Multi-image" wording means at least two images in a positive clause and at most one in a
    negative clause ("a carousel is outside this slot"); a clause with neither reading is skipped."""
    out: list[tuple[str, int, str, str]] = []
    seen: set[tuple[str, int, str]] = set()
    for q in rule.quotes:
        for clause, pol in _clauses(q.text):
            for op, rx in _CARD_PATTERNS:
                for m in rx.finditer(clause):
                    noun = (m.groupdict().get("noun") or "image").lower()
                    counted = "video" if _VIDEO_NOUN.match(noun) else ("asset" if _ANY_NOUN.match(noun) else "image")
                    if op == "multi":
                        # A bare "carousel"/"gallery" in a positive clause usually names the format being discussed,
                        # not a count requirement, so it only counts when a negative clause rules it out.
                        bare = m.group(0).lower() in ("carousel", "gallery")
                        if pol is None or (bare and pol != "must_not_show"):
                            continue
                        op_n = ("le", 1) if pol == "must_not_show" else ("ge", 2)
                    elif op == "eq1":
                        op_n = ("eq", 1)
                    else:
                        raw = m.group("n").lower()
                        op_n = (op, int(raw) if raw.isdigit() else _NUM_WORDS[raw])
                        if pol == "must_not_show" and op == "eq":
                            continue        # "not just one image": no usable count
                    key = (op_n[0], op_n[1], counted)
                    if key not in seen:
                        seen.add(key)
                        out.append((op_n[0], op_n[1], counted, m.group(0)))
    return out


def media_counts(ad: Ad) -> dict[str, int]:
    """Images, videos and assets in the delivered ad (one media path per line; text-only ads have none)."""
    lines = [p.strip() for p in (ad.media_path or "").splitlines() if p.strip()]
    kinds = [asset_kind(p) for p in lines]
    return {"image": kinds.count("image"), "video": kinds.count("video"), "asset": len(lines)}


def visual_remainder(topic_text: str, copy_quote: str) -> str:
    """The part of a mixed topic that the ad text did not already carry: "Riverside, Pune cafe storefront" with
    copy quote "Riverside, Pune" -> "cafe storefront". Returns the topic unchanged when nothing meaningful remains
    or the quote is not part of the topic."""
    t, q = _norm(topic_text), _norm(copy_quote)
    if not q or q not in t or q == t:
        return topic_text
    rest = re.sub(r"\s+", " ", t.replace(q, " ")).strip(" ,;:-")
    words = [w for w in re.split(r"[\s,]+", rest) if w]
    if not any(re.search(r"[a-z]", w) and w not in _REMAINDER_STOP for w in words):
        return topic_text
    return rest


def check_requirements(ev: CaseEvidence, rules: Any, client: Any, cache: Any, *,
                       dataset_dir: Path | str = config.DATASET_DIR) -> tuple[list[RequirementCheck], list[Observation]]:
    """RequirementCheck per (active creative_requirement rule, matching (ad, scope) with a delivery).

    Deterministic aspects run first (played duration from segment rows,
    text-only, crop geometry, copy language). Visual cues are judged by the
    model over catalog frames inside the served window; a crop rule for the
    same placement makes the crop the render that is judged. ``satisfied`` is
    None when the fact cannot be established (no client, model uncertain,
    rejected frame IDs, audio/motion on a still). Rules that share one quoted
    sentence containing " or " are treated as alternatives.
    """
    all_rules = rule_list(rules)
    reqs = [r for r in all_rules if r.kind == "creative_requirement" and rule_is_current(r, ev, all_rules)]
    ck = _Checker(ev, all_rules, client, cache, Path(dataset_dir))
    for (ad_id, scope_id), dels in sorted(ck.pairs.items(), key=lambda kv: pair_key(kv[0])):
        ck.base_video_observations(ev.ads[ad_id], scope_id, dels)
    targets = {r.rule_id: rule_targets(r, ev, ck.pairs) for r in reqs}
    crop_rules: dict[tuple[str, str], Rule] = {}
    for r in reqs:
        if "crop" in _aspects(r, ev) and r.get("crop_fraction") is not None:
            for t in targets[r.rule_id]:
                crop_rules.setdefault(t, r)
    raw: list[tuple[Rule, RequirementCheck, str]] = []
    for r in reqs:
        aspects = _aspects(r, ev)
        for ad_id, scope_id in targets[r.rule_id]:
            ad = ev.ads[ad_id]
            dels = ck.pairs[(ad_id, scope_id)]
            crop_rule = crop_rules.get((ad_id, scope_id))
            spec = _crop_for(ad, crop_rule, ck.dataset_dir) if crop_rule else None
            parts: list[tuple[Optional[bool], str, list[str]]] = []
            skipped: list[str] = []
            for a in aspects:
                if any(p[0] is False for p in parts):
                    skipped.append(a)          # a failed aspect already decides the check; save model calls
                    continue
                if a == "cardinality":
                    parts.append(ck.cardinality(r, ad))
                elif a == "duration":
                    parts.append(ck.duration(r, ad, scope_id, dels))
                elif a == "text_only":
                    parts.append(ck.text_only(r, ad))
                elif a == "crop":
                    parts.append(ck.crop(r, ad, scope_id, _crop_for(ad, r, ck.dataset_dir)))
                elif a == "language":
                    parts.append(ck.language(r, ad, scope_id))
                elif a == "cue":
                    phrases = _cue_phrases(r, ev) or [r.condition or rule_text(r)]
                    for cue in phrases:
                        parts.extend(ck.routed_cue(r, cue, cue_polarity(r, cue), ad, scope_id, dels, spec))
                elif a == "unchanged":
                    parts.append((True, "The placement uses the delivered ad's own copy, CTA and asset.", []))
                elif a == "window_only":
                    parts.append((True, "Checks use the footage that played in this placement (segment rows).", []))
            if not parts:
                parts.append((None, "Creative requirement has no machine-checkable term.", []))
            vals = [p[0] for p in parts]
            sat = False if any(v is False for v in vals) else (None if any(v is None for v in vals) else True)
            detail = f"{r.source_id}: " + " ".join(p[1] for p in parts if p[1])
            if skipped:
                detail += f" Not checked after the failure: {', '.join(skipped)}."
            obs_ids = [o for p in parts for o in p[2]]
            chk = RequirementCheck(rule_id=r.rule_id, ad_id=ad_id, scope_id=scope_id, satisfied=sat, detail=detail,
                                   observation_ids=list(dict.fromkeys(obs_ids)))
            raw.append((r, chk, aspects[0] if aspects else ""))
    return _apply_alternatives(raw), list(ck.obs.values())


def _apply_alternatives(raw: list[tuple[Rule, RequirementCheck, str]]) -> list[RequirementCheck]:
    """Rules from one source sharing a quote span that contains ' or ' are either-or alternatives."""
    groups: dict[tuple, list[int]] = {}
    for i, (r, c, _) in enumerate(raw):
        if not r.quotes:
            continue
        q = r.quotes[0]
        if re.search(r"\bor\b", q.text):
            groups.setdefault((r.source_id, q.start, q.end, c.ad_id, c.scope_id), []).append(i)
    out = [c for _, c, _ in raw]
    for idx in groups.values():
        if len(idx) < 2:
            continue
        vals = [raw[i][1].satisfied for i in idx]
        sat = True if any(v is True for v in vals) else (None if any(v is None for v in vals) else False)
        names = ", ".join(raw[i][0].rule_id for i in idx)
        for i in idx:
            c = raw[i][1]
            out[i] = RequirementCheck(rule_id=c.rule_id, ad_id=c.ad_id, scope_id=c.scope_id, satisfied=sat,
                                      detail=c.detail + f" Either-or requirement with {names}: met if any alternative holds.",
                                      observation_ids=c.observation_ids)
    return out


# ---------------------------------------------------------------------------
# Element references (shared with experiments.propose_test)
# ---------------------------------------------------------------------------

ELEMENT_PATTERNS: list[tuple[str, str]] = [
    (r"opening[- ]shot|opening scene|first scene|opening frame|opening edit|open(?:s|ing)? with|opener", "opening_scene"),
    (r"opening[- ]line|first line|first sentence|opening sentence|opening[- ]copy|headline", "first_line"),
    (r"sentence about ([\w-]+)|([\w-]+)[- ]message|([\w-]+)[- ]instruction", "sentence"),
    (r"\bCTA\b|call to action|button", "cta"),
    (r"\blanguage\b", "language"),
    (r"framing|composition", "composition"),
    (r"\bcrop\b", "crop"),
]

_SYNONYMS = {"verif": ("verif", "check", "confirm", "expected output"), "deliver": ("deliver", "shipping", "ship"),
             "price": ("price", "cost", "$", "save"), "pickup": ("pickup", "pick up", "pick-up")}


def resolve_element(text: str) -> Optional[tuple[str, Optional[str]]]:
    """(element_kind, topic word) from requested-answer text, first match by position."""
    best = None
    for pat, kind in ELEMENT_PATTERNS:
        m = re.search(pat, text or "", re.I)
        if m and (best is None or m.start() < best[0]):
            topic = next((g for g in m.groups() if g), None) if m.groups() else None
            best = (m.start(), kind, topic)
    return (best[1], best[2]) if best else None


def copy_sentences(copy: Optional[str]) -> list[str]:
    parts = []
    for line in (copy or "").splitlines():
        parts += [s.strip() for s in re.split(r"(?<=[.!?])\s+", line) if s.strip()]
    return parts


def sentence_about(copy: Optional[str], topic: Optional[str]) -> Optional[tuple[int, str]]:
    sents = copy_sentences(copy)
    if not topic:
        return None
    t = topic.lower()
    keys = next((v for k, v in _SYNONYMS.items() if t.startswith(k)), (t[:6],))
    for i, s in enumerate(sents):
        if any(k in s.lower() for k in keys):
            return i, s
    return None


ORDINALS = ["first", "second", "third", "fourth", "fifth"]


def _segment_engagement(ev: CaseEvidence, delivery_ids: list[str]) -> list[dict]:
    rows = []
    for did in delivery_ids:
        for s in ev.segments.get(did, []):
            if s.cta_clicks is None or not s.playbacks_at_start:
                continue
            rows.append({"segment": s.segment_report_id, "delivery_id": did, "start_ms": s.segment_start_ms, "end_ms": s.segment_end_ms,
                         "clicks": s.cta_clicks, "starts": s.playbacks_at_start, "rate": Fraction(100 * s.cta_clicks, s.playbacks_at_start)})
    return rows


def element_reference(ev: CaseEvidence, ad: Ad, scope_id: Optional[str], kind: str, topic: Optional[str],
                      observations: list[Observation]) -> dict:
    """Current state of a creative element with an exact reference and source.

    Returns {element, kind, reference, source_id, current, detail}.
    """
    obs = [o for o in observations if o.ad_id == ad.ad_id and (scope_id is None or f":{scope_id}:" in o.obs_id or o.obs_id.count(":") < 3)]
    dels = [d for d in ev.deliveries if d.ad_id == ad.ad_id and (scope_id is None or d.scope_id == scope_id)]
    out = {"kind": kind, "element": kind.replace("_", " "), "reference": None, "source_id": ad.ad_id, "current": None, "detail": ""}
    sents = copy_sentences(ad.ad_copy)
    if kind == "opening_scene":
        out["element"] = "video opening"
        eng = [r for r in _segment_engagement(ev, [d.delivery_id for d in dels]) if r["start_ms"] > 0]
        if eng:
            best = max(eng, key=lambda r: (r["rate"], -r["start_ms"]))
            out["reference"] = fmt_range(best["start_ms"], best["end_ms"], short=True, precise_end=True)
            out["source_id"] = best["segment"]
            scene_txt = _text_in_range(obs, best["start_ms"], best["end_ms"])
            out["current"] = scene_txt
            out["detail"] = (f"Segment {best['segment']} ({out['reference']}) drew {best['clicks']} CTA clicks from {best['starts']} "
                             f"playbacks at its start ({_pct_text(best['rate'])} per 100), the highest after the opening.")
            out["move_scene"] = {"start_ms": best["start_ms"], "end_ms": best["end_ms"], "text": scene_txt}
            return out
        kind = "opening_headline"          # no segment engagement: change the opening headline instead
        out["kind"] = kind
    if kind == "opening_headline":
        out["element"] = "opening headline"
        first = next((o for o in sorted(obs, key=lambda o: o.start_ms or 0) if o.kind == "scene" and o.verified_by == "opencv" and o.start_ms == 0), None)
        if first is not None:
            out["reference"] = fmt_range(first.start_ms, first.end_ms, short=True)
            did = next((d.delivery_id for d in dels if ev.segments.get(d.delivery_id)), None)
            out["source_id"] = segment_at(ev, did, 0) if did else ad.ad_id
            out["current"] = _text_in_range(obs, first.start_ms, first.end_ms)
            out["detail"] = f"Opening scene {out['reference']} before the first cut."
        return out
    if kind in ("first_line", "sentence"):
        idx = 0
        if kind == "sentence":
            hit = sentence_about(ad.ad_copy, topic)
            if hit:
                idx = hit[0]
            out["element"] = f"{ORDINALS[idx] if idx < len(ORDINALS) else 'one'} sentence of the copy"
        else:
            out["element"] = "first line of the copy"
        if sents:
            out["reference"] = sents[idx]
            out["current"] = sents[idx]
        return out
    if kind == "cta":
        out["element"] = "CTA"
        out["reference"] = ad.cta
        out["current"] = ad.cta
        return out
    if kind == "language":
        info = copy_language(ad.ad_copy, getattr(ev.scope(scope_id), "language", None) if scope_id else None)
        out["element"] = "copy language"
        out["reference"] = sents[0] if sents else None
        out["current"] = info["label"]
        return out
    if kind in ("composition", "crop"):
        out["element"] = "image composition" if kind == "composition" else "image crop"
        region = next((o for o in obs if o.kind in ("crop", "scene") and o.verified_by in ("model", "opencv") and o.crop), None)
        if region is not None:
            out["reference"] = region.description
        elif ad.media_path:
            out["reference"] = Path(ad.media_path).name
        return out
    return out


def _text_in_range(obs: list[Observation], a: int, b: int) -> Optional[str]:
    texts = []
    for o in sorted(obs, key=lambda o: (o.start_ms or 0)):
        if o.verified_by != "model" or o.start_ms is None or o.end_ms is None or ":frame:" not in o.obs_id:
            continue
        if o.start_ms < b and o.end_ms > a:
            texts += re.findall(r"“([^”]+)”", o.description)
    return " / ".join(dict.fromkeys(texts)) or None


def _pct_text(x: Fraction) -> str:
    d = (Decimal(x.numerator) / Decimal(x.denominator)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return format(d.normalize(), "f")


# ---------------------------------------------------------------------------
# Creative recommendations
# ---------------------------------------------------------------------------

_ASK_CREATIVE = re.compile(r"\b(creative|edit|brief|opening|headline|copy|cta|test|cut|image|still|crop|timestamp|caption|line)\b", re.I)


def _asked(rules: Any, ev: CaseEvidence) -> tuple[bool, bool, str]:
    """(asks for a creative edit or test, asks for a new brief, text of the asks)."""
    ras = required_answers(rules)
    if ras:
        rel = [ra for ra in ras if ra.topic in ("creative", "test_design")]
        text = " ".join(f"{ra.quote.text} {ra.ask}" for ra in rel)
        brief = any(re.search(r"\bbrief\b|new creative|new ad|new video|new image", f"{ra.quote.text} {ra.ask}", re.I) for ra in rel)
        return bool(rel), brief, text
    # Fallback without extracted answers: only sentences that ask for something creative.
    sents = [s for s in re.split(r"(?<=[.?!])\s+", ev.request.question)
             if re.search(r"\b(propose|recommend|suggest|draft|sketch|specify|design|give)\b", s, re.I) and _ASK_CREATIVE.search(s)]
    brief = any(re.search(r"\bbrief\b", s, re.I) for s in sents)
    return bool(sents), brief, " ".join(sents)


def creative_recommendations(ev: CaseEvidence, rules: Any, alloc: Optional[AllocationResult], candidates: list,
                             observations: list[Observation], comparisons: list[Comparison]) -> list[CreativeRecommendation]:
    """Keep the approved cue and recommend one specific edit (plus a brief when asked).

    References are original-video time ranges intersected with what played,
    image details or exact copy lines; ``source_id`` names the segment, ad or
    limit record behind each one. Proposed wording is never invented here:
    new language is marked ``extra.new_language`` for the writer to draft.
    """
    asked, brief, ask_text = _asked(rules, ev)
    proposed = [c for c in comparisons if c.status == "proposed"]
    if (not proposed and not brief and re.search(r"which message can travel", ev.request.question, re.I)
            and not re.search(r"\b(?:rewrite|draft|write|change the copy)\b", ev.request.question, re.I)):
        # A transfer check asks about existing approved wording, not a speculative rewrite.
        return [CreativeRecommendation(ad_variant_id=l.ad_id, element="approved copy",
                    proposed_change=f"Keep the existing caption and CTA in {ev.scope(l.scope_id).region}.",
                    reference=ev.ads[l.ad_id].ad_copy, source_id=l.ad_id, extra={"action": "keep"})
                for l in alloc.lines if ev.ads[l.ad_id].ad_copy] if alloc else []
    if not asked and not proposed:
        return []
    recs: list[CreativeRecommendation] = []
    funded = [l for l in (alloc.lines if alloc else []) if l.amount_cents > 0]
    funded.sort(key=lambda l: (-l.amount_cents, l.ad_id, l.scope_id))
    obs_by_id = {o.obs_id: o for o in observations}
    # 1. Keep the approved cue on each funded placement.
    seen: set[tuple[str, str]] = set()
    for line in funded:
        ad = ev.ads.get(line.ad_id)
        if ad is None:
            continue
        cue_obs = [o for o in observations if o.obs_id.startswith(f"obs:{ad.ad_id}:{line.scope_id}:cue:")
                   and not o.obs_id.endswith((":absent", ":outside")) and o.verified_by == "model"]
        for o in cue_obs:
            m = re.match(r"“([^”]+)”", o.description)
            cue = m.group(1) if m else "required cue"
            if (ad.ad_id, cue) in seen:
                continue
            seen.add((ad.ad_id, cue))
            ref, src = None, ad.ad_id
            if o.start_ms is not None and o.end_ms is not None:
                did = next((s for s in o.source_ids if s.startswith("delivery_")), None)
                win = served_window(ev, did) if did else None
                ref = fmt_range(o.start_ms, o.end_ms, short=True, precise_end=bool(win and o.end_ms == win[1]))
                src = (segment_at(ev, did, o.start_ms) if did else None) or ad.ad_id
            elif o.crop:
                ref = f"top {o.crop['height_px']} of {o.crop['of_px']} px"
                src = next((s for s in o.source_ids if s != ad.ad_id), ad.ad_id)
            recs.append(CreativeRecommendation(
                ad_variant_id=ad.ad_id, element=cue, proposed_change=f"Keep {cue} exactly as served in {line.scope_id}.",
                reference=ref, reason=o.description, source_id=src,
                extra={"action": "keep", "observation_ids": [o.obs_id], "scope_id": line.scope_id}))
        crop_obs = obs_by_id.get(f"obs:{ad.ad_id}:{line.scope_id}:crop")
        if crop_obs is not None and crop_obs.crop:
            recs.append(CreativeRecommendation(
                ad_variant_id=ad.ad_id, element="image crop",
                proposed_change=f"Serve only the approved top {crop_obs.crop['height_px']} of {crop_obs.crop['of_px']} pixel rows; keep the copy and CTA unchanged.",
                reference=f"rows 0-{crop_obs.crop['height_px'] - 1} of {crop_obs.crop['of_px']}", reason=crop_obs.description,
                source_id=next((s for s in crop_obs.source_ids if s != ad.ad_id), ad.ad_id),
                extra={"action": "crop", "observation_ids": [crop_obs.obs_id], "scope_id": line.scope_id}))
    # 2. One specific edit: the proposed test's single change, or the requested element.
    edit_done = False
    for comp in proposed:
        x = comp.extra or {}
        if x.get("supplied_variants"):
            edit_done = True
            continue
        ad = _ad_for_variant(ev, x.get("base_ad_id"))
        if ad is None:
            continue
        ref = x.get("reference") or {}
        recs.append(CreativeRecommendation(
            ad_variant_id=ad.ad_id, element=ref.get("element") or (comp.varied[0] if comp.varied else "creative element"),
            proposed_change=x.get("proposed_change") or f"Test a new version of {comp.varied[0] if comp.varied else 'the element'}.",
            reference=ref.get("reference"), reason=ref.get("detail") or comp.decision_rule, source_id=ref.get("source_id") or ad.ad_id,
            extra={"action": "edit", "new_language": bool(x.get("new_language")), "current": ref.get("current"),
                   "comparison": "proposed", "scope_id": x.get("scope_id")}))
        edit_done = True
        break
    if any(r.extra.get("action") == "crop" for r in recs) and "supplied caption" in ev.request.question.lower():
        return recs
    if asked and not edit_done:
        base = None
        for line in funded:
            base = (ev.ads.get(line.ad_id), line.scope_id)
            break
        if base is None:
            pairs = sorted(client_pairs(ev, True), key=pair_key)
            if pairs:
                base = (ev.ads.get(pairs[0][0]), pairs[0][1])
        if base and base[0] is not None:
            ad, scope_id = base
            kind, topic = resolve_element(ask_text) or (_default_element(ad), None)
            ref = element_reference(ev, ad, scope_id, kind, topic, observations)
            recs.append(CreativeRecommendation(
                ad_variant_id=ad.ad_id, element=ref["element"], proposed_change=edit_text(ref, ad),
                reference=ref["reference"], reason=ref["detail"] or None, source_id=ref["source_id"],
                extra={"action": "edit", "new_language": ref["kind"] not in ("opening_scene", "crop"), "current": ref["current"],
                       "scope_id": scope_id}))
    # 3. New creative brief when asked.
    if brief:
        recs.append(_brief(ev, funded, observations))
    return recs


def _default_element(ad: Ad) -> str:
    kind = asset_kind(ad.media_path)
    if kind == "video":
        return "opening_headline"
    return "first_line"


def edit_text(ref: dict, ad: Ad) -> str:
    """Deterministic description of the edit; new wording is left to the writer and flagged as new."""
    k = ref["kind"]
    if k == "opening_scene" and ref.get("move_scene"):
        txt = ref["move_scene"].get("text")
        return (f"Open with the scene now at {ref['reference']}" + (f" showing “{txt}”" if txt else "") +
                ", keeping the rest of the cut, copy and CTA unchanged.")
    if k in ("opening_headline", "opening_scene"):
        cur = f" (currently “{ref['current']}”)" if ref.get("current") else ""
        return f"Replace the on-screen opening headline{cur} with one new line (new copy, to be written); keep the rest of the cut unchanged."
    if k in ("first_line", "sentence"):
        cur = f"“{ref['reference']}”" if ref.get("reference") else "the current line"
        return f"Rewrite {ref['element']} {cur} as one new line (new copy, to be written); keep every other sentence, the CTA and the asset."
    if k == "cta":
        return f"Test one new CTA label in place of “{ad.cta}” (new copy); keep the asset and copy."
    if k == "language":
        return "Test the copy in the audience's language setting (new translation); keep the asset and CTA."
    if k in ("composition", "crop"):
        return "Make one matched variant of the still that changes only this element; keep the product, background, caption and CTA."
    return "Change only this element in a matched variant."


def _brief(ev: CaseEvidence, funded: list, observations: list[Observation]) -> CreativeRecommendation:
    base = ev.ads.get(funded[0].ad_id) if funded else None
    cue_obs = [o for o in observations if base and o.ad_id == base.ad_id and (
        ":cue:" in o.obs_id and o.verified_by == "model" and not o.obs_id.endswith((":absent", ":outside")))]
    scene = cue_obs[0].description if cue_obs else None
    brief = {
        "scene": scene or (f"Open on the product as shown in {Path(base.media_path).name}" if base and base.media_path else None),
        "headline": "new (to be written)",
        "cta": base.cta if base else None,
    }
    return CreativeRecommendation(ad_variant_id=None, element="new creative brief",
                                  proposed_change="New creative brief: " + "; ".join(f"{k}: {v}" for k, v in brief.items() if v),
                                  reference=scene, reason="Built from the verified cue and the funded placement.",
                                  source_id=(cue_obs[0].source_ids[0] if cue_obs and cue_obs[0].source_ids else (base.ad_id if base else None)),
                                  extra={"action": "brief", "brief": brief, "new_language": True})
