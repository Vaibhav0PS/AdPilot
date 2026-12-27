"""Offline orthographic shader for the glacier mesh. All geometry is procedural."""
from pathlib import Path
import numpy as np
import cv2

rng=np.random.default_rng(87)
W,H=1900,2280
def field(a,b):
    return cv2.resize(rng.standard_normal((b,a),dtype=np.float32),(W,H),interpolation=cv2.INTER_CUBIC)
def fb(a,b,n,p):
    return sum(field(a<<k,b<<k)*p**k for k in range(n))
def sat(x):
    return np.clip(x,0,1)
# z points up, waterline is exactly 1/4 of the image height.
x,z=np.meshgrid(np.linspace(-1,1,W,dtype='f'),np.linspace(.6,-1.8,H,dtype='f'))
fine=fb(34,29,5,.62)
rock=fb(8,6,5,.54)
rake=x+.035*rock+.012*fine+.12*z
summit=np.interp(x[0],[-1,-.76,-.59,-.52,-.35,-.23,-.12,.09,.14,.23,.35,.46,.51,.6,.72,1],
                 [-.3,-.04,.07,.21,.19,.35,.39,.56,.49,.245,.175,.18,.1,.09,-.03,-.32]).astype('f')
top=summit[None,:]-z+.016*fine+.021*rock
width=np.interp(-z[:,0],[0,.14,.23,.48,.7,.88,1.12,1.24,1.54,1.76,1.8],
                [.7,.79,.83,.87,.77,.66,.6,.46,.29,.04,-.05]).astype('f')
wall=width[:,None]-abs(x+.086*np.sin(z*4)+.09*z)+.027*rock+.009*fine
inside=np.where(z>=0,top,wall)
# Intersect several folded ice ridges. The slopes control the snow coverage.
h=np.minimum(summit[None,:]-z+.018*rock,.58-abs(rake))
peaks=0
for p,t,b,r in [(-.49,.205,.16,.07),(-.25,.31,.19,-.29),(.108,.555,.4,.25),
                 (.38,.185,.26,.14),(-.038,.283,.35,-.18),(-.29,.1,.22,.15)]:
    peaks=np.maximum(peaks,np.minimum(t-z,b-np.abs(x-p+(t-z)*r+rock*.019))*.94)
fault=fb(55,8,4,.47)
shelf=np.minimum(np.maximum(wall,0)**.64,.64)+.045*rock+.024*fault
ridge=np.sin(31*rake+.47*fault)
depth=np.where(z>=0,.42*h+.82*peaks+.012*fault+.005*fine,
               shelf+.012*fine+.031*ridge)
gy,gx=np.gradient(cv2.GaussianBlur(depth,(0,0),1.75)*W/2)
lenN=np.sqrt(1+gx**2+gy**2)
diffuse=sat((.72*gx+.63*gy+.36)/lenN)
snow=sat(.48*gy+diffuse+.19*fine-.02)
day=np.array([48,135,194])+snow[...,None]*np.array([217,131,76])
day+=((.042*rock-.03*fine)*60)[...,None]
veins=fb(155,5,3,.5)
light=sat(.52+.12*rock+.045*veins+.027*fine+.34*diffuse+.32*z-.09*x+.23*np.exp(8*z))
deep=np.array([3,21,53])+light[...,None]*np.array([44,185,197])
deep+=np.power(light[...,None],4)*np.array([86,51,17])
deep+=sat(.75-wall/.16)[...,None]*np.array([28,55,62])
color=np.where((z>0)[...,None],day,deep)
alpha=sat(inside*600)*255
rgba=np.dstack((color,alpha)).clip(0,255).astype('uint8')
out=Path(__file__).resolve().parents[1]/'public/film'
cv2.imwrite(str(out/'glacier.png'),rgba[:,:,[2,1,0,3]])
