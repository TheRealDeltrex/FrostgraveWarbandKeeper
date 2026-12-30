"""Builds docs/hero.webp, the warband line-up on the landing page.

Joins default portraits into one panorama. Their backgrounds are all the same
snowbound city, so feathering the seams is enough to make them read as one scene.
The top and the outer ends fade to transparent; the page colour shows through.

Usage (from the repo root): python scripts/build_landing_hero.py
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageChops

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "hero.webp"
FIGURES = ["archer", "barbarian", "apprentice_female", "wizard", "knight", "thief", "war_hound"]

TILE = 384      # portraits are 256px; enlarged so high-density screens stay clean
OVERLAP = 84
TOP_FADE = 110
END_FADE = 150


def ramp(width: int, height: int, fade: int) -> Image.Image:
    """Opaque mask whose left `fade` pixels rise from 0 to 255."""
    row = Image.new("L", (width, 1), 255)
    for x in range(fade):
        t = x / fade
        row.putpixel((x, 0), round(255 * t * t * (3 - 2 * t)))
    return row.resize((width, height))


def main() -> None:
    step = TILE - OVERLAP
    width = step * len(FIGURES) + OVERLAP
    scene = Image.new("RGB", (width, TILE))
    for i, name in enumerate(FIGURES):
        tile = Image.open(ROOT / "static" / "portraits" / f"{name}.png").convert("RGB")
        tile = tile.resize((TILE, TILE), Image.Resampling.LANCZOS)
        scene.paste(tile, (i * step, 0), ramp(TILE, TILE, OVERLAP) if i else None)

    left = ramp(width, TILE, END_FADE)
    right = left.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    top = ramp(TILE, width, TOP_FADE).transpose(Image.Transpose.ROTATE_270)
    scene.putalpha(ImageChops.multiply(ImageChops.multiply(left, right), top))
    scene.save(OUT, "WEBP", quality=80, method=6)
    print(f"wrote {OUT} {scene.size} ({OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
