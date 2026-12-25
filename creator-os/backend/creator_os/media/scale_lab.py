"""A gravity-scaled timing experiment. No terrain or inundation prediction."""
import math
from PIL import ImageDraw


def experiment(scale, crest_m, reference_m, trial_s, event_s):
    if not (len(event_s) == 2 and 0 < event_s[0] <= event_s[1] and trial_s > 0
            and scale > 1 and crest_m > reference_m and all(math.isfinite(n) for n in
            [scale, crest_m, reference_m, trial_s, *event_s])):
        raise ValueError("Invalid scale experiment")
    ratio = math.sqrt(scale)
    return dict(scale=scale, crest=crest_m, lake=reference_m, gap=crest_m-reference_m,
                gap_cm=100*(crest_m-reference_m)/scale, ratio=ratio, trial=trial_s/ratio,
                low=event_s[0]/ratio, high=event_s[1]/ratio, trial_s=trial_s, event_s=event_s)


def draw(img, spec, t, dur, ctx, oa):
    from .graphics import font

    w, h = img.size
    d = ImageDraw.Draw(img)
    u = min(w, h) / 1000
    v = spec["result"]
    m = spec["mode"]
    p = min(1., t / dur)
    gold, mint, white = "#ffbd55", "#64e6eb", "#f2f6ff"

    def pt(x, y):
        return round(w*x), round(h*y)

    def label(x, y, text, size=42, color=white, width=.9):
        f = font("bold", max(10, round(u*size)))
        if f.getlength(text) > w*width:
            f = font("bold", max(8, int(f.size*w*width/f.getlength(text))))
        d.text(pt(x,y), text, font=f, fill=color, anchor="mm")

    def line(a, b, color, size=4):
        d.line([pt(*a),pt(*b)], color, max(1,round(size*u)))

    def area(coords, color):
        d.polygon([pt(*a) for a in coords], color)

    label(.5,.155,spec.get("label",""),61)
    if m == "archive":
        d.rounded_rectangle([pt(.09,.27),pt(.91,.82)], int(u*22), fill="#f7eed8")
        label(.50,.35,"RESEARCH NOTE    /    2024",32,"#7e502a",.74)
        line((.15,.41),(.85,.41),"#b5a994")
        label(.5,.52,spec["note"],49,"#172d41",.75)
        line((.15,.59),(.15+.7*min(1,p*2),.59),"#d88a36",10)
        label(.5,.69,"Scientific Reports   /   Vajont modelling study",36,"#224458",.73)
        label(.5,.76,"Paraphrase   •   PMC11554770",26,"#586777",.72)
    elif m in {"race","trial","event","clocks","limits"}:
        maximum=max(v["high"],v["trial"])
        elapsed=min(maximum,t*maximum/min(maximum,dur*.9))
        label(.5,.28,f"1 : {v['scale']}     /     Model time     {elapsed:.1f} s",39,mint)
        for y,tm,caption,color in [(.47,v["trial"],f"Example   /   {v['trial_s']} s  →  {v['trial']:.1f} s",gold),
                                   (.70,v["high"],f"Estimate   /   {v['event_s'][0]}–{v['event_s'][1]} s  →  {v['low']:.1f}–{v['high']:.1f} s",mint)]:
            label(.5,y-.08,caption,40,color)
            line((.12,y),(.88,y),"#435876",12)
            x=.12+.76*min(1,elapsed/tm)
            line((.12,y),(x,y),color,12)
            r=17*u
            a,b=pt(x,y)
            d.ellipse([a-r,b-r,a+r,b+r],white)
        label(.5,.83,"Uniform markers   /   upper estimate shown",30)
        label(.5,.89,"Timing only   •   no wave prediction",29,gold)
    elif m == "time":
        for j in range(2):
            x=.31+.38*j
            frac=min(j+1,p*3)
            line((x,.33),(x,.73),"#4c6380")
            line((x,.33),(x,.33+.1*frac**2),mint,9)
            a,b=pt(x,.33+.1*frac**2)
            d.ellipse((a-16*u,b-16*u,a+16*u,b+16*u),gold)
            label(x,.26,f"{j+1} × time",39,white,.34)
            label(x,.81,f"{(j+1)**2} × drop",39,mint,.34)
        label(.5,.9,"Free fall from rest   /   no air drag",28)
    else:
        # Schematic section. The ruler is a separate dimensioned inset.
        for i,col in enumerate(["#273c59","#425772","#687c8f"]):
            ridge=[(j/100,.43+.06*i+.11*math.sin(j*.08+i)+.025*math.cos(.48*j)) for j in range(101)]
            area([*ridge,(1,.86),(0,.86)],col)
        area([(0,.31),(.17,.42),(.34,.73),(.56,.78),(.85,.81),(1,.74),(1,.87),(0,.87)],"#192c3f")
        surge=m in {"arch","surge"}
        q=min(1,p*1.7) if m=="surge" else .66+.06*math.sin(t)
        crest=[(x/100,.56-(.29*math.exp(-((x/100-.24-.55*q)/.13)**2) if surge else 0)+.004*math.sin(x*.6+t*2)) for x in range(23,75)]
        area([*crest,(.74,.80),(.32,.73)],"#1389b1")
        d.line([pt(*a) for a in crest],mint,max(1,int(6*u)))
        area([(.69,.43),(.735,.43),(.80,.84),(.67,.84)],"#d6dfdc")
        area([(.722,.43),(.735,.43),(.80,.84),(.765,.84)],"#96a9ac")
        if surge:
            if q>.52:
                d.arc([pt(.60,.31),pt(.94,.72)],220,360,mint,max(2,int(u*15)))
            if "label" in spec:
                label(.5,.90,"Schematic section   /   not to scale",31)
        else:
            for y,color in [(.43,gold),(.56,mint)]:
                line((.24,y),(.70,y),color)
            line((.45,.43),(.45,.56),white)
            label(.5,.28,f"{v['crest']} m  −  {v['lake']} m  =  {v['gap']} m",54,gold)
            if m in {"scale","ruler","bench"}:
                d.rectangle([pt(.11,.68),pt(.89,.79)],"#f6dda9")
                for j in range(51):
                    x=.13+.74*j/50
                    line((x,.68),(x,.75 if j%5==0 else .71),"#1b3046",3)
                line((.13,.77),(.13+.74*min(p*2,1),.77),"#b6602e",8)
                label(.50,.88,f"1 : {v['scale']}     /     {v['gap_cm']:g} cm on the model",44,mint)
            else:
                label(.5,.90,"Elevation above sea level   /   rounded",31)
