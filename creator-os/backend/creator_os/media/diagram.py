"""Animated drawings: the "diagram" scene type.

A diagram is a list of simple elements on a 1600 x 900 canvas: shapes in a material (concrete,
steel, earth, water...), lines and arrows, water that rises, cracks that grow, particles that
flow, bursts, building grids, people for scale, and labels. Each can enter at a point in the
scene, move, turn, sway and leave. The visual director (agents/director.py) writes them for each
topic, so a dam video shows a dam. All of it is original work drawn by this code.

    {"type": "diagram", "backdrop": "dusk", "focus": [x, y], "camera": [x, y, w, h], "title": "",
     "elements": [{"kind": "poly", "points": [[x, y], ...], "fill": "concrete", "at": 0.2, ...}]}

Times ("at", "until", "start", "end") are fractions of the scene, because its length is only known
once the narration is recorded. `clean` turns whatever a language model wrote into elements this
module can draw, dropping the rest."""
from __future__ import annotations

import itertools
import math
import random
import re
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from . import graphics as g

CW, CH = 1600, 900
SS = 2  # canvas pixels per unit; scaled down to the frame, which smooths every edge
MAX_ELEMENTS = 70

# name: (colour, texture)
MATERIALS = {
    "concrete": ((150, 157, 168), "speckle"), "steel": ((112, 132, 160), "brushed"), "earth": ((122, 92, 64), "speckle"),
    "silt": ((190, 160, 112), "speckle"), "sand": ((201, 176, 130), "speckle"), "rock": ((92, 90, 100), "rock"),
    "grass": ((74, 112, 70), "speckle"), "brick": ((152, 86, 66), "brick"), "wood": ((142, 104, 66), "brushed"),
    "water": ((44, 118, 190), None), "deep_water": ((22, 66, 122), None), "ice": ((186, 220, 238), None), "glass": ((132, 186, 220), None),
    "foam": ((222, 146, 66), "speckle"), "rubber": ((44, 46, 54), None), "tile": ((52, 56, 68), "brick"), "copper": ((190, 114, 72), "brushed"),
    "white": ((234, 239, 246), None), "grey": ((128, 136, 152), None), "dark": ((28, 34, 50), None), "black": ((12, 14, 22), None),
    "fire": ((255, 138, 48), None), "smoke": ((96, 98, 110), None), "red": ((226, 74, 70), None), "green": ((84, 190, 120), None),
    "yellow": ((250, 208, 92), None), "orange": ((240, 144, 62), None), "blue": ((72, 140, 224), None), "skin": ((206, 164, 130), None),
}
THEME_COLOURS = {"accent": "accent", "accent2": "accent2", "danger": "danger", "text": "text", "muted": "muted"}
BACKDROPS = {  # top, bottom
    "day": ((52, 92, 140), (142, 172, 196)), "dusk": ((26, 36, 72), (150, 104, 98)), "storm": ((30, 38, 52), (84, 98, 114)),
    "night": ((8, 12, 30), (30, 40, 72)), "space": ((3, 5, 14), (10, 14, 34)), "underwater": ((18, 74, 116), (6, 26, 52)),
    "interior": ((38, 42, 56), (62, 64, 78)), "underground": ((46, 40, 44), (24, 22, 28)), "plain": ((14, 22, 44), (26, 36, 68)),
}
KINDS = ("poly", "rect", "ellipse", "line", "water", "particles", "crack", "burst", "grid", "person", "label")
ENTER = ("none", "fade", "draw", "rise", "drop", "grow")
SIZES = {"small": 30, "medium": 38, "large": 58}


# --------------------------------------------------------------------------- cleaning a spec
def _num(v, lo: float, hi: float, default=None):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return default
    return max(lo, min(hi, float(v)))


def _pt(v):
    if not isinstance(v, (list, tuple)) or len(v) != 2:
        return None
    x, y = _num(v[0], -1600, 3200), _num(v[1], -1600, 2500)
    return None if x is None or y is None else [x, y]


def _points(v, least: int):
    if not isinstance(v, list):
        return None
    pts = [p for p in map(_pt, v[:80]) if p]
    return pts if len(pts) >= least else None


def _colour(v, default=None):
    if isinstance(v, str):
        k = v.strip().lower().replace(" ", "_")
        if k in MATERIALS or k in THEME_COLOURS or re.fullmatch(r"#[0-9a-f]{6}", k):
            return k
    return default


def clean_element(e) -> dict | None:
    """One drawable element with every field in range, or None."""
    if not isinstance(e, dict) or e.get("kind") not in KINDS:
        return None
    k = e["kind"]
    out: dict = {"kind": k}
    if isinstance(e.get("id"), str) and e["id"].strip():
        out["id"] = e["id"].strip()[:40]
    out["at"] = _num(e.get("at"), 0, 0.95, 0.0)
    if (u := _num(e.get("until"), 0.02, 1)) is not None and u > out["at"]:
        out["until"] = u
    out["enter"] = e["enter"] if e.get("enter") in ENTER else ("draw" if k in ("line", "crack") else "fade")
    out["opacity"] = _num(e.get("opacity"), 0.05, 1, 1.0)
    if k in ("poly", "water"):
        out["points"] = _points(e.get("points"), 3)
    elif k in ("line", "crack", "particles"):
        out["points"] = _points(e.get("points"), 2)
    elif k in ("rect", "grid"):
        out.update(x=_num(e.get("x"), -1600, 3200), y=_num(e.get("y"), -1600, 2500), w=_num(e.get("w"), 2, 4800), h=_num(e.get("h"), 2, 4800))
    elif k == "ellipse":
        out.update(cx=_num(e.get("cx"), -1600, 3200), cy=_num(e.get("cy"), -1600, 2500), rx=_num(e.get("rx"), 1, 2400), ry=_num(e.get("ry", e.get("rx")), 1, 2400))
    elif k == "burst":
        out.update(cx=_num(e.get("cx"), 0, CW), cy=_num(e.get("cy"), 0, CH), r=_num(e.get("r"), 10, 500, 120.0))
    elif k in ("person", "label"):
        out.update(x=_num(e.get("x"), 0, CW), y=_num(e.get("y"), 0, CH))
    if any(v is None for v in out.values()):
        return None
    if k in ("poly", "rect", "ellipse", "water", "grid", "person"):
        out["fill"] = _colour(e.get("fill"), {"water": "water", "person": "dark"}.get(k, None))
        out["stroke"] = _colour(e.get("stroke"))
        if not out["fill"] and not out["stroke"]:
            out["fill"] = "grey"
        out["width"] = _num(e.get("width"), 1, 60, 4.0)
    if k == "rect":
        out["radius"] = _num(e.get("radius"), 0, 400, 0.0)
    if k in ("line", "crack", "particles", "burst"):
        out["color"] = _colour(e.get("color"), {"particles": "accent2", "burst": "fire", "crack": "black"}.get(k, "text"))
        out["width"] = _num(e.get("width"), 1, 80, 6.0)
    if k == "line":
        out["arrow"], out["dashed"], out["smooth"] = e.get("arrow") is True, e.get("dashed") is True, e.get("smooth") is True
    if k == "water" and isinstance(lv := e.get("level"), (list, tuple)) and len(lv) == 2:
        a, b = _num(lv[0], -200, 1100), _num(lv[1], -200, 1100)
        if a is not None and b is not None:
            out["level"] = [a, b]
    if k == "particles":
        out.update(count=int(_num(e.get("count"), 3, 160, 40)), size=_num(e.get("size"), 1.5, 24, 6.0), spread=_num(e.get("spread"), 0, 200, 14.0),
                   speed=_num(e.get("speed"), 0.05, 4, 0.5))
    if k == "grid":
        out["rows"], out["cols"] = int(_num(e.get("rows"), 1, 40, 8)), int(_num(e.get("cols"), 1, 30, 5))
        out["cell"] = _colour(e.get("cell"), "glass")
        miss = e.get("missing") if isinstance(e.get("missing"), list) else []
        out["missing"] = [[int(m[0]), int(m[1])] for m in miss[:200] if isinstance(m, (list, tuple)) and len(m) == 2 and all(_num(x, 0, 99) is not None for x in m)]
        out["missing_at"] = _num(e.get("missing_at"), 0, 1, 0.0)
    if k == "person":
        out["h"] = _num(e.get("h"), 8, 500, 70.0)
    if k == "label":
        text = re.sub(r"\s+", " ", str(e.get("text") or "")).strip()
        if not text or len(text) > 70:
            return None  # a longer text is a sentence, and the narration already says it
        out["text"], out["size"] = text, e["size"] if e.get("size") in SIZES else "medium"
        out["color"] = _colour(e.get("color"), "text")
        if p := _pt(e.get("point_to")):
            out["point_to"] = p
    if isinstance(m := e.get("move"), dict):
        mv = {"dx": _num(m.get("dx"), -2400, 2400, 0.0), "dy": _num(m.get("dy"), -2400, 2400, 0.0), "rotate": _num(m.get("rotate"), -720, 720, 0.0),
              "start": _num(m.get("start"), 0, 1, out["at"]), "end": _num(m.get("end"), 0, 1, 1.0), "ease": "in" if m.get("ease") == "in" else "in_out"}
        if p := _pt(m.get("pivot")):
            mv["pivot"] = p
        if mv["end"] > mv["start"] and (mv["dx"] or mv["dy"] or mv["rotate"]):
            out["move"] = mv
    if isinstance(w := e.get("sway"), dict) and (amp := _num(w.get("amp"), 0, 80, 0.0)):
        out["sway"] = {"amp": amp, "hz": _num(w.get("hz"), 0.1, 6, 0.6)}
    return out


def clean(spec) -> dict | None:
    """A diagram spec that renders, or None when too little of it can be drawn to be a picture."""
    if not isinstance(spec, dict):
        return None
    els = [c for c in map(clean_element, spec.get("elements") or []) if c][:MAX_ELEMENTS]
    if sum(e["kind"] != "label" for e in els) < 3:
        return None
    out = {"type": "diagram", "backdrop": spec["backdrop"] if spec.get("backdrop") in BACKDROPS else "plain", "elements": els}
    f = _pt(spec.get("focus"))
    out["focus"] = [max(0, min(CW, f[0])), max(0, min(CH, f[1]))] if f else [CW / 2, CH / 2]
    cam = spec.get("camera")
    if isinstance(cam, (list, tuple)) and len(cam) == 4 and all(_num(v, -1e6, 1e6) is not None for v in cam):
        w = max(640.0, min(CW, float(cam[2])))  # 16:9, never closer than 2.5x
        h = w * CH / CW
        out["camera"] = [max(0.0, min(CW - w, float(cam[0]))), max(0.0, min(CH - h, float(cam[1]))), w, h]
    for k in ("title", "set"):
        if isinstance(spec.get(k), str) and spec[k].strip():
            out[k] = spec[k].strip()[:90]
    for k in ("join_prev", "join_next"):
        if spec.get(k) is True:
            out[k] = True
    if isinstance(spec.get("t_shift"), (int, float)) and 0 < spec["t_shift"] <= 1:
        out["t_shift"] = float(spec["t_shift"])
    return out


def problems(spec: dict) -> list[str]:
    els = spec.get("elements")
    if not isinstance(els, list) or sum(isinstance(e, dict) and e.get("kind") in KINDS and e["kind"] != "label" for e in els) < 3:
        return ["diagram needs at least 3 drawn 'elements'"]
    bad = [i for i, e in enumerate(els) if clean_element(e) is None]
    return [f"diagram elements {bad[:5]} can't be drawn"] if bad else []


# --------------------------------------------------------------------------- colour and texture
def _rgb(name: str, th) -> tuple:
    if name.startswith("#"):
        return tuple(int(name[i:i + 2], 16) for i in (1, 3, 5))
    if name in THEME_COLOURS:
        return tuple(getattr(th, THEME_COLOURS[name]))[:3]
    return MATERIALS[name][0]


@lru_cache(maxsize=64)
def _tile(colour: tuple, texture: str) -> Image.Image:
    n = 512
    rng = np.random.default_rng(7)
    base = np.ones((n, n, 3), np.float32) * np.array(colour, np.float32)
    if texture == "speckle":
        noise = rng.normal(0, 9, (n // 2, n // 2)).repeat(2, 0).repeat(2, 1)
        stones = np.zeros((n, n), np.float32)
        for _ in range(130):
            x, y, r = int(rng.integers(6, n - 6)), int(rng.integers(6, n - 6)), int(rng.integers(2, 5))
            stones[y - r:y + r, x - r:x + r] += rng.choice([-24, 20])
        base += (noise + stones)[..., None]
    elif texture == "brushed":
        base += rng.normal(0, 7, (n, 1)).repeat(n, 1)[..., None]
    elif texture == "rock":
        base += rng.normal(0, 6, (n // 4, n // 4)).repeat(4, 0).repeat(4, 1)[..., None]
    img = Image.fromarray(np.clip(base, 0, 255).astype(np.uint8))
    d = ImageDraw.Draw(img)
    if texture == "brick":
        line = tuple(int(c * 0.72) for c in colour)
        for r in range(0, n, 32):
            d.line([0, r, n, r], fill=line, width=3)
            for x in range((r // 32 % 2) * 32, n, 64):
                d.line([x, r, x, r + 32], fill=line, width=3)
    elif texture == "rock":
        line, rr = tuple(int(c * 0.68) for c in colour), random.Random(3)
        for _ in range(16):
            x, y = rr.uniform(0, n), rr.uniform(0, n)
            pts = [(x, y)]
            for _ in range(5):
                x, y = x + rr.uniform(10, 46), y + rr.uniform(-28, 28)
                pts.append((x, y))
            d.line(pts, fill=line, width=3)
    return img


def _fill(img: Image.Image, shape, box, name: str, th, alpha: float) -> None:
    """Fill a shape with its material: texture plus light from above. `shape(draw, fill)` draws it."""
    col = _rgb(name, th)
    texture = MATERIALS.get(name, (None, None))[1]
    x0, y0, x1, y1 = (int(math.floor(box[0])), int(math.floor(box[1])), int(math.ceil(box[2])) + 1, int(math.ceil(box[3])) + 1)
    cx0, cy0, cx1, cy1 = max(0, x0), max(0, y0), min(img.width, x1), min(img.height, y1)
    if cx1 <= cx0 or cy1 <= cy0:
        return
    mask = Image.new("L", (cx1 - cx0, cy1 - cy0), 0)
    shape(ImageDraw.Draw(mask), int(255 * alpha), -cx0, -cy0)
    w, h = mask.size
    if texture:
        tile, src = _tile(col, texture), Image.new("RGB", (w, h))
        for yy in range(-((cy0 - y0) % 512), h, 512):
            for xx in range(-((cx0 - x0) % 512), w, 512):
                src.paste(tile, (xx, yy))
    else:
        src = Image.new("RGB", (w, h), col)
    top, span = cy0 - y0, max(1, y1 - y0)
    shade = Image.fromarray((np.clip(np.linspace(top / span, (top + h) / span, h), 0, 1) * 70).astype(np.uint8)[:, None]).resize((w, h))
    src.paste((0, 0, 0), (0, 0), shade)
    img.paste(src, (cx0, cy0), mask)


@lru_cache(maxsize=8)
def _backdrop(name: str) -> Image.Image:
    top, bottom = BACKDROPS[name]
    H, W = CH * SS, CW * SS
    y = np.linspace(0, 1, H)[:, None]
    col = np.array(top)[None] * (1 - y) + np.array(bottom)[None] * y
    img = Image.fromarray(np.repeat(col[:, None, :], W, axis=1).astype(np.uint8))
    d, rng = ImageDraw.Draw(img, "RGBA"), random.Random(5)
    if name in ("space", "night"):
        for _ in range(420 if name == "space" else 160):
            x, yy, r = rng.uniform(0, W), rng.uniform(0, H * (1 if name == "space" else 0.6)), rng.choice([1, 1, 2, 3])
            d.ellipse([x - r, yy - r, x + r, yy + r], fill=(255, 255, 255, rng.randint(60, 220)))
    elif name in ("day", "dusk", "storm"):
        clouds = Image.new("L", (W // 4, H // 4), 0)  # small and blurred: soft edges for little work
        cd = ImageDraw.Draw(clouds)
        for _ in range(9 if name != "storm" else 16):
            x, yy, w = rng.uniform(0, W / 4), rng.uniform(H * 0.01, H * 0.1), rng.uniform(80, 220)
            for _ in range(7):
                dx, r = rng.uniform(-w / 2, w / 2), rng.uniform(5, 14)
                cd.ellipse([x + dx - r * 4, yy - r * 0.7, x + dx + r * 4, yy + r * 0.7], fill=rng.randint(24, 60))
        img.paste((226, 232, 242), (0, 0), clouds.filter(ImageFilter.GaussianBlur(9)).resize((W, H), Image.BILINEAR))
    elif name in ("plain", "interior"):
        for k in range(0, W, 100):
            d.line([k, 0, k, H], fill=(255, 255, 255, 9), width=2)
        for k in range(0, H, 100):
            d.line([0, k, W, k], fill=(255, 255, 255, 9), width=2)
    return img


# --------------------------------------------------------------------------- timing and motion
def _visible(e: dict, t: float, dur: float) -> float:
    """How far an element has entered (0 to 1), times how much of it is left after 'until'."""
    if e["enter"] == "none" and e["at"] == 0:
        a = 1.0
    else:
        a = g.appear(t, 0.05 + e["at"] * dur, 0.15 if e["enter"] == "none" else 0.9 if e["enter"] == "draw" else 0.6)
    if "until" in e:
        a *= 1 - g.appear(t, e["until"] * dur, 0.35)
    return a


def _settled(e: dict, t: float, dur: float) -> bool:
    """True when an element no longer changes for the rest of the scene, so one drawing of it can be reused."""
    if e["kind"] in ("water", "particles", "burst") or "sway" in e or "until" in e:
        return False
    if (m := e.get("move")) and t < m["end"] * dur:
        return False
    if e["kind"] == "grid" and e["missing"] and t < e["missing_at"] * dur + 2:
        return False
    return _visible(e, t, dur) >= 1.0


def _mover(e: dict, t: float, dur: float, a: float, centre: tuple, foot: float):
    """The function that places an element's points at time t."""
    dx = dy = rot = 0.0
    piv, scale = centre, 1.0
    if m := e.get("move"):
        p = g.clamp((t / dur - m["start"]) / (m["end"] - m["start"]))
        p = p * p if m["ease"] == "in" else g.ease_in_out(p)
        dx, dy, rot = m["dx"] * p, m["dy"] * p, math.radians(m["rotate"] * p)
        piv = tuple(m.get("pivot") or centre)
    if w := e.get("sway"):
        dx += w["amp"] * math.sin(2 * math.pi * w["hz"] * t)
    if a < 1 and "until" not in e:
        if e["enter"] == "rise":
            dy += (1 - a) * 70
        elif e["enter"] == "drop":
            dy -= (1 - a) * 260
        elif e["enter"] == "grow":
            scale = max(0.02, a)
    c, s = math.cos(rot), math.sin(rot)

    def f(x: float, y: float) -> tuple[float, float]:
        if scale != 1.0:
            x, y = centre[0] + (x - centre[0]) * scale, foot + (y - foot) * scale
        if rot:
            x, y = piv[0] + (x - piv[0]) * c - (y - piv[1]) * s, piv[1] + (x - piv[0]) * s + (y - piv[1]) * c
        return (x + dx) * SS, (y + dy) * SS

    return f


def _smooth(pts: list) -> list:
    """Catmull-Rom curve through the points."""
    if len(pts) < 3:
        return pts
    p, out = [pts[0], *pts, pts[-1]], []
    for i in range(1, len(p) - 2):
        for k in range(12):
            u = k / 12
            out.append([0.5 * (2 * p[i][j] + (p[i + 1][j] - p[i - 1][j]) * u + (2 * p[i - 1][j] - 5 * p[i][j] + 4 * p[i + 1][j] - p[i + 2][j]) * u * u
                               + (3 * p[i][j] - p[i - 1][j] - 3 * p[i + 1][j] + p[i + 2][j]) * u ** 3) for j in (0, 1)])
    return [*out, pts[-1]]


def _along(pts: list, frac: float) -> list:
    """The first part of a path, by length."""
    if frac >= 1:
        return pts
    seg = [math.dist(a, b) for a, b in zip(pts, pts[1:])]
    left, out = sum(seg) * max(0.0, frac), [pts[0]]
    for (a, b), n in zip(zip(pts, pts[1:]), seg):
        if n >= left:
            u = left / n if n else 0
            return [*out, [a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u]]
        out.append(b)
        left -= n
    return out


def _below(pts: list, level: float) -> list:
    """The part of a polygon under a horizontal line (y grows downwards)."""
    out = []
    for a, b in zip(pts, pts[1:] + pts[:1]):
        if a[1] >= level:
            out.append(a)
        if (a[1] >= level) != (b[1] >= level):
            u = (level - a[1]) / (b[1] - a[1])
            out.append([a[0] + (b[0] - a[0]) * u, level])
    return out


def _bounds(pts):
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


# --------------------------------------------------------------------------- drawing
def _outline(e: dict) -> list:
    k = e["kind"]
    if k in ("rect", "grid"):
        return [[e["x"], e["y"]], [e["x"] + e["w"], e["y"]], [e["x"] + e["w"], e["y"] + e["h"]], [e["x"], e["y"] + e["h"]]]
    if k == "ellipse":
        return [[e["cx"] + e["rx"] * math.cos(a), e["cy"] + e["ry"] * math.sin(a)] for a in np.linspace(0, 2 * math.pi, 64, endpoint=False)]
    if k == "burst":
        return [[e["cx"] - e["r"], e["cy"] - e["r"]], [e["cx"] + e["r"], e["cy"] + e["r"]]]
    if k == "person":
        return [[e["x"] - e["h"] * 0.2, e["y"] - e["h"]], [e["x"] + e["h"] * 0.2, e["y"]]]
    return e["points"]


def _polygon(img, pts, e, th, alpha):
    if len(pts) < 3:
        return
    if e.get("fill"):
        _fill(img, lambda d, v, ox, oy: d.polygon([(x + ox, y + oy) for x, y in pts], fill=v), _bounds(pts), e["fill"], th, alpha)
    if e.get("stroke"):
        ImageDraw.Draw(img, "RGBA").line([*pts, pts[0], pts[1]], fill=g.with_alpha(_rgb(e["stroke"], th), alpha), width=max(1, int(e["width"] * SS)), joint="curve")


def _draw_element(img: Image.Image, e: dict, t: float, dur: float, th) -> None:
    k = e["kind"]
    a = _visible(e, t, dur)
    if a <= 0.01 or k == "label":
        return
    alpha = a * e["opacity"]
    base = _outline(e)
    x0, y0, x1, y1 = _bounds(base)
    f = _mover(e, t, dur, a, ((x0 + x1) / 2, (y0 + y1) / 2), y1)
    d = ImageDraw.Draw(img, "RGBA")
    if k in ("poly", "ellipse") or (k == "rect" and not e["radius"]):
        _polygon(img, [f(*p) for p in base], e, th, alpha)
    elif k == "rect":
        r = min(e["radius"], e["w"] / 2, e["h"] / 2)
        pts = []
        for cx, cy, st in ((x1 - r, y0 + r, -90), (x1 - r, y1 - r, 0), (x0 + r, y1 - r, 90), (x0 + r, y0 + r, 180)):
            pts += [f(cx + r * math.cos(math.radians(st + q)), cy + r * math.sin(math.radians(st + q))) for q in range(0, 91, 10)]
        _polygon(img, pts, e, th, alpha)
    elif k == "water":
        lv = None
        if "level" in e:
            p = g.ease_in_out((t / dur - e["at"]) / max(0.05, 0.95 - e["at"]))
            lv = e["level"][0] + (e["level"][1] - e["level"][0]) * p
        pts = _below(base, lv) if lv is not None else base
        if len(pts) < 3:
            return
        surf = min(p[1] for p in pts)
        top = [p[0] for p in pts if abs(p[1] - surf) < 2]
        _polygon(img, [f(*p) for p in pts], e, th, alpha * 0.92)
        if len(top) >= 2 and max(top) - min(top) > 12:  # a moving surface
            l, r = min(top), max(top)
            xs = np.linspace(l, r, max(8, int((r - l) / 14)))
            wave = [f(x, surf + 3.2 * math.sin(x * 0.045 + t * 2.6) + 1.6 * math.sin(x * 0.11 - t * 3.4)) for x in xs]
            d.line(wave, fill=(206, 232, 250, int(220 * alpha)), width=int(5 * SS), joint="curve")
    elif k in ("line", "crack"):
        pts = _smooth(base) if e.get("smooth") else base
        if k == "crack":
            rr, jag = random.Random(int(base[0][0] * 7 + base[0][1])), []
            for p, q in zip(base, base[1:]):
                n = max(2, int(math.dist(p, q) / 26))
                for i in range(n):
                    u, amp = i / n, 9 if 0 < i else 0
                    jag.append([p[0] + (q[0] - p[0]) * u + rr.uniform(-amp, amp), p[1] + (q[1] - p[1]) * u + rr.uniform(-amp, amp)])
            pts = [*jag, base[-1]]
        if e["enter"] == "draw":
            pts = _along(pts, a)
            alpha = e["opacity"] * min(1.0, a * 4)
        q = [f(*p) for p in pts]
        if len(q) < 2:
            return
        col, w = _rgb(e["color"], th), max(1, int(e["width"] * SS))
        if e.get("arrow"):
            (ax, ay), (bx, by) = next((p for p in reversed(q[:-1]) if math.dist(p, q[-1]) > w), q[0]), q[-1]
            ang, n = math.atan2(by - ay, bx - ax), max(w * 3.0, 26 * SS)
            tip = [(bx, by)] + [(bx - n * math.cos(ang + s), by - n * math.sin(ang + s)) for s in (0.45, -0.45)]
            q[-1] = (bx - n * 0.7 * math.cos(ang), by - n * 0.7 * math.sin(ang))
            d.polygon(tip, fill=g.with_alpha(col, alpha))
        if e.get("dashed"):
            on = max(3.0 * w, 18 * SS)
            total = sum(math.dist(p, r) for p, r in zip(q, q[1:])) or 1
            for i in range(int(total / (on * 1.8)) + 1):
                s0, s1 = i * on * 1.8 / total, min(1, (i * 1.8 + 1) * on / total)
                part, head = _along(q, s1), _along(q, s0)
                d.line([tuple(head[-1]), *map(tuple, part[len(head) - 1 if len(head) > 1 else 1:])], fill=g.with_alpha(col, alpha), width=w)
        else:
            d.line(q, fill=g.with_alpha(col, alpha), width=w, joint="curve")
    elif k == "particles":
        path = _smooth(base)
        rr, col = random.Random(int(base[0][0] * 3 + base[-1][1])), _rgb(e["color"], th)
        seg = [0.0]
        for p, q in zip(path, path[1:]):
            seg.append(seg[-1] + math.dist(p, q))
        arr, total = np.array(path), seg[-1] or 1
        for _ in range(e["count"]):
            u = (rr.random() + t * e["speed"] * rr.uniform(0.7, 1.3) * 400 / max(200, total)) % 1.0
            ox, oy = rr.gauss(0, 0.5) * e["spread"], rr.gauss(0, 0.5) * e["spread"]
            r = e["size"] * rr.uniform(0.6, 1.3) * SS
            x, y = f(float(np.interp(u * total, seg, arr[:, 0])) + ox * (0.4 + u), float(np.interp(u * total, seg, arr[:, 1])) + oy * (0.4 + u))
            d.ellipse([x - r, y - r, x + r, y + r], fill=g.with_alpha(col, alpha * min(1, u * 8, (1 - u) * 5)))
    elif k == "burst":
        p = (t - (0.05 + e["at"] * dur)) / 1.6
        if p >= 1:  # leaves a scorch
            x, y = f(e["cx"], e["cy"])
            for i in range(4):
                r = e["r"] * 0.42 * (1 - i * 0.2) * SS
                d.ellipse([x - r, y - r, x + r, y + r], fill=(10, 8, 8, int(34 * e["opacity"])))
            return
        x, y = f(e["cx"], e["cy"])
        out, col, rr = g.ease_out(p), _rgb(e["color"], th), random.Random(9)
        for i, c in enumerate((col, g.mix(col, (255, 236, 170), 0.5), (255, 250, 226))):
            r = e["r"] * out * (1 - 0.28 * i) * SS
            d.ellipse([x - r, y - r, x + r, y + r], fill=g.with_alpha(c, (1 - p) * 0.75 * e["opacity"]))
        for i in range(16):
            ang, n = i / 16 * 2 * math.pi + rr.uniform(-0.15, 0.15), e["r"] * rr.uniform(1.1, 1.7)
            s0, s1 = n * out * 0.55 * SS, n * out * SS
            d.line([x + s0 * math.cos(ang), y + s0 * math.sin(ang), x + s1 * math.cos(ang), y + s1 * math.sin(ang)],
                   fill=g.with_alpha(col, (1 - p) * e["opacity"]), width=5 * SS)
    elif k == "grid":
        rows, cols, cw, ch = e["rows"], e["cols"], e["w"] / e["cols"], e["h"] / e["rows"]
        missing = {tuple(m) for m in e["missing"]}
        rr = random.Random(4)
        tm = e["missing_at"] * dur
        for r in range(rows):
            for c in range(cols):
                tone, drop, fade = rr.uniform(0.72, 1.12), 0.0, 1.0
                if (r, c) in missing:
                    if tm <= 0:
                        continue
                    late = tm + (abs(r - min(m[0] for m in missing))) * 0.06
                    if t > late:
                        drop = 900 * (t - late) ** 2
                        fade = g.clamp(1 - (t - late) / 1.1)
                    if fade <= 0.02:
                        continue
                x, y = e["x"] + c * cw, e["y"] + r * ch + drop
                cell = [f(x, y), f(x + cw + 0.6, y), f(x + cw + 0.6, y + ch + 0.6), f(x, y + ch + 0.6)]
                wall = _rgb(e["fill"] or "concrete", th)
                d.polygon(cell, fill=g.with_alpha(tuple(int(v * 0.93) for v in wall) if (r + c) % 2 else wall, alpha * fade))
                win = [f(x + cw * 0.2, y + ch * 0.22), f(x + cw * 0.8, y + ch * 0.22), f(x + cw * 0.8, y + ch * 0.72), f(x + cw * 0.2, y + ch * 0.72)]
                pane = tuple(min(255, int(v * tone)) for v in _rgb(e["cell"], th))
                d.polygon(win, fill=g.with_alpha(pane, alpha * fade))
                d.line([*cell, cell[0]], fill=(20, 24, 36, int(110 * alpha * fade)), width=SS)
    elif k == "person":
        h, x, y, col = e["h"], e["x"], e["y"], g.with_alpha(_rgb(e["fill"], th), alpha)
        hx, hy = f(x, y - h * 0.88)
        r = h * 0.1 * SS
        d.ellipse([hx - r, hy - r, hx + r, hy + r], fill=col)
        d.polygon([f(x - h * 0.13, y - h * 0.75), f(x + h * 0.13, y - h * 0.75), f(x + h * 0.1, y - h * 0.4), f(x - h * 0.1, y - h * 0.4)], fill=col)
        for s in (-1, 1):
            d.line([f(x + s * h * 0.05, y - h * 0.42), f(x + s * h * 0.09, y)], fill=col, width=max(1, int(h * 0.075 * SS)))
            d.line([f(x + s * h * 0.12, y - h * 0.72), f(x + s * h * 0.17, y - h * 0.42)], fill=col, width=max(1, int(h * 0.055 * SS)))


_ids = itertools.count(1)
_still: dict = {}  # the settled first elements of the scene being drawn (one scene per worker process at a time)


def _canvas(spec: dict, els: list[dict], t: float, dur: float, th) -> Image.Image:
    k = 0
    while k < len(els) and _settled(els[k], t, dur):
        k += 1
    key = (spec.setdefault("_draw_id", next(_ids)), dur, k)  # not id(spec): a freed spec's id can come back
    if _still.get("key") != key:
        img = _backdrop(spec.get("backdrop", "plain")).copy()
        for e in els[:k]:
            _draw_element(img, e, t, dur, th)
        _still.update(key=key, img=img)
    img = _still["img"].copy()
    for e in els[k:]:
        _draw_element(img, e, t, dur, th)
    return img


# --------------------------------------------------------------------------- labels
def _hits(a, b, gap=8) -> bool:
    return a[0] < b[2] + gap and b[0] < a[2] + gap and a[1] < b[3] + gap and b[1] < a[3] + gap


def layout_labels(els: list[dict], view: tuple, px: float, scale: float, reserved: list[tuple]) -> list[dict]:
    """Place each label in view without covering another one that is on screen at the same time.
    `view` is the visible canvas box, `px` frame pixels per canvas unit, `scale` the text scale."""
    vx, vy, vw, vh = view
    placed = []
    for e in (x for x in els if x["kind"] == "label"):
        tgt = e.get("point_to")
        ax, ay = tgt or (e["x"], e["y"])
        if not (vx <= ax <= vx + vw and vy <= ay <= vy + vh):
            continue  # what it names is out of the picture
        f = g.font("bold", max(16, int(SIZES[e["size"]] * scale)))
        lines = g.wrap(e["text"], f, int(vw * px * (0.34 if vw > 1100 else 0.5)))
        pad = 14 * scale
        w = (max(f.getlength(x) for x in lines) + 2 * pad) / px
        h = (len(lines) * f.size * 1.18 + 1.3 * pad) / px
        end = e.get("until", 1.01)
        others = [(p["box"], p) for p in placed if p["e"]["at"] < end and e["at"] < p["e"].get("until", 1.01)]
        blocked = [b for b, _ in others] + reserved
        m = 18
        best = None
        for r in range(0, 14):
            for dx, dy in ((0, 0),) if r == 0 else ((0, -1), (0, 1), (1, 0), (-1, 0), (1, -1), (-1, -1), (1, 1), (-1, 1)):
                cx = max(vx + w / 2 + m, min(vx + vw - w / 2 - m, e["x"] + dx * r * 36))
                cy = max(vy + h / 2 + m, min(vy + vh - h / 2 - m - 14, e["y"] + dy * r * 28))
                box = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
                if not any(_hits(box, b) for b in blocked):
                    best = box
                    break
            if best:
                break
        if best:  # with no free place it is left out: an unreadable pile helps nobody
            placed.append({"e": e, "box": best, "lines": lines, "font": f, "pad": pad})
    return placed


def scene_diagram(img: Image.Image, spec: dict, t: float, dur: float, ctx, oa: float, labels: bool = True, view: tuple | None = None) -> None:
    th, s = ctx.theme, ctx.s
    if shift := spec.get("t_shift"):  # start part-way into the scene's action (a Short's first frame)
        t, dur = t + shift * dur, dur * (1 + shift)
    if any("enter" not in e for e in spec.get("elements") or []):  # hand-written: fill in what `clean` would
        spec.update(clean(spec) or {"elements": []})
    els = spec.get("elements") or []
    W, H = ctx.W, ctx.H
    fx, fy = spec.get("focus") or (CW / 2, CH / 2)
    bare = W / H < 1.2  # Shorts: a tall window onto the part that matters
    if view is None:
        if bare:
            vh = float(CH)
            vw = vh * W / H
            view = (max(0.0, min(CW - vw, fx - vw / 2)), 0.0, vw, vh)
        else:
            view = (0.0, 0.0, float(CW), float(CH))
            if cam := spec.get("camera"):
                p = g.ease_in_out(t / max(1.0, dur * 0.55))
                view = tuple(a + (b - a) * p for a, b in zip(view, cam))
            else:  # a slow push-in keeps a settled drawing alive
                z = 1 - 0.045 * g.clamp(t / dur)
                view = (fx - fx * z, fy - fy * z, CW * z, CH * z)
    x, y, w, h = view
    frame = _canvas(spec, els, t, dur, th).resize((W, H), Image.BILINEAR, box=(x * SS, y * SS, min(CW, x + w) * SS, min(CH, y + h) * SS))
    px = W / w
    d = ImageDraw.Draw(frame, "RGBA")  # on an RGB picture this blends; on an RGBA one it would punch holes
    if not bare:  # keeps the section name at the top readable on a bright sky
        for i in range(int(150 * s)):
            d.line([0, i, W, i], fill=(6, 9, 20, int(120 * (1 - i / (150 * s)))))
    if labels:
        scale = s * (1.12 if bare else 1.0)
        reserved = [(x, y, x + 760 / px * s, y + 112 / px * s)] if not bare else []
        if bare and spec.get("title"):
            reserved.append((x, y, x + w, y + 250 * s / px))
        # laid out for the final view, so labels don't jump while the camera moves
        end = tuple(spec["camera"]) if spec.get("camera") and not bare else (x, y, w, h) if bare else (0.0, 0.0, float(CW), float(CH))
        for p in layout_labels(els, end, W / end[2], scale, reserved if bare else [(end[0], end[1], end[0] + 640 * end[2] / CW, end[1] + 94 * end[3] / CH)]):
            e, a = p["e"], _visible(p["e"], t, dur)
            if a <= 0.01:
                continue
            # position relative to the final view, drawn in frame pixels
            q = W / end[2]
            bx0, by0, bx1, by1 = (p["box"][0] - end[0]) * q, (p["box"][1] - end[1]) * q, (p["box"][2] - end[0]) * q, (p["box"][3] - end[1]) * q
            col = _rgb(e["color"], th)
            if tgt := e.get("point_to"):
                tx, ty = (tgt[0] - x) * px, (tgt[1] - y) * px
                sx, sy = max(bx0, min(bx1, tx)), max(by0, min(by1, ty))
                ex, ey = sx + (tx - sx) * a, sy + (ty - sy) * a
                d.line([sx, sy, ex, ey], fill=g.with_alpha(col, a * 0.95), width=max(2, int(4 * s)))
                r = 8 * s
                d.ellipse([ex - r, ey - r, ex + r, ey + r], fill=g.with_alpha(col, a))
            d.rounded_rectangle([bx0, by0, bx1, by1], radius=int(12 * s), fill=(8, 12, 26, int(205 * a)))
            for i, line in enumerate(p["lines"]):
                g.draw_text(d, ((bx0 + bx1) / 2, by0 + p["pad"] * 0.5 + i * p["font"].size * 1.18), line, p["font"], col, a, anchor="ma")
        if bare and spec.get("title"):
            f, lines = g.fit_font(spec["title"], "black", int(W * 0.88), 3, int(80 * s), 40)
            for i in range(int(300 * s)):
                d.line([0, i, W, i], fill=(6, 9, 20, int(225 * (1 - i / (300 * s)) ** 0.6)))
            for i, line in enumerate(lines):
                g.draw_text(d, (W // 2, int(26 * s) + i * int(f.size * 1.1)), line, f, th.text, 1.0, anchor="ma")
    im = frame.convert("RGBA")
    alpha = (1.0 if spec.get("join_next") else oa) * (1.0 if spec.get("join_prev") else g.appear(t, -0.12, 0.4))
    if ctx.extra.get("soft_edge") or (bare and ctx.vertical):  # melts into the background above the captions
        ramp = np.ones(H, np.float32)
        n = max(2, int(H * 0.07))
        ramp[-n:] = np.linspace(1, 0, n)
        ramp[:n // 2] = np.linspace(0, 1, n // 2)
        im.putalpha(Image.fromarray((np.repeat(ramp[:, None], W, 1) * 255 * alpha).astype(np.uint8)))
    elif alpha < 1:
        im.putalpha(int(255 * g.clamp(alpha)))
    img.alpha_composite(im)
