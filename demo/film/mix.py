"""Assemble original Sound cues, sidechain to the narration, export for Studio."""
from voice import cache, demo, read, write, fade, sr, rate
import numpy as np
import json
from scipy.ndimage import maximum_filter1d, gaussian_filter1d

v=np.load(cache/'speech.npy')
m=json.loads((demo/'src/film/timeline.json').read_text())['marks']
fx,score,deep=[read(cache/(k+'.wav')) for k in ('fx','score','deep')]
bed=np.zeros_like(v)
foley=np.zeros_like(v)
def insert(target,at,x,left,right,level,ramp=.045):
    a=round(at*sr)
    p=x[round(left*sr):round(right*sr)][:len(target)-a].copy()
    if target is bed:
        p*=level/np.std(p)
    else:
        p*=level/np.max(abs(p))
    target[a:a+len(p)]+=fade(p,min(len(p)//3,round(ramp*sr)))

for k,lo,hi in [(0,0,16),(15.82,16,32),(31.82,16,32),(47.82,16,26.62)]:
    insert(bed,k,score,lo,hi,.046,.08)
# Recue the music at its original tempo. Only the narration is faster.
insert(bed,60.32/rate,deep,0,36.15,.046,.85)
insert(bed,m['cost']/rate,score,16,32,.041,.1)
insert(bed,m['cost']/rate+16,score,16,21.05,.038,.19)
insert(bed,len(v)/sr-16,score,32,48,.046,.48)
# Ride underneath complete phrases, leaving space for the speaker's breaths.
energy=np.sqrt(np.mean(v.reshape(-1,48,2)**2,axis=(1,2)))
duck=.86-.51*gaussian_filter1d(np.minimum(1,maximum_filter1d(energy,491)/.054),95)
bed*=np.repeat(duck,48)[:,None]
def hit(t,a,b,gain=.19):
    insert(foley,t/rate,fx,a,b,gain,.012)
for t in [0,m['boxes'],m['party'],m['numbers'],m['wall'],m['question'],m['meet']]:
    hit(max(0,t-.09),.107,.393,.084)
for t in [m['stamp'],m['refuse']]:hit(t-.055,1.47,2.17,.28)
for i in range(3):hit(m['countdown']+.51*i,2.96,3.48,.073)
for t in [m['agent']-.2,m['orangeStart']+2*rate]:hit(t,2.96,3.48,.073)
hit(63.41,4.13,6.58,.27)
for t in [64.88,67.57,72.05,76.74,79.76,85.09,89.22,92.46]:
    hit(t,6.51,8.89,.105)
hit(m['cost']-.055,12,13.92,.16)
hit(m['ship'],9.42,10.58,.145)
hit(m['cash']-.16,12,13.89,.235)
hit(119.45,2.96,3.6,.11)
hit(128.38,6.59,8.9,.14)
fade(bed,22000)
mixed=v+bed+foley
write(mixed,demo/'public/film/iceberg.mp3')
write(mixed,cache/'master.wav')
print('Duration',len(v)/sr, 'Peak',np.max(np.abs(mixed)))
