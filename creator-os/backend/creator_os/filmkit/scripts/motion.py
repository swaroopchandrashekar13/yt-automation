"""Original explanatory animations in a 1000-unit stage, composed independently for each aspect."""
from pathlib import Path
from functools import lru_cache
import math
from PIL import Image, ImageDraw, ImageFont, ImageOps

ASSETS=Path(__file__).resolve().parents[1]/'assets'
INK='#0b1421'
PALE='#f5f1df'
GOLD='#ffbf51'
BLUE='#80e0df'
DIM='#96aabb'
RUST='#ff8066'
def ease(x):
    x=max(0,min(1,x))
    return x*x*(3-2*x)

@lru_cache(maxsize=180)
def font(n,heavy=False):
    return ImageFont.truetype(str(ASSETS/('Anton.ttf' if heavy else 'Barlow.ttf')),max(8,n))

def type_at(d,xy,text,n,width,color=PALE,heavy=False,anchor='mm',stroke=0):
    face=font(round(n),heavy)
    if face.getlength(text)>width:
        face=font(int(n*width/face.getlength(text)),heavy)
    d.text(xy,text,font=face,fill=color,anchor=anchor,stroke_width=stroke,stroke_fill=INK)

@lru_cache(maxsize=4)
def paper(w,h):
    small=Image.new('RGB',(200,200))
    for j in range(200):
        for i in range(200):
            v=max(0,1-math.hypot(i-88,j-78)/124)**2
            small.putpixel((i,j),(int(8+20*v),int(16+39*v),int(28+44*v)))
    a=small.resize((w,h),Image.Resampling.BICUBIC)
    d=ImageDraw.Draw(a,'RGBA')
    step=max(8,min(w,h)//14)
    for i in range(step//2,w,step):d.line((i,0,i,h),(173,208,219,12))
    for i in range(step//2,h,step):d.line((0,i,w,i),(173,208,219,12))
    return a

def arrow(d,x,y,x2,col):
    k=1 if x2>x else -1
    d.line((x,y,x2,y),col,6)
    d.polygon([(x2,y),(x2-21*k,y-13),(x2-21*k,y+13)],col)

def switch(d,p,reverse=False,y=240,scale=1):
    # Fixed reference frame. Reversed mass rests against its stop while the force points away from the contact.
    def pt(x,v):return (500+(-1 if reverse else 1)*(x-500)*scale,y+v*scale)
    def box(a,b,c,e,col,rad=7):
        x1,y1=pt(a,b);x2,y2=pt(c,e)
        d.rounded_rectangle((min(x1,x2),y1,max(x1,x2),y2),max(1,rad*scale),fill=col)
    z=0 if reverse else ease((p-.14)/.28)*(1-ease((p-.69)/.22))
    shift=z*270
    box(76,-104,924,104,'#5a7687',29)
    box(85,-96,915,96,'#b3c4c9',25)
    box(101,-77,899,77,INK,18)
    for i in range(10):
        box(113+i*83,-93,117+i*83,-83,'#587182',0)
    points=[pt(365+shift+(505-shift)*i/180,52*math.sin(i/180*math.pi*18)) for i in range(181)]
    d.line(points,'#aec5cc',round(7*scale),joint='curve')
    box(114+shift,-64,365+shift,64,'#9e5520',12)
    box(114+shift,-64,365+shift,53,GOLD,12)
    box(126+shift,-54,350+shift,-45,'#ffe7ac',4)
    box(355+shift,-16,475+shift,16,GOLD)
    box(745,-22,882,22,BLUE)
    box(862,-6,958,6,BLUE)
    if z>.999:
        a,b=pt(745,0)
        d.ellipse((a-21,b-21,a+21,b+21),PALE)
    length=(50+235*ease((p-.08)/.35)*(1-ease((p-.71)/.27)))*scale
    arrow(d,500-length/2,y-151*scale,500+length/2,GOLD)
    if reverse and .24<p<.86:
        # The stop prevents motion. Highlight the contact on the opposite end.
        px,py=pt(745,0)
        rad=scale*(39+26*math.sin((p-.24)*math.pi/.62))
        d.ellipse((px-rad,py-rad,px+rad,py+rad),outline=RUST,width=4)
    type_at(d,(500,y+146*scale),'OPEN  /  REVERSED' if reverse else ('CLOSED' if z>.999 else 'OPEN'),36*scale,680,RUST if reverse else BLUE,True)

def cart(d,p,stage):
    # Constant-speed mass until the end of this idealized demonstration. Cart decelerates smoothly over 0.2 units of time.
    t=min(p*1.22,.46 if stage=='ask' else .99)
    x=90+620*(t if t<.4 else .4+(t-.4)-2.5*(t-.4)**2 if t<.6 else .5)
    b=179+620*t
    d.line((28,364,973,364),'#6d8798',6)
    for i in range(20):d.line((40+i*49,371,30+i*49,383),'#425967',3)
    for xx in (x+67,x+370):
        for r,col in [(42,'#101a22'),(36,'#86a4b4'),(27,'#162833'),(10,'#ffffff')]:
            d.ellipse((xx-r,319-r,xx+r,319+r),col)
        angle=x/36
        d.line((xx,319,xx+32*math.cos(angle),319+32*math.sin(angle)),GOLD,6)
    d.rounded_rectangle((x,242,x+438,294),12,BLUE)
    d.rectangle((x+5,278,x+433,290),'#2a777c')
    d.ellipse((b-48,146,b+48,242),'#9c4e1d')
    d.ellipse((b-47,146,b+44,232),GOLD)
    d.ellipse((b-29,158,b-6,177),'#ffeccc')
    if t>.4 and stage!='ask':
        d.line((427,137,427,241),DIM,3)
        type_at(d,(170,99),'BRAKE',36,220,RUST,True)
    if stage=='ask' and p>.4:
        d.line((150,425,150+700*(1-p)/.6,425),GOLD,6)
    if stage!='ask':
        arrow(d,b-78,98,b+86,GOLD)
        if t>.6:type_at(d,(588,421),'CART STOPPED',38,480,BLUE,True)
    else:type_at(d,(500,71),'BACK    OR    FORWARD?',40,800,GOLD,True)

def illustration(row,p,t):
    a=Image.new('RGBA',(1000,480))
    d=ImageDraw.Draw(a)
    kind=row['kind']
    if kind=='brake':cart(d,p,row.get('stage','show'))
    elif kind in ('switch','reverse'):switch(d,p,kind=='reverse')
    elif kind=='compare':
        switch(d,p,True,124,.58);switch(d,p,True,362,.58)
        for y,name in [(124,'A'),(362,'B')]:type_at(d,(130,y),name,54,100,GOLD,True)
    elif kind=='bars':
        largest=max(row['values'])
        for i,(name,v) in enumerate(zip(row['names'],row['values'])):
            y=80+i*112
            type_at(d,(50,y),name,38,280,PALE,True,'lm')
            length=int(480*v/largest*ease((p-i*.1)*2))
            if length:d.rounded_rectangle((350,y-17,350+length,y+17),5,[BLUE,GOLD,RUST,PALE][i])
            type_at(d,(951,y),str(v),38,110,PALE,True,'rm')
    elif kind=='choice':
        for i,opt in enumerate(row['options']):
            x=235+i*530
            d.rounded_rectangle((x-193,139,x+193,333),25,fill='#122739',outline=BLUE,width=3)
            type_at(d,(x,236),opt,54,348,PALE,True)
        remaining=round((1-p)*row['_duration'],3)
        if remaining<=5:
            d.arc((445,181,555,291),-90,-90+72*remaining,GOLD,8)
            type_at(d,(500,236),str(max(1,math.ceil(remaining))),48,85,GOLD,True)
    elif kind=='timeline':
        d.line((80,231,920,231),DIM,4)
        d.line((80,231,80+840*ease(p*1.3),231),GOLD,8)
        for i,e in enumerate(row['events']):
            q=i/(len(row['events'])-1)
            x=80+840*q
            if q<=ease(p*1.3):
                d.ellipse((x-13,218,x+13,244),GOLD)
                type_at(d,(max(135,min(865,x)),172),e[0],43,244,PALE,True)
                type_at(d,(max(135,min(865,x)),303),e[1],39,241,BLUE)
    if kind=='diagram':
        for item in row['items']:
            points=item['keys']
            end=next((i for i,key in enumerate(points) if key[0]>=p),len(points)-1)
            left=points[max(0,end-1)];right=points[end]
            r=min(1,max(0,(p-left[0])/max(1e-8,right[0]-left[0])))
            if item.get('ease',False):r=ease(r)
            x,y=[round(left[i]+(right[i]-left[i])*r) for i in (1,2)]
            color={'water':BLUE,'focus':GOLD,'alert':RUST,'metal':DIM,'paper':PALE}[item['color']]
            shape=item['shape'];w,h=item['size']
            if shape=='arrow':
                d.line((x,y,x+w,y+h),color,7)
                theta=math.atan2(h,w)
                d.polygon([(x+w,y+h)]+[(x+w-25*math.cos(theta+a0),y+h-25*math.sin(theta+a0)) for a0 in (-.5,.5)],color)
            elif shape=='label':type_at(d,(x,y),item['text'],h,w,color,True)
            elif shape=='circle':d.ellipse((x-w/2,y-h/2,x+w/2,y+h/2),color)
            elif shape=='box':d.rounded_rectangle((x-w/2,y-h/2,x+w/2,y+h/2),min(w,h,12)/2,color)
    return a

def draw(plan,row,size,t,caption,media=None):
    w,h=size;v=h>w;s=min(w,h);dur=row['_duration'];p=min(1,t/dur)
    im=paper(w,h).copy()
    if media is not None:
        if row.get('fit')=='cover':
            im=ImageOps.fit(media,size,centering=tuple(row.get('center',[.5,.5])))
            mask=Image.new('L',(1,256))
            mask.putdata([int(213*max(0,1-min(i/84,(255-i)/95))) for i in range(256)])
            im.paste(INK,(0,0,w,h),mask.resize(size))
        else:
            box=ImageOps.contain(media,(int(w*.93),int(h*(.395 if v else .54))),Image.Resampling.LANCZOS)
            im.paste(box,((w-box.width)//2,int(h*(.445 if v else .49)-box.height/2)))
    else:
        a=illustration(row,p,t)
        width=int(min(w*(.92 if v else .82),h*1.22))
        a=a.resize((width,round(width*.48)),Image.Resampling.LANCZOS)
        im.paste(a,(round((w-a.width)*(.43 if v else .5)),int(h*(.425 if v else .492)-a.height/2)),a)
    d=ImageDraw.Draw(im);cx=w*(.46 if v else .5)
    tag=plan['series'].upper()+('   /   '+str(plan['episode']).zfill(2) if 'episode' in plan else '')
    type_at(d,(cx,h*(.078 if v else .052)),tag,s*.033,w*.79,BLUE)
    type_at(d,(cx,h*(.166 if v else .125)),row['label'],s*(.095 if v else .066),w*(.80 if v else .88),PALE,True,stroke=1)
    if caption:
        type_at(d,(cx,h*(.676 if v else .852)),caption,s*(.062 if v else .052),w*(.80 if v else .89),PALE,stroke=max(1,int(s*.003)))
    credit=plan['sources'][row['source']]['label']
    if row['kind'] in ('photo','clip'):credit=row['provenance'].upper()+'   /   '+credit
    else:credit='MODEL   /   '+credit
    type_at(d,(cx,h*(.773 if v else .95)),credit,s*(.033 if v else .029),w*(.79 if v else .92),DIM,stroke=1)
    return im


MOTIONS=('none','push','pull','pan-left','pan-right','tilt-up','tilt-down')

class Stills:
    """One or more photographs or document scans shown with slow, smooth camera motion (a push in, a pull back, a pan
    or a tilt) and a cross-dissolve between images. Positions are computed in floating point and resampled each frame,
    so the move doesn't step or shimmer. The picture is never stretched: the window keeps the frame's shape."""
    def __init__(self,images,size,fit,motion,zoom,center,duration,vertical):
        self.motion,self.zoom,self.center,self.duration=motion,zoom,center,duration
        w,h=size
        self.items=[]
        for im in images:
            if fit=='cover':out=(w,h)
            else:out=ImageOps.contain(im,(int(w*.93),int(h*(.395 if vertical else .54)))).size
            # pre-scale once so each frame only resamples about the output's own pixels
            base=min(im.width/out[0],im.height/out[1])
            need=max(1.0,zoom)*1.02
            k=min(1.0,need/base)
            if k<1:im=im.resize((max(out[0],round(im.width*k)),max(out[1],round(im.height*k))),Image.Resampling.LANCZOS)
            self.items.append((im,out))
        self.seg=duration/len(self.items)
        self.fade=min(.6,self.seg*.3)

    def _one(self,k,p):
        im,(ow,oh)=self.items[k]
        motion=self.motion
        if len(self.items)>1 and k%2 and motion in ('push','pull'):motion='pull' if motion=='push' else 'push'
        if len(self.items)>1 and k%2 and motion.startswith(('pan','tilt')):
            motion={'pan-left':'pan-right','pan-right':'pan-left','tilt-up':'tilt-down','tilt-down':'tilt-up'}[motion]
        e=ease(p)
        s={'push':1+(self.zoom-1)*e,'pull':self.zoom-(self.zoom-1)*e,'none':1}.get(motion,self.zoom)
        base=min(im.width/ow,im.height/oh)
        cw,ch=ow*base/s,oh*base/s
        fx,fy=self.center
        x0=min(max(fx*im.width-cw/2,0),im.width-cw)
        y0=min(max(fy*im.height-ch/2,0),im.height-ch)
        if motion in ('pan-left','pan-right'):
            q=e if motion=='pan-right' else 1-e
            x0=(im.width-cw)*q
        if motion in ('tilt-up','tilt-down'):
            q=e if motion=='tilt-down' else 1-e
            y0=(im.height-ch)*q
        a=cw/ow
        return im.transform((ow,oh),Image.Transform.AFFINE,(a,0,x0,0,a,y0),resample=Image.Resampling.BICUBIC)

    def frame(self,t):
        k=min(len(self.items)-1,int(t/self.seg))
        local=(t-k*self.seg)/self.seg
        im=self._one(k,min(1,local))
        left=self.seg*(k+1)-t
        if k<len(self.items)-1 and left<self.fade:
            nxt=self._one(k+1,0)
            if nxt.size!=im.size:nxt=ImageOps.fit(nxt,im.size)
            im=Image.blend(im,nxt,1-left/self.fade)
        return im
