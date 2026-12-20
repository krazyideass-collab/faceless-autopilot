"""Original animated devotional artwork, drawn frame by frame with cairo (no stock, no copying).

Layers: Mata-ni-Pachedi style border, rotating mandala, pulsing halo, deity emblem (Meldi Maa:
trishul with chundadi; Chamunda Maa: Chotila hill shrine with a waving flag), an optional
AI-painted hero image in a temple-arch frame, flickering diyas, falling marigold petals and
rising sparks. Frames are piped straight into ffmpeg.
"""
from __future__ import annotations

import io
import math
import subprocess
from pathlib import Path

import cairocffi as cairo
import numpy as np

W, H, FPS = 1080, 1920, 30

THEMES = {
    "meldi": {"top": (0.36, 0.02, 0.06), "bottom": (0.06, 0.0, 0.03), "gold": (1.0, 0.78, 0.25),
              "accent": (0.93, 0.13, 0.18), "glow": (1.0, 0.55, 0.15)},
    "chamunda": {"top": (0.55, 0.12, 0.02), "bottom": (0.07, 0.02, 0.12), "gold": (1.0, 0.82, 0.32),
                 "accent": (1.0, 0.42, 0.05), "glow": (1.0, 0.45, 0.1)},
}


def _rgba(c, a=1.0):
    return (*c, a)


# ─────────────── static layers (drawn once) ───────────────
def _background(th) -> cairo.ImageSurface:
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    c = cairo.Context(s)
    g = cairo.LinearGradient(0, 0, 0, H)
    g.add_color_stop_rgb(0, *th["top"])
    g.add_color_stop_rgb(1, *th["bottom"])
    c.set_source(g)
    c.paint()
    v = cairo.RadialGradient(W / 2, H * 0.45, 200, W / 2, H * 0.45, H * 0.75)
    v.add_color_stop_rgba(0, 0, 0, 0, 0)
    v.add_color_stop_rgba(1, 0, 0, 0, 0.7)
    c.set_source(v)
    c.paint()
    _border(c, th)
    return s


def _border(c, th):
    gold = th["gold"]
    for inset, wdt, a in ((26, 5, 0.95), (44, 2, 0.7)):
        c.set_source_rgba(*gold, a)
        c.set_line_width(wdt)
        c.rectangle(inset, inset, W - 2 * inset, H - 2 * inset)
        c.stroke()
    # kangura (temple-crest) triangles along the inner edge, Pachedi style
    step = 36
    c.set_source_rgba(*th["accent"], 0.85)
    for x in range(52, W - 52, step):
        for y0, d in ((50, 1), (H - 50, -1)):
            c.move_to(x, y0)
            c.line_to(x + step / 2, y0 + 16 * d)
            c.line_to(x + step, y0)
            c.close_path()
            c.fill()
    for y in range(52, H - 52, step):
        for x0, d in ((50, 1), (W - 50, -1)):
            c.move_to(x0, y)
            c.line_to(x0 + 16 * d, y + step / 2)
            c.line_to(x0, y + step)
            c.close_path()
            c.fill()
    c.set_source_rgba(*gold, 0.9)
    for x in range(70, W - 52, step):
        for y in (74, H - 74):
            c.arc(x, y, 3, 0, 2 * math.pi)
            c.fill()
    for (cx, cy) in ((60, 60), (W - 60, 60), (60, H - 60), (W - 60, H - 60)):
        _flower(c, cx, cy, 26, 8, gold, th["accent"])


def _flower(c, cx, cy, r, n, col, inner):
    c.save()
    c.translate(cx, cy)
    for i in range(n):
        c.save()
        c.rotate(2 * math.pi * i / n)
        c.move_to(0, 0)
        c.curve_to(r * 0.35, r * 0.3, r * 0.35, r * 0.8, 0, r)
        c.curve_to(-r * 0.35, r * 0.8, -r * 0.35, r * 0.3, 0, 0)
        c.set_source_rgba(*col, 0.95)
        c.fill()
        c.restore()
    c.arc(0, 0, r * 0.28, 0, 2 * math.pi)
    c.set_source_rgba(*inner, 1)
    c.fill()
    c.restore()


def _mandala(th, size=1000) -> cairo.ImageSurface:
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    c = cairo.Context(s)
    c.translate(size / 2, size / 2)
    gold = th["gold"]
    rings = [(120, 12, 60), (200, 16, 80), (290, 24, 95), (380, 32, 110), (470, 40, 70)]
    for k, (r, n, plen) in enumerate(rings):
        for i in range(n):
            c.save()
            c.rotate(2 * math.pi * (i + (k % 2) * 0.5) / n)
            c.move_to(0, r - plen * 0.5)
            c.curve_to(plen * 0.28, r - plen * 0.1, plen * 0.2, r + plen * 0.35, 0, r + plen * 0.5)
            c.curve_to(-plen * 0.2, r + plen * 0.35, -plen * 0.28, r - plen * 0.1, 0, r - plen * 0.5)
            c.set_source_rgba(*gold, 0.16 if k % 2 else 0.1)
            c.fill_preserve()
            c.set_source_rgba(*gold, 0.42)
            c.set_line_width(2)
            c.stroke()
            c.restore()
        c.arc(0, 0, r + plen * 0.55, 0, 2 * math.pi)
        c.set_source_rgba(*gold, 0.22)
        c.set_line_width(1.5)
        c.stroke()
    for i in range(72):
        a = 2 * math.pi * i / 72
        c.arc(495 * math.cos(a), 495 * math.sin(a), 3, 0, 2 * math.pi)
        c.set_source_rgba(*gold, 0.5)
        c.fill()
    return s


def _trishul(c, cx, cy, scale, th, t):
    gold = th["gold"]
    c.save()
    c.translate(cx, cy)
    c.scale(scale, scale)
    g = cairo.LinearGradient(-60, -300, 60, 300)
    g.add_color_stop_rgb(0, 1.0, 0.95, 0.7)
    g.add_color_stop_rgb(0.5, *gold)
    g.add_color_stop_rgb(1, 0.7, 0.45, 0.1)
    # shaft
    c.rectangle(-9, -150, 18, 470)
    c.set_source(g)
    c.fill()
    # central spear
    c.move_to(0, -330)
    c.curve_to(30, -260, 26, -190, 14, -150)
    c.line_to(-14, -150)
    c.curve_to(-26, -190, -30, -260, 0, -330)
    c.fill()
    # side prongs
    for d in (1, -1):
        c.move_to(0, -120)
        c.curve_to(110 * d, -120, 130 * d, -200, 105 * d, -275)
        c.curve_to(98 * d, -240, 80 * d, -190, 20 * d, -158)
        c.close_path()
        c.set_source(g)
        c.fill()
    # cross bar + damru-like knot
    c.rectangle(-60, -150, 120, 22)
    c.fill()
    c.arc(0, -100, 26, 0, 2 * math.pi)
    c.fill()
    # chundadi (red cloth with white dots) tied below, waving
    wave = 10 * math.sin(t * 2.2)
    c.move_to(9, -75)
    c.curve_to(90, -60 + wave, 150, -20 - wave, 200, -40 + wave)
    c.curve_to(170, 20 + wave, 110, 30 - wave, 9, -20)
    c.close_path()
    c.set_source_rgb(*th["accent"])
    c.fill_preserve()
    c.set_source_rgba(*gold, 0.9)
    c.set_line_width(3)
    c.stroke()
    c.set_source_rgba(1, 1, 1, 0.85)
    for (x, y) in ((50, -45), (95, -30), (140, -25), (75, -8), (120, -6), (165, -22)):
        c.arc(x, y + wave * (x / 200), 3.5, 0, 2 * math.pi)
        c.fill()
    # kumkum swastik-free tilak mark on shaft
    c.rectangle(-4, 0, 8, 60)
    c.set_source_rgb(*th["accent"])
    c.fill()
    c.restore()


def _hill_shrine(c, cx, base_y, th, t):
    """Chotila-style hill with a shrine on top and a waving red flag."""
    gold = th["gold"]
    c.save()
    c.rectangle(56, 56, W - 112, H - 112)
    c.clip()
    g = cairo.LinearGradient(0, base_y - 520, 0, H)
    g.add_color_stop_rgba(0, 0.18, 0.05, 0.12, 1)
    g.add_color_stop_rgba(1, 0.04, 0.01, 0.05, 1)
    c.move_to(cx - 560, base_y)
    c.curve_to(cx - 380, base_y - 160, cx - 170, base_y - 470, cx - 70, base_y - 500)
    c.line_to(cx + 70, base_y - 500)
    c.curve_to(cx + 170, base_y - 470, cx + 380, base_y - 160, cx + 560, base_y)
    c.line_to(cx + 560, H)
    c.line_to(cx - 560, H)
    c.close_path()
    c.set_source(g)
    c.fill()
    # zig-zag steps of lamps up the hill
    for i in range(18):
        f = i / 17
        x = cx + 150 * math.sin(f * 9) * (1 - f)
        y = base_y - 30 - f * 450
        tw = 0.6 + 0.4 * math.sin(t * 4 + i * 1.7)
        c.arc(x, y, 4 + 2 * (1 - f), 0, 2 * math.pi)
        c.set_source_rgba(1, 0.75, 0.3, tw)
        c.fill()
    # shrine
    top = base_y - 500
    c.rectangle(cx - 60, top - 70, 120, 70)
    c.set_source_rgb(0.95, 0.88, 0.75)
    c.fill()
    c.move_to(cx - 70, top - 70)
    c.curve_to(cx - 50, top - 150, cx - 15, top - 190, cx, top - 210)
    c.curve_to(cx + 15, top - 190, cx + 50, top - 150, cx + 70, top - 70)
    c.close_path()
    c.fill()
    c.arc(cx, top - 215, 10, 0, 2 * math.pi)
    c.set_source_rgb(*gold)
    c.fill()
    c.rectangle(cx - 22, top - 55, 44, 55)
    c.set_source_rgb(*th["accent"])
    c.fill()
    # flag pole + flag
    c.set_source_rgb(0.9, 0.85, 0.8)
    c.set_line_width(4)
    c.move_to(cx, top - 220)
    c.line_to(cx, top - 330)
    c.stroke()
    w1 = 12 * math.sin(t * 3)
    w2 = 12 * math.sin(t * 3 + 1.4)
    c.move_to(cx, top - 330)
    c.curve_to(cx + 50, top - 340 + w1, cx + 90, top - 320 - w2, cx + 140, top - 330 + w2)
    c.line_to(cx + 120, top - 300 + w1)
    c.curve_to(cx + 80, top - 290 - w2, cx + 40, top - 300 + w1, cx, top - 285)
    c.close_path()
    c.set_source_rgb(0.92, 0.1, 0.12)
    c.fill()
    c.restore()


def _diya(c, cx, cy, t, i, th):
    c.save()
    # bowl
    g = cairo.LinearGradient(cx, cy - 20, cx, cy + 34)
    g.add_color_stop_rgb(0, 0.85, 0.45, 0.15)
    g.add_color_stop_rgb(1, 0.45, 0.17, 0.05)
    c.move_to(cx - 62, cy)
    c.curve_to(cx - 50, cy + 40, cx + 50, cy + 40, cx + 62, cy)
    c.curve_to(cx + 30, cy - 8, cx - 30, cy - 8, cx - 62, cy)
    c.set_source(g)
    c.fill()
    c.set_source_rgba(*th["gold"], 0.9)
    c.set_line_width(2.5)
    c.move_to(cx - 50, cy + 14)
    c.curve_to(cx - 20, cy + 22, cx + 20, cy + 22, cx + 50, cy + 14)
    c.stroke()
    # flame with flicker
    fl = 1 + 0.12 * math.sin(t * 13 + i * 2.1) + 0.07 * math.sin(t * 23 + i)
    sway = 4 * math.sin(t * 5 + i)
    glow = cairo.RadialGradient(cx, cy - 40, 5, cx, cy - 40, 120 * fl)
    glow.add_color_stop_rgba(0, 1, 0.75, 0.3, 0.55)
    glow.add_color_stop_rgba(1, 1, 0.5, 0.1, 0)
    c.set_source(glow)
    c.arc(cx, cy - 40, 120 * fl, 0, 2 * math.pi)
    c.fill()
    h = 70 * fl
    c.move_to(cx, cy - 6)
    c.curve_to(cx - 22, cy - 20, cx - 10 + sway, cy - h * 0.7, cx + sway, cy - h)
    c.curve_to(cx + 10 + sway, cy - h * 0.7, cx + 22, cy - 20, cx, cy - 6)
    fg = cairo.LinearGradient(cx, cy - h, cx, cy)
    fg.add_color_stop_rgb(0, 1, 0.95, 0.6)
    fg.add_color_stop_rgb(0.6, 1, 0.65, 0.1)
    fg.add_color_stop_rgb(1, 0.95, 0.3, 0.05)
    c.set_source(fg)
    c.fill()
    c.restore()


class Particles:
    def __init__(self, seed, n_petals=34, n_sparks=60):
        r = np.random.default_rng(seed)
        self.p = r.uniform(size=(n_petals, 6))     # x, y, speed, size, spin, colour
        self.s = r.uniform(size=(n_sparks, 5))     # x, y, speed, size, phase

    def draw(self, c, t):
        for x, y, sp, sz, spin, col in self.p:
            yy = ((y + t * (0.03 + 0.04 * sp)) % 1.1) * H - 60
            xx = x * W + 40 * math.sin(t * 0.8 + y * 9)
            c.save()
            c.translate(xx, yy)
            c.rotate(t * (spin - 0.5) * 2 + y * 6)
            rr = 10 + sz * 14
            c.scale(1, 0.55)
            c.arc(0, 0, rr, 0, 2 * math.pi)
            c.set_source_rgba(1, 0.55 + 0.35 * col, 0.05, 0.85)
            c.fill()
            c.restore()
        for x, y, sp, sz, ph in self.s:
            yy = H - ((y + t * (0.02 + 0.05 * sp)) % 1.0) * H
            xx = x * W + 15 * math.sin(t * 2 + ph * 9)
            a = 0.4 + 0.6 * abs(math.sin(t * 3 + ph * 7))
            c.arc(xx, yy, 1.5 + sz * 2.5, 0, 2 * math.pi)
            c.set_source_rgba(1, 0.85, 0.45, a)
            c.fill()


def _hero_surface(path: Path, w: int, h: int, th) -> cairo.ImageSurface:
    """AI/own image cropped into a temple-arch window with a gold frame."""
    from PIL import Image
    im = Image.open(path).convert("RGBA")
    sw, sh = im.size
    scale = max(w / sw, h / sh) * 1.1          # 10% headroom for the slow zoom
    im = im.resize((int(sw * scale), int(sh * scale)), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    buf.seek(0)
    return cairo.ImageSurface.create_from_png(buf)


def _arch_path(c, x, y, w, h):
    r = w / 2
    c.move_to(x, y + h)
    c.line_to(x, y + r)
    c.arc(x + r, y + r, r, math.pi, 2 * math.pi)
    c.line_to(x + w, y + h)
    c.close_path()


def render(deity: str, seconds: float, out: Path, hero=None, seed: int = 1,
           fps: int = FPS) -> Path:
    """hero: one image path or a list — several images change through the reel (crossfade)."""
    th = THEMES[deity]
    bg = _background(th)
    mand = _mandala(th)
    parts = Particles(seed)
    heroes = [hero] if isinstance(hero, (str, Path)) else list(hero or [])
    hero_list = []
    for h in heroes:
        try:
            if h and Path(h).exists():
                hero_list.append(_hero_surface(h, 780, 1000, th))
        except Exception:  # noqa: BLE001
            pass
    hero_s = hero_list[0] if hero_list else None
    seg = seconds / max(len(hero_list), 1)
    xf = 0.7
    ax, ay, aw, ah = (W - 780) / 2, 380, 780, 1000
    frame = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    c = cairo.Context(frame)
    n = int(seconds * fps)
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{W}x{H}",
           "-r", str(fps), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
           "-pix_fmt", "yuv420p", str(out)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    cy = 880 if hero_s else 860
    for i in range(n):
        t = i / fps
        c.set_source_surface(bg, 0, 0)
        c.paint()
        # halo
        pulse = 1 + 0.06 * math.sin(t * 1.6)
        hg = cairo.RadialGradient(W / 2, cy, 30, W / 2, cy, 560 * pulse)
        hg.add_color_stop_rgba(0, *th["glow"], 0.55)
        hg.add_color_stop_rgba(0.5, *th["glow"], 0.16)
        hg.add_color_stop_rgba(1, *th["glow"], 0)
        c.set_source(hg)
        c.paint()
        # mandala
        c.save()
        c.translate(W / 2, cy)
        c.rotate(t * 0.12)
        s = 1.0 + 0.03 * math.sin(t * 0.9)
        c.scale(s, s)
        c.set_source_surface(mand, -500, -500)
        c.paint_with_alpha(0.9)
        c.restore()
        if hero_s:
            k = min(int(t // seg), len(hero_list) - 1)
            local = t - k * seg
            layers = [(hero_list[k], local, 1.0)]
            if k > 0 and local < xf:                      # crossfade from the previous image
                layers = [(hero_list[k - 1], local + seg, 1.0), (hero_list[k], local, local / xf)]
            c.save()
            _arch_path(c, ax, ay, aw, ah)
            c.clip()
            for idx, (surf, lt, alpha) in enumerate(layers):
                zoom = 1.0 + 0.09 * min(lt / max(seg, 1), 1.15)   # slow Ken Burns per image
                iw, ih = surf.get_width(), surf.get_height()
                c.save()
                c.translate(W / 2, ay + ah / 2)
                c.scale(zoom / 1.1, zoom / 1.1)
                c.set_source_surface(surf, -iw / 2, -ih / 2)
                c.paint_with_alpha(alpha)
                c.restore()
            c.restore()
            c.save()
            _arch_path(c, ax, ay, aw, ah)
            c.set_source_rgba(*th["gold"], 1)
            c.set_line_width(12)
            c.stroke()
            _arch_path(c, ax - 18, ay - 18, aw + 36, ah + 18)
            c.set_source_rgba(*th["accent"], 0.9)
            c.set_line_width(5)
            c.stroke()
            c.restore()
        elif deity == "chamunda":
            _hill_shrine(c, W / 2, 1300, th, t)
            # rising sun disc behind the shrine
        else:
            bob = 8 * math.sin(t * 1.3)
            _trishul(c, W / 2, cy + bob, 1.25, th, t)
        parts.draw(c, t)
        for k, x in enumerate((170, 355, 540, 725, 910)):
            _diya(c, x, 1760, t, k, th)
        frame.flush()
        proc.stdin.write(bytes(frame.get_data()))
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError("art render: ffmpeg failed")
    return out
