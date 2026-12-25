"""Render a local, rights-cleared photo cover and two phone previews."""
from pathlib import Path
import argparse
from PIL import Image,ImageOps,ImageDraw
from motion import type_at,GOLD,PALE,INK

def cover(src,folder,text,side,credit):
    words=text.split()
    if not 1<=len(words)<=5 or len(text)>38 or not credit.strip():raise ValueError('Use 1–5 short words and a photo credit')
    with Image.open(src) as im:
        a=ImageOps.fit(ImageOps.exif_transpose(im).convert('RGB'),(1280,720),centering=(.66 if side=='left' else .34,.47))
    layer=Image.new('L',(1280,1))
    layer.putdata([int(226*max(0,1-i/980)**.65) for i in range(1280)])
    if side=='right':layer=ImageOps.mirror(layer)
    a.paste(INK,(0,0,1280,720),layer.resize(a.size))
    d=ImageDraw.Draw(a)
    k=min(range(1,len(words)),key=lambda i:abs(len(' '.join(words[:i]))-len(' '.join(words[i:]))),default=len(words))
    for n,line in enumerate((' '.join(words[:k]),' '.join(words[k:]))):
        if line:type_at(d,(72 if side=='left' else 1208,250+n*190 if k<len(words) else 350),line.upper(),151,642,[PALE,GOLD][n],True,'lm' if side=='left' else 'rm',2)
    folder.mkdir(parents=True,exist_ok=False)
    a.save(folder/'thumbnail.jpg',quality=94)
    for w in (320,160):a.resize((w,w*9//16),Image.Resampling.LANCZOS).save(folder/f'phone-{w}.jpg',quality=92)
    (folder/'credits.txt').write_text(credit,encoding='utf8')

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('image',type=Path);ap.add_argument('output',type=Path)
    ap.add_argument('headline');ap.add_argument('--side',choices=['left','right'],default='left')
    ap.add_argument('--credit',required=True)
    a=ap.parse_args()
    cover(a.image,a.output,a.headline,a.side,a.credit)
