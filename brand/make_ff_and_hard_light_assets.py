import sys, math
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageChops
OUT, FD = sys.argv[1], sys.argv[2]
def vfont(path, size, **ax):
    f = ImageFont.truetype(path, size)
    try:
        vals=[]
        for a in f.get_variation_axes():
            n=a['name'] if isinstance(a['name'],str) else a['name'].decode()
            vals.append(ax.get(n, a['default']))
        f.set_variation_by_axes(vals)
    except Exception as e: print("axes", e)
    return f
def lerp(a,b,t): return tuple(int(a[i]+(b[i]-a[i])*t) for i in range(3))
def grain(img, a=0.035):
    n=Image.effect_noise(img.size,40).convert("L"); return Image.blend(img.convert("RGB"), Image.merge("RGB",(n,n,n)), a)
def center_text(d, W, y, txt, f, fill, spacing=0):
    if spacing:
        widths=[d.textlength(c,font=f) for c in txt]; tw=sum(widths)+spacing*(len(txt)-1); x=(W-tw)/2
        for c,w in zip(txt,widths): d.text((x,y),c,font=f,fill=fill); x+=w+spacing
        return
    bb=d.textbbox((0,0),txt,font=f); d.text(((W-(bb[2]-bb[0]))/2-bb[0], y-bb[1]), txt, font=f, fill=fill)
S=3
# ================= Fortune & Folly =================
G=(15,42,34); GOLD=(184,145,58); IV=(244,239,227); OX=(107,30,35)
COR=f"{FD}/Cormorant.ttf"; PLEX=f"{FD}/Plex.ttf"
o=f"{OUT}/fortune-and-folly"
def ledger_bg(W,H):
    img=Image.new("RGB",(W,H),G); d=ImageDraw.Draw(img)
    for y in range(H): d.line([(0,y),(W,y)], fill=lerp((22,56,46),G,y/H))
    step=int(H/18)
    for y in range(step, H, step): d.line([(0,y),(W,y)], fill=(24,58,48), width=max(1,S))
    return img
# pfp seal
W=800*S; img=ledger_bg(W,W); d=ImageDraw.Draw(img); c=W/2
for r,w in [(0.40,int(6*S)),(0.365,int(2*S))]:
    R=W*r; d.ellipse([c-R,c-R,c+R,c+R], outline=GOLD, width=w)
f=vfont(COR,int(270*S),Weight=600); center_text(d,W,c-int(150*S),"F&F",f,IV)
fs=vfont(PLEX,int(30*S),Weight=500); center_text(d,W,c+int(150*S),"FORTUNE · FOLLY",fs,GOLD,spacing=int(6*S))
img=grain(img.resize((800,800),Image.LANCZOS)); img.save(f"{o}/profile-picture-800.png")
# banner
W,H=2560*S,1440*S; img=ledger_bg(W,H); d=ImageDraw.Draw(img)
# chart line: rise then fall
pts=[]; 
for i in range(0,201):
    t=i/200; x=t*W
    yv = math.sin(t*math.pi*0.92)**1.6
    yv += 0.04*math.sin(t*40)
    pts.append((x, H*0.5+int(400*S) - yv*int(260*S) + (int(330*S)*max(0,t-0.62)**1.5/0.38**1.5 if t>0.62 else 0)))
for i in range(len(pts)-1):
    t=i/len(pts); col = GOLD if t<0.62 else lerp(GOLD,OX,min(1,(t-0.62)/0.15))
    d.line([pts[i],pts[i+1]], fill=lerp(G,col,0.55), width=int(4*S))
f=vfont(COR,int(170*S),Weight=600); center_text(d,W,H/2-int(170*S),"Fortune & Folly",f,IV)
ft=vfont(PLEX,int(40*S),Weight=400); center_text(d,W,H/2+int(40*S),"How fortunes are really made, and lost.",ft,GOLD)
img=grain(img.resize((2560,1440),Image.LANCZOS)); img.save(f"{o}/banner-2560x1440.png")
chk=img.copy(); cd=ImageDraw.Draw(chk); sx=(2560-1546)//2; sy=(1440-423)//2; cd.rectangle([sx,sy,sx+1546,sy+423],outline=(255,0,0),width=4); chk.save("/tmp/brandgen/ff-check.png")
# wordmark
W,H=2200*S,600*S; wm=Image.new("RGBA",(W,H),(0,0,0,0)); d=ImageDraw.Draw(wm)
f=vfont(COR,int(220*S),Weight=600); d.text((int(80*S),int(80*S)),"Fortune",font=f,fill=IV+(255,))
x=d.textbbox((int(80*S),int(80*S)),"Fortune",font=f)[2]+int(30*S)
d.text((x,int(80*S)),"&",font=f,fill=GOLD+(255,)); x=d.textbbox((x,int(80*S)),"&",font=f)[2]+int(30*S)
d.text((x,int(80*S)),"Folly",font=f,fill=IV+(255,)); x2=d.textbbox((x,int(80*S)),"Folly",font=f)[2]
wm=wm.crop((0,0,x2+int(80*S),H)).resize(((x2+int(80*S))//S,600),Image.LANCZOS); wm.save(f"{o}/wordmark-on-dark.png")
pv=Image.new("RGB",wm.size,G); pv.paste(wm,(0,0),wm); pv.save(f"{o}/wordmark-preview.png")

# ================= Hard Light =================
K=(11,11,12); STEEL=(138,145,153); OW=(245,245,242); RED=(200,55,45)
ARC=f"{FD}/ArchivoNarrow.ttf"; SS=f"{FD}/SourceSerif4.ttf"
o=f"{OUT}/hard-light"
def beam(W,H, x_top, x_bot, width, blur, strength=0.9):
    m=Image.new("L",(W,H),0); d=ImageDraw.Draw(m)
    d.polygon([(x_top-width*0.35,0),(x_top+width*0.35,0),(x_bot+width,H),(x_bot-width,H)], fill=255)
    m=m.filter(ImageFilter.GaussianBlur(blur))
    # fade along length
    fade=Image.new("L",(W,H)); fd=ImageDraw.Draw(fade)
    for y in range(H): fd.line([(0,y),(W,y)], fill=int(255*(1-0.65*y/H)*strength))
    return ImageChops.multiply(m,fade)
# pfp
W=800*S; img=Image.new("RGB",(W,W),K)
bm=beam(W,W,int(W*0.30),int(W*0.72),int(W*0.13),int(25*S),0.55)
img=Image.composite(Image.new("RGB",(W,W),(200,204,210)),img,bm)
d=ImageDraw.Draw(img)
f=vfont(ARC,int(330*S),Weight=700); center_text(d,W,int(W*0.27),"HL",f,OW)
d.rectangle([W*0.42,W*0.73,W*0.58,W*0.73+int(12*S)], fill=RED)
img=grain(img.resize((800,800),Image.LANCZOS),0.05); img.save(f"{o}/profile-picture-800.png")
# banner
W,H=2560*S,1440*S; img=Image.new("RGB",(W,H),K)
bm=beam(W,H,int(W*0.36),int(W*0.62),int(W*0.06),int(40*S),0.38)
img=Image.composite(Image.new("RGB",(W,H),(200,204,210)),img,bm); d=ImageDraw.Draw(img)
f=vfont(ARC,int(190*S),Weight=700); center_text(d,W,H/2-int(170*S),"HARD LIGHT",f,OW,spacing=int(22*S))
d.rectangle([W/2-int(60*S),H/2+int(165*S),W/2+int(60*S),H/2+int(173*S)],fill=RED)
ft=vfont(SS,int(44*S),Weight=400); center_text(d,W,H/2+int(85*S),"Stories of people who did the hard thing.",ft,STEEL)
img=grain(img.resize((2560,1440),Image.LANCZOS),0.05); img.save(f"{o}/banner-2560x1440.png")
chk=img.copy(); cd=ImageDraw.Draw(chk); cd.rectangle([sx,sy,sx+1546,sy+423],outline=(255,0,0),width=4); chk.save("/tmp/brandgen/hl-check.png")
# wordmark
W,H=2400*S,500*S; wm=Image.new("RGBA",(W,H),(0,0,0,0)); d=ImageDraw.Draw(wm)
f=vfont(ARC,int(230*S),Weight=700); x=int(80*S)
for ch in "HARD LIGHT":
    d.text((x,int(90*S)),ch,font=f,fill=OW+(255,)); x+=d.textlength(ch,font=f)+int(24*S)
d.rectangle([int(80*S),int(400*S),int(260*S),int(412*S)],fill=RED+(255,))
wm=wm.crop((0,0,int(x+60*S),H)).resize((int(x+60*S)//S,500),Image.LANCZOS); wm.save(f"{o}/wordmark-on-dark.png")
pv=Image.new("RGB",wm.size,K); pv.paste(wm,(0,0),wm); pv.save(f"{o}/wordmark-preview.png")
print("done")
