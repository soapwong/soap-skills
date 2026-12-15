#!/usr/bin/env python3
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import io
import json
import math
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageOps

from visual_detection import (
    attach_caption_candidate,
    detect_visual_candidates,
    preserve_candidate_ids,
)


CAPTION_PATTERN = re.compile(
    r"^\s*([图表])\s*([0-9０-９一二三四五六七八九十百零〇]{1,4})\s*([^。；]{0,80})"
)
DATE_PATTERN = re.compile(r"(?:19|20)\d{2}\s*年(?:\s*\d{1,2}\s*月)?(?:\s*\d{1,2}\s*日)?")
DATE_LINE_PATTERN = re.compile(
    r"^\s*[（(]?\s*(?:19|20)\d{2}\s*年(?:\s*\d{1,2}\s*月)?"
    r"(?:\s*\d{1,2}\s*[。.]?\s*日)?\s*[）)]?\s*$"
)

REVIEW_REASON_CODES = {
    "caption_pattern": "cap",
    "non_text_ink": "ink",
    "dense_region": "dense",
    "grid_structure": "grid",
    "whitespace_partition": "split",
    "sibling_caption_partition": "cap-split",
}

HASH_CHUNK_SIZE = 1024 * 1024
PAGE_FALLBACK_HASH_VERSION = b"scan-pdf-to-text-epub:page-content:v1"
CONTACT_COLUMNS = 4
CONTACT_CELL_WIDTH = 310
CONTACT_CELL_HEIGHT = 440
THUMBNAIL_BOX = (CONTACT_CELL_WIDTH - 16, CONTACT_CELL_HEIGHT - 34)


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
    parser.add_argument("--publication-id")
    parser.add_argument("--modified-utc")
    parser.add_argument("--overwrite-config", action="store_true")
    parser.add_argument(
        "--workers",
        type=int,
        default=0,
        help="Worker processes for visual detection and thumbnails (0 = auto, 1 = sequential).",
    )
    parser.add_argument(
        "--with-reports",
        action="store_true",
        help="Also generate ocr-quality and structure-suggestions reports after inspection.",
    )
    return parser.parse_args()


def load_page(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def resolve_manifest_path(manifest_path: Path, value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else manifest_path.parent / path


def nearby_lines(lines: list[dict[str, Any]], index: int) -> list[str]:
    start = max(0, index - 2)
    end = min(len(lines), index + 3)
    return [line["text"] for line in lines[start:end]]


def _attach_captions_for_page(
    page: dict[str, Any],
    payload: dict[str, Any],
    page_candidates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    lines = payload.get("lines", [])
    for index, line in enumerate(lines):
        match = CAPTION_PATTERN.match(line["text"])
        if not match:
            continue
        kind = "figure" if match.group(1) == "图" else "table"
        page_candidates = attach_caption_candidate(
            page_candidates,
            page=int(page["page"]),
            kind=kind,
            line=line,
            line_index=index,
            nearby=nearby_lines(lines, index),
            pdf_width=float(payload["pdf_width"]),
            pdf_height=float(payload["pdf_height"]),
        )
    return page_candidates


def _make_thumbnail(source: Image.Image) -> Image.Image:
    rgb = source if source.mode == "RGB" else source.convert("RGB")
    return ImageOps.contain(rgb, THUMBNAIL_BOX, method=Image.Resampling.BILINEAR)


def _inspect_page_worker(
    task: tuple[dict[str, Any], dict[str, Any]],
) -> tuple[int, list[dict[str, Any]], bytes]:
    page, payload = task
    with Image.open(Path(page["image"])) as source:
        page_candidates = detect_visual_candidates(page, payload, source_image=source)
        thumb = _make_thumbnail(source)
    page_candidates = _attach_captions_for_page(page, payload, page_candidates)
    buffer = io.BytesIO()
    thumb.save(buffer, format="PNG", optimize=False, compress_level=1)
    return int(page["page"]), page_candidates, buffer.getvalue()


def visual_candidates(
    pages: list[dict[str, Any]],
    *,
    payloads_by_page: dict[int, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for page in pages:
        page_number = int(page["page"])
        payload = (
            payloads_by_page[page_number]
            if payloads_by_page is not None and page_number in payloads_by_page
            else load_page(Path(page["text"]))
        )
        page_candidates = detect_visual_candidates(page, payload)
        page_candidates = _attach_captions_for_page(page, payload, page_candidates)
        candidates.extend(page_candidates)
    return sorted(candidates, key=lambda item: (item["page"], item["box"][1], item["box"][0]))


def _visual_candidates_and_thumbnails(
    pages: list[dict[str, Any]],
    payloads_by_page: dict[int, dict[str, Any]],
    workers: int,
) -> tuple[list[dict[str, Any]], dict[int, bytes | Image.Image]]:
    candidates: list[dict[str, Any]] = []
    thumbnails: dict[int, bytes | Image.Image] = {}

    if workers > 1 and len(pages) >= 8:
        tasks = [(page, payloads_by_page[int(page["page"])]) for page in pages]
        with ProcessPoolExecutor(max_workers=min(workers, len(pages))) as executor:
            for page_number, page_candidates, thumb_bytes in executor.map(
                _inspect_page_worker, tasks
            ):
                candidates.extend(page_candidates)
                thumbnails[page_number] = thumb_bytes
    else:
        for page in pages:
            page_number = int(page["page"])
            payload = payloads_by_page[page_number]
            with Image.open(Path(page["image"])) as source:
                page_candidates = detect_visual_candidates(
                    page, payload, source_image=source
                )
                thumbnails[page_number] = _make_thumbnail(source)
            page_candidates = _attach_captions_for_page(page, payload, page_candidates)
            candidates.extend(page_candidates)

    candidates.sort(key=lambda item: (item["page"], item["box"][1], item["box"][0]))
    return candidates, thumbnails


def article_candidates(
    pages: list[dict[str, Any]],
    *,
    payloads_by_page: dict[int, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for page in pages:
        page_number = int(page["page"])
        payload = (
            payloads_by_page[page_number]
            if payloads_by_page is not None and page_number in payloads_by_page
            else load_page(Path(page["text"]))
        )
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
    *,
    payload: dict[str, Any] | None = None,
) -> Image.Image:
    if payload is None:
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
        x0, y0, x1, y1 = candidate["box"]
        box = tuple(round(value) for value in (x0 * scale_x, y0 * scale_y, x1 * scale_x, y1 * scale_y))
        draw.rectangle(box, outline=(10, 145, 95), width=4)
        candidate_id = str(candidate["candidate_id"])
        short_id = candidate_id.removeprefix("visual-")
        if len(short_id) > 14:
            short_id = f"..{short_id[-12:]}"
        reasons = ",".join(
            REVIEW_REASON_CODES.get(reason, reason[:5]) for reason in candidate["reasons"]
        )
        label = f"{short_id} {candidate['confidence']:.2f} {reasons}"
        label_box = draw.textbbox((0, 0), label)
        label_width = label_box[2] - label_box[0]
        label_x = min(max(4, box[0]), max(4, image.width - label_width - 4))
        label_y = max(0, box[1] - 18)
        draw.text((label_x, label_y), label, fill=(0, 100, 65))
        if candidate["caption_bbox"] is not None:
            caption_box = tuple(
                round(value)
                for value in (
                    candidate["caption_bbox"][0] * scale_x,
                    candidate["caption_bbox"][1] * scale_y,
                    candidate["caption_bbox"][2] * scale_x,
                    candidate["caption_bbox"][3] * scale_y,
                )
            )
            draw.rectangle(caption_box, outline=(220, 30, 30), width=3)
    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output, format="PNG", optimize=False, compress_level=1)
    return _make_thumbnail(image)


def _load_thumbnail(item: Path | bytes | Image.Image) -> Image.Image:
    if isinstance(item, Image.Image):
        return item
    if isinstance(item, bytes):
        with Image.open(io.BytesIO(item)) as source:
            return source.convert("RGB")
    with Image.open(item) as source:
        return _make_thumbnail(source)


def make_contact_sheets(
    images: list[tuple[Path | bytes | Image.Image, str]],
    output_dir: Path,
    prefix: str,
    per_sheet: int = 20,
) -> None:
    columns = CONTACT_COLUMNS
    cell_width = CONTACT_CELL_WIDTH
    cell_height = CONTACT_CELL_HEIGHT
    output_dir.mkdir(parents=True, exist_ok=True)
    for start in range(0, len(images), per_sheet):
        subset = images[start : start + per_sheet]
        rows = math.ceil(len(subset) / columns)
        sheet = Image.new("RGB", (columns * cell_width, rows * cell_height), "white")
        draw = ImageDraw.Draw(sheet)
        for index, (item, label) in enumerate(subset):
            column = index % columns
            row = index // columns
            x = column * cell_width
            y = row * cell_height
            thumb = _load_thumbnail(item)
            sheet.paste(thumb, (x + (cell_width - thumb.width) // 2, y + 28))
            draw.text((x + 8, y + 8), label, fill="black")
            draw.rectangle((x, y, x + cell_width - 1, y + cell_height - 1), outline="#aaaaaa")
        number = start // per_sheet + 1
        sheet.save(
            output_dir / f"{prefix}-{number:02d}.png",
            format="PNG",
            optimize=False,
            compress_level=1,
        )


def archive_generated_images(
    review_dir: Path, revision: str, inspection_bytes: bytes | None
) -> None:
    archive_root = review_dir / "history" / f"inspection-{revision}"
    if inspection_bytes is not None:
        archived_inspection = archive_root / "inspection.json"
        archived_inspection.parent.mkdir(parents=True, exist_ok=True)
        if not archived_inspection.exists():
            archived_inspection.write_bytes(inspection_bytes)
    generated_groups = (
        (review_dir / "candidate-pages", "page-*.png", Path("candidate-pages")),
        (review_dir, "visual-candidates-*.png", Path()),
        (review_dir / "all-pages", "pages-*.png", Path("all-pages")),
    )
    for source_dir, pattern, relative_dir in generated_groups:
        if not source_dir.exists():
            continue
        for source in source_dir.glob(pattern):
            if not source.is_file():
                continue
            destination = archive_root / relative_dir / source.name
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                source.unlink()
            else:
                source.replace(destination)


def archive_existing_config(config_path: Path) -> Path:
    config_bytes = config_path.read_bytes()
    revision = hashlib.sha256(config_bytes).hexdigest()[:12]
    backup = (
        config_path.parent
        / "config-history"
        / f"{config_path.stem}-{revision}{config_path.suffix}"
    )
    backup.parent.mkdir(parents=True, exist_ok=True)
    if not backup.exists():
        backup.write_bytes(config_bytes)
    return backup


def update_hash_from_file(digest: Any, path: Path) -> None:
    with path.open("rb") as source:
        while chunk := source.read(HASH_CHUNK_SIZE):
            digest.update(chunk)


def update_framed_file_hash(digest: Any, marker: bytes, path: Path) -> None:
    digest.update(len(marker).to_bytes(2, "big"))
    digest.update(marker)
    digest.update(path.stat().st_size.to_bytes(8, "big"))
    update_hash_from_file(digest, path)


def stable_publication_identifier(
    source_pdf: Path,
    manifest_path: Path,
    pages: list[dict[str, Any]],
) -> str:
    digest = hashlib.sha256()
    try:
        update_hash_from_file(digest, source_pdf)
    except FileNotFoundError:
        digest.update(len(PAGE_FALLBACK_HASH_VERSION).to_bytes(2, "big"))
        digest.update(PAGE_FALLBACK_HASH_VERSION)
        digest.update(len(pages).to_bytes(8, "big"))
        for page_index, page in enumerate(pages, start=1):
            digest.update(page_index.to_bytes(8, "big"))
            for field in ("image", "text"):
                path = resolve_manifest_path(manifest_path, str(page[field]))
                update_framed_file_hash(digest, field.encode("ascii"), path)
    return f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_OID, digest.hexdigest())}"


def make_config(
    manifest_path: Path,
    manifest: dict[str, Any],
    inspection_path: Path,
    candidates: list[dict[str, Any]],
    args: argparse.Namespace,
) -> dict[str, Any]:
    source_pdf = resolve_manifest_path(manifest_path, str(manifest["source_pdf"]))
    title = args.title or re.sub(r"\s*[（(\[].*$", "", source_pdf.stem).strip()
    output_dir = manifest_path.parent
    publication_id = (
        args.publication_id
        if args.publication_id is not None
        else stable_publication_identifier(source_pdf, manifest_path, manifest["pages"])
    )
    modified_utc = args.modified_utc if args.modified_utc is not None else ""
    visuals = []
    for candidate in candidates:
        visuals.append(
            {
                "candidate_id": candidate["candidate_id"],
                "enabled": False,
                "id": candidate["candidate_id"],
                "kind": candidate["kind"],
                "page": candidate["page"],
                "caption": candidate["caption"],
                "text_exclusion_boxes": [candidate["box"]]
                + ([candidate["caption_bbox"]] if candidate["caption_bbox"] is not None else []),
                "anchor_y": candidate["box"][1],
                "crop": candidate["box"],
            }
        )
    return {
        "schema_version": 2,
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
        "publication": {
            "identifier": publication_id,
            "modified_utc": modified_utc,
        },
        "page_offset": 0,
        "content_start_page": 1,
        "content_end_page": manifest["page_count"],
        "skip_pages": [],
        "running_headers": [title],
        "header_patterns": [],
        "footer_patterns": [],
        "replacements": {},
        "front_matter": [],
        "articles": [],
        "chunk_size": 20,
        "visuals": visuals,
        "ignored_visual_candidates": [],
        "ignored_structure_candidates": [],
        "text_checks": [],
        "forbidden_text": [],
    }


def _resolve_workers(requested: int) -> int:
    if requested > 0:
        return requested
    return min(4, max(1, (os.cpu_count() or 1) // 2))


def main() -> int:
    args = parse_args()
    if args.workers < 0:
        raise SystemExit("--workers must be >= 0")
    manifest_path = args.manifest.resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    pages = []
    payloads_by_page: dict[int, dict[str, Any]] = {}
    for raw_page in manifest["pages"]:
        page = dict(raw_page)
        page["image"] = str(resolve_manifest_path(manifest_path, page["image"]))
        page["text"] = str(resolve_manifest_path(manifest_path, page["text"]))
        pages.append(page)
        payloads_by_page[int(page["page"])] = load_page(Path(page["text"]))
    work_dir = resolve_manifest_path(manifest_path, manifest["work_dir"]).resolve()
    review_dir = work_dir / "review"
    candidate_pages_dir = review_dir / "candidate-pages"
    all_pages_dir = review_dir / "all-pages"

    workers = _resolve_workers(args.workers)
    visuals, page_thumbnails = _visual_candidates_and_thumbnails(
        pages, payloads_by_page, workers
    )
    articles = article_candidates(pages, payloads_by_page=payloads_by_page)
    inspection_path = work_dir / "inspection.json"
    previous_revision = "untracked"
    previous_bytes: bytes | None = None
    if inspection_path.exists():
        try:
            previous_bytes = inspection_path.read_bytes()
            previous_inspection = json.loads(previous_bytes.decode("utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise SystemExit(f"Cannot read existing inspection file: {error}") from error
        previous_revision = hashlib.sha256(previous_bytes).hexdigest()[:12]
        previous_visuals = previous_inspection.get("visual_candidates", [])
        if isinstance(previous_visuals, list):
            visuals = preserve_candidate_ids(visuals, previous_visuals)
    inspection = {
        "schema_version": 2,
        "manifest": str(manifest_path),
        "page_count": manifest["page_count"],
        "visual_candidates": visuals,
        "article_candidates": articles,
    }
    inspection_path.write_text(
        json.dumps(inspection, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    archive_generated_images(review_dir, previous_revision, previous_bytes)

    by_page: dict[int, list[dict[str, Any]]] = {}
    for candidate in visuals:
        by_page.setdefault(candidate["page"], []).append(candidate)
    annotated: list[tuple[Path | bytes | Image.Image, str]] = []
    for page_number, page_candidates in sorted(by_page.items()):
        page = pages[page_number - 1]
        output = candidate_pages_dir / f"page-{page_number:04d}.png"
        thumb = annotate_candidate_page(
            page,
            page_candidates,
            output,
            payload=payloads_by_page[page_number],
        )
        annotated.append((thumb, f"page {page_number}"))
    if annotated:
        make_contact_sheets(annotated, review_dir, "visual-candidates", per_sheet=12)

    all_pages: list[tuple[Path | bytes | Image.Image, str]] = [
        (page_thumbnails[int(page["page"])], f"page {page['page']}") for page in pages
    ]
    make_contact_sheets(all_pages, all_pages_dir, "pages")

    config_path = (args.config or work_dir / "book-config.json").resolve()
    if args.overwrite_config or not config_path.exists():
        if args.overwrite_config and config_path.exists():
            backup_path = archive_existing_config(config_path)
            print(f"archived existing config {backup_path}")
        config = make_config(manifest_path, manifest, inspection_path, visuals, args)
        config_path.write_text(
            json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"wrote {config_path}")
        if args.modified_utc is None:
            print(
                "WARNING: --modified-utc was not provided; "
                "publication.modified_utc is empty. Fill in an explicit UTC "
                "timestamp before building a release EPUB."
            )
    else:
        print(f"kept existing config {config_path}")
    print(f"wrote {inspection_path}")
    print(f"visual candidates: {len(visuals)}")
    print(f"article/date candidates: {len(articles)}")
    print(f"review sheets: {review_dir}")

    if args.with_reports:
        import ocr_quality
        import structure_inference

        ocr_json, ocr_md = ocr_quality.write_report(config_path)
        struct_json, struct_md = structure_inference.write_report(config_path)
        print(f"wrote {ocr_json}")
        print(f"wrote {ocr_md}")
        print(f"wrote {struct_json}")
        print(f"wrote {struct_md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
