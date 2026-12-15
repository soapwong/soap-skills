#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Create contact sheets for generated visual crops.")
    parser.add_argument("config", type=Path)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    config = json.loads(args.config.resolve().read_text(encoding="utf-8"))
    manifest = json.loads(Path(config["manifest"]).read_text(encoding="utf-8"))
    visuals = [visual for visual in config.get("visuals", []) if visual.get("enabled", False)]
    source_dir = Path(manifest["work_dir"]) / "visuals"
    output_dir = Path(manifest["work_dir"]) / "review" / "generated-visuals"
    output_dir.mkdir(parents=True, exist_ok=True)
    files = [(source_dir / f"visual-{visual['id']}.png", visual["id"]) for visual in visuals]
    missing = [str(path) for path, _ in files if not path.exists()]
    if missing:
        raise SystemExit(f"Build the EPUB first; missing visual crops: {', '.join(missing[:3])}")

    columns = 3
    per_sheet = 12
    cell_width = 620
    cell_height = 460
    for start in range(0, len(files), per_sheet):
        subset = files[start : start + per_sheet]
        rows = math.ceil(len(subset) / columns)
        sheet = Image.new("RGB", (columns * cell_width, rows * cell_height), "white")
        draw = ImageDraw.Draw(sheet)
        for index, (path, label) in enumerate(subset):
            column = index % columns
            row = index // columns
            x = column * cell_width
            y = row * cell_height
            with Image.open(path) as source:
                thumb = ImageOps.contain(source.convert("RGB"), (cell_width - 28, cell_height - 54))
            sheet.paste(thumb, (x + (cell_width - thumb.width) // 2, y + 40))
            draw.text((x + 12, y + 12), label, fill="black")
            draw.rectangle((x, y, x + cell_width - 1, y + cell_height - 1), outline="#aaaaaa")
        number = start // per_sheet + 1
        output = output_dir / f"visuals-{number:02d}.png"
        sheet.save(output, format="PNG", optimize=False, compress_level=1)
        print(f"wrote {output}")
    print(f"visuals: {len(files)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
