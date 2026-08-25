#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageOps


CAPTION_PATTERN = re.compile(
    r"^\s*([图表])\s*([0-9０-９]{1,3})\s*([^。；]{0,80})"
)
DATE_PATTERN = re.compile(r"(?:19|20)\d{2}\s*年(?:\s*\d{1,2}\s*月)?(?:\s*\d{1,2}\s*日)?")
DATE_LINE_PATTERN = re.compile(
    r"^\s*[（(]?\s*(?:19|20)\d{2}\s*年(?:\s*\d{1,2}\s*月)?"
    r"(?:\s*\d{1,2}\s*[。.]?\s*日)?\s*[）)]?\s*$"
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Find likely chapters and visuals, then create review sheets and a config template."
    )
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--title")
    parser.add_argument("--author", default="")
    parser.add_argument("--publisher", default="")
    parser.add_argument("--publication-date", default="")
    parser.add_argument("--overwrite-config", action="store_true")
    return parser.parse_args()


def load_page(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def nearby_lines(lines: list[dict[str, Any]], index: int) -> list[str]:
    start = max(0, index - 2)
    end = min(len(lines), index + 3)
    return [line["text"] for line in lines[start:end]]


def visual_candidates(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for page in pages:
        payload = load_page(Path(page["text"]))
        lines = payload.get("lines", [])
        for index, line in enumerate(lines):
            match = CAPTION_PATTERN.match(line["text"])
            if not match:
                continue
            kind = "figure" if match.group(1) == "图" else "table"
            candidates.append(
                {
                    "candidate_id": f"visual-{len(candidates) + 1:03d}",
                    "page": page["page"],
                    "kind": kind,
                    "caption": line["text"].strip(),
                    "caption_bbox": [line["x0"], line["y0"], line["x1"], line["y1"]],
                    "line_index": index,
                    "nearby_lines": nearby_lines(lines, index),
                }
            )
    return candidates


def article_candidates(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for page in pages:
        payload = load_page(Path(page["text"]))
        lines = payload.get("lines", [])
        page_candidates: list[dict[str, Any]] = []
        for index, line in enumerate(lines):
            date_match = DATE_PATTERN.search(line["text"])
            if not date_match or not DATE_LINE_PATTERN.fullmatch(line["text"]):
                continue
            value = "".join(line["text"].split())
            if len(value) > 25 or float(line["y0"]) > float(payload["pdf_height"]) * 0.45:
                continue
            midpoint = (float(line["x0"]) + float(line["x1"])) / 2
            if abs(midpoint - float(payload["pdf_width"]) / 2) > float(payload["pdf_width"]) * 0.22:
                continue
            preceding = [item["text"].strip() for item in lines[max(0, index - 3) : index]]
            preceding = [text for text in preceding if text and not re.fullmatch(r"\d{1,4}", text)]
            title = "".join(preceding[-2:]) if preceding else ""
            page_candidates.append(
                {
                    "page": page["page"],
                    "title_guess": title,
                    "date": date_match.group(0),
                    "context": nearby_lines(lines, index),
                }
            )
        if len(page_candidates) <= 2:
            candidates.extend(page_candidates)
    return candidates


def annotate_candidate_page(
    page: dict[str, Any],
    candidates: list[dict[str, Any]],
    output: Path,
) -> None:
    payload = load_page(Path(page["text"]))
    with Image.open(page["image"]) as source:
        image = source.convert("RGB")
    draw = ImageDraw.Draw(image)
    scale_x = image.width / payload["pdf_width"]
    scale_y = image.height / payload["pdf_height"]
    for y in range(0, math.ceil(payload["pdf_height"]) + 1, 50):
        py = round(y * scale_y)
        draw.line((0, py, image.width, py), fill=(80, 140, 220), width=1)
        draw.text((5, py + 2), str(y), fill=(20, 80, 180))
    for candidate in candidates:
        x0, y0, x1, y1 = candidate["caption_bbox"]
        box = tuple(round(value) for value in (x0 * scale_x, y0 * scale_y, x1 * scale_x, y1 * scale_y))
        draw.rectangle(box, outline=(220, 30, 30), width=4)
        draw.text((box[0], max(0, box[1] - 18)), candidate["candidate_id"], fill=(220, 30, 30))
    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output, format="PNG", optimize=True)


def make_contact_sheets(
    images: list[tuple[Path, str]], output_dir: Path, prefix: str, per_sheet: int = 20
) -> None:
    columns = 4
    cell_width = 310
    cell_height = 440
    output_dir.mkdir(parents=True, exist_ok=True)
    for start in range(0, len(images), per_sheet):
        subset = images[start : start + per_sheet]
        rows = math.ceil(len(subset) / columns)
        sheet = Image.new("RGB", (columns * cell_width, rows * cell_height), "white")
        draw = ImageDraw.Draw(sheet)
        for index, (path, label) in enumerate(subset):
            column = index % columns
            row = index // columns
            x = column * cell_width
            y = row * cell_height
            with Image.open(path) as source:
                thumb = ImageOps.contain(source.convert("RGB"), (cell_width - 16, cell_height - 34))
            sheet.paste(thumb, (x + (cell_width - thumb.width) // 2, y + 28))
            draw.text((x + 8, y + 8), label, fill="black")
            draw.rectangle((x, y, x + cell_width - 1, y + cell_height - 1), outline="#aaaaaa")
        number = start // per_sheet + 1
        sheet.save(output_dir / f"{prefix}-{number:02d}.png", format="PNG", optimize=True)


def make_config(
    manifest_path: Path,
    manifest: dict[str, Any],
    inspection_path: Path,
    candidates: list[dict[str, Any]],
    args: argparse.Namespace,
) -> dict[str, Any]:
    source_pdf = Path(manifest["source_pdf"])
    title = args.title or re.sub(r"\s*[（(\[].*$", "", source_pdf.stem).strip()
    output_dir = manifest_path.parent
    visuals = []
    for candidate in candidates:
        payload = load_page(Path(manifest["pages"][candidate["page"] - 1]["text"]))
        width = payload["pdf_width"]
        visuals.append(
            {
                "candidate_id": candidate["candidate_id"],
                "enabled": False,
                "id": candidate["candidate_id"],
                "kind": candidate["kind"],
                "page": candidate["page"],
                "caption": candidate["caption"],
                "region": [None, None],
                "crop": [round(width * 0.12, 2), None, round(width * 0.88, 2), None],
            }
        )
    return {
        "schema_version": 1,
        "manifest": str(manifest_path.resolve()),
        "inspection": str(inspection_path.resolve()),
        "output_epub": str((output_dir / f"{title}_文字版.epub").resolve()),
        "output_txt": str((output_dir / f"{title}_文字版.txt").resolve()),
        "metadata": {
            "title": title,
            "creator": args.author,
            "language": "zh-CN",
            "publisher": args.publisher,
            "date": args.publication_date,
        },
        "page_offset": 0,
        "content_start_page": 1,
        "content_end_page": manifest["page_count"],
        "skip_pages": [],
        "running_headers": [title],
        "header_patterns": [],
        "replacements": {},
        "front_matter": [],
        "articles": [],
        "chunk_size": 20,
        "visuals": visuals,
        "ignored_visual_candidates": [],
        "text_checks": [],
        "forbidden_text": [],
    }


def main() -> int:
    args = parse_args()
    manifest_path = args.manifest.resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    pages = manifest["pages"]
    work_dir = Path(manifest["work_dir"])
    review_dir = work_dir / "review"
    candidate_pages_dir = review_dir / "candidate-pages"

    visuals = visual_candidates(pages)
    articles = article_candidates(pages)
    inspection = {
        "schema_version": 1,
        "manifest": str(manifest_path),
        "page_count": manifest["page_count"],
        "visual_candidates": visuals,
        "article_candidates": articles,
    }
    inspection_path = work_dir / "inspection.json"
    inspection_path.write_text(
        json.dumps(inspection, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    by_page: dict[int, list[dict[str, Any]]] = {}
    for candidate in visuals:
        by_page.setdefault(candidate["page"], []).append(candidate)
    annotated: list[tuple[Path, str]] = []
    for page_number, page_candidates in sorted(by_page.items()):
        page = pages[page_number - 1]
        output = candidate_pages_dir / f"page-{page_number:04d}.png"
        annotate_candidate_page(page, page_candidates, output)
        annotated.append((output, f"page {page_number}"))
    if annotated:
        make_contact_sheets(annotated, review_dir, "visual-candidates", per_sheet=12)

    all_pages = [(Path(page["image"]), f"page {page['page']}") for page in pages]
    make_contact_sheets(all_pages, review_dir / "all-pages", "pages")

    config_path = (args.config or work_dir / "book-config.json").resolve()
    if args.overwrite_config or not config_path.exists():
        config = make_config(manifest_path, manifest, inspection_path, visuals, args)
        config_path.write_text(
            json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"wrote {config_path}")
    else:
        print(f"kept existing config {config_path}")
    print(f"wrote {inspection_path}")
    print(f"visual candidates: {len(visuals)}")
    print(f"article/date candidates: {len(articles)}")
    print(f"review sheets: {review_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
