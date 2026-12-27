"""Picture assets for the film: the three Sola cuts and TV static.

Run from adpilot/demo:  python film/assets.py
"""
import pathlib
import subprocess

import imageio_ffmpeg
import numpy as np
from PIL import Image

HERE = pathlib.Path(__file__).parent
ROOT = HERE.parent
OUT = ROOT / "public" / "film"
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()

SOLA = {
    "citrus": ROOT.parent / "dataset" / "media" / "sola" / "citrus-rush.mp4",
    "offer": ROOT.parent / "dataset" / "media" / "sola" / "offer-first.mp4",
    "slice": ROOT.parent / "dataset" / "media" / "sola" / "slice-first.mp4",
}


def main():
    (OUT / "sola").mkdir(parents=True, exist_ok=True)
    for name, source in SOLA.items():
        subprocess.run(
            [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", str(source), "-an",
             "-vf", "scale=1280:720:flags=lanczos,fps=30", "-c:v", "libx264", "-preset", "slow", "-crf", "21",
             "-pix_fmt", "yuv420p", "-g", "15", "-movflags", "+faststart", str(OUT / "sola" / f"{name}.mp4")],
            check=True)
    (OUT / "noise").mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(3)
    for i in range(6):
        grain = rng.integers(0, 255, (270, 480), dtype=np.uint8)
        lines = (rng.random((270, 1)) * 90).astype(np.int16) - 45
        frame = np.clip(grain.astype(np.int16) + lines, 0, 255).astype(np.uint8)
        Image.fromarray(frame, "L").save(OUT / "noise" / f"{i}.png")
    print("assets ready")


main()
