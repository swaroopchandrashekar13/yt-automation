"""Layouts that make each channel look like its own programme, not one template in three colours.

centred  (visuals.Frame)  text in the middle of a dark frame, a timeline filling along the bottom
stark    (StarkFrame)     capitals set hard left over a moving beam of light, rows instead of columns
ledger   (LedgerFrame)    a ruled account-book page: entries on the left, figures on the right, sums underlined

A channel picks one with look.layout in its profile, and its thumbnail with thumbnail.style.
"""
from __future__ import annotations

from dataclasses import replace

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from ..story import Scene
from .visuals import Frame, block_height, draw_block, fit_font, font, mix

CAPITALS = {"title", "chapter", "text", "stat", "date", "list", "compare", "milestones"}


def shrink(parts, room: float, leading=lambda f: 1.18):
    """The same stack of text in smaller sizes, until it fits the room it has."""
    height = lambda ps: sum(block_height(l, f, leading(f)) + gap for l, f, _, gap in ps)  # noqa: E731
    while height(parts) > room and all(f.size > 12 for _, f, _, _ in parts):
        parts = [(l, font(f.studio[0], int(f.size * 0.94), f.studio[1]), fill, gap * 0.94) for l, f, fill, gap in parts]
    return parts, height(parts)


def first_fit(build, room: float):
    """build(scale) -> (rows, height). The largest scale whose rows fit the room."""
    for scale in (1, 0.9, 0.8, 0.7, 0.6, 0.5):
        rows, height = build(scale)
        if height <= room:
            break
    return rows, height


class StarkFrame(Frame):
    """Hard Light. Everything hangs from one bar on the left; the light moves as the story does."""

    def __init__(self, *a):
        super().__init__(*a)
        self.x0 = self.px(90 if self.vertical else 170)
        self.maxw = int(self.W * (0.84 if self.vertical else 0.66))
        self.floor = int(self.H * (0.58 if self.vertical else 0.70))  # text ends above the captions

    def background(self, progress: float) -> Image.Image:
        W, H = self.W, self.H
        img = Image.new("RGB", (W, H), self.bg)
        mask = Image.new("L", (W, H), 0)
        top = W * (0.95 - 0.45 * progress)      # the beam swings across as the story goes on
        foot = W * (0.45 + 0.45 * progress)
        ImageDraw.Draw(mask).polygon([(top - W * 0.02, 0), (top + W * 0.02, 0), (foot + W * 0.13, H), (foot - W * 0.13, H)], fill=70)
        mask = mask.filter(ImageFilter.GaussianBlur(self.px(38)))
        img = Image.composite(Image.new("RGB", (W, H), (206, 210, 216)), img, mask)
        shade = Image.new("L", (W, H), 0)       # keep the left, where the words are, dark
        sd = ImageDraw.Draw(shade)
        for x in range(0, W, 8):
            sd.rectangle([x, 0, x + 8, H], fill=int(225 * max(0.0, 1 - x / (W * (1.15 if self.vertical else 0.85)))))
        return Image.composite(Image.new("RGB", (W, H), self.bg), img, shade)

    def render(self, scene: Scene, index: int, total: int) -> Image.Image:
        if scene.kind in CAPITALS:
            scene = replace(scene, title=scene.title.upper(), value=scene.value.upper(),
                            text=scene.text.upper() if scene.kind == "text" else scene.text)
        return super().render(scene, index, total)

    def corner_label(self, d):
        f = font(self.title_font, self.px(26), 600)
        d.text((self.x0, self.px(64)), self.ch.name, font=f, fill=mix(self.bg, self.fg, 0.6))

    def source_chip(self, d, scene):
        names = self.source_names(scene)
        if names:
            f = font(self.body_font, self.px(22), 400)
            y = self.px(106) if self.vertical else self.px(70)
            text = "Source: " + ", ".join(names)
            x = self.x0 if self.vertical else self.W - self.px(80) - d.textlength(text, font=f)
            d.text((x, y), text, font=f, fill=mix(self.bg, self.fg, 0.5))

    def leading(self, f) -> float:
        return 1.0 if f.studio[0] == self.title_font else 1.18   # capitals have no descenders to make room for

    def centered(self, d, parts):
        parts, total = shrink(parts, self.floor - self.px(150), self.leading)
        top = start = self.floor - total
        for lines, f, fill, gap in parts:
            top = draw_block(d, lines, f, fill, self.x0, top, leading=self.leading(f), align="left") + gap
        if top - self.px(6) > start + self.px(14):   # a scene without words gets no bar
            d.rectangle([self.x0 - self.px(46), start + self.px(14), self.x0 - self.px(32), top - self.px(6)], fill=self.accent)

    def rows(self, d, s, rows):
        """rows: (value, value size, value colour, label). Stacked, values in one column, labels beside them."""
        hl, hf, hh = self.heading(d, s)
        colw = int(self.maxw * 0.42)
        gap = self.px(26)

        def build(k):
            cells = []
            for value, size, colour, label in rows:
                vf, vl = fit_font(d, value, self.title_font, self.px(size * k), self.px(44 * k), colw, 2, 700) if value else (None, [])
                lw = self.maxw - (colw + self.px(50) if value else 0)
                lf, ll = fit_font(d, label, self.body_font if value else self.title_font, self.px(46 * max(k, 0.8) if value else 70 * k), self.px(30 * max(k, 0.8) if value else 30 * k), lw, 3, 400)
                cells.append((vf, vl, colour, lf, ll, max(block_height(vl, vf) if vl else 0, block_height(ll, lf))))
            return cells, hh + sum(c[5] for c in cells) + gap * (len(cells) - 1)
        cells, total = first_fit(build, self.floor - self.px(140))
        y = start = self.floor - total
        if hl:
            draw_block(d, hl, hf, self.accent, self.x0, y, align="left")
            y += hh
        for i, (vf, vl, colour, lf, ll, h) in enumerate(cells):
            if vl:
                draw_block(d, vl, vf, colour, self.x0, y + (h - block_height(vl, vf)) / 2, align="left")
            draw_block(d, ll, lf, self.fg, self.x0 + (colw + self.px(50) if vl else 0), y + (h - block_height(ll, lf)) / 2, align="left")
            y += h + gap
            if i < len(cells) - 1:
                d.line([(self.x0, y - gap / 2), (self.x0 + self.maxw, y - gap / 2)], fill=mix(self.bg, self.fg, 0.18), width=self.px(2))
        d.rectangle([self.x0 - self.px(46), start, self.x0 - self.px(32), y - gap], fill=self.accent)

    def scene_list(self, d, s, img):
        self.rows(d, s, [("", 0, self.fg, s.item(i)["label"].upper()) for i in range(len(s.items))])

    def scene_compare(self, d, s, img):
        a, b = s.item(0), s.item(1)
        self.rows(d, s, [(a["value"], 120, mix(self.bg, self.fg, 0.6), a["label"]), (b["value"], 190, self.fg, b["label"])])

    def scene_milestones(self, d, s, img):
        n = len(s.items)
        size = 96 if n <= 3 else 72
        self.rows(d, s, [(s.item(i)["value"], size, self.accent if i == n - 1 else self.fg, s.item(i)["label"]) for i in range(n)])

    def image_bg(self, s):
        img = ImageOps.autocontrast(super().image_bg(s).convert("L"), cutoff=1).convert("RGB")
        return Image.blend(img, Image.new("RGB", img.size, self.bg), 0.25)

    def scene_image(self, d, s, img):
        if s.text:
            tf, tl = fit_font(d, s.text.upper(), self.title_font, self.px(90), self.px(48), self.maxw, self.lines(2), 700)
            self.centered(d, [(tl, tf, self.fg, 0)])

    def thumbnail_image(self) -> Image.Image:
        img = self.background(0.2)
        d = ImageDraw.Draw(img)
        big, small = self.thumbnail_words()
        x = self.px(70)
        bf, bl = fit_font(d, big.upper(), self.title_font, self.px(380), self.px(130), int(self.W * 0.88), 3, 700)
        sf, sl = fit_font(d, small.upper(), self.title_font, self.px(84), self.px(48), int(self.W * 0.8), 2, 700)
        bh, sh = block_height(bl, bf, 1.0), block_height(sl, sf, 1.05)
        y = self.H - self.px(80) - sh - bh - self.px(50)
        draw_block(d, bl, bf, self.fg, x, y, leading=1.0, align="left")
        y += bh + self.px(50)
        widest = max(d.textlength(l, font=sf) for l in sl)
        d.rectangle([0, y - self.px(18), x + widest + self.px(40), y + sh + self.px(14)], fill=self.accent)
        draw_block(d, sl, sf, self.fg, x, y, leading=1.05, align="left")
        return img


class LedgerFrame(Frame):
    """Fortune and Folly. The frame is a page of an account book; red ink is reserved for what it cost."""

    def __init__(self, *a):
        super().__init__(*a)
        self.cover = self.bg                                    # the field around the page
        self.gold = self.accent
        self.bg, self.fg, self.accent = self.ch.color("text"), self.ch.color("bg"), self.ch.color("muted")
        self.muted = mix(self.bg, self.fg, 0.45)
        side = self.px(44 if self.vertical else 100)
        self.page = (side, int(self.H * (0.07 if self.vertical else 0.075)), self.W - side, int(self.H * (0.65 if self.vertical else 0.82)))
        self.folio = 1
        self.left = self.page[0] + self.px(70 if self.vertical else 190)   # text starts right of the margin rule
        self.right = self.page[2] - self.px(50 if self.vertical else 110)
        self.head = self.page[1] + self.px(96)

    def background(self, progress: float) -> Image.Image:
        W, H = self.W, self.H
        img = Image.new("RGB", (W, H), self.cover)
        x0, y0, x1, y1 = self.page
        shadow = Image.new("L", (W, H), 0)
        ImageDraw.Draw(shadow).rectangle([x0, y0 + self.px(14), x1, y1 + self.px(22)], fill=150)
        img = Image.composite(Image.new("RGB", (W, H), mix(self.cover, (0, 0, 0), 0.6)), img, shadow.filter(ImageFilter.GaussianBlur(self.px(22))))
        d = ImageDraw.Draw(img)
        d.rectangle([x0, y0, x1, y1], fill=self.bg)
        for y in range(self.head, y1 - self.px(20), self.px(54)):
            d.line([(x0, y), (x1, y)], fill=mix(self.bg, self.fg, 0.11), width=self.px(1) or 1)
        mx = self.left - self.px(34)
        for off in (0, self.px(8)):
            d.line([(mx + off, y0), (mx + off, y1)], fill=mix(self.bg, self.accent, 0.45), width=self.px(2))
        return img

    def render(self, scene, index, total):
        self.folio = index + 1
        return super().render(scene, index, total)

    def corner_label(self, d):
        f = font(self.title_font, self.px(34), 600)
        y = self.page[1] + self.px(26)
        d.text((self.left, y), self.ch.name, font=f, fill=self.fg)
        no = f"Page {self.folio}"
        d.text((self.right - d.textlength(no, font=f), y), no, font=f, fill=mix(self.bg, self.fg, 0.6))

    def source_chip(self, d, scene):
        names = self.source_names(scene)
        if names:
            f = font(self.body_font, self.px(21), 400)
            d.text((self.left, self.page[3] - self.px(44)), "Source: " + ", ".join(names), font=f, fill=mix(self.bg, self.fg, 0.62))

    def place(self, total):
        lo, hi = self.head + self.px(10), self.page[3] - self.px(64)
        return max(lo, lo + (hi - lo - total) / 2)

    def mw(self, frac):
        return self.right - self.left

    def room(self) -> float:
        return self.page[3] - self.px(64) - self.head - self.px(10)

    def centered(self, d, parts):
        parts, total = shrink(parts, self.room())
        top = self.place(total)
        for lines, f, fill, gap in parts:
            top = draw_block(d, lines, f, fill, self.left, top, align="left") + gap

    def underline(self, d, x0, x1, y, colour):
        """The double rule under a final sum."""
        for off in (0, self.px(11)):
            d.line([(x0, y + off), (x1, y + off)], fill=colour, width=self.px(4))

    def entry(self, d, value, label, vsize, colour, k=1):
        """One line of the account: what it was on the left, the figure on the right."""
        wide = self.right - self.left
        stacked = self.vertical
        vf, vl = fit_font(d, value, self.title_font, self.px(vsize), self.px(64 * k), wide if stacked else int(wide * 0.6), 1, 700)
        vw = max(d.textlength(l, font=vf) for l in vl)
        lf, ll = fit_font(d, label, self.body_font, self.px(50 * k), self.px(30 * k), wide if stacked else int(max(wide * 0.3, wide - vw - self.px(70))), 4, 400)
        vh, lh = block_height(vl, vf, 1.0), block_height(ll, lf)
        height = (lh + self.px(14) + vh if stacked else max(vh, lh)) + self.px(34)

        def draw(y):
            if stacked:
                draw_block(d, ll, lf, self.fg, self.left, y, align="left")
                vy = y + lh + self.px(14)
            else:
                draw_block(d, ll, lf, self.fg, self.left, y + (max(vh, lh) - lh) / 2, align="left")
                vy = y + (max(vh, lh) - vh) / 2
            draw_block(d, vl, vf, colour, self.right - vw, vy, leading=1.0, align="left")
            return self.right - vw, vy + vh
        return height, draw

    def scene_stat(self, d, s, img):
        h, draw = self.entry(d, s.value, s.label, 290, self.accent)
        x, y = draw(self.place(h))
        self.underline(d, x, self.right, y + self.px(6), self.fg)

    def scene_date(self, d, s, img):
        h, draw = self.entry(d, s.value, s.label, 240, self.fg)
        draw(self.place(h))

    def table(self, d, s, cells_at, rule_last):
        """cells_at(scale) -> [(height, draw)]. Ruled entries under an optional heading, sized to fit the page."""
        hl, hf, hh = self.heading(d, s)
        gap = self.px(20)

        def build(k):
            cells = cells_at(k)
            return cells, hh + sum(h for h, _ in cells) + gap * (len(cells) - 1)
        cells, total = first_fit(build, self.room())
        y = self.place(total)
        if hl:
            draw_block(d, hl, hf, self.accent, self.left, y, align="left")
            y += hh
        for i, (h, draw) in enumerate(cells):
            x, foot = draw(y)
            y += h + gap
            if i < len(cells) - 1:
                d.line([(self.left, y - gap / 2), (self.right, y - gap / 2)], fill=mix(self.bg, self.fg, 0.35), width=self.px(2))
            elif rule_last:
                self.underline(d, x, self.right, foot + self.px(6), self.fg)

    def heading(self, d, s):
        if not s.title:
            return [], None, 0
        hf = font(self.title_font, self.px(46), 700)
        return [s.title], hf, block_height([s.title], hf) + self.px(30)

    def scene_compare(self, d, s, img):
        a, b = s.item(0), s.item(1)
        self.table(d, s, lambda k: [self.entry(d, a["value"], a["label"], 130 * k, self.fg, k),
                                    self.entry(d, b["value"], b["label"], 170 * k, self.accent, k)], True)

    def scene_milestones(self, d, s, img):
        n = len(s.items)
        size = 96 if n <= 3 else 70
        self.table(d, s, lambda k: [self._dated(d, s.item(i)["value"], s.item(i)["label"], size * k, self.accent if i == n - 1 else self.fg, k)
                                    for i in range(n)], False)

    def _dated(self, d, value, label, size, colour, k):
        """A date column, then the entry, the way a journal is kept."""
        wide = self.right - self.left
        col = int(wide * 0.34)
        vf, vl = fit_font(d, value, self.title_font, self.px(size), self.px(40 * k), col - self.px(20), 2, 700)
        lf, ll = fit_font(d, label, self.body_font, self.px(42 * k), self.px(28 * k), wide - col, 3, 400)
        vh, lh = block_height(vl, vf, 1.0), block_height(ll, lf)
        h = max(vh, lh)

        def draw(y):
            draw_block(d, vl, vf, colour, self.left, y + (h - vh) / 2, leading=1.0, align="left")
            draw_block(d, ll, lf, self.fg, self.left + col, y + (h - lh) / 2, align="left")
            return self.left, y + h
        return h, draw

    def scene_list(self, d, s, img):
        n = len(s.items)

        def line(i, k):
            rf, rl = fit_font(d, s.item(i)["label"], self.title_font, self.px((72 if n <= 3 else 58) * k), self.px(38 * k), self.right - self.left, 3, 500)

            def draw(y):
                return self.left, draw_block(d, rl, rf, self.fg, self.left, y, align="left")
            return block_height(rl, rf), draw
        self.table(d, s, lambda k: [line(i, k) for i in range(n)], False)

    def image_bg(self, s):
        img = self.background(0)
        x0, y0, x1, y1 = self.left, self.head + self.px(10), self.right, self.page[3] - self.px(170 if s.text else 70)
        src = ImageOps.fit(Image.open(self.story.folder / s.image).convert("RGB"), (int(x1 - x0), int(y1 - y0)), Image.LANCZOS)
        img.paste(src, (int(x0), int(y0)))
        ImageDraw.Draw(img).rectangle([x0, y0, x1, y1], outline=self.fg, width=self.px(3))
        return img

    def scene_image(self, d, s, img):
        if s.text:
            tf, tl = fit_font(d, s.text, self.title_font, self.px(58), self.px(34), self.right - self.left, 1, 600)
            draw_block(d, tl, tf, self.fg, self.left, self.page[3] - self.px(150), align="left")

    def thumbnail_image(self) -> Image.Image:
        self.page = (self.px(60), self.px(50), self.W + self.px(40), self.H + self.px(40))  # the page runs off the edge
        self.left, self.right, self.head = self.px(210), self.W - self.px(70), self.px(200)
        img = self.background(0)
        d = ImageDraw.Draw(img)
        big, small = self.thumbnail_words()
        sf, sl = fit_font(d, small, self.title_font, self.px(120), self.px(60), self.right - self.left, 2, 700)
        bf, bl = fit_font(d, big, self.title_font, self.px(460), self.px(140), self.right - self.left, 2, 700)
        y = draw_block(d, sl, sf, self.fg, self.left, self.px(90), leading=1.0, align="left")
        bh = block_height(bl, bf, 0.95)
        y = max(y + self.px(20), self.H - self.px(90) - bh)
        for line in bl:
            w = d.textlength(line, font=bf)
            draw_block(d, [line], bf, self.accent, self.right - w, y, leading=0.95, align="left")
            y += block_height([line], bf, 0.95)
        w = max(d.textlength(l, font=bf) for l in bl)
        self.underline(d, self.right - w, self.right, min(y, self.H - self.px(50)), self.fg)
        return img


LAYOUTS = {"centred": Frame, "stark": StarkFrame, "ledger": LedgerFrame}
THUMBNAILS = {"spotlight": Frame, "headline": StarkFrame, "account": LedgerFrame}


def frame_for(channel) -> type[Frame]:
    return LAYOUTS[(channel.look or {}).get("layout", "centred")]


def thumbnail_frame_for(channel) -> type[Frame]:
    return THUMBNAILS[(channel.thumbnail or {}).get("style", "spotlight")]
