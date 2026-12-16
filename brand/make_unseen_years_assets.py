import sys, random, math
from PIL import Image, ImageDraw, ImageFont, ImageFilter
OUT = sys.argv[1]; FR = sys.argv[2]
INTER = "/usr/share/fonts/opentype/inter/Inter-Medium.otf"
CHAR=(21,23,26); PARCH=(239,230,210); AMBER=(217,142,43); SLATE=(74,90,106)

def fraunces(size, wght=500, opsz=96, soft=50):
    f = ImageFont.truetype(FR, size)
    try:
        axes = {a['name'] if isinstance(a['name'],str) else a['name'].decode(): a for a in f.get_variation_axes()}
        vals=[]
        for a in f.get_variation_axes():
            n=a['name'] if isinstance(a['name'],str) else a['name'].decode()
            vals.append({'Optical Size':opsz,'Optical size':opsz,'Weight':wght,'Softness':soft,'Wonky':0}.get(n,a['default']))
        f.set_variation_by_axes(vals)
    except Exception as e:
        print("axes fail", e)
    return f

def lerp(a,b,t): return tuple(int(a[i]+(b[i]-a[i])*t) for i in range(3))

def grain(img, amt=6, seed=1):
    random.seed(seed)
    n = Image.effect_noise(img.size, 40).convert("L")
    n = n.point(lambda v: 128+ (v-128)*amt//40)
    base = img.convert("RGB")
    return Image.blend(base, Image.merge("RGB",(n,n,n)), 0.04)

def timeline(draw, x0, x1, y, w, bright_from=0.78, glow_img=None, scale=1):
    # dim slate line that brightens to amber near the end
    steps = int(x1-x0)
    for i in range(steps):
        t = i/steps
        if t < bright_from:
            c = lerp(CHAR, SLATE, min(1, t/0.15)) if t<0.15 else SLATE
        else:
            u=(t-bright_from)/(1-bright_from)
            c = lerp(SLATE, AMBER, u**0.8)
        draw.line([(x0+i,y-w/2),(x0+i,y+w/2)], fill=c)
    r = w*2.2
    draw.ellipse([x1-r,y-r,x1+r,y+r], fill=AMBER)

def add_glow(img, cx, cy, radius, strength=0.55):
    g = Image.new("RGB", img.size, (0,0,0))
    d = ImageDraw.Draw(g)
    d.ellipse([cx-radius,cy-radius,cx+radius,cy+radius], fill=AMBER)
    g = g.filter(ImageFilter.GaussianBlur(radius*0.6))
    from PIL import ImageChops
    return ImageChops.add(img, Image.blend(Image.new("RGB",img.size,(0,0,0)), g, strength))

def vignette_bg(W,H, top=(28,31,36), bottom=CHAR):
    img = Image.new("RGB",(W,H),bottom); d=ImageDraw.Draw(img)
    for y in range(H):
        d.line([(0,y),(W,y)], fill=lerp(top,bottom,y/H))
    return img

S=3  # supersample
# ---------- Profile picture 800x800 ----------
W=800*S
img = vignette_bg(W,W)
d=ImageDraw.Draw(img)
y=int(W*0.56); x0=int(W*0.14); x1=int(W*0.80)
timeline(d,x0,x1,y,int(10*S))
img = add_glow(img, x1, y, int(70*S))
d=ImageDraw.Draw(img)
r=int(10*S*2.2); d.ellipse([x1-r,y-r,x1+r,y+r], fill=AMBER)
f = fraunces(int(300*S), wght=600)
txt="UY"
bb=d.textbbox((0,0),txt,font=f)
d.text(((W-(bb[2]-bb[0]))/2-bb[0], y-int(40*S)-(bb[3]-bb[1])-bb[1]), txt, font=f, fill=PARCH)
img = img.resize((800,800), Image.LANCZOS); img=grain(img)
img.save(f"{OUT}/profile-picture-800.png")

# ---------- Wordmark (transparent) 2400x700 ----------
W,H=2400*S,700*S
wm = Image.new("RGBA",(W,H),(0,0,0,0)); d=ImageDraw.Draw(wm)
f_small = ImageFont.truetype(INTER, int(64*S))
f_big = fraunces(int(230*S), wght=500)
d.text((int(120*S), int(80*S)), "T H E", font=f_small, fill=AMBER+(255,))
d.text((int(110*S), int(150*S)), "Unseen Years", font=f_big, fill=PARCH+(255,))
bb=d.textbbox((int(110*S), int(150*S)), "Unseen Years", font=f_big)
ly = bb[3]+int(70*S)
tmp = Image.new("RGB",(W,H),(0,0,0)); td=ImageDraw.Draw(tmp)
timeline(td, int(120*S), bb[2], ly, int(8*S))
mask = tmp.convert("L").point(lambda v: 255 if v>8 else 0)
wm.paste(tmp, (0,0), mask)
wm = wm.crop((0,0,bb[2]+int(140*S),H)).resize(((bb[2]+int(140*S))//S,700), Image.LANCZOS)
wm.save(f"{OUT}/wordmark-on-dark.png")
# preview on charcoal
pv = Image.new("RGB",wm.size,CHAR); pv.paste(wm,(0,0),wm); pv.save(f"{OUT}/wordmark-preview.png")

# ---------- Banner 2560x1440 (safe area 1546x423 centered) ----------
W,H=2560*S,1440*S
img = vignette_bg(W,H, top=(34,38,44))
d=ImageDraw.Draw(img)
# horizon band
for yy in range(int(H*0.40), int(H*0.62)):
    t = 1-abs((yy-H*0.51)/(H*0.11))
    d.line([(0,yy),(W,yy)], fill=lerp(lerp((34,38,44),CHAR,yy/H), (58,52,44), max(0,t)*0.6))
ly=int(H*0.5+40*S)
timeline(d, 0, int(W*0.69), ly, int(5*S), bright_from=0.82)
img = add_glow(img, int(W*0.69), ly, int(110*S), 0.5)
d=ImageDraw.Draw(img)
r=int(5*S*2.2); cx=int(W*0.69); d.ellipse([cx-r,ly-r,cx+r,ly+r], fill=AMBER)
f_big = fraunces(int(150*S), wght=500)
f_small = ImageFont.truetype(INTER, int(40*S))
f_tag = ImageFont.truetype("/usr/share/fonts/opentype/inter/Inter-Regular.otf", int(42*S))
title="The Unseen Years"
bb=d.textbbox((0,0),title,font=f_big)
tx=(W-(bb[2]-bb[0]))/2-bb[0]; ty=ly-int(60*S)-bb[3]
d.text((tx,ty), title, font=f_big, fill=PARCH)
tag="Every overnight success took years nobody saw."
bb2=d.textbbox((0,0),tag,font=f_tag)
d.text(((W-(bb2[2]-bb2[0]))/2-bb2[0], ly+int(28*S)), tag, font=f_tag, fill=(190,182,166))
img = img.resize((2560,1440), Image.LANCZOS); img=grain(img,seed=2)
img.save(f"{OUT}/banner-2560x1440.png")
# safe-area check overlay
chk=img.copy(); cd=ImageDraw.Draw(chk)
sx=(2560-1546)//2; sy=(1440-423)//2
cd.rectangle([sx,sy,sx+1546,sy+423], outline=(255,0,0), width=4)
chk.save(f"/tmp/brandgen/banner-safe-check.png")
print("done")
