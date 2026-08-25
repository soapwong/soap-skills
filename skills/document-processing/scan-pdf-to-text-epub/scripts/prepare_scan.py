#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from pathlib import Path
from typing import Any

import pdfplumber
import pypdfium2 as pdfium
from PIL import Image


def compact(text: str) -> str:
    return "".join(text.split())


def join_tokens(tokens: list[dict[str, Any]]) -> str:
    result: list[str] = []
    previous = ""
    for token in tokens:
        text = token["text"].strip()
        if not text:
            continue
        if previous and re.search(r"[A-Za-z0-9]$", previous) and re.match(r"[A-Za-z0-9]", text):
            result.append(" ")
        result.append(text)
        previous = text
    return "".join(result)


def group_tokens(tokens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not tokens:
        return []
    heights = [max(1.0, token["y1"] - token["y0"]) for token in tokens]
    tolerance = max(2.0, statistics.median(heights) * 0.6)
    rows: list[dict[str, Any]] = []
    for token in sorted(tokens, key=lambda item: (item["ymid"], item["x0"])):
        for row in rows:
            if abs(row["ymid"] - token["ymid"]) <= tolerance:
                row["items"].append(token)
                row["ymid"] = statistics.mean(item["ymid"] for item in row["items"])
                break
        else:
            rows.append({"ymid": token["ymid"], "items": [token]})

    lines: list[dict[str, Any]] = []
    for row in sorted(rows, key=lambda item: item["ymid"]):
        items = sorted(row["items"], key=lambda item: item["x0"])
        text = join_tokens(items)
        if not text:
            continue
        lines.append(
            {
                "text": text,
                "x0": min(item["x0"] for item in items),
                "y0": min(item["y0"] for item in items),
                "x1": max(item["x1"] for item in items),
                "y1": max(item["y1"] for item in items),
                "score": round(statistics.mean(item.get("score", 1.0) for item in items), 5),
            }
        )
    return lines


def embedded_lines(page: Any) -> list[dict[str, Any]]:
    words = page.extract_words(x_tolerance=1, y_tolerance=3) or []
    tokens = [
        {
            "text": word["text"],
            "x0": float(word["x0"]),
            "y0": float(word["top"]),
            "x1": float(word["x1"]),
            "y1": float(word["bottom"]),
            "ymid": (float(word["top"]) + float(word["bottom"])) / 2,
            "score": 1.0,
        }
        for word in words
        if word.get("text", "").strip()
    ]
    return group_tokens(tokens)


def rapidocr_lines(
    image_path: Path,
    pdf_width: float,
    pdf_height: float,
    image_width: int,
    image_height: int,
    engine: Any,
) -> list[dict[str, Any]]:
    result, _ = engine(str(image_path))
    scale_x = pdf_width / image_width
    scale_y = pdf_height / image_height
    tokens: list[dict[str, Any]] = []
    for box, text, score in result or []:
        if not text.strip():
            continue
        xs = [float(point[0]) * scale_x for point in box]
        ys = [float(point[1]) * scale_y for point in box]
        tokens.append(
            {
                "text": text.strip(),
                "x0": min(xs),
                "y0": min(ys),
                "x1": max(xs),
                "y1": max(ys),
                "ymid": statistics.mean(ys),
                "score": float(score),
            }
        )
    return group_tokens(tokens)


def choose_mode(document: Any, requested: str) -> str:
    if requested != "auto":
        return requested
    page_count = len(document.pages)
    sample_count = min(12, page_count)
    if sample_count == 1:
        indexes = [0]
    else:
        indexes = sorted(
            {round(index * (page_count - 1) / (sample_count - 1)) for index in range(sample_count)}
        )
    useful = 0
    for index in indexes:
        text = document.pages[index].extract_text(x_tolerance=1, y_tolerance=3) or ""
        if len(compact(text)) >= 60:
            useful += 1
    return "embedded" if useful >= max(2, round(len(indexes) * 0.55)) else "rapidocr"


def render_page(page: Any, output: Path, dpi: int) -> None:
    scale = dpi / 72
    bitmap = page.render(scale=scale)
    image = bitmap.to_pil().convert("RGB")
    image.save(output, format="PNG", optimize=True)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Render a PDF and prepare positioned text for reflowable EPUB conversion."
    )
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--dpi", type=int, default=180)
    parser.add_argument(
        "--ocr-mode",
        choices=("auto", "embedded", "rapidocr"),
        default="auto",
        help="Use the PDF text layer when reliable, or run RapidOCR.",
    )
    parser.add_argument("--force", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    pdf_path = args.pdf.resolve()
    if not pdf_path.exists():
        raise SystemExit(f"PDF not found: {pdf_path}")
    work_dir = (args.work_dir or pdf_path.with_name(f"{pdf_path.stem}_epub_work")).resolve()
    pages_dir = work_dir / "pages"
    text_dir = work_dir / "text"
    pages_dir.mkdir(parents=True, exist_ok=True)
    text_dir.mkdir(parents=True, exist_ok=True)

    pdfium_document = pdfium.PdfDocument(pdf_path)
    plumber_document = pdfplumber.open(pdf_path)
    try:
        mode = choose_mode(plumber_document, args.ocr_mode)
        rapidocr = None
        if mode == "rapidocr":
            try:
                from rapidocr_onnxruntime import RapidOCR
            except ImportError as error:
                raise SystemExit(
                    "RapidOCR is required because the PDF has no usable text layer."
                ) from error
            rapidocr = RapidOCR()

        pages: list[dict[str, Any]] = []
        for index, plumber_page in enumerate(plumber_document.pages, start=1):
            pdfium_page = pdfium_document[index - 1]
            image_path = pages_dir / f"page-{index:04d}.png"
            json_path = text_dir / f"page-{index:04d}.json"
            txt_path = text_dir / f"page-{index:04d}.txt"
            if args.force or not image_path.exists():
                render_page(pdfium_page, image_path, args.dpi)
            pdfium_page.close()
            with Image.open(image_path) as image:
                image_width, image_height = image.size

            if args.force or not json_path.exists():
                if mode == "embedded":
                    lines = embedded_lines(plumber_page)
                    page_mode = "embedded"
                    if not lines:
                        if rapidocr is None:
                            try:
                                from rapidocr_onnxruntime import RapidOCR
                            except ImportError as error:
                                raise SystemExit(
                                    "RapidOCR is required for pages without a usable text layer."
                                ) from error
                            rapidocr = RapidOCR()
                        lines = rapidocr_lines(
                            image_path,
                            float(plumber_page.width),
                            float(plumber_page.height),
                            image_width,
                            image_height,
                            rapidocr,
                        )
                        if lines:
                            page_mode = "rapidocr"
                else:
                    lines = rapidocr_lines(
                        image_path,
                        float(plumber_page.width),
                        float(plumber_page.height),
                        image_width,
                        image_height,
                        rapidocr,
                    )
                    page_mode = "rapidocr"
                payload = {
                    "page": index,
                    "pdf_width": float(plumber_page.width),
                    "pdf_height": float(plumber_page.height),
                    "image_width": image_width,
                    "image_height": image_height,
                    "text_source": page_mode,
                    "lines": lines,
                }
                json_path.write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                txt_path.write_text("\n".join(line["text"] for line in lines), encoding="utf-8")
            else:
                payload = json.loads(json_path.read_text(encoding="utf-8"))

            pages.append(
                {
                    "page": index,
                    "image": str(image_path),
                    "text": str(json_path),
                    "text_source": payload.get("text_source", mode),
                    "line_count": len(payload.get("lines", [])),
                    "pdf_width": float(plumber_page.width),
                    "pdf_height": float(plumber_page.height),
                }
            )
            if index % 10 == 0 or index == len(pdfium_document):
                print(f"prepared {index}/{len(pdfium_document)}")

        manifest = {
            "schema_version": 1,
            "source_pdf": str(pdf_path),
            "work_dir": str(work_dir),
            "dpi": args.dpi,
            "selected_text_source": mode,
            "page_count": len(pages),
            "pages": pages,
        }
        manifest_path = work_dir / "manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"wrote {manifest_path}")
        print(f"text source: {mode}")
    finally:
        plumber_document.close()
        pdfium_document.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
