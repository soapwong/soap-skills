"""Create deterministic, synthetic scan inputs for the EPUB skill tests.

The factory deliberately writes only to the caller-provided directory.  It is
used from pytest with ``tmp_path`` so generated page images and OCR payloads
never become repository fixtures or carry content from a user's book.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from PIL import Image, ImageDraw, ImageFont


PAGE_WIDTH = 600
PAGE_HEIGHT = 800
PAGE_SIZE = (PAGE_WIDTH, PAGE_HEIGHT)
BACKGROUND = (250, 249, 245)
TEXT = (35, 35, 35)
MUTED = (115, 120, 122)
VISUAL_FILL = (213, 231, 226)
VISUAL_DARK = (38, 100, 91)

SCENARIOS = (
    "single-column",
    "right-visual-left-text",
    "two-column",
    "multiline-heading",
    "repeated-header-footer",
    "table-of-contents",
    "low-confidence-ocr",
    "captionless-photo",
    "captionless-diagram",
    "captionless-table",
    "captioned-figure",
    "captioned-text-panel",
    "stacked-captioned-figures",
    "diagonal-captionless-photos",
    "boxed-prose",
    "decorative-frame",
)

KEY_PIXEL_POINTS = (
    (0, 0),
    (40, 40),
    (120, 120),
    (340, 200),
    (450, 300),
    (599, 799),
)


@dataclass(frozen=True)
class FixtureBundle:
    """Paths and manifest data returned by :func:`build_fixture`."""

    root: Path
    manifest_path: Path
    manifest: dict[str, Any]


def _line(
    text: str,
    box: tuple[int, int, int, int],
    *,
    score: float = 0.98,
) -> dict[str, Any]:
    left, top, right, bottom = box
    return {
        "text": text,
        "x0": float(left),
        "y0": float(top),
        "x1": float(right),
        "y1": float(bottom),
        "score": score,
    }


def _draw_marker(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], label: str) -> None:
    """Draw a font-independent text surrogate inside an OCR bounding box."""

    left, top, right, bottom = box
    draw.rectangle((left, top, right, bottom), outline=MUTED, width=1)
    marker_width = max(8, min(right - left - 8, 8 + len(label) * 4))
    marker_top = top + max(2, (bottom - top - 4) // 2)
    draw.rectangle((left + 4, marker_top, left + marker_width, marker_top + 2), fill=TEXT)


def _draw_lines(
    draw: ImageDraw.ImageDraw,
    lines: Iterable[dict[str, Any]],
    *,
    prefix: str,
) -> None:
    for index, line in enumerate(lines, start=1):
        box = (
            int(line["x0"]),
            int(line["y0"]),
            int(line["x1"]),
            int(line["y1"]),
        )
        _draw_marker(draw, box, f"{prefix}{index:02d}")


def _font() -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    # The default bitmap font keeps output independent of installed system fonts.
    return ImageFont.load_default()


def _base_page() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("RGB", PAGE_SIZE, BACKGROUND)
    draw = ImageDraw.Draw(image)
    draw.line((40, 55, PAGE_WIDTH - 40, 55), fill=(205, 204, 198), width=1)
    draw.text((40, 28), "SYNTHETIC SCAN FIXTURE", fill=TEXT, font=_font())
    return image, draw


def _single_column() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lines = [
        _line("普通单栏正文第一句。", (70, 105, 530, 125)),
        _line("普通单栏正文第二句，保留在正文中。", (70, 145, 530, 165)),
        _line("普通单栏正文第三句。", (70, 185, 530, 205)),
    ]
    return lines, {"expected_reading_order": [line["text"] for line in lines]}


def _side_by_side() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lines = [
        _line("左侧正文第一句，不能被图片区域删除。", (60, 190, 305, 212)),
        _line("左侧正文第二句，仍然属于正文。", (60, 235, 305, 257)),
        _line("图内标签", (375, 270, 465, 292)),
        _line("左侧正文第三句。", (60, 300, 305, 322)),
        _line("右侧图注", (355, 448, 510, 470)),
    ]
    return lines, {
        "visual_regions": [[340, 180, 550, 430]],
        "gold_visuals": [
            {
                "kind": "figure",
                "box": [340, 180, 550, 430],
            }
        ],
        "caption_region": [350, 438, 520, 478],
        "must_keep": [
            "左侧正文第一句，不能被图片区域删除。",
            "左侧正文第二句，仍然属于正文。",
            "左侧正文第三句。",
        ],
        "must_exclude": ["图内标签"],
    }


def _two_column() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    left = [
        _line("双栏左栏第一句用于验证阅读顺序。", (55, 175, 275, 197)),
        _line("双栏左栏第二句需要保持连贯。", (55, 215, 275, 237)),
        _line("双栏左栏第三句完成本栏内容。", (55, 255, 275, 277)),
    ]
    right = [
        _line("双栏右栏第一句用于验证阅读顺序。", (330, 175, 550, 197)),
        _line("双栏右栏第二句需要保持连贯。", (330, 215, 550, 237)),
        _line("双栏右栏第三句完成本栏内容。", (330, 255, 550, 277)),
    ]
    # This is the page's coordinate order; a future layout pass can compare it
    # with the expected column-major reading order below.
    lines = [item for pair in zip(left, right) for item in pair]
    return lines, {
        "column_bounds": [[45, 300], [320, 560]],
        "expected_reading_order": [line["text"] for line in left + right],
    }


def _multiline_heading() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lines = [
        _line("跨行章节", (70, 90, 235, 112)),
        _line("标题示例", (70, 120, 235, 142)),
        _line("跨行标题下面的第一段正文。", (70, 185, 530, 207)),
        _line("正文第二句。", (70, 225, 530, 247)),
    ]
    return lines, {"heading_line_indexes": [0, 1]}


def _repeated_header_footer(page_number: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    printed_page = 41 + page_number
    lines = [
        _line("合成扫描书", (70, 28, 180, 46)),
        _line("重复页眉下的正文。", (70, 105, 530, 127)),
        _line("重复页眉页脚测试正文第二句。", (70, 145, 530, 167)),
        _line(str(printed_page), (292, 760, 308, 780)),
    ]
    return lines, {
        "header_text": "合成扫描书",
        "footer_text": str(printed_page),
        "repeat_key": "合成扫描书",
    }


def _table_of_contents() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lines = [
        _line("目录", (245, 82, 355, 105)),
        _line("第一章 起点 ........ 1", (85, 155, 515, 177)),
        _line("第二章 方法 ........ 18", (85, 195, 515, 217)),
        _line("附录 复核清单 ........ 42", (85, 235, 515, 257)),
        _line("目录页说明文字用于验证内容可以搜索。", (85, 285, 515, 307)),
    ]
    return lines, {
        "printed_page_numbers": [1, 18, 42],
        "toc_titles": ["第一章 起点", "第二章 方法", "附录 复核清单"],
    }


def _low_confidence() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lines = [
        _line("低置信度识别行一仍然需要人工复核。", (70, 105, 530, 127), score=0.42),
        _line("低置信度识别行二仍然需要人工复核。", (70, 145, 530, 167), score=0.51),
        _line("可以确认的正文内容用于对照检查。", (70, 185, 530, 207), score=0.97),
    ]
    return lines, {
        "low_confidence_threshold": 0.8,
        "low_confidence_texts": [lines[0]["text"], lines[1]["text"]],
    }


def _captionless_photo() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lines = [
        _line("无图题照片上方的正文。", (70, 105, 530, 127)),
        _line("照片没有可以依赖的图字标题。", (70, 145, 530, 167)),
        _line("无图题照片下方的正文。", (70, 615, 530, 637)),
    ]
    return lines, {
        "gold_visuals": [
            {
                "kind": "figure",
                "box": [90, 230, 510, 560],
            }
        ]
    }


def _captionless_diagram() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lines = [
        _line("示意图上方正文用于分隔内容。", (70, 105, 530, 127)),
        _line("节点甲", (135, 285, 195, 307)),
        _line("节点乙", (405, 285, 465, 307)),
        _line("节点丙", (270, 465, 330, 487)),
        _line("示意图下方正文仍应保留。", (70, 620, 530, 642)),
    ]
    return lines, {
        "gold_visuals": [
            {
                "kind": "figure",
                "box": [105, 215, 495, 555],
            }
        ]
    }


def _captionless_table() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lines = [
        _line("无图题表格之前的正文。", (70, 105, 530, 127)),
        _line("甲", (110, 250, 145, 272)),
        _line("乙", (230, 250, 265, 272)),
        _line("丙", (350, 250, 385, 272)),
        _line("丁", (465, 250, 500, 272)),
        _line("无图题表格之后的正文。", (70, 625, 530, 647)),
    ]
    return lines, {
        "gold_visuals": [
            {
                "kind": "table",
                "box": [80, 205, 520, 565],
            }
        ]
    }


def _captioned_figure() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lines = [
        _line("带图题图像之前的正文。", (70, 105, 530, 127)),
        _line("图一 合成示意图", (170, 500, 430, 522)),
        _line("带图题图像之后的正文。", (70, 585, 530, 607)),
    ]
    return lines, {
        "gold_visuals": [
            {
                "kind": "figure",
                "box": [90, 165, 510, 475],
                "caption": "图一 合成示意图",
            }
        ]
    }


def _captioned_text_panel() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lines = [
        _line("带图题文字框之前的正文。", (70, 105, 530, 127)),
        _line("框内第一项内容", (125, 270, 475, 292)),
        _line("框内第二项内容", (125, 320, 475, 342)),
        _line("框内第三项内容", (125, 370, 475, 392)),
        _line("框内第四项内容", (125, 420, 475, 442)),
        _line("图四 合成文字面板", (170, 565, 430, 587)),
        _line("带图题文字框之后的正文。", (70, 625, 530, 647)),
    ]
    return lines, {
        "gold_visuals": [
            {
                "kind": "figure",
                "box": [100, 225, 500, 540],
                "caption": "图四 合成文字面板",
            }
        ]
    }


def _stacked_captioned_figures() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lines = [
        _line("图5-2 上方浅色折线图", (170, 315, 430, 337)),
        _line("图5-3 下方深色折线图", (170, 575, 430, 597)),
        _line("两张图之后的正文。", (70, 650, 530, 672)),
    ]
    return lines, {
        "gold_visuals": [
            {
                "kind": "figure",
                "box": [100, 135, 500, 295],
                "caption": "图5-2 上方浅色折线图",
            },
            {
                "kind": "figure",
                "box": [100, 395, 500, 555],
                "caption": "图5-3 下方深色折线图",
            },
        ]
    }


def _diagonal_captionless_photos() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lines = [
        _line("右上照片左侧的正文。", (55, 110, 245, 132)),
        _line("左下照片右侧的正文。", (315, 585, 545, 607)),
    ]
    return lines, {
        "gold_visuals": [
            {"kind": "figure", "box": [280, 150, 550, 400]},
            {"kind": "figure", "box": [40, 400, 270, 650]},
        ]
    }


def _boxed_prose() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lines = [
        _line("边框内仍然只是普通正文第一句。", (85, 220, 515, 242)),
        _line("边框不是图像候选的充分条件。", (85, 270, 515, 292)),
        _line("第三句让这个文本框看起来很完整。", (85, 320, 515, 342)),
        _line("第四句继续提供正文墨迹。", (85, 370, 515, 392)),
        _line("文本框结束。", (85, 420, 515, 442)),
    ]
    return lines, {"gold_visuals": []}


def _decorative_frame() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lines = [
        _line("装饰边框内的普通正文。", (95, 250, 505, 272)),
        _line("四角花纹不应被当成插图。", (95, 305, 505, 327)),
        _line("页面仍然只包含正文。", (95, 360, 505, 382)),
    ]
    return lines, {"gold_visuals": []}


def _spec(page_number: int, scenario: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if scenario == "single-column":
        return _single_column()
    if scenario == "right-visual-left-text":
        return _side_by_side()
    if scenario == "two-column":
        return _two_column()
    if scenario == "multiline-heading":
        return _multiline_heading()
    if scenario == "repeated-header-footer":
        return _repeated_header_footer(page_number)
    if scenario == "table-of-contents":
        return _table_of_contents()
    if scenario == "low-confidence-ocr":
        return _low_confidence()
    if scenario == "captionless-photo":
        return _captionless_photo()
    if scenario == "captionless-diagram":
        return _captionless_diagram()
    if scenario == "captionless-table":
        return _captionless_table()
    if scenario == "captioned-figure":
        return _captioned_figure()
    if scenario == "captioned-text-panel":
        return _captioned_text_panel()
    if scenario == "stacked-captioned-figures":
        return _stacked_captioned_figures()
    if scenario == "diagonal-captionless-photos":
        return _diagonal_captionless_photos()
    if scenario == "boxed-prose":
        return _boxed_prose()
    if scenario == "decorative-frame":
        return _decorative_frame()
    raise ValueError(f"Unknown fixture scenario: {scenario}")


def _draw_scenario(
    draw: ImageDraw.ImageDraw,
    scenario: str,
    lines: list[dict[str, Any]],
) -> None:
    if scenario == "right-visual-left-text":
        draw.rectangle((340, 180, 550, 430), fill=VISUAL_FILL, outline=VISUAL_DARK, width=3)
        draw.rectangle((370, 225, 520, 255), fill=(177, 207, 198), outline=VISUAL_DARK, width=1)
        draw.ellipse((400, 300, 480, 380), fill=(152, 190, 178), outline=VISUAL_DARK, width=2)
        draw.line((360, 430, 530, 430), fill=VISUAL_DARK, width=2)
    elif scenario == "two-column":
        draw.line((300, 145, 300, 325), fill=(195, 195, 188), width=2)
    elif scenario == "multiline-heading":
        draw.line((65, 155, 250, 155), fill=VISUAL_DARK, width=2)
    elif scenario == "table-of-contents":
        draw.rectangle((235, 75, 365, 112), outline=VISUAL_DARK, width=2)
        for y in (177, 217, 257):
            draw.line((85, y, 515, y), fill=(220, 218, 210), width=1)
    elif scenario == "captionless-photo":
        draw.rectangle((90, 230, 510, 560), fill=(186, 204, 198), outline=(45, 70, 66), width=3)
        for y in range(234, 558, 18):
            tone = 70 + ((y // 18) * 17) % 105
            draw.rectangle((94, y, 506, min(y + 11, 556)), fill=(tone, tone + 18, tone + 10))
        draw.ellipse((155, 300, 315, 480), fill=(72, 124, 109), outline=(30, 70, 60), width=3)
        draw.polygon(((330, 490), (430, 285), (485, 515)), fill=(118, 92, 78))
    elif scenario == "captionless-diagram":
        nodes = ((105, 245, 225, 345), (375, 245, 495, 345), (240, 435, 360, 535))
        draw.line((225, 295, 375, 295), fill=VISUAL_DARK, width=5)
        draw.line((180, 345, 270, 435), fill=VISUAL_DARK, width=5)
        draw.line((420, 345, 330, 435), fill=VISUAL_DARK, width=5)
        for node in nodes:
            draw.ellipse(node, fill=(205, 225, 219), outline=VISUAL_DARK, width=5)
    elif scenario == "captionless-table":
        draw.rectangle((80, 205, 520, 565), outline=VISUAL_DARK, width=4)
        for x in (190, 300, 410):
            draw.line((x, 205, x, 565), fill=VISUAL_DARK, width=3)
        for y in (245, 325, 405, 485):
            draw.line((80, y, 520, y), fill=VISUAL_DARK, width=3)
        draw.rectangle((84, 209, 516, 241), fill=(191, 218, 210))
    elif scenario == "captioned-figure":
        for left, right, offset in ((90, 285, 0), (315, 510, 1)):
            draw.rectangle((left, 165, right, 475), fill=(215, 226, 218), outline=VISUAL_DARK, width=4)
            draw.ellipse(
                (left + 35, 220 + offset * 35, right - 35, 395 + offset * 20),
                fill=(108, 163, 148),
                outline=VISUAL_DARK,
                width=3,
            )
    elif scenario == "captioned-text-panel":
        draw.rectangle((100, 225, 500, 540), outline=(75, 75, 72), width=3)
    elif scenario == "stacked-captioned-figures":
        faint = (232, 232, 228)
        draw.rectangle((100, 135, 500, 295), outline=faint, width=2)
        draw.line((120, 270, 205, 240, 285, 255, 375, 185, 480, 220), fill=faint, width=2)
        draw.rectangle((100, 395, 500, 555), outline=VISUAL_DARK, width=3)
        draw.line((120, 520, 205, 470, 285, 505, 375, 430, 480, 455), fill=VISUAL_DARK, width=4)
    elif scenario == "diagonal-captionless-photos":
        draw.rectangle((280, 150, 550, 400), fill=(175, 200, 191), outline=VISUAL_DARK, width=3)
        draw.ellipse((340, 205, 500, 355), fill=(82, 137, 121), outline=VISUAL_DARK, width=3)
        draw.rectangle((40, 400, 270, 650), fill=(192, 211, 204), outline=VISUAL_DARK, width=3)
        draw.polygon(((65, 620), (145, 445), (245, 620)), fill=(93, 124, 114))
    elif scenario == "boxed-prose":
        draw.rectangle((60, 170, 540, 500), outline=(75, 75, 72), width=3)
    elif scenario == "decorative-frame":
        draw.rectangle((50, 110, 550, 690), outline=(92, 98, 94), width=3)
        draw.rectangle((60, 120, 540, 680), outline=(178, 183, 178), width=2)
        for x, y in ((50, 110), (550, 110), (50, 690), (550, 690)):
            draw.ellipse((x - 14, y - 14, x + 14, y + 14), outline=VISUAL_DARK, width=3)
    _draw_lines(draw, lines, prefix=scenario[:2].upper())


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def build_fixture(output_dir: Path) -> FixtureBundle:
    """Generate a complete synthetic scan manifest under ``output_dir``.

    The generated manifest intentionally uses paths relative to its own root.
    This makes two independently generated bundles directly comparable while
    keeping the page payload compatible with the scan skill's manifest shape.
    """

    root = Path(output_dir)
    pages_dir = root / "pages"
    text_dir = root / "text"
    pages_dir.mkdir(parents=True, exist_ok=True)
    text_dir.mkdir(parents=True, exist_ok=True)

    page_scenarios = (
        "single-column",
        "right-visual-left-text",
        "two-column",
        "multiline-heading",
        "repeated-header-footer",
        "repeated-header-footer",
        "table-of-contents",
        "low-confidence-ocr",
        "captionless-photo",
        "captionless-diagram",
        "captionless-table",
        "captioned-figure",
        "captioned-text-panel",
        "stacked-captioned-figures",
        "diagonal-captionless-photos",
        "boxed-prose",
        "decorative-frame",
    )
    pages: list[dict[str, Any]] = []
    for page_number, scenario in enumerate(page_scenarios, start=1):
        lines, expectations = _spec(page_number, scenario)
        image, draw = _base_page()
        _draw_scenario(draw, scenario, lines)

        image_path = pages_dir / f"page-{page_number:04d}.png"
        text_path = text_dir / f"page-{page_number:04d}.json"
        image.save(image_path, format="PNG", optimize=False)
        payload = {
            "page": page_number,
            "pdf_width": float(PAGE_WIDTH),
            "pdf_height": float(PAGE_HEIGHT),
            "image_width": PAGE_WIDTH,
            "image_height": PAGE_HEIGHT,
            "text_source": "rapidocr",
            "scenario": scenario,
            "expectations": expectations,
            "lines": lines,
        }
        _write_json(text_path, payload)
        pages.append(
            {
                "page": page_number,
                "image": image_path.relative_to(root).as_posix(),
                "text": text_path.relative_to(root).as_posix(),
                "text_source": "rapidocr",
                "line_count": len(lines),
                "pdf_width": float(PAGE_WIDTH),
                "pdf_height": float(PAGE_HEIGHT),
                "scenario": scenario,
            }
        )

    manifest = {
        "schema_version": 1,
        "fixture": {
            "purpose": "Deterministic synthetic scan pages for scan-pdf-to-text-epub tests.",
            "source": "Generated locally with Python and Pillow; no user book content.",
            "privacy": "Generated artifacts belong in pytest's temporary directory.",
        },
        "source_pdf": "synthetic-scan.pdf",
        "work_dir": ".",
        "dpi": 72,
        "selected_text_source": "rapidocr",
        "page_count": len(pages),
        "page_size": [PAGE_WIDTH, PAGE_HEIGHT],
        "scenarios": list(SCENARIOS),
        "pages": pages,
    }
    manifest_path = root / "manifest.json"
    _write_json(manifest_path, manifest)
    return FixtureBundle(root=root, manifest_path=manifest_path, manifest=manifest)
