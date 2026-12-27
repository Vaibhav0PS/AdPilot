"""Build the shared picture, speech and subtitle clock from forced word alignments.

Input is the private Sound session under film/cache. Timings are centiseconds
from PocketSphinx at 16 kHz. The public timeline and mix are ready to render.
"""
import json, subprocess as sp
from pathlib import Path
import imageio_ffmpeg
import numpy as np

demo = Path(__file__).resolve().parents[1]
cache = demo/'film/cache'
exe = imageio_ffmpeg.get_ffmpeg_exe()
sr = 48000
# A suffix groups spoken words under one written token, e.g. four dollars.
script = [
"""rocket 1960.:2
breakfast Cheerios launched a rocket|to sell breakfast.
boxes Kellogg's gave her every box they had.
party Kodak threw a party.
numbers Crest brought percentages.
wall Somebody paid for every second of this.
question And then came the only question that matters.
stamp Did it work?
later 66:2 years later, we're still asking.""",
"""meet Meet Sola.
budget $1,500:3 left, and three versions of one ad.
cheap This one's the cheapest.
four $4:2 an order.
fund Would you fund it?
catch Here's what the spreadsheet won't tell you.
rules The client wants the can on screen|in the first second.
returns Returns can't exceed 8%.:2
late And late reports don't count.""",
"""agent So we built AdPilot.:2
reads An agent that reads the reports,|reads the rules, and watches every video.
slice That cheap one?
orange Two full seconds of orange|before you even see the can.
refuse Refused.
plan It allocates $1,250,:5|keeps $250,:4 and shows you why.""",
"""upload Now you might think,|just upload a video to an AI.:2
done Done.
tip That's only the tip.
cutoff Underneath, reports that arrive late|are thrown out.
quote Every rule is quoted|from the client's own words|and checked by code.
templates Templates read more than half the text.
free No AI:2 call at all.""",
"""frames The model only sees frames that actually played.
cents Python counts the money in exact cents.
math The model never does the math.
ledger We check the cost before every call,|and reuse the answers.
checker Then a second program|checks every decision again.""",
"""proud And the part we're proudest of?
cost Cost.
estimate Our first design on AWS:3|was estimated at about $16:2 a run.
ship We shipped it for about 90¢.:2
per That's 500:2 budget decisions,|at less than one fifth of one cent each.""",
"""bigger We tried a much bigger model.
same Same score on our vision test,|at six times the price.
zero And our independent checker|found zero failures.
human Five cases needed a human review.
yours Drop in your own video|and watch it answer.
end AdPilot.:2
video The video is the tip.
trust Everything underneath|is why you can trust it."""
]

def read(path, rate=1):
    return np.frombuffer(sp.check_output([exe,'-v','error','-i',path,'-af',f'atempo={rate}',
        '-ar','48000','-ac','2','-f','f32le','-']),np.float32).reshape(-1,2).copy()

def write(x,path):
    sp.run([exe,'-v','error','-y','-f','f32le','-ar','48000','-ac','2','-i','-',
        '-af','alimiter=limit=0.86:attack=5:release=65:level=false:latency=true',
        *(['-b:a','256k'] if path.suffix=='.mp3' else []),path],
        input=x.astype('f').tobytes(),check=True)

def fade(x,n):
    x[:n]*=np.linspace(0,1,n)[:,None]
    x[-n:]*=np.linspace(1,0,n)[:,None]
    return x

def tc(s):
    n=round(s*1000)
    return f'00:{n//60000:02d}:{n//1000%60:02d},{n%1000:03d}'

def build():
    words=json.loads((cache/'alignment.json').read_text())
    timeline,cues,track={},[],[]
    rates=[1.07,1.07,1.04,1.056,1.046,1.045,1.046]
    # Extra beats for the countdown, the plan, the pullback and upload.
    gaps=[(1,9.18,1.4),(2,12.63,.33),(2,18.5,1.12),(3,6.42,.65),
          (4,17.1,2.7),(5,10.65,.42),(6,11.69,.42),(6,15.36,1.48)]
    total=0
    for part,lines in enumerate(script):
        rate=rates[part]
        x=read(cache/f'part{part}.wav',rate)
        rms=np.sqrt(np.mean(x[:len(x)//1200*1200].reshape(-1,1200,2)**2,axis=(1,2)))
        x*=.111/np.mean(rms[rms>.015])
        local=[(s,d) for i,s,d in gaps if i==part]
        for s,d in reversed(local):
            j=min(len(x),round(s*sr/rate))
            fade(x[:j],850)
            if len(x)-j>850:fade(x[j:],850)
            x=np.concatenate((x[:j],np.zeros((round(d*sr),2),'f'),x[j:]))
        def timing(t):
            return round(total/sr+t/rate+sum(d for s,d in local if s<=t),3)
        index=0
        for row in lines.splitlines():
            name,txt=row.split(' ',1)
            timeline[name]=timing(words[part][index][1])
            for phrase in txt.split('|'):
                tokens=[]
                for raw in phrase.split():
                    label,_,count=raw.partition(':')
                    t=timing(words[part][index][1])
                    index+=int(count or 1)
                    tokens.append(dict(label=label,t=t))
                stop=timing(words[part][index-1][2])
                cues.append(dict(t=tokens[0]['t'],end=round(stop+.09,3),words=tokens))
        assert index==len(words[part]),(part,index,len(words[part]))
        total+=len(x)
        track.append(fade(x,1200))
    for c,d in zip(cues,cues[1:]):
        c['end']=min(c['end'],d['t'])
    raw=np.concatenate(track)
    frames=int(np.ceil(len(raw)/800))+62
    voice=np.pad(raw,((0,frames*800-len(raw)),(0,0)))
    for k,t in timeline.items():print(k,t)
    print(frames,'frames',frames/60,'seconds')
    (demo/'src/film/timeline.json').write_text(json.dumps(dict(frames=frames,marks=timeline,cues=cues),
        ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    (demo/'AdPilot-Iceberg.srt').write_text('\n\n'.join(
        f"{n}\n{tc(c['t'])} --> {tc(c['end'])}\n"+' '.join(v['label'] for v in c['words'])
        for n,c in enumerate(cues,1))+'\n',encoding='utf8')
    preview=demo/'film/preview'
    preview.mkdir(exist_ok=True)
    sample=fade(voice[:int((timeline['wall']-.035)*sr)].copy(),800)
    for ext in ['.wav','.mp3']:write(sample,preview/('Voice'+ext))
    np.save(cache/'speech.npy',voice)

if __name__=='__main__':
    build()
