from __future__ import annotations

import json
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path


PAGE_WIDTH = 600
PAGE_HEIGHT = 800


@dataclass(frozen=True)
class EndToEndBook:
    root: Path
    config: Path
    manifest: Path
    output_epub: Path
    output_txt: Path
    page_images: tuple[Path, ...]
    page_text: tuple[Path, ...]
    visual_filename: str
    title: str
    article_title: str
    pre_visual_text: str
    post_visual_text: str
    forbidden_text: str


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


def _write_page_png(path: Path, page_number: int) -> None:
    rows = bytearray()
    for y in range(PAGE_HEIGHT):
        rows.append(0)
        for x in range(PAGE_WIDTH):
            in_visual = 100 <= x < 500 and 300 <= y < 500
            if in_visual:
                edge = x in {100, 499} or y in {300, 499}
                if edge:
                    pixel = (25, 45, 70)
                else:
                    pixel = (
                        (x * 17 + y * 7 + page_number * 13) % 256,
                        (x * 5 + y * 19 + page_number * 29) % 256,
                        (x * 23 + y * 11 + page_number * 3) % 256,
                    )
            else:
                pixel = (250, 250, 250)
            rows.extend(pixel)

    png = b"\x89PNG\r\n\x1a\n"
    png += _png_chunk(
        b"IHDR",
        struct.pack(">IIBBBBB", PAGE_WIDTH, PAGE_HEIGHT, 8, 2, 0, 0, 0),
    )
    png += _png_chunk(b"IDAT", zlib.compress(bytes(rows), level=6))
    png += _png_chunk(b"IEND", b"")
    path.write_bytes(png)


def _line(text: str, y0: int, y1: int, x0: int = 80, x1: int = 520) -> dict[str, object]:
    return {"text": text, "x0": x0, "y0": y0, "x1": x1, "y1": y1}


def _write_page_text(path: Path, page_number: int, lines: list[dict[str, object]]) -> None:
    payload = {
        "page": page_number,
        "pdf_width": PAGE_WIDTH,
        "pdf_height": PAGE_HEIGHT,
        "lines": lines,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def create_end_to_end_book(root: Path) -> EndToEndBook:
    root.mkdir(parents=True, exist_ok=True)
    pages_dir = root / "pages"
    output_dir = root / "output"
    pages_dir.mkdir()
    output_dir.mkdir()

    title = "最小端到端测试"
    article_title = "正文金标准"
    date = "2026年8月29日"
    pre_visual_text = "这是第一页视觉前的正文内容，用于验证文字可以搜索并且能够重排。"
    post_visual_text = "这是第一页视觉后的正文内容，用于验证视觉插入不会吞掉相邻正文。"
    forbidden_text = "图内标签泄漏"
    page_text_values = [
        pre_visual_text,
        "这是第二页的正文内容，用于验证跨页面文字仍然可以被校验器抽样找到。",
        "这是第三页的正文内容，用于完成最小端到端书籍的正文覆盖检查。",
    ]

    page_images: list[Path] = []
    page_text: list[Path] = []
    for page_number in range(1, 4):
        image_path = pages_dir / f"page-{page_number:03d}.png"
        text_path = pages_dir / f"page-{page_number:03d}.json"
        _write_page_png(image_path, page_number)
        page_images.append(image_path)
        if page_number == 1:
            lines = [
                _line(title, 80, 100),
                _line(date, 120, 136),
                _line(pre_visual_text, 160, 182),
                _line(forbidden_text, 370, 390, x0=140, x1=460),
                _line(post_visual_text, 550, 572),
                _line("1", 760, 780, x0=290, x1=310),
            ]
        else:
            lines = [
                _line(title, 80, 100),
                _line(page_text_values[page_number - 1], 150, 174),
                _line(str(page_number), 760, 780, x0=290, x1=310),
            ]
        _write_page_text(text_path, page_number, lines)
        page_text.append(text_path)

    manifest_path = root / "manifest.json"
    manifest = {
        "page_count": 3,
        "work_dir": str(root),
        "pages": [
            {
                "page": page_number,
                "image": str(page_images[page_number - 1]),
                "text": str(page_text[page_number - 1]),
                "pdf_width": PAGE_WIDTH,
                "pdf_height": PAGE_HEIGHT,
            }
            for page_number in range(1, 4)
        ],
    }
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    inspection_path = root / "inspection.json"
    inspection_path.write_text(
        json.dumps(
            {"visual_candidates": [{"candidate_id": "visual-001"}]},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    output_epub = output_dir / "golden-smoke.epub"
    output_txt = output_dir / "golden-smoke.txt"
    config_path = root / "book-config.json"
    config = {
        "schema_version": 1,
        "manifest": str(manifest_path),
        "inspection": str(inspection_path),
        "output_epub": str(output_epub),
        "output_txt": str(output_txt),
        "metadata": {
            "title": title,
            "creator": "测试作者",
            "language": "zh-CN",
            "publisher": "测试出版社",
            "date": date,
        },
        "publication": {
            "identifier": "urn:uuid:11111111-2222-4333-8444-555555555555",
            "modified_utc": "2026-08-30T00:00:00Z",
        },
        "page_offset": 0,
        "content_start_page": 1,
        "content_end_page": 3,
        "skip_pages": [],
        "running_headers": [title],
        "header_patterns": [],
        "footer_patterns": [],
        "note_patterns": [],
        "replacements": {},
        "front_matter": [],
        "articles": [
            {
                "title": article_title,
                "date": date,
                "start_page": 1,
                "end_page": 3,
                "strip_opening": True,
            }
        ],
        "chunk_size": 20,
        "visuals": [
            {
                "candidate_id": "visual-001",
                "enabled": True,
                "id": "figure-001",
                "kind": "figure",
                "page": 1,
                "caption": "测试示意图",
                "region": [300, 520],
                "crop": [100, 300, 500, 500],
            }
        ],
        "ignored_visual_candidates": [],
        "text_checks": [
            {"page": 1, "contains": pre_visual_text},
            {"page": 1, "contains": post_visual_text},
        ],
        "forbidden_text": [forbidden_text],
    }
    config_path.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    return EndToEndBook(
        root=root,
        config=config_path,
        manifest=manifest_path,
        output_epub=output_epub,
        output_txt=output_txt,
        page_images=tuple(page_images),
        page_text=tuple(page_text),
        visual_filename="visual-figure-001.png",
        title=title,
        article_title=article_title,
        pre_visual_text=pre_visual_text,
        post_visual_text=post_visual_text,
        forbidden_text=forbidden_text,
    )
