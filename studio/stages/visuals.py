"""Brand-styled scene frames, drawn with Pillow at twice the output size."""
from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

from ..config import Channel
from ..story import Scene, Story

SCALE = 2


@lru_cache(maxsize=64)
def font(path: str, size: int, weight: int | None = None) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(path, size)
    if weight is not None:
        try:
            values = []
            for axis in f.get_variation_axes():
                name = axis["name"] if isinstance(axis["name"], str) else axis["name"].decode()
                values.append(weight if name.lower() in ("weight", "wght") else axis["default"])
            f.set_variation_by_axes(values)
        except (OSError, AttributeError):
            pass  # not a variable font
    f.studio = (path, weight)  # so a layout can ask for the same face in another size
    return f


def mix(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def wrap(draw, text: str, f, max_width: int) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=f) <= max_width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def draw_block(draw, lines, f, fill, cx, top, leading=1.18, align="center"):
    asc, desc = f.getmetrics()
    lh = int((asc + desc) * leading)
    for i, line in enumerate(lines):
        w = draw.textlength(line, font=f)
        x = cx - w / 2 if align == "center" else cx
        draw.text((x, top + i * lh), line, font=f, fill=fill)
    return top + len(lines) * lh


def block_height(lines, f, leading=1.18):
    asc, desc = f.getmetrics()
    return int((asc + desc) * leading) * len(lines)


def fit_font(draw, text, path, start, min_size, max_width, max_lines, weight=None):
    """Largest size from start down to min_size at which text fits in max_lines lines,
    with no line (even a single long word) wider than max_width."""
    size = start
    while size > min_size:
        f = font(path, size, weight)
        lines = wrap(draw, text, f, max_width)
        if len(lines) <= max_lines and all(draw.textlength(l, font=f) <= max_width for l in lines):
            return f, lines
        size = int(size * 0.95)
    f = font(path, min_size, weight)
    return f, wrap(draw, text, f, max_width)


@lru_cache(maxsize=4)
def grain(width: int, height: int) -> Image.Image:
    """Fine film grain. Seeded, so an unchanged scene draws identically and its clip can be reused."""
    try:
        import numpy as np
        arr = np.random.default_rng(7).normal(128, 30, (height // 2, width // 2)).clip(0, 255).astype("uint8")
        small = Image.fromarray(arr, "L")
    except ImportError:
        small = Image.effect_noise((width // 2, height // 2), 30)
    return small.resize((width, height)).convert("RGB")


class Frame:
    def __init__(self, story: Story, channel: Channel, width: int, height: int):
        self.story, self.ch = story, channel
        self.W, self.H = width * SCALE, height * SCALE
        self.vertical = self.H > self.W
        # Shorts players cover the bottom fifth with buttons and the caption box.
        self.safe_bottom = int(self.H * 0.2) if self.vertical else 0
        self.bg, self.fg = channel.color("bg"), channel.color("text")
        self.accent, self.muted = channel.color("accent"), channel.color("muted")
        self.title_font = str(channel.font_path("title"))
        self.body_font = str(channel.font_path("body"))
        self.strong_font = str(channel.font_path("body_strong"))

    def px(self, v: float) -> int:
        """Sizes are designed for 1080 pixels on the short side of the frame."""
        return int(v * min(self.W, self.H) / 1080)

    def mw(self, frac: float) -> int:
        """Text width as a share of the frame; a narrow vertical frame uses more of it."""
        return int(self.W * (max(frac, 0.86) if self.vertical else frac))

    def lines(self, n: int) -> int:
        return n * 2 if self.vertical else n

    # --- backgrounds ---------------------------------------------------
    def background(self, progress: float) -> Image.Image:
        W, H = self.W, self.H
        img = Image.new("RGB", (W, H), self.bg)
        lift = mix(self.bg, self.fg, 0.06)
        glow = Image.new("L", (W, H), 0)
        ImageDraw.Draw(glow).ellipse([W * 0.15, -H * 0.4, W * 0.85, H * 0.9], fill=255)
        glow = glow.filter(ImageFilter.GaussianBlur(self.px(260)))
        img = Image.composite(Image.new("RGB", (W, H), lift), img, glow)
        motif = self.ch.motif
        d = ImageDraw.Draw(img)
        if motif == "ledger":
            step = self.px(60)
            line = mix(self.bg, self.fg, 0.05)
            for y in range(step, H, step):
                d.line([(0, y), (W, y)], fill=line, width=SCALE)
        elif motif == "beam":
            mask = Image.new("L", (W, H), 0)
            md = ImageDraw.Draw(mask)
            x0, x1, bw = W * 0.30, W * 0.62, W * 0.07
            md.polygon([(x0 - bw * 0.4, 0), (x0 + bw * 0.4, 0), (x1 + bw, H), (x1 - bw, H)], fill=70)
            mask = mask.filter(ImageFilter.GaussianBlur(self.px(50)))
            img = Image.composite(Image.new("RGB", (W, H), (200, 204, 210)), img, mask)
        # vignette
        vig = Image.new("L", (W, H), 0)
        ImageDraw.Draw(vig).ellipse([-W * 0.25, -H * 0.35, W * 1.25, H * 1.35], fill=255)
        vig = vig.filter(ImageFilter.GaussianBlur(self.px(200)))
        img = Image.composite(img, Image.new("RGB", (W, H), mix(self.bg, (0, 0, 0), 0.5)), vig)
        if motif == "timeline":
            self.timeline(img, progress)
        return img

    def timeline(self, img, progress):
        """A thin line along the bottom that fills with the accent as the story moves on."""
        d = ImageDraw.Draw(img)
        y = self.H - self.px(120) - self.safe_bottom
        x0, x1 = self.px(160 if not self.vertical else 90), self.W - self.px(160 if not self.vertical else 90)
        d.line([(x0, y), (x1, y)], fill=mix(self.bg, self.muted, 0.8), width=self.px(2))
        xp = x0 + (x1 - x0) * max(0.02, min(1, progress))
        d.line([(x0, y), (xp, y)], fill=self.accent, width=self.px(3))
        r = self.px(7)
        glow = Image.new("RGB", img.size, (0, 0, 0))
        ImageDraw.Draw(glow).ellipse([xp - r * 5, y - r * 5, xp + r * 5, y + r * 5], fill=mix((0, 0, 0), self.accent, 0.5))
        img.paste(ImageChops.add(img, glow.filter(ImageFilter.GaussianBlur(self.px(18)))))
        ImageDraw.Draw(img).ellipse([xp - r, y - r, xp + r, y + r], fill=self.accent)

    # --- furniture -----------------------------------------------------
    def corner_label(self, d):
        f = font(self.strong_font, self.px(22), 600)
        txt = self.ch.name.upper()
        x, y = self.px(80), self.px(64)
        for ch in txt:
            d.text((x, y), ch, font=f, fill=mix(self.bg, self.fg, 0.55))
            x += d.textlength(ch, font=f) + self.px(4)

    def source_names(self, scene: Scene) -> list[str]:
        names = []
        for sid in scene.sources:
            src = self.story.source(sid)
            if src:
                host = urlparse(src.url).netloc.removeprefix("www.") if src.url else src.title
                if host not in names:
                    names.append(host)
        return names[:3]   # more don't fit on the line; the description lists them all

    def source_chip(self, d, scene: Scene):
        names = self.source_names(scene)
        if not names:
            return
        f = font(self.body_font, self.px(22), 400)
        y = self.px(108) if self.vertical else self.H - self.px(78)
        d.text((self.px(80), y), "Source: " + ", ".join(names), font=f, fill=mix(self.bg, self.fg, 0.45))

    # --- scenes --------------------------------------------------------
    def render(self, scene: Scene, index: int, total: int) -> Image.Image:
        progress = (index + 1) / total
        if scene.kind == "image":
            img = self.image_bg(scene)
        else:
            img = self.background(progress)
        d = ImageDraw.Draw(img)
        getattr(self, f"scene_{scene.kind}")(d, scene, img)
        if scene.kind not in ("end",):
            self.corner_label(d)
        self.source_chip(d, scene)
        return Image.blend(img, grain(self.W, self.H), 0.025)

    def place(self, total: float) -> float:
        """Top edge for a centred block of this height. On a vertical frame the block
        stays above the caption band, which sits over the lower third of a Short."""
        if not self.vertical:
            return (self.H - total) / 2 - self.px(55)
        top = (self.H - total) / 2 - self.H * 0.07
        floor = self.H * 0.6  # captions start about here
        if top + total > floor:
            top = max(self.H * 0.1, floor - total)
        return top

    def centered(self, d, parts):
        """parts: list of (lines, font, fill, gap_after). Draws them as one centred block."""
        total = sum(block_height(l, f) + gap for l, f, _, gap in parts)
        top = self.place(total)
        for lines, f, fill, gap in parts:
            top = draw_block(d, lines, f, fill, self.W / 2, top) + gap

    def scene_title(self, d, s, img):
        maxw = self.mw(0.78)
        tf, tl = fit_font(d, s.title or self.story.title, self.title_font, self.px(230), self.px(90), maxw, self.lines(2), 600)
        parts = [(tl, tf, self.fg, self.px(30))]
        if s.subtitle:
            sf, sl = fit_font(d, s.subtitle, self.body_font, self.px(46), self.px(30), maxw, 2, 400)
            parts.append((sl, sf, self.accent, 0))
        self.centered(d, parts)

    def scene_chapter(self, d, s, img):
        maxw = self.mw(0.75)
        lf = font(self.strong_font, self.px(30), 600)
        tf, tl = fit_font(d, s.title, self.title_font, self.px(150), self.px(70), maxw, 2, 500)
        self.centered(d, [([s.label.upper() or "CHAPTER"], lf, self.accent, self.px(26)), (tl, tf, self.fg, 0)])

    def scene_date(self, d, s, img):
        vf, _ = fit_font(d, s.value, self.title_font, self.px(300), self.px(120), self.mw(0.8), 1, 600)
        lf, ll = fit_font(d, s.label, self.body_font, self.px(52), self.px(32), self.mw(0.7), self.lines(2), 400)
        self.centered(d, [([s.value], vf, self.accent, self.px(10)), (ll, lf, self.fg, 0)])

    def scene_stat(self, d, s, img):
        vf, vl = fit_font(d, s.value, self.title_font, self.px(280), self.px(120), self.mw(0.8), 1, 600)
        lf, ll = fit_font(d, s.label, self.body_font, self.px(52), self.px(32), self.mw(0.7), self.lines(2), 400)
        self.centered(d, [(vl, vf, self.fg, self.px(16)), (ll, lf, self.accent, 0)])

    def scene_text(self, d, s, img):
        tf, tl = fit_font(d, s.text, self.title_font, self.px(110), self.px(56), self.mw(0.72), self.lines(4), 400)
        self.centered(d, [(tl, tf, self.fg, 0)])

    def scene_quote(self, d, s, img):
        qf, ql = fit_font(d, f"“{s.text}”", self.title_font, self.px(92), self.px(48), self.mw(0.72), self.lines(4), 400)
        af, al = fit_font(d, f"— {s.attribution}", self.body_font, self.px(40), self.px(28), self.mw(0.72), 2, 400)
        self.centered(d, [(ql, qf, self.fg, self.px(40)), (al, af, self.accent, 0)])

    def scene_end(self, d, s, img):
        nf, nl = fit_font(d, self.ch.name, self.title_font, self.px(170), self.px(80), self.mw(0.8), self.lines(2), 600)
        tf, tl = fit_font(d, self.ch.tagline, self.body_font, self.px(44), self.px(30), self.mw(0.8), 2, 400)
        parts = [(nl, nf, self.fg, self.px(30)), (tl, tf, self.accent, self.px(36))]
        if self.ch.handle:
            hf = font(self.strong_font, self.px(34), 600)
            parts.append(([self.ch.handle], hf, mix(self.bg, self.fg, 0.6), 0))
        self.centered(d, parts)

    def heading(self, d, s) -> tuple[list, object, int]:
        if not s.title:
            return [], None, 0
        hf = font(self.strong_font, self.px(30), 600)
        return [s.title.upper()], hf, block_height([s.title], hf) + self.px(44)

    def scene_list(self, d, s, img):
        """Two to five short points, each with an accent bar."""
        n = len(s.items)
        maxw = self.mw(0.62)
        size = self.px(64 if n <= 3 else 54)
        f = font(self.title_font, size, 400)
        rows = [fit_font(d, s.item(i)["label"], self.title_font, size, self.px(38), maxw, 3, 400) for i in range(n)]
        gap = self.px(38)
        hl, hf, hh = self.heading(d, s)
        total = hh + sum(block_height(l, rf) for rf, l in rows) + gap * (n - 1)
        top = self.place(total)
        widest = max(max(d.textlength(line, font=rf) for line in l) for rf, l in rows)
        x = (self.W - widest) / 2 + self.px(26)
        if hl:
            draw_block(d, hl, hf, self.accent, self.W / 2, top)
            top += hh
        for rf, l in rows:
            asc, _ = rf.getmetrics()
            d.rectangle([x - self.px(40), top + asc * 0.28, x - self.px(30), top + asc * 0.95], fill=self.accent)
            top = draw_block(d, l, rf, self.fg, x, top, align="left") + gap

    def scene_compare(self, d, s, img):
        """Two figures side by side (stacked on a vertical frame), such as before and after."""
        a, b = s.item(0), s.item(1)
        hl, hf, hh = self.heading(d, s)
        colw = self.mw(0.8) if self.vertical else int(self.W * 0.36)
        def block(it, colour):
            vf, vl = fit_font(d, it["value"], self.title_font, self.px(190), self.px(80), colw, 1, 600)
            lf, ll = fit_font(d, it["label"], self.body_font, self.px(44), self.px(30), colw, 2, 400)
            return [(vl, vf, colour, self.px(12)), (ll, lf, self.fg, 0)]
        left, right = block(a, mix(self.bg, self.fg, 0.75)), block(b, self.accent)
        if self.vertical:
            arrow = (["↓"], font(self.body_font, self.px(70), 400), self.muted, self.px(30))
            parts = ([(hl, hf, self.accent, self.px(44))] if hl else []) + left[:-1] + [(left[-1][0], left[-1][1], left[-1][2], self.px(40)), arrow] + right
            self.centered(d, parts)
            return
        h = max(sum(block_height(l, f) + g for l, f, _, g in col) for col in (left, right))
        top = (self.H - h - hh) / 2 - self.px(55)
        if hl:
            draw_block(d, hl, hf, self.accent, self.W / 2, top)
            top += hh
        for cx, col in ((self.W * 0.29, left), (self.W * 0.71, right)):
            y = top + (h - sum(block_height(l, f) + g for l, f, _, g in col)) / 2
            for lines_, f, fill, g in col:
                y = draw_block(d, lines_, f, fill, cx, y) + g
        af = font(self.body_font, self.px(80), 400)
        aw = d.textlength("→", font=af)
        d.text((self.W / 2 - aw / 2, top + h / 2 - self.px(60)), "→", font=af, fill=self.muted)

    def scene_milestones(self, d, s, img):
        """Two to five dated steps along a line (a column on a vertical frame)."""
        n = len(s.items)
        hl, hf, hh = self.heading(d, s)
        vf = font(self.title_font, self.px(84 if n <= 3 else 68), 600)
        if self.vertical:
            parts = [(hl, hf, self.accent, self.px(44))] if hl else []
            for i in range(n):
                it = s.item(i)
                lf, ll = fit_font(d, it["label"], self.body_font, self.px(40), self.px(28), self.mw(0.8), 2, 400)
                parts += [([it["value"]], vf, self.accent, self.px(6)), (ll, lf, self.fg, self.px(44) if i < n - 1 else 0)]
            self.centered(d, parts)
            return
        x0, x1 = self.W * 0.14, self.W * 0.86
        step = (x1 - x0) / max(1, n - 1)
        colw = int(min(step * 0.9, self.W * 0.3))
        y = self.H / 2 - self.px(40) + hh / 2
        if hl:
            draw_block(d, hl, hf, self.accent, self.W / 2, y - self.px(230) - hh)
        d.line([(x0, y), (x1, y)], fill=mix(self.bg, self.muted, 0.8), width=self.px(3))
        r = self.px(12)
        for i in range(n):
            it = s.item(i)
            cx = x0 + step * i if n > 1 else self.W / 2
            last = i == n - 1
            d.ellipse([cx - r, y - r, cx + r, y + r], fill=self.accent if last else self.fg)
            vh = block_height([it["value"]], vf)
            draw_block(d, [it["value"]], vf, self.accent if last else self.fg, cx, y - self.px(40) - vh)
            lf, ll = fit_font(d, it["label"], self.body_font, self.px(38), self.px(26), colw, 3, 400)
            draw_block(d, ll, lf, mix(self.bg, self.fg, 0.85), cx, y + self.px(40))

    def image_bg(self, s: Scene) -> Image.Image:
        src = Image.open(self.story.folder / s.image).convert("RGB")
        img = ImageOps.fit(src, (self.W, self.H), Image.LANCZOS)
        shade = Image.new("L", (self.W, self.H))
        sd = ImageDraw.Draw(shade)
        for y in range(self.H):
            sd.line([(0, y), (self.W, y)], fill=int(40 + 170 * max(0, (y / self.H - 0.45) / 0.55)))
        return Image.composite(Image.new("RGB", img.size, self.bg), img, shade)

    def scene_image(self, d, s, img):
        if s.text:
            tf, tl = fit_font(d, s.text, self.title_font, self.px(80), self.px(44), self.mw(0.75), self.lines(2), 500)
            top = self.H - self.px(170) - self.safe_bottom - block_height(tl, tf)
            draw_block(d, tl, tf, self.fg, self.W / 2, top)


    def thumbnail_words(self) -> tuple[str, str]:
        """The big words and the line under them, from the story's first scene."""
        first = self.story.scenes[0] if self.story.scenes else Scene(kind="title")
        return first.value or first.title or self.story.title, first.subtitle or first.label or self.story.title

    def thumbnail_image(self) -> Image.Image:
        img = self.background(0.5)
        d = ImageDraw.Draw(img)
        big, small = self.thumbnail_words()
        bf, bl = fit_font(d, big, self.title_font, self.px(330), self.px(120), int(self.W * 0.86), 2, 700)
        sf, sl = fit_font(d, small, self.strong_font, self.px(70), self.px(40), int(self.W * 0.8), 2, 600)
        self.centered(d, [(bl, bf, self.accent, self.px(20)), (sl, sf, self.fg, 0)])
        self.corner_label(d)
        return img


def render_scenes(story: Story, channel: Channel, out_dir: Path, width=1920, height=1080,
                  only: list[int] | None = None) -> list[Path]:
    """Draws each scene (or only the listed scene indexes, in order) and returns the PNG paths."""
    from .looks import frame_for

    out_dir.mkdir(parents=True, exist_ok=True)
    frame = frame_for(channel)(story, channel, width, height)
    ids = list(range(len(story.scenes))) if only is None else list(only)
    paths = []
    for pos, i in enumerate(ids):
        path = out_dir / f"scene-{i + 1:02d}.png"
        frame.render(story.scenes[i], pos, len(ids)).save(path, optimize=False, compress_level=1)
        paths.append(path)
    return paths


# YouTube refuses custom thumbnails over 2 MB.
THUMBNAIL_MAX_BYTES = 2 * 1024 * 1024


def render_thumbnail(story: Story, channel: Channel, path: Path) -> Path:
    """1280x720 JPEG thumbnail. Uses the story's own image (thumbnail: in story.yaml) when
    it has one; otherwise draws the first scene's big text in the channel's thumbnail style."""
    own = story.thumbnail_file
    if own is not None:
        return _use_own_thumbnail(own, path)
    from .looks import thumbnail_frame_for

    img = thumbnail_frame_for(channel)(story, channel, 1280, 720).thumbnail_image()
    img.resize((1280, 720), Image.LANCZOS).save(path, quality=92)
    return path


def _use_own_thumbnail(src: Path, path: Path) -> Path:
    """Fit the story's own image to 1280x720 and save it as a JPEG under YouTube's 2 MB limit."""
    with Image.open(src) as im:
        img = ImageOps.fit(im.convert("RGB"), (1280, 720), Image.LANCZOS)
    for quality in (95, 90, 85, 80, 75, 70):
        img.save(path, quality=quality, optimize=True)
        if path.stat().st_size <= THUMBNAIL_MAX_BYTES:
            break
    return path
