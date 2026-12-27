"""Cache silent source frames shared by Studio and the native renderer."""
from pathlib import Path
import subprocess as sp
import imageio_ffmpeg

demo = Path(__file__).resolve().parents[1]
root = demo / 'public/film'
for folder in ('ads', 'sola'):
    for src in (root / folder).glob('*.mp4'):
        output = root / 'frames' / src.stem
        output.mkdir(parents=True, exist_ok=True)
        if (output / 'count.txt').exists():
            continue
        sp.run([imageio_ffmpeg.get_ffmpeg_exe(), '-loglevel', 'error','-y',
                '-i', src, '-t', '7', '-vf','fps=30', '-q:v','2',
                '-start_number','0', output / '%d.jpg'], check=True)
        frames = len(list(output.glob('*.jpg')))
        (output / 'count.txt').write_text(str(frames))
        print(src.stem,frames,flush=True)
