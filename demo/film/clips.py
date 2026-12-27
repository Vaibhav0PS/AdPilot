"""Cut the archive commercials used by the film.

Every source is a public-domain item in the Internet Archive's Prelinger
collection (https://archive.org/details/prelinger). Downloads are cached in
film/cache/raw and trimmed into public/film/ads.

Run from adpilot/demo:  python film/clips.py
"""
import pathlib
import subprocess
import urllib.request

import imageio_ffmpeg

HERE = pathlib.Path(__file__).parent
RAW = HERE / "cache" / "raw"
AUDIO = HERE / "cache" / "audio"
OUT = HERE.parent / "public" / "film" / "ads"
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()

# name: (archive.org item, start second, length)
FEATURE = {
    "rocket": ("Cheerios1960", 2.05, 5.2),
    "boxes": ("kelloggs_variety_pak", 3.6, 2.6),
    "party": ("kodak_instamatic", 42.0, 1.8),
    "numbers": ("CrestToothpa", 31.25, 2.3),
    "what": ("chevrolet", 29.0, 2.0),
    "face": ("BountyPaperT", 12.2, 2.6),
}

WALL = {
    "w01": ("Cheerios1960", 23.5, 3.4),
    "w02": ("kelloggs_variety_pak", 14.5, 3.4),
    "w03": ("kodak_instamatic", 53.5, 3.4),
    "w04": ("CrestToothpa", 40.0, 3.4),
    "w05": ("chevrolet", 38.0, 3.4),
    "w06": ("BountyPaperT", 51.0, 3.4),
    "w07": ("FolgersCoffe", 55.0, 3.4),
    "w08": ("ivory_soap", 33.0, 3.4),
    "w09": ("tide_xk", 13.0, 3.4),
    "w10": ("rca_victor", 58.0, 3.4),
    "w11": ("wonder_bread", 2.0, 3.4),
    "w12": ("post_grape-nuts_flakes", 9.0, 3.4),
}


def source(item):
    path = RAW / f"{item}.mp4"
    if not path.exists():
        url = f"https://archive.org/download/{item}/{item}.mp4"
        print("downloading", url)
        urllib.request.urlretrieve(url, path)
    return path


def run(*args):
    subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def main():
    for folder in (RAW, AUDIO, OUT):
        folder.mkdir(parents=True, exist_ok=True)
    for name, (item, start, seconds) in {**FEATURE, **WALL}.items():
        src = source(item)
        size = "640:480" if name in FEATURE else "384:288"
        run("-ss", str(start), "-i", str(src), "-t", str(seconds), "-an",
            "-vf", f"scale={size}:flags=lanczos,fps=30",
            "-c:v", "libx264", "-preset", "slow", "-crf", "20",
            "-pix_fmt", "yuv420p", "-g", "15", "-movflags", "+faststart",
            str(OUT / f"{name}.mp4"))
        run("-ss", str(start), "-i", str(src), "-t", str(seconds), "-vn",
            "-ac", "2", "-ar", "48000", str(AUDIO / f"{name}.wav"))
        print(name, item, f"{(OUT / f'{name}.mp4').stat().st_size / 1e6:.2f} MB")


main()
