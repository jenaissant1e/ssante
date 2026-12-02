#!/usr/bin/env python3
"""Render the SSANTE INF mark on transparency at every size the desktop build uses.

The source mark is #FF6A00 on pure white. The blue channel is 0 in the mark and
255 on the background, so it carries coverage directly: alpha = 1 - B/255. The
mark colour is flat, so every pixel is written as #FF6A00 with that coverage.
No fringe is left on the edges and the white field becomes fully transparent.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

MARK = (255, 106, 0)
SIZES = (1024, 512, 256, 128, 64, 32)


def transparent(source: Path) -> Image.Image:
    image = Image.open(source).convert("RGBA")
    width, height = image.size
    out = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    src = image.load()
    dst = out.load()
    for y in range(height):
        for x in range(width):
            blue = src[x, y][2]
            alpha = (255 - blue) / 255.0
            if alpha <= 0.004:
                continue
            r, g, b = MARK
            dst[x, y] = (r, g, b, max(0, min(255, round(alpha * 255))))
    return out


def main() -> int:
    root = Path(__file__).resolve().parent
    source = root / "ssanteinf-logo-1024.png"
    if not source.exists():
        raise SystemExit(f"missing {source}")
    master = transparent(source)
    master.save(root / "ssanteinf-logo-transparent-1024.png")
    for size in SIZES:
        resized = master.resize((size, size), Image.LANCZOS)
        resized.save(root / f"ssanteinf-logo-transparent-{size}.png")
    master.resize((256, 256), Image.LANCZOS).save(
        root / "ssanteinf-transparent.ico",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print("wrote transparent mark and ico in %s" % root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
