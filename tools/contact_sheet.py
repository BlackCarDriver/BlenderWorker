#!/usr/bin/env python3
"""Tile the four preview renders into one contact sheet.

    python3 tools/contact_sheet.py /tmp/farmhouse
    python3 tools/contact_sheet.py /tmp/farmhouse --tile 380 --out /tmp/sheet.png

Four separate 1000 px renders cost four image reads to review. One 2×2 sheet at
320–420 px per tile is enough to judge silhouette, contact and framing, which is
what the geometry loop actually needs; keep the full-size renders for the final
check and for the submitted artifacts.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageDraw

ORDER = ("three-quarter", "front", "side", "back")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("directory")
    ap.add_argument("--tile", type=int, default=400, help="edge length per tile in px")
    ap.add_argument("--out", default=None, help="default <directory>/contact-sheet.png")
    ap.add_argument("--background", default="#10141c")
    args = ap.parse_args()

    folder = Path(args.directory)
    tiles = [(name, folder / f"{name}.png") for name in ORDER if (folder / f"{name}.png").exists()]
    if not tiles:
        raise SystemExit(f"no {'/'.join(ORDER)}.png in {folder}")

    size = args.tile
    label_h = max(18, size // 18)
    cols = 2 if len(tiles) > 1 else 1
    rows = (len(tiles) + cols - 1) // cols

    sheet = Image.new("RGB", (cols * size, rows * (size + label_h)), args.background)
    draw = ImageDraw.Draw(sheet)

    for index, (name, path) in enumerate(tiles):
        with Image.open(path) as img:
            img = img.convert("RGB").resize((size, size), Image.LANCZOS)
        x = (index % cols) * size
        y = (index // cols) * (size + label_h)
        sheet.paste(img, (x, y))
        draw.text((x + 8, y + size + 3), name, fill="#8fa4c8")

    out = Path(args.out) if args.out else folder / "contact-sheet.png"
    sheet.save(out)
    print(f"{out}  ({len(tiles)} views @ {size}px)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
