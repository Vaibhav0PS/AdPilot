"""Conform both narrators to 1.20x playback, preserving their pitches.

The narration WAV and its PocketSphinx word alignments live in film/cache.
The public soundtrack and JSON are sufficient for both renderers.
"""
import json
import subprocess as sp
from pathlib import Path

import imageio_ffmpeg
import numpy as np

demo = Path(__file__).resolve().parents[1]
cache = demo / 'film/cache'
exe = imageio_ffmpeg.get_ffmpeg_exe()
sr = 48000
speed = 1.20
frames = round(129 * 60 / speed)
rate = 8130 / frames  # Original animation seconds per finished second

# The row key is a picture cue. A vertical bar starts a new caption.
# Numeric suffixes group several spoken words under one printed token.
script = """rocket In 1960,:2
breakfast Cheerios launched a rocket|to sell breakfast.
boxes Kellogg's gave her every box they had.
party Kodak threw a party,
numbers and Crest brought percentages.
wall Somebody paid for every second of that.
question And they all wanted to know one thing.
stamp Did it work?
later 66:2 years later, we're still asking.
meet Sola has $1,500:3 left
budget and three versions of one ad.
cheap This one's cheapest
four at $4:2 an order.
fund Would you fund it?
catch Well, here's what the spreadsheet leaves out.
rules The client wants the can on screen|in the first second.
returns Returns can't exceed 8%,:2
late and late reports don't count.
agent That's why we built AdPilot.:2
reads It reads the reports,|checks the rules, and watches each video.
slice That $4:2 ad?
orange Two full seconds of orange|before the can appears.
refuse So it's out.
plan AdPilot:2 allocates $1,250,:5|holds back $250,:4 and shows you why.
upload You might think,|just upload the video to an AI.:2
tip Well, that's only the tip.
cutoff Underneath, we filter out late reports.
quote We quote each rule in the client's own words|and check it in code.
templates Templates handle more than half the text
free without a single AI:2 call.
frames And the model only sees frames|that actually played.
cents Python handles the money,
math so every decision adds up to the last cent.
ledger We check the cost before each call|and reuse answers when we can.
checker Then a separate program|double-checks:2 every decision.
proud Here's my favorite part.
cost The cost.
estimate We estimated our first design on AWS:3|would cost about $16:2 a run.
ship The version we shipped|came in at about 90¢.:2
per That's 500:2 budget decisions|for less than a fifth of a cent each.
bigger A much bigger model got
same the same score on our vision test,|at six times the price.
zero Our independent checker found zero failures.
human It flagged five cases for human review.
yours Try it yourself.|Drop in a video and see what AdPilot:2 finds.
end AdPilot.:2
video The video is the tip.
trust Everything underneath|is why you can trust it."""


def read(path):
    raw = sp.check_output([exe, '-v', 'error', '-i', path, '-ar', str(sr),
                           '-ac', '2', '-f', 'f32le', '-'])
    return np.frombuffer(raw, np.float32).reshape(-1, 2).copy()


def write(x, path):
    sp.run([exe, '-v', 'error', '-y', '-f', 'f32le', '-ar', str(sr), '-ac', '2',
            '-i', '-', '-af', 'alimiter=limit=0.86:attack=5:release=65:level=false:latency=true',
            *(['-b:a', '256k'] if path.suffix == '.mp3' else []), path],
           input=x.astype('f').tobytes(), check=True)


def fade(x, n):
    x[:n] *= np.linspace(0, 1, n)[:, None]
    x[-n:] *= np.linspace(1, 0, n)[:, None]
    return x


def tc(s):
    n = round(s * 1000)
    return f'00:{n // 60000:02d}:{n // 1000 % 60:02d},{n % 1000:03d}'


def duet():
    words = json.loads((cache / 'read-alignment.json').read_text())
    raw = sp.check_output([exe, '-v', 'error', '-i', cache/'narration.wav',
                           '-af', f'atempo={rate},apad', '-t', str(frames/60),
                           '-ar', str(sr), '-ac', '2', '-f', 'f32le', '-'])
    speech = np.frombuffer(raw, np.float32).reshape(-1, 2).copy()
    assert len(speech) == frames * sr // 60
    # Conform each original take once so the two voices keep their pitch.
    take = read(cache / 'sola.wav')
    case = json.loads((cache / 'sola-alignment.json').read_text())
    start = next(i for i, w in enumerate(words) if w[0] == 'sola')
    end = next(i for i, w in enumerate(words) if w[1] > 57.5)
    # Restore the almost inaudible final consonant of "shows" from "dollars".
    z = fade(take[round(35.588*sr):round(35.662*sr)].copy(), 720)
    pos = round(36.36*sr)
    take = np.concatenate([take[:pos], z[720:-720], take[pos:]])
    take[pos-720:pos] = take[pos-720:pos]*np.linspace(1,0,720)[:,None] + z[:720]
    tail = pos + len(z) - 1440
    take[tail:tail+720] = take[tail:tail+720]*np.linspace(0,1,720)[:,None] + z[-720:]
    for item in case[-2:]:
        item[1] += .044
        item[2] += .044
    offset = 17.62
    a, b = round(offset*sr/speed), round(55*sr/speed)
    conformed = sp.check_output([exe, '-v', 'error', '-f', 'f32le', '-ar', str(sr),
                                 '-ac', '2', '-i', '-', '-af', f'atempo={speed}',
                                 '-f', 'f32le', '-'], input=take.astype('f').tobytes())
    take = fade(np.frombuffer(conformed, np.float32).reshape(-1, 2)[:b-a].copy(), 1680)
    speech[a:b] = take * 5.06
    speech[a-720:a] *= np.linspace(1,0,720)[:,None]
    speech[b:b+720] *= np.linspace(0,1,720)[:,None]
    words[start:end] = [[w, (offset+t)*rate/speed, (offset+stop)*rate/speed] for w,t,stop in case]
    return speech, words


def build():
    speech, words = duet()
    marks, cues = {}, []
    index = 0
    for row in script.splitlines():
        name, txt = row.split(' ', 1)
        marks[name] = round(words[index][1], 4)
        for phrase in txt.split('|'):
            tokens = []
            for raw in phrase.split():
                label, _, count = raw.partition(':')
                spoken, t, _ = words[index]
                if not count:
                    assert label.lower().strip('.,?') == spoken, (label, spoken)
                index += int(count or 1)
                tokens.append(dict(label=label, t=round(t/rate, 3)))
            stop = words[index-1][2]
            cues.append(dict(t=tokens[0]['t'], end=round(stop/rate+.12, 3), words=tokens))
    assert index == len(words)
    for c, d in zip(cues, cues[1:]):
        c['end'] = min(c['end'], d['t'])

    # The video chip shrinks on "that's only the tip", after the rhetorical question.
    marks['done'] = marks['tip'] - .53
    marks['tip'] = next(w[1] for w in words if w[0] == "that's" and 61 < w[1] < 63)
    marks['cost'] = next(w[1] for w in words if w[0] == 'cost' and 96 < w[1] < 98)
    marks['cash'] = next(w[1] for w in words if w[0] == 'ninety')
    marks['countdown'] = round(marks['catch'] - 1.66, 4)
    marks['orangeStart'] = round(marks['orange'] + .1, 4)
    clock = dict(frames=frames, rate=rate, marks=marks, cues=cues)
    (demo / 'src/film/timeline.json').write_text(json.dumps(clock, ensure_ascii=False, indent=2)+'\n',
                                                encoding='utf8')
    (demo / 'AdPilot-Iceberg.srt').write_text('\n\n'.join(
        f"{n}\n{tc(c['t'])} --> {tc(c['end'])}\n"+' '.join(v['label'] for v in c['words'])
        for n, c in enumerate(cues, 1))+'\n', encoding='utf8')
    preview = demo / 'film/preview'
    preview.mkdir(exist_ok=True)
    sample = fade(speech[round(14.49*sr/speed):round(26.05*sr/speed)].copy(), 840)
    for ext in ['.wav', '.mp3']:
        write(sample, preview / ('Voice'+ext))
    np.save(cache / 'speech.npy', speech)
    print(len(cues), 'captions', len(speech)/sr, 'seconds', marks)


if __name__ == '__main__':
    build()
