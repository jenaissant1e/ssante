#!/usr/bin/env python3
"""Render the IVY INF brand set.

    py -3 render.py            # writes beside this file
    IVY_FONT_DIR=... py -3 render.py

Fonts: Libre Bodoni (SIL OFL), bundled in ./fonts.
"""
from __future__ import annotations

import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ORANGE = (255, 106, 0, 255)
MUTED = (198, 198, 198, 255)
DIM = (140, 140, 140, 255)
HERE = Path(__file__).resolve().parent
FONT_DIR = Path(os.environ.get("IVY_FONT_DIR", HERE / "fonts"))
REG = FONT_DIR / "LibreBodoni.ttf"


def face(size: int, weight: int = 700) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(str(REG), size)
    try:
        font.set_variation_by_axes([weight])
    except Exception:
        pass
    return font


def bounds(draw, text, font):
    return draw.textbbox((0, 0), text, font=font)


def spaced(draw, xy, text, font, fill, gap):
    """Draw glyphs with an explicit optical gap between inks, returns end x."""
    x, y = xy
    for i, ch in enumerate(text):
        l, t, r, b = bounds(draw, ch, font)
        draw.text((x - l, y - t), ch, font=font, fill=fill)
        x += (r - l) + (gap if i < len(text) - 1 else 0)
    return x


def spaced_width(draw, text, font, gap):
    w = [bounds(draw, c, font)[2] - bounds(draw, c, font)[0] for c in text]
    return sum(w) + gap * (len(text) - 1)


def tracked_width(draw, text, font, tracking):
    return sum(draw.textlength(c, font=font) for c in text) + tracking * max(0, len(text) - 1)


def tracked(draw, xy, text, font, fill, tracking):
    x, y = xy
    for ch in text:
        draw.text((x, y), ch, font=font, fill=fill)
        x += draw.textlength(ch, font=font) + tracking


def wordmark(width: int, height: int) -> Image.Image:
    s = 4
    img = Image.new("RGBA", (width * s, height * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    f = face(int(height * 0.60 * s), 700)
    gap = f.size * 0.055
    total = spaced_width(d, "IVY", f, gap)
    # optical centring: lighten the I side by 1.5% for the Y's open right
    x = (width * s - total) / 2 + width * s * 0.005
    l, t, r, b = bounds(d, "IVY", f)
    y = height * s * 0.40 - (b - t) / 2 - t
    spaced(d, (x, y), "IVY", f, ORANGE, gap)

    small = face(int(height * 0.050 * s), 500)
    label, track = "infinite", height * 0.026 * s
    lw = tracked_width(d, label, small, track)
    rule, gapx = height * 0.070 * s, height * 0.038 * s
    span = rule * 2 + gapx * 2 + lw
    rx = (width * s - span) / 2
    ly = y + (b - t) + height * 0.085 * s
    mid = ly + small.size * 0.50
    lwpx = max(1, int(s * 0.9))
    d.line([(rx, mid), (rx + rule, mid)], fill=ORANGE, width=lwpx)
    tracked(d, (rx + rule + gapx, ly), label, small, ORANGE, track)
    d.line([(rx + rule + gapx + lw + gapx, mid), (rx + rule + gapx + lw + gapx + rule, mid)],
           fill=ORANGE, width=lwpx)
    return img.resize((width, height), Image.LANCZOS)


def logo(size: int) -> Image.Image:
    s = 4
    img = Image.new("RGBA", (size * s, size * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    f = face(int(size * 0.46 * s), 700)
    gap = f.size * 0.050
    total = spaced_width(d, "IVY", f, gap)
    cap = bounds(d, "IVY", f)
    target = size * s * 0.84
    if total > target:
        f = face(int(f.size * target / total), 700)
        gap = f.size * 0.050
        total = spaced_width(d, "IVY", f, gap)
        cap = bounds(d, "IVY", f)
    x = (size * s - total) / 2
    y = (size * s - (cap[3] - cap[1])) / 2
    spaced(d, (x, y), "IVY", f, ORANGE, gap)
    return img.resize((size, size), Image.LANCZOS)


def og(path: Path) -> None:
    w, h, s = 1280, 640, 2
    card = Image.new("RGB", (w * s, h * s), (6, 6, 6))
    glow = Image.new("RGBA", (w * s // 4, h * s // 4), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for i in range(16, 0, -1):
        r = int((w * s // 4) * 0.42 * i / 16)
        gd.ellipse([(w * s // 8 - r, h * s // 7 - r), (w * s // 8 + r, h * s // 7 + r)],
                   fill=(255, 106, 0, 6))
    card.paste(glow.resize((w * s, h * s), Image.LANCZOS), (0, 0),
               glow.resize((w * s, h * s), Image.LANCZOS))
    d = ImageDraw.Draw(card)

    f = face(int(200 * s), 700)
    gap = f.size * 0.055
    total = spaced_width(d, "IVY", f, gap)
    b = bounds(d, "IVY", f)
    x = (w * s - total) / 2
    y = h * s * 0.22
    spaced(d, (x, y), "IVY", f, ORANGE, gap)

    small = face(int(22 * s), 600)
    label = "I N F I N I T E"
    lw = d.textlength(label, font=small)
    d.text(((w * s - lw) / 2, y + (b[3] - b[1]) + 44 * s), label, font=small, fill=ORANGE)

    tag = face(int(30 * s), 400)
    line = "privacy-first windows coding agent"
    d.text(((w * s - d.textlength(line, font=tag)) / 2, h * s - 140 * s), line, font=tag, fill=MUTED)
    sub = face(int(23 * s), 400)
    line2 = "zero telemetry   ·   rotating exits   ·   no usage wall"
    d.text(((w * s - d.textlength(line2, font=sub)) / 2, h * s - 92 * s), line2, font=sub, fill=DIM)
    card.resize((w, h), Image.LANCZOS).save(path, "PNG")


def main() -> None:
    out = HERE
    wordmark(1280, 384).save(out / "ivyinf-banner-1280.png", "PNG")
    wordmark(640, 192).save(out / "ivyinf-banner-640.png", "PNG")
    master = logo(1024)
    for size in (1024, 512, 256, 128, 64, 32):
        (master if size == 1024 else master.resize((size, size), Image.LANCZOS)).save(
            out / f"ivyinf-logo-{size}.png", "PNG")
    master.resize((256, 256), Image.LANCZOS).save(
        out / "ivyinf.ico",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    og(out / "ivyinf-og-1280x640.png")
    for f in sorted(out.glob("ivyinf-*")):
        print(f.name, f.stat().st_size)


if __name__ == "__main__":
    main()
