"""Decode every exported frame. Check the subtitle rail and audio against the edit clock."""
from render import exe, timestamps, total, Path, sp, json, sys
import numpy as np
import re

timeline=json.loads(Path('src/film/timeline.json').read_text(encoding='utf-8'))
cues=timeline['cues']
srt=Path('AdPilot-Iceberg.srt').read_text(encoding='utf-8').strip().split('\n\n')
assert len(cues)==len(srt)
def seconds(ts):
    h,m,s=ts.replace(',','.').split(':')
    return round(int(h)*3600+int(m)*60+float(s),3)

expected=np.zeros(total,dtype=bool)
words=0
for i,(row,c) in enumerate(zip(srt,cues),1):
    n,timing,text=row.splitlines()
    assert n==str(i) and text==' '.join(w['label'] for w in c['words'])
    start,end=map(seconds,timing.split(' --> '))
    assert start==c['t'] and end==c['end']
    assert 0<=start<end<=total/60
    assert all(start<=w['t']<end for w in c['words'])
    if i>1: assert cues[i-2]['end']<=start
    expected|=(np.arange(total)/60>=start)&(np.arange(total)/60<end)
    words+=len(c['words'])

def check_picture(path,first,count):
    stamps=timestamps(path)
    assert stamps==list(range(0,count*1000,1000)),(path,len(stamps))
    proc=sp.Popen([exe,'-hide_banner','-nostats','-xerror','-threads','4','-i',path,
        '-an','-filter_threads','2','-vf','scale=384:216:flags=fast_bilinear,format=gray',
        '-f','rawvideo','pipe:1'],stdout=sp.PIPE,stderr=sp.PIPE)
    bad=[]; empty=[]; n=0
    while True:
        data=proc.stdout.read(216*384)
        if not data:break
        frame=np.frombuffer(data,np.uint8).reshape(216,384)
        # y=188 is the 940/1080 hard clipping boundary. Exclude the progress line.
        text=frame[190:212]
        if (np.count_nonzero(text>110)>9)!=expected[first+n]:
            bad.append(n+first)
        if np.max(frame[:188])<34: empty.append(n+first)
        n+=1
    diag=proc.stderr.read().decode(errors='replace')
    assert proc.wait()==0,diag[-1000:]
    assert '2880x1620' in diag and '60 fps' in diag and 'h264' in diag.lower()
    assert n==count
    print(path,n,'frames. Caption mismatches',len(bad),bad[:10],'Dark transitions',empty[:15],flush=True)
    assert not bad
    assert len(empty)<=12

def check_audio(path):
    def decode(file):
        raw=sp.check_output([exe,'-v','error','-xerror','-i',file,'-map','0:a','-ac','1','-ar','12000','-f','f32le','pipe:1'])
        return np.frombuffer(raw,np.float32)
    actual=decode(path)
    ref=decode('public/film/iceberg.mp3')
    assert abs(len(actual)/12000-total/60)<.03
    # Correlation for each second catches skew, lost samples and accidental pauses.
    corr=[]
    for i in range(total//60):
        a=actual[i*12000:(i+1)*12000];b=ref[i*12000:(i+1)*12000]
        corr.append(np.dot(a,b)/np.sqrt(np.dot(a,a)*np.dot(b,b)))
    print('Minimum one-second mix correlation',round(float(min(corr)),4))
    assert min(corr)>.93
    result=sp.run([exe,'-nostats','-i',path,'-vn','-af','volumedetect','-f','null','-'],capture_output=True,check=True)
    status=result.stderr.decode(errors='replace')
    for line in status.splitlines():
        if 'Duration:' in line or 'Stream #0:' in line or '_volume:' in line:print(line)
    assert '48000 Hz, stereo' in status
    assert float(re.search(r'max_volume: ([\d.-]+)',status)[1])<0

if __name__=='__main__':
    if len(sys.argv)>1:
        for part in sys.argv[1:]:
            p=Path(part)
            start=int(p.stem[1:])
            check_picture(p,start,min(300,total-start))
    else:
        path=Path('AdPilot-Iceberg.mp4')
        assert path.stat().st_size<100_000_000 and total<180*60
        print('Bytes',path.stat().st_size,'Frames',total,'Seconds',total/60,'Cues',len(cues),'Tokens',words,flush=True)
        check_audio(path)
        check_picture(path,0,total)
