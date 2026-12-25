"""Procedural establishing shots and time inserts for the Vajont investigation."""
from functools import lru_cache
from math import sin, cos, pi
import random

import numpy as np
from PIL import Image, ImageDraw
from .graphics import font


@lru_cache(maxsize=6)
def plate(w, h, dial):
    rng = random.Random(1963)
    y, x = np.ogrid[:h, :w]
    radial = np.hypot(x/w-.61, y/h-.28)
    light = np.exp(-radial*4)
    sky = np.array([14, 36, 54]) + light[..., None]*[375, 227, 112]
    img = Image.fromarray(np.clip(sky, 0, 255).astype('uint8'))
    d = ImageDraw.Draw(img)
    d.circle((w*.61, h*.28), min(w,h)*.038, '#fff5cc')
    for j, color in enumerate(['#ae7760','#895c51','#61484a','#343f49','#192d38','#0b1d29']):
        def ridge(i):
            u = i/w
            return h*(.38+j*.062-abs(u-.54)*(.48+j*.095)+.041*sin(u*19+j*4)+.014*sin(47*u+j)+rng.uniform(-.008,.008))
        points = [(i, ridge(i)) for i in range(0,w+4,3)]
        d.polygon([(0,h), *points, (w,h)],color)
        if j >= 3:
            for i, top in points:
                d.polygon([(i-4,top+9),(i,top-rng.random()*h*.032),(i+4,top+9)],color)
    if dial:
        img.paste('#091823',(0,0,w,h))
        for i in range(0,w,48):
            d.line((i,0,i,h),'#142934')
        for i in range(0,h,48):
            d.line((0,i,w,i),'#142934')
    grain = np.random.default_rng(9).normal(0,3,(h,w))
    shade = np.minimum(1, 1.38-.92*np.hypot(x/w-.5, y/h-.38))
    return Image.fromarray(np.clip(np.asarray(img)*shade[...,None]+grain[...,None],0,255).astype('uint8'))


def draw(img, spec, shot, t, dur):
    w,h = img.size
    v = h>w
    unit = min(w,h)
    p = min(1,t/max(.01,dur))
    d = ImageDraw.Draw(img)
    gold, paper = '#ffb65e','#fff1d2'
    r = spec['result']
    mode = spec['mode']
    img.paste(plate(w,h,shot=='dial'))
    def caption(x,y,msg,size,color=paper,width=.88):
        f = font('bold',int(unit*size))
        if f.getlength(msg)>w*width:
            f = font('bold',max(10,int(unit*size*w*width/f.getlength(msg))))
        d.text((w*x,h*y),msg,font=f,anchor='mm',fill=color,stroke_width=2,stroke_fill='#0b1924')

    if shot=='dial':
        cx,cy = (w*.5,h*.32) if v else (w*.29,h*.43)
        radius = unit*(.313+.029*p)
        for scale,col in [(1.05,'#030e13'),(1.02,'#77563d'),(1,'#ffda90'),(.986,'#81553b'),(.953,'#382e2d'),(.921,'#e2c698'),(.898,paper)]:
            d.circle((cx,cy),radius*scale,col)
        def polar(a,l):
            return cx+radius*l*sin(a*pi/30),cy-radius*l*cos(a*pi/30)
        for i in range(120):
            d.line([polar(i/2,.89),polar(i/2,.76 if i%10==0 else .84)],'#282b2c',3 if i%2==0 else 1)
            if i%10==0:
                d.text(polar(i/2,.65),str(i//2 or 60),font=font('bold',int(radius*.135)),anchor='mm',fill='#162535')
        end,msg,sub = {
            'trial': (r['trial'],'HYPOTHETICAL',f"{r['trial']:.1f} s"),
            'event': (r['high'],'MODEL EQUIVALENT',f"{r['low']:.1f} – {r['high']:.1f} s"),
            'clocks': (r['ratio'],'VALLEY / MODEL',f"{r['ratio']:.2f} ×")
        }.get(mode,(None,'MODEL INPUT','Slide duration'))
        a = min(t,end) if end is not None else t
        d.line([polar(a,-.16),polar(a,.85)],'#b83e24',max(3,int(radius*.018)))
        d.circle((cx,cy),radius*.047,'#202a31')
        x,y = (.5,.55) if v else (.73,.36)
        caption(x,y,msg,.038,gold,.79 if v else .42)
        caption(x,y+.09,sub,.088,paper,.85 if v else .45)
        return

    # Project the curved crest and vertical concrete joints as the camera rises.
    center = w*(.49+.035*p)
    span = w*(.34+.055*p)
    base = h*(.405+.032*p)
    def edge(u):
        return (center+span*u,base+h*.087*(1-u*u))
    for i in range(100):
        u = i/50-1
        a,b = edge(u),edge(u+.02)
        c = int(101+50*u+7*cos(176*u))
        d.polygon([a,b,(b[0],h),(a[0],h)],(c,c+4,c+2))
        if not i%5:
            d.line([a,(a[0],h)],'#4c5150',2)
            d.line([(a[0]+3,a[1]),(a[0]+3,h)],'#979586')
    for sign in [-1,1]:
        x,y = edge(sign)
        d.polygon([(x,y-8),(x+sign*w*.12,h*.3),(x+sign*w*.4,h*.22),
                   (x+sign*w*.4,h),(x-sign*span*.83,h),(x-sign*span*.45,h*.68)],'#102330')
    pts = [edge(i/50) for i in range(-50,51)]
    d.line(pts,'#373939',int(unit*.018))
    d.line([(x,y-unit*.008) for x,y in pts],'#ffda98',max(2,int(unit*.006)))
    for x,y in pts[::3]:
        d.line((x,y,x,y-unit*.024),'#403e39',2)
    d.line([(x,y-unit*.024) for x,y in pts],'#eed6a9',2)
    if shot=='spill':
        rng = random.Random(20)
        cross = []
        for i in range(401):
            u = i/200-1
            flow = p*1.45-.46*abs(u)-.09
            if flow <= 0:
                continue
            x,y = edge(u)
            swell = (.085+.019*sin(u*9+t*2)+.007*sin(u*41+t*4)+rng.random()*.006)
            top = y-h*min(1,flow*6)*swell
            drop = h*flow**2*(.57+.043*sin(24*u)+.014*sin(83*u+t)+rng.random()*.022)
            cross.append((x,top,y+drop))
        if len(cross)>2:
            for depth, color in [(1,'#eff6e9'),(.95,'#b3dada'),(.87,'#649ca8'),(.74,'#357586')]:
                d.polygon([(x,a) for x,a,b in cross]+[(x,a+(b-a)*depth) for x,a,b in reversed(cross)],color)
            for x,a,b in cross:
                z = (rng.random()+t*.75)%1
                d.line((x,a+z*z*(b-a),x,min(b,a+(z+.21)**2*(b-a))),
                       rng.choice(['#93c8cb','#69adb6','#c4dcd4']),max(1,int(unit*.0017)))
                d.circle((x,a),unit*rng.uniform(.004,.014),'#d6ebe3')
                d.circle((x,a-unit*.042*((rng.random()+t*.52)%1)**2),unit*rng.uniform(.0007,.003),'#f3f6e9')
    for i in range(80):
        x = (17*i**2+t*(4+i%8))%w
        y = (.29+.46*((i*.618-t*.015)%1))*h
        d.circle((x,y),unit*.0012,'#e6c99d')
    caption(.5,.117,'VAJONT    /    ILLUSTRATION',.032,gold)
    title = spec.get('note') or spec['label']
    if mode=='arch' and spec.get('opening'):
        title = 'The dam is still there.' if p<.46 else 'How did the wave get past?'
    caption(.5,.62,title,.073)
