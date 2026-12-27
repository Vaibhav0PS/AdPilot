"""Render the shared Remotion canvas in resumable chunks and check every timestamp."""
import concurrent.futures as cf
from pathlib import Path
import imageio_ffmpeg as ff
import json, os, subprocess as sp, sys, time, hashlib

os.chdir(Path(__file__).resolve().parents[1])
exe=ff.get_ffmpeg_exe()
# A changed word time invalidates the baked-in captions even if duration is unchanged.
inputs=['src/film/timeline.json','src/film/paint.ts','film/paint.cjs']
revision=hashlib.sha256(b''.join(Path(p).read_bytes() for p in inputs)).hexdigest()[:12]
out=Path("out/iceberg")/revision
out.mkdir(exist_ok=True,parents=True)
total=json.loads(Path('src/film/timeline.json').read_text())['frames']
def timestamps(path):
    data=sp.check_output([exe,'-v','error','-i',path,'-map','0:v','-c','copy','-f','framecrc','-'])
    return sorted(int(line.split(b',')[2]) for line in data.splitlines() if not line.startswith(b'#'))
def encode(first):
    last=min(total,first+300)
    target=out/f'p{first:05}.mp4'
    if target.exists() and timestamps(target)==list(range(0,(last-first)*1000,1000)):
        return target
    partial=target.with_suffix('.tmp.mp4')
    start=time.time()
    with target.with_suffix('.log').open('w') as log:
        sp.run(['node','film/paint.cjs','part',exe,partial,str(first),str(last)],stdout=log,stderr=sp.STDOUT,check=True)
    assert timestamps(partial)==list(range(0,(last-first)*1000,1000)),first
    partial.replace(target)
    print(f'{first:05}-{last-1:05}   {time.time()-start:.1f}s   {target.stat().st_size/1e6:.2f} MB',flush=True)
    return target

if __name__=='__main__':
    sp.run(['node','film/paint.cjs','preflight'],check=True)
    with cf.ThreadPoolExecutor(max_workers=int(sys.argv[1]) if len(sys.argv)>1 else 3) as pool:
        parts=list(pool.map(encode,range(0,total,300)))
    (out/'cuts.txt').write_text(''.join("file '"+x.name+"'\n" for x in parts))
    # Concatenate on the integer frame clock. Use the private lossless mix when available.
    mix=Path('film/cache/master.wav')
    if not mix.exists():mix=Path('public/film/iceberg.mp3')
    tmp=out/'master.mp4'
    sp.run([exe,'-v','error','-y','-f','concat','-safe','0','-i',out/'cuts.txt','-i',mix,
            '-map','0:v','-map','1:a','-c:v','copy','-c:a','aac','-b:a','224k',
            '-video_track_timescale','60000','-movflags','+faststart',
            '-metadata','title=AdPilot | The tip of the iceberg | AI Agent Hackathon 2026',tmp],check=True)
    assert timestamps(tmp)==list(range(0,total*1000,1000))
    assert tmp.stat().st_size<100_000_000
    tmp.replace('AdPilot-Iceberg.mp4')
    print('Complete',total,'frames',flush=True)
