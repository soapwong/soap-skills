from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from support.end_to_end_book import EndToEndBook, create_end_to_end_book


REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "document-processing" / "scan-pdf-to-text-epub" / "scripts"
BUILD_SCRIPT = SCRIPTS_DIR / "build_epub.py"
VALIDATE_SCRIPT = SCRIPTS_DIR / "validate_epub.py"


def _runtime_python() -> str:
    for variable in ("SCAN_PDF_EPUB_PYTHON", "PYTHON"):
        value = os.environ.get(variable)
        if value:
            return value
    return sys.executable


def _run_cli(script: Path, config: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_runtime_python(), str(script), str(config)],
        cwd=REPO_ROOT,
        capture_output=True,
        check=False,
        encoding="utf-8",
        errors="replace",
        text=True,
    )


def _build_and_validate(config: Path) -> None:
    build = _run_cli(BUILD_SCRIPT, config)
    assert build.returncode == 0, build.stdout + build.stderr
    validate = _run_cli(VALIDATE_SCRIPT, config)
    assert validate.returncode == 0, validate.stdout + validate.stderr


def _v2_config(book: EndToEndBook) -> dict[str, Any]:
    config_path = book.config
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["schema_version"] = 2
    visual = config["visuals"][0]
    top, bottom = visual.pop("region")
    visual["text_exclusion_boxes"] = [[0, top, 600, bottom]]
    visual["anchor_y"] = top
    return config


def _assert_config_rejected(book: EndToEndBook, config: dict[str, Any], phrase: str) -> None:
    book.config.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for script in (BUILD_SCRIPT, VALIDATE_SCRIPT):
        result = _run_cli(script, book.config)
        output = result.stdout + result.stderr
        assert result.returncode != 0
        assert phrase in output, output
        assert "Traceback" not in output, output


def test_configured_margin_rules_use_ocr_midpoints_in_external_build(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    configured_header = "边界配置页眉"
    configured_footer = "边界配置页脚"
    neighboring_body = "这是第二页的正文内容，用于验证跨页面文字仍然可以被校验器抽样找到。"

    page_path = book.page_text[1]
    page = json.loads(page_path.read_text(encoding="utf-8"))
    page["lines"].extend(
        [
            {"text": configured_header, "x0": 80, "x1": 260, "y0": 112, "y1": 120},
            {"text": configured_footer, "x0": 80, "x1": 260, "y0": 688, "y1": 704},
        ]
    )
    page_path.write_text(json.dumps(page, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    config = json.loads(book.config.read_text(encoding="utf-8"))
    config["running_headers"].append(configured_header)
    config["footer_patterns"] = [rf"^{re.escape(configured_footer)}$"]
    book.config.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    build = _run_cli(BUILD_SCRIPT, book.config)
    assert build.returncode == 0, build.stdout + build.stderr

    text = book.output_txt.read_text(encoding="utf-8")
    assert configured_header not in text
    assert configured_footer not in text
    assert neighboring_body in text


def test_first_line_indentation_controls_paragraph_boundaries(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    page_path = book.page_text[1]
    page = json.loads(page_path.read_text(encoding="utf-8"))
    first_paragraph = ("第一段第一句。", "第一段第二句。")
    second_paragraph = ("第二段第一句。", "第二段第二句。")
    page["lines"] = [
        page["lines"][0],
        {
            "text": first_paragraph[0],
            "x0": 100,
            "x1": 520,
            "y0": 150,
            "y1": 172,
        },
        {
            "text": first_paragraph[1],
            "x0": 80,
            "x1": 520,
            "y0": 180,
            "y1": 202,
        },
        {
            "text": second_paragraph[0],
            "x0": 100,
            "x1": 520,
            "y0": 230,
            "y1": 252,
        },
        {
            "text": second_paragraph[1],
            "x0": 80,
            "x1": 520,
            "y0": 260,
            "y1": 282,
        },
        page["lines"][-1],
    ]
    page_path.write_text(
        json.dumps(page, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    _build_and_validate(book.config)

    with zipfile.ZipFile(book.output_epub) as archive:
        article = ET.fromstring(archive.read("EPUB/article-001.xhtml"))
    namespace = {"x": "http://www.w3.org/1999/xhtml"}
    paragraphs = [
        "".join(element.itertext()) for element in article.findall(".//x:p", namespace)
    ]
    assert "".join(first_paragraph) in paragraphs
    assert "".join(second_paragraph) in paragraphs
    assert not any(text in paragraphs for text in (*first_paragraph, *second_paragraph))


def test_opening_cleanup_preserves_body_after_a_long_printed_title(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    printed_title = "这是一个超过常规标题长度并用于验证开篇清理边界的测试标题"
    first_paragraph = ("正文开篇第一句。", "正文开篇第二句。")
    second_paragraph = ("后续段落第一句。", "后续段落第二句。")

    page_path = book.page_text[0]
    page = json.loads(page_path.read_text(encoding="utf-8"))
    page["lines"] = [
        {"text": printed_title, "x0": 80, "x1": 520, "y0": 130, "y1": 152},
        {"text": first_paragraph[0], "x0": 100, "x1": 520, "y0": 165, "y1": 187},
        {"text": first_paragraph[1], "x0": 80, "x1": 520, "y0": 195, "y1": 217},
        {"text": second_paragraph[0], "x0": 100, "x1": 520, "y0": 230, "y1": 252},
        {"text": second_paragraph[1], "x0": 80, "x1": 520, "y0": 260, "y1": 282},
        {"text": "1", "x0": 290, "x1": 310, "y0": 760, "y1": 780},
    ]
    page_path.write_text(
        json.dumps(page, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    config = json.loads(book.config.read_text(encoding="utf-8"))
    config["articles"][0]["title"] = printed_title
    config["articles"][0]["date"] = ""
    config["text_checks"] = [
        {"page": 1, "contains": first_paragraph[0]},
        {"page": 1, "contains": second_paragraph[1]},
    ]
    book.config.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    _build_and_validate(book.config)

    with zipfile.ZipFile(book.output_epub) as archive:
        article = ET.fromstring(archive.read("EPUB/article-001.xhtml"))
    namespace = {"x": "http://www.w3.org/1999/xhtml"}
    paragraphs = [
        "".join(element.itertext()) for element in article.findall(".//x:p", namespace)
    ]
    assert "".join(first_paragraph) in paragraphs
    assert "".join(second_paragraph) in paragraphs


def test_v2_exclusion_boxes_keep_side_text_and_remove_visual_ocr(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    page_path = book.page_text[0]
    page = json.loads(page_path.read_text(encoding="utf-8"))
    for line in page["lines"]:
        if line["text"] == book.pre_visual_text:
            line.update(x0=60, x1=305, y0=190, y1=212)
        elif line["text"] == book.forbidden_text:
            line.update(x0=375, x1=465, y0=270, y1=292)
        elif line["text"] == book.post_visual_text:
            line.update(x0=60, x1=305, y0=300, y1=322)
    caption_ocr = "右侧图注 OCR 泄漏"
    page["lines"].append(
        {"text": caption_ocr, "x0": 355, "x1": 510, "y0": 448, "y1": 470}
    )
    page_path.write_text(json.dumps(page, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    config = json.loads(book.config.read_text(encoding="utf-8"))
    config["schema_version"] = 2
    visual = config["visuals"][0]
    visual.pop("region")
    visual["text_exclusion_boxes"] = [
        [340, 180, 550, 430],
        [350, 438, 520, 478],
    ]
    visual["anchor_y"] = 438
    config["forbidden_text"].append(caption_ocr)
    book.config.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    build = _run_cli(BUILD_SCRIPT, book.config)
    assert build.returncode == 0, build.stdout + build.stderr
    validate = _run_cli(VALIDATE_SCRIPT, book.config)
    assert validate.returncode == 0, validate.stdout + validate.stderr

    text = book.output_txt.read_text(encoding="utf-8")
    assert book.pre_visual_text in text
    assert book.post_visual_text in text
    assert book.forbidden_text not in text
    assert caption_ocr not in text


def test_v1_and_v2_visual_configs_have_equivalent_text_order_and_navigation(
    tmp_path: Path,
) -> None:
    legacy_book = create_end_to_end_book(tmp_path / "legacy")
    modern_book = create_end_to_end_book(tmp_path / "modern")
    for book in (legacy_book, modern_book):
        config = json.loads(book.config.read_text(encoding="utf-8"))
        second_visual = dict(config["visuals"][0])
        second_visual.update(
            id="figure-002",
            caption="第二张测试示意图",
        )
        second_visual.pop("candidate_id")
        second_visual["page"] = 2
        config["visuals"].append(second_visual)
        book.config.write_text(
            json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    legacy_config_text = legacy_book.config.read_text(encoding="utf-8")

    modern_config = json.loads(modern_book.config.read_text(encoding="utf-8"))
    modern_config["schema_version"] = 2
    for visual in modern_config["visuals"]:
        top, bottom = visual.pop("region")
        visual["text_exclusion_boxes"] = [[0, top, 600, bottom]]
        visual["anchor_y"] = top
    modern_book.config.write_text(
        json.dumps(modern_config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    _build_and_validate(legacy_book.config)
    _build_and_validate(modern_book.config)

    assert legacy_book.config.read_text(encoding="utf-8") == legacy_config_text
    assert legacy_book.output_txt.read_text(encoding="utf-8") == modern_book.output_txt.read_text(
        encoding="utf-8"
    )
    with zipfile.ZipFile(legacy_book.output_epub) as legacy_archive:
        with zipfile.ZipFile(modern_book.output_epub) as modern_archive:
            for name in ("EPUB/article-001.xhtml", "EPUB/nav.xhtml"):
                assert legacy_archive.read(name) == modern_archive.read(name)
            legacy_ncx = legacy_archive.read("EPUB/toc.ncx").decode("utf-8")
            modern_ncx = modern_archive.read("EPUB/toc.ncx").decode("utf-8")
            normalize_uid = lambda value: re.sub(
                r"urn:uuid:[^<']+", "urn:uuid:normalized", value
            )
            assert normalize_uid(legacy_ncx) == normalize_uid(modern_ncx)
            article = legacy_archive.read("EPUB/article-001.xhtml").decode("utf-8")
            assert re.findall(r"<figure id=['\"]([^'\"]+)", article) == [
                "figure-001",
                "figure-002",
            ]


def test_build_and_validate_reject_missing_v2_anchor_at_the_same_config_boundary(
    tmp_path: Path,
) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = _v2_config(book)
    config["visuals"][0].pop("anchor_y")
    book.config.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    build = _run_cli(BUILD_SCRIPT, book.config)
    validate = _run_cli(VALIDATE_SCRIPT, book.config)
    build_output = build.stdout + build.stderr
    validate_output = validate.stdout + validate.stderr
    assert build.returncode != 0
    assert validate.returncode != 0
    assert "anchor_y" in build_output
    assert "anchor_y" in validate_output


def test_same_page_visuals_use_anchor_and_order_for_stable_insertion(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = _v2_config(book)
    first = config["visuals"][0]
    first.update(id="figure-late", caption="后插入视觉", anchor_y=438, order=20)
    second = dict(first)
    second.update(id="figure-early", caption="先插入视觉", order=10)
    second.pop("candidate_id", None)
    config["visuals"] = [first, second]
    book.config.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    _build_and_validate(book.config)

    with zipfile.ZipFile(book.output_epub) as archive:
        article = archive.read("EPUB/article-001.xhtml").decode("utf-8")
    assert re.findall(r"<figure id=['\"]([^'\"]+)", article) == [
        "figure-early",
        "figure-late",
    ]


def test_same_page_visuals_are_sorted_by_anchor_before_config_order(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = _v2_config(book)
    first = config["visuals"][0]
    first.update(id="figure-late", caption="锚点较后的视觉", anchor_y=500)
    second = dict(first)
    second.update(id="figure-early", caption="锚点较前的视觉", anchor_y=200)
    second.pop("candidate_id", None)
    config["visuals"] = [first, second]
    book.config.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    _build_and_validate(book.config)

    with zipfile.ZipFile(book.output_epub) as archive:
        article = archive.read("EPUB/article-001.xhtml").decode("utf-8")
    assert re.findall(r"<figure id=['\"]([^'\"]+)", article) == [
        "figure-early",
        "figure-late",
    ]


def test_exclusion_box_uses_left_top_inclusive_and_right_bottom_exclusive_edges(
    tmp_path: Path,
) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    page_path = book.page_text[0]
    page = json.loads(page_path.read_text(encoding="utf-8"))
    left_edge_text = "左边界命中的 OCR 应排除"
    top_edge_text = "上边界命中的 OCR 应排除"
    right_edge_text = "右边界相切的 OCR 应保留"
    bottom_edge_text = "下边界相切的 OCR 应保留"
    page["lines"].extend(
        [
            {"text": left_edge_text, "x0": 90, "x1": 110, "y0": 370, "y1": 390},
            {"text": top_edge_text, "x0": 190, "x1": 210, "y0": 290, "y1": 310},
            {"text": right_edge_text, "x0": 490, "x1": 510, "y0": 370, "y1": 390},
            {"text": bottom_edge_text, "x0": 190, "x1": 210, "y0": 490, "y1": 510},
        ]
    )
    page_path.write_text(json.dumps(page, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    config = _v2_config(book)
    visual = config["visuals"][0]
    visual["text_exclusion_boxes"] = [[100, 300, 500, 500]]
    visual["anchor_y"] = 520
    config["forbidden_text"].extend([left_edge_text, top_edge_text])
    book.config.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    _build_and_validate(book.config)

    text = book.output_txt.read_text(encoding="utf-8")
    assert left_edge_text not in text
    assert top_edge_text not in text
    assert right_edge_text in text
    assert bottom_edge_text in text
    assert book.forbidden_text not in text


def test_region_and_exclusion_boxes_are_rejected_as_ambiguous(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = _v2_config(book)
    visual = config["visuals"][0]
    visual["region"] = [300, 520]

    _assert_config_rejected(book, config, "both region and text_exclusion_boxes")


def test_v2_visual_requires_at_least_one_exclusion_box(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = _v2_config(book)
    config["visuals"][0]["text_exclusion_boxes"] = []

    _assert_config_rejected(book, config, "at least one box")


def test_v2_visual_rejects_inverted_exclusion_box(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = _v2_config(book)
    config["visuals"][0]["text_exclusion_boxes"] = [[500, 430, 340, 300]]

    _assert_config_rejected(book, config, "0 <= left < right")


def test_v2_visual_rejects_exclusion_box_outside_page_bounds(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = _v2_config(book)
    config["visuals"][0]["text_exclusion_boxes"] = [[340, 180, 601, 430]]

    _assert_config_rejected(book, config, "0 <= left < right")


def test_v2_visual_rejects_page_that_is_missing_from_manifest(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = _v2_config(book)
    config["visuals"][0]["page"] = 99

    _assert_config_rejected(book, config, "visual page does not exist")


def test_v2_visual_rejects_non_finite_geometry_values(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = _v2_config(book)
    config["visuals"][0]["text_exclusion_boxes"] = [[340, float("nan"), 550, 430]]

    _assert_config_rejected(book, config, "finite number")


def test_v2_visual_rejects_a_single_exclusion_box_over_75_percent_of_page(
    tmp_path: Path,
) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = _v2_config(book)
    config["visuals"][0]["text_exclusion_boxes"] = [[0, 0, 600, 601]]

    _assert_config_rejected(book, config, "more than 75%")


def test_v2_visual_accepts_an_exclusion_box_covering_exactly_75_percent(
    tmp_path: Path,
) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = _v2_config(book)
    config["visuals"][0]["text_exclusion_boxes"] = [[0, 0, 600, 600]]
    config["text_checks"] = []
    config["forbidden_text"] = []
    book.config.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    _build_and_validate(book.config)


def test_manifest_page_dimensions_are_the_shared_geometry_source(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = _v2_config(book)
    page_payload = json.loads(book.page_text[0].read_text(encoding="utf-8"))
    page_payload["pdf_width"] = 500
    book.page_text[0].write_text(
        json.dumps(page_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    book.config.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    _build_and_validate(book.config)


def test_legacy_full_page_region_remains_accepted_as_compatibility_frame(
    tmp_path: Path,
) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = json.loads(book.config.read_text(encoding="utf-8"))
    config["visuals"][0]["region"] = [0, 800]
    config["text_checks"] = []
    config["forbidden_text"] = []
    book.config.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    _build_and_validate(book.config)


def test_legacy_visual_keeps_accepting_an_empty_caption(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = json.loads(book.config.read_text(encoding="utf-8"))
    config["visuals"][0]["caption"] = ""
    book.config.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    _build_and_validate(book.config)


def test_disabled_visual_is_ignored_by_geometry_and_epub_validation(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = _v2_config(book)
    config["visuals"].append(
        {
            "enabled": False,
            "id": "INVALID ID",
            "page": 999,
            "caption": "禁用视觉不应进入 EPUB",
        }
    )
    book.config.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    _build_and_validate(book.config)

    with zipfile.ZipFile(book.output_epub) as archive:
        article = archive.read("EPUB/article-001.xhtml").decode("utf-8")
    assert "禁用视觉不应进入 EPUB" not in article
    assert re.findall(r"<figure id=['\"]([^'\"]+)", article) == ["figure-001"]


def test_unknown_schema_version_is_rejected_by_both_cli_boundaries(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = _v2_config(book)
    config["schema_version"] = 3

    _assert_config_rejected(book, config, "schema_version must be 1 or 2")


def test_visual_kind_must_be_a_string_at_both_cli_boundaries(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = _v2_config(book)
    config["visuals"][0]["kind"] = []

    _assert_config_rejected(book, config, "invalid visual kind")


def test_v2_visual_rejects_non_numeric_order(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = _v2_config(book)
    config["visuals"][0]["order"] = "first"

    _assert_config_rejected(book, config, "order must be a positive integer")


def test_v2_visuals_reject_duplicate_order_at_same_page_and_anchor(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = _v2_config(book)
    first = config["visuals"][0]
    first.update(id="figure-first", anchor_y=438, order=10)
    second = dict(first)
    second.update(id="figure-second", caption="重复顺序视觉")
    second.pop("candidate_id", None)
    config["visuals"] = [first, second]

    _assert_config_rejected(book, config, "duplicate order")


def test_v2_visual_rejects_bool_order(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = _v2_config(book)
    config["visuals"][0]["order"] = True

    _assert_config_rejected(book, config, "order must be a positive integer")


def test_v2_visual_rejects_zero_order(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = _v2_config(book)
    config["visuals"][0]["order"] = 0

    _assert_config_rejected(book, config, "order must be a positive integer")


def test_v2_visual_rejects_negative_order(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = _v2_config(book)
    config["visuals"][0]["order"] = -1

    _assert_config_rejected(book, config, "order must be a positive integer")


def test_v2_visual_rejects_fractional_order(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = _v2_config(book)
    config["visuals"][0]["order"] = 1.5

    _assert_config_rejected(book, config, "order must be a positive integer")


def test_v2_visual_rejects_anchor_outside_page(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = _v2_config(book)
    config["visuals"][0]["anchor_y"] = 801

    _assert_config_rejected(book, config, "anchor_y must be within the page")
