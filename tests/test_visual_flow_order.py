from __future__ import annotations

import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from support.end_to_end_book import create_end_to_end_book


BUILD_SCRIPT = (
    REPO_ROOT
    / "skills"
    / "document-processing"
    / "scan-pdf-to-text-epub"
    / "scripts"
    / "build_epub.py"
)
XHTML_NAMESPACE = {"x": "http://www.w3.org/1999/xhtml"}
XHTML_P = "{http://www.w3.org/1999/xhtml}p"
XHTML_FIGURE = "{http://www.w3.org/1999/xhtml}figure"


def _runtime_python() -> str:
    for variable in ("SCAN_PDF_EPUB_PYTHON", "PYTHON"):
        value = os.environ.get(variable)
        if value:
            return value
    return sys.executable


def _line(text: str, x0: int, y0: int, x1: int) -> dict[str, object]:
    return {"text": text, "x0": x0, "y0": y0, "x1": x1, "y1": y0 + 22}


def _prepare_book(root: Path, visual_id: str, visual_x0: int) -> tuple[Path, list[str]]:
    book = create_end_to_end_book(root)
    left_x0, left_x1 = 60, 270
    right_x0, right_x1 = 330, 540
    body_lines = [
        _line("左栏视觉前第一行正文。", left_x0, 140, left_x1),
        _line("左栏视觉前第二行正文。", left_x0, 190, left_x1),
        _line("左栏视觉后第一行正文。", left_x0, 350, left_x1),
        _line("左栏视觉后第二行正文。", left_x0, 400, left_x1),
        _line("右栏视觉前第一行正文。", right_x0, 140, right_x1),
        _line("右栏视觉前第二行正文。", right_x0, 190, right_x1),
        _line("右栏视觉后第一行正文。", right_x0, 350, right_x1),
        _line("右栏视觉后第二行正文。", right_x0, 400, right_x1),
    ]
    page_path = book.page_text[0]
    page = json.loads(page_path.read_text(encoding="utf-8"))
    page["lines"] = body_lines
    page_path.write_text(
        json.dumps(page, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    config = json.loads(book.config.read_text(encoding="utf-8"))
    config.update(
        schema_version=2,
        content_end_page=1,
        running_headers=[],
        text_checks=[],
        forbidden_text=[],
    )
    article = config["articles"][0]
    article.update(
        title="双栏视觉顺序测试",
        date="",
        start_page=1,
        end_page=1,
        strip_opening=False,
    )
    config["visuals"] = [
        {
            "candidate_id": "visual-001",
            "enabled": True,
            "id": visual_id,
            "kind": "figure",
            "page": 1,
            "caption": f"合成视觉 {visual_id}",
            "crop": [visual_x0, 280, visual_x0 + 210, 430],
            "text_exclusion_boxes": [[visual_x0, 280, visual_x0 + 210, 330]],
            "anchor_y": 300,
        }
    ]
    book.config.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return book.output_epub, [line["text"] for line in body_lines]


def _build(config: Path) -> None:
    command = [_runtime_python(), str(BUILD_SCRIPT), str(config)]
    try:
        result = subprocess.run(
            command,
            cwd=REPO_ROOT,
            capture_output=True,
            check=False,
            encoding="utf-8",
            errors="replace",
            text=True,
        )
    except OSError as error:
        pytest.fail(f"could not start public EPUB build CLI: {error}")
    assert result.returncode == 0, result.stdout + result.stderr


def _direct_content(epub: Path) -> list[str]:
    with zipfile.ZipFile(epub) as archive:
        article = ET.fromstring(archive.read("EPUB/article-001.xhtml"))
    article_element = article.find(".//x:article", XHTML_NAMESPACE)
    assert article_element is not None
    return [
        (
            f"visual:{child.attrib['id']}"
            if child.tag == XHTML_FIGURE
            else "".join(child.itertext())
        )
        for child in list(article_element)
        if child.tag == XHTML_FIGURE
        or (child.tag == XHTML_P and child.attrib.get("class") != "article-date")
    ]


def _assert_body_is_preserved(content: list[str], body_lines: list[str]) -> None:
    body_content = "".join(
        item for item in content if not item.startswith("visual:")
    )
    assert len(body_content) == sum(len(line) for line in body_lines)
    assert all(body_content.count(line) == 1 for line in body_lines)


def _add_spanning_visual(root: Path, local_anchor_y: int) -> Path:
    config_path = root / "book-config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    local_visual = config["visuals"][0]
    local_visual["anchor_y"] = local_anchor_y
    spanning_visual = dict(local_visual)
    spanning_visual.update(
        id="spanning",
        caption="合成跨栏视觉",
        crop=[80, 280, 520, 430],
        text_exclusion_boxes=[[80, 280, 520, 330]],
        anchor_y=300,
    )
    spanning_visual.pop("candidate_id", None)
    config["visuals"].append(spanning_visual)
    config_path.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return config_path


def _add_middle_spanning_text(root: Path) -> str:
    text = "跨栏过渡说明。"
    page_path = root / "pages" / "page-001.json"
    page = json.loads(page_path.read_text(encoding="utf-8"))
    page["lines"].append(_line(text, 50, 270, 550))
    page_path.write_text(
        json.dumps(page, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return text


def test_left_column_visual_completes_left_column_before_right_column(
    tmp_path: Path,
) -> None:
    epub, body_lines = _prepare_book(tmp_path / "left-visual", "left", 80)
    _build(tmp_path / "left-visual" / "book-config.json")

    content = _direct_content(epub)
    _assert_body_is_preserved(content, body_lines)
    assert content == [
        "左栏视觉前第一行正文。",
        "左栏视觉前第二行正文。",
        "visual:left",
        "左栏视觉后第一行正文。",
        "左栏视觉后第二行正文。",
        "右栏视觉前第一行正文。",
        "右栏视觉前第二行正文。",
        "右栏视觉后第一行正文。",
        "右栏视觉后第二行正文。",
    ]


def test_left_column_visual_stays_in_upper_region_before_spanning_visual(
    tmp_path: Path,
) -> None:
    root = tmp_path / "mixed-upper"
    epub, body_lines = _prepare_book(root, "left", 80)
    config = _add_spanning_visual(root, local_anchor_y=180)
    _build(config)

    content = _direct_content(epub)
    _assert_body_is_preserved(content, body_lines)
    assert content == [
        "左栏视觉前第一行正文。",
        "visual:left",
        "左栏视觉前第二行正文。",
        "右栏视觉前第一行正文。",
        "右栏视觉前第二行正文。",
        "visual:spanning",
        "左栏视觉后第一行正文。",
        "左栏视觉后第二行正文。",
        "右栏视觉后第一行正文。",
        "右栏视觉后第二行正文。",
    ]


def test_right_column_visual_stays_in_lower_region_after_spanning_visual(
    tmp_path: Path,
) -> None:
    root = tmp_path / "mixed-lower"
    epub, body_lines = _prepare_book(root, "right", 310)
    config = _add_spanning_visual(root, local_anchor_y=380)
    _build(config)

    content = _direct_content(epub)
    _assert_body_is_preserved(content, body_lines)
    assert content == [
        "左栏视觉前第一行正文。",
        "左栏视觉前第二行正文。",
        "右栏视觉前第一行正文。",
        "右栏视觉前第二行正文。",
        "visual:spanning",
        "左栏视觉后第一行正文。",
        "左栏视觉后第二行正文。",
        "右栏视觉后第一行正文。",
        "visual:right",
        "右栏视觉后第二行正文。",
    ]


def test_right_column_visual_is_ordered_inside_right_column_after_left_column(
    tmp_path: Path,
) -> None:
    epub, body_lines = _prepare_book(tmp_path / "right-visual", "right", 310)
    _build(tmp_path / "right-visual" / "book-config.json")

    content = _direct_content(epub)
    _assert_body_is_preserved(content, body_lines)
    assert content == [
        "左栏视觉前第一行正文。",
        "左栏视觉前第二行正文。",
        "左栏视觉后第一行正文。",
        "左栏视觉后第二行正文。",
        "右栏视觉前第一行正文。",
        "右栏视觉前第二行正文。",
        "visual:right",
        "右栏视觉后第一行正文。",
        "右栏视觉后第二行正文。",
    ]


def test_gutter_visual_fallback_uses_full_page_vertical_order(
    tmp_path: Path,
) -> None:
    root = tmp_path / "gutter-visual"
    epub, _ = _prepare_book(root, "gutter", 200)
    body_lines = [
        "右栏上方正文。",
        "左栏上方正文。",
        "右栏下方正文。",
        "左栏下方正文。",
    ]
    page_path = root / "pages" / "page-001.json"
    page = json.loads(page_path.read_text(encoding="utf-8"))
    page["lines"] = [
        _line(body_lines[0], 420, 90, 540),
        _line(body_lines[1], 60, 100, 180),
        _line(body_lines[2], 420, 200, 540),
        _line(body_lines[3], 60, 210, 180),
    ]
    page_path.write_text(
        json.dumps(page, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    config_path = root / "book-config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["visuals"][0].update(
        crop=[200, 120, 400, 180],
        text_exclusion_boxes=[[200, 120, 400, 180]],
        anchor_y=150,
    )
    config_path.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    _build(config_path)

    content = _direct_content(epub)
    _assert_body_is_preserved(content, body_lines)
    assert content == [
        "右栏上方正文。",
        "左栏上方正文。",
        "visual:gutter",
        "右栏下方正文。",
        "左栏下方正文。",
    ]


def test_column_visual_stays_in_its_vertical_region_after_spanning_text(
    tmp_path: Path,
) -> None:
    root = tmp_path / "spanning-text-region"
    epub, body_lines = _prepare_book(root, "right", 310)
    spanning_text = _add_middle_spanning_text(root)
    body_lines.append(spanning_text)
    config_path = root / "book-config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["visuals"][0]["anchor_y"] = 380
    config_path.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    _build(config_path)

    content = _direct_content(epub)
    _assert_body_is_preserved(content, body_lines)
    assert content == [
        "左栏视觉前第一行正文。",
        "左栏视觉前第二行正文。",
        "右栏视觉前第一行正文。",
        "右栏视觉前第二行正文。",
        spanning_text,
        "左栏视觉后第一行正文。",
        "左栏视觉后第二行正文。",
        "右栏视觉后第一行正文。",
        "visual:right",
        "右栏视觉后第二行正文。",
    ]
