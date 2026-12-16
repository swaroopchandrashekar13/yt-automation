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
    size = start
    while size > min_size:
        f = font(path, size, weight)
        lines = wrap(draw, text, f, max_width)
        if len(lines) <= max_lines:
            return f, lines
        size = int(size * 0.92)
    f = font(path, min_size, weight)
    return f, wrap(draw, text, f, max_width)


class Frame:
    def __init__(self, story: Story, channel: Channel, width: int, height: int):
        self.story, self.ch = story, channel
        self.W, self.H = width * SCALE, height * SCALE
        self.bg, self.fg = channel.color("bg"), channel.color("text")
        self.accent, self.muted = channel.color("accent"), channel.color("muted")
        self.title_font = str(channel.font_path("title"))
        self.body_font = str(channel.font_path("body"))
        self.strong_font = str(channel.font_path("body_strong"))

    def px(self, v: float) -> int:
        return int(v * self.H / 1080)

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
        y, x0, x1 = self.H - self.px(120), self.px(160), self.W - self.px(160)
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

    def source_chip(self, d, scene: Scene):
        names = []
        for sid in scene.sources:
            src = self.story.source(sid)
            if src:
                host = urlparse(src.url).netloc.removeprefix("www.") if src.url else src.title
                if host not in names:
                    names.append(host)
        if not names:
            return
        f = font(self.body_font, self.px(22), 400)
        d.text((self.px(80), self.H - self.px(78)), "Source: " + ", ".join(names), font=f,
               fill=mix(self.bg, self.fg, 0.45))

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
        noise = Image.effect_noise((self.W // 2, self.H // 2), 30).resize((self.W, self.H)).convert("RGB")
        return Image.blend(img, noise, 0.025)

    def centered(self, d, parts):
        """parts: list of (lines, font, fill, gap_after). Draws them as one centred block."""
        total = sum(block_height(l, f) + gap for l, f, _, gap in parts)
        top = (self.H - total) / 2 - self.px(55)
        for lines, f, fill, gap in parts:
            top = draw_block(d, lines, f, fill, self.W / 2, top) + gap

    def scene_title(self, d, s, img):
        maxw = int(self.W * 0.78)
        tf, tl = fit_font(d, s.title or self.story.title, self.title_font, self.px(230), self.px(90), maxw, 2, 600)
        parts = [(tl, tf, self.fg, self.px(30))]
        if s.subtitle:
            sf, sl = fit_font(d, s.subtitle, self.body_font, self.px(46), self.px(30), maxw, 2, 400)
            parts.append((sl, sf, self.accent, 0))
        self.centered(d, parts)

    def scene_chapter(self, d, s, img):
        maxw = int(self.W * 0.75)
        lf = font(self.strong_font, self.px(30), 600)
        tf, tl = fit_font(d, s.title, self.title_font, self.px(150), self.px(70), maxw, 2, 500)
        self.centered(d, [([s.label.upper() or "CHAPTER"], lf, self.accent, self.px(26)), (tl, tf, self.fg, 0)])

    def scene_date(self, d, s, img):
        vf = font(self.title_font, self.px(300), 600)
        lf, ll = fit_font(d, s.label, self.body_font, self.px(52), self.px(32), int(self.W * 0.7), 2, 400)
        self.centered(d, [([s.value], vf, self.accent, self.px(10)), (ll, lf, self.fg, 0)])

    def scene_stat(self, d, s, img):
        vf, vl = fit_font(d, s.value, self.title_font, self.px(280), self.px(120), int(self.W * 0.8), 1, 600)
        lf, ll = fit_font(d, s.label, self.body_font, self.px(52), self.px(32), int(self.W * 0.7), 2, 400)
        self.centered(d, [(vl, vf, self.fg, self.px(16)), (ll, lf, self.accent, 0)])

    def scene_text(self, d, s, img):
        tf, tl = fit_font(d, s.text, self.title_font, self.px(110), self.px(56), int(self.W * 0.72), 4, 400)
        self.centered(d, [(tl, tf, self.fg, 0)])

    def scene_quote(self, d, s, img):
        qf, ql = fit_font(d, f"“{s.text}”", self.title_font, self.px(92), self.px(48), int(self.W * 0.72), 4, 400)
        af = font(self.body_font, self.px(40), 400)
        self.centered(d, [(ql, qf, self.fg, self.px(40)), ([f"— {s.attribution}"], af, self.accent, 0)])

    def scene_end(self, d, s, img):
        nf, nl = fit_font(d, self.ch.name, self.title_font, self.px(170), self.px(80), int(self.W * 0.8), 2, 600)
        tf = font(self.body_font, self.px(44), 400)
        self.centered(d, [(nl, nf, self.fg, self.px(30)), ([self.ch.tagline], tf, self.accent, 0)])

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
            tf, tl = fit_font(d, s.text, self.title_font, self.px(80), self.px(44), int(self.W * 0.75), 2, 500)
            top = self.H - self.px(170) - block_height(tl, tf)
            draw_block(d, tl, tf, self.fg, self.W / 2, top)


def render_scenes(story: Story, channel: Channel, out_dir: Path, width=1920, height=1080) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    frame = Frame(story, channel, width, height)
    paths = []
    for i, scene in enumerate(story.scenes):
        path = out_dir / f"scene-{i + 1:02d}.png"
        frame.render(scene, i, len(story.scenes)).save(path, optimize=False, compress_level=1)
        paths.append(path)
    return paths


def render_thumbnail(story: Story, channel: Channel, path: Path) -> Path:
    """1280x720 thumbnail: the first scene's big text over the brand background."""
    frame = Frame(story, channel, 1280, 720)
    img = frame.background(0.5)
    d = ImageDraw.Draw(img)
    first = story.scenes[0] if story.scenes else Scene(kind="title")
    big = first.value or first.title or story.title
    bf, bl = fit_font(d, big, frame.title_font, frame.px(330), frame.px(120), int(frame.W * 0.86), 2, 700)
    sf, sl = fit_font(d, first.subtitle or first.label or story.title, frame.strong_font,
                      frame.px(70), frame.px(40), int(frame.W * 0.8), 2, 600)
    frame.centered(d, [(bl, bf, frame.accent, frame.px(20)), (sl, sf, frame.fg, 0)])
    frame.corner_label(d)
    img.resize((1280, 720), Image.LANCZOS).save(path, quality=92)
    return path
