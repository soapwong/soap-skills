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

from support.end_to_end_book import EndToEndBook, create_end_to_end_book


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
XHTML_H2 = "{http://www.w3.org/1999/xhtml}h2"


def _runtime_python() -> str:
    for variable in ("SCAN_PDF_EPUB_PYTHON", "PYTHON"):
        value = os.environ.get(variable)
        if value:
            return value
    return sys.executable


def _line(
    text: str,
    *,
    x0: int,
    y0: int,
    x1: int = 520,
    height: int = 22,
) -> dict[str, object]:
    return {"text": text, "x0": x0, "y0": y0, "x1": x1, "y1": y0 + height}


def _prepare_book(root: Path, lines: list[dict[str, object]]) -> EndToEndBook:
    book = create_end_to_end_book(root)
    page = json.loads(book.page_text[0].read_text(encoding="utf-8"))
    page["lines"] = lines
    book.page_text[0].write_text(
        json.dumps(page, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    config = json.loads(book.config.read_text(encoding="utf-8"))
    config.update(
        content_end_page=1,
        running_headers=[],
        visuals=[],
        text_checks=[],
        forbidden_text=[],
    )
    config["articles"][0].update(
        title="几何标题测试",
        date="",
        start_page=1,
        end_page=1,
        strip_opening=False,
    )
    book.config.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return book


def _build(book: EndToEndBook) -> None:
    command = [_runtime_python(), str(BUILD_SCRIPT), str(book.config)]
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


def _article_text_elements(epub: Path) -> list[ET.Element]:
    with zipfile.ZipFile(epub) as archive:
        article = ET.fromstring(archive.read("EPUB/article-001.xhtml"))
    article_element = article.find(".//x:article", XHTML_NAMESPACE)
    assert article_element is not None
    return [
        element
        for element in list(article_element)
        if element.tag in {XHTML_P, XHTML_H2}
        and element.attrib.get("class") != "article-date"
    ]


def _element_text(element: ET.Element) -> str:
    return "".join(element.itertext())


def _assert_text_once(elements: list[ET.Element], lines: list[str]) -> None:
    rendered = "".join(_element_text(element) for element in elements)
    expected = "".join(lines)
    assert rendered == expected
    for line in lines:
        assert rendered.count(line) == 1


def test_short_unpunctuated_baseline_line_stays_in_body_paragraph(
    tmp_path: Path,
) -> None:
    lines = [
        _line("前段正文正在继续阅读，", x0=80, y0=180),
        _line("短行正文继续", x0=80, y0=210),
        _line("后段正文在此结束。", x0=80, y0=240),
    ]
    book = _prepare_book(tmp_path / "same-baseline", lines)

    _build(book)

    elements = _article_text_elements(book.output_epub)
    assert [element.tag for element in elements] == [XHTML_P]
    assert [_element_text(element) for element in elements] == [
        "前段正文正在继续阅读，短行正文继续后段正文在此结束。"
    ]
    _assert_text_once(elements, [line["text"] for line in lines])


def test_centered_taller_spaced_line_becomes_heading(
    tmp_path: Path,
) -> None:
    lines = [
        _line("前面的正文正在页面中继续展开阅读，", x0=80, y0=170),
        _line(
            "这是一个超过旧阈值的居中独立标题测试行",
            x0=145,
            y0=260,
            x1=455,
            height=28,
        ),
        _line("后面的正文继续展开并在这里结束。", x0=80, y0=350),
    ]
    book = _prepare_book(tmp_path / "centered-heading", lines)

    _build(book)

    elements = _article_text_elements(book.output_epub)
    assert [element.tag for element in elements] == [XHTML_P, XHTML_H2, XHTML_P]
    assert [_element_text(element) for element in elements] == [
        "前面的正文正在页面中继续展开阅读，",
        "这是一个超过旧阈值的居中独立标题测试行",
        "后面的正文继续展开并在这里结束。",
    ]
    _assert_text_once(elements, [line["text"] for line in lines])


def test_left_aligned_line_with_large_gaps_becomes_heading(tmp_path: Path) -> None:
    lines = [
        _line("前一段正文仍在继续，", x0=80, y0=140),
        _line("前一段正文在此结束。", x0=80, y0=170),
        _line("左对齐但上下留白明显的小标题", x0=80, x1=300, y0=240),
        _line("后一段正文从这里开始，", x0=80, y0=310),
        _line("后一段正文在这里结束。", x0=80, y0=340),
    ]
    book = _prepare_book(tmp_path / "spaced-left-heading", lines)

    _build(book)

    elements = _article_text_elements(book.output_epub)
    assert [element.tag for element in elements] == [XHTML_P, XHTML_H2, XHTML_P]
    assert [_element_text(element) for element in elements] == [
        "前一段正文仍在继续，前一段正文在此结束。",
        "左对齐但上下留白明显的小标题",
        "后一段正文从这里开始，后一段正文在这里结束。",
    ]
    _assert_text_once(elements, [line["text"] for line in lines])


def test_single_level_arabic_numbered_line_remains_a_heading(tmp_path: Path) -> None:
    lines = [
        _line("编号标题之前的正文结束。", x0=80, y0=180),
        _line("1.第一类情况", x0=80, x1=220, y0=210),
        _line("编号标题之后的正文结束。", x0=80, y0=240),
    ]
    book = _prepare_book(tmp_path / "numbered-heading", lines)

    _build(book)

    elements = _article_text_elements(book.output_epub)
    assert [element.tag for element in elements] == [XHTML_P, XHTML_H2, XHTML_P]
    assert [_element_text(element) for element in elements] == [
        "编号标题之前的正文结束。",
        "1.第一类情况",
        "编号标题之后的正文结束。",
    ]
    _assert_text_once(elements, [line["text"] for line in lines])


def test_prose_beginning_with_ordinal_section_words_stays_in_body(tmp_path: Path) -> None:
    lines = [
        _line("前一段正文在这里结束。", x0=80, y0=180),
        _line("第三篇是正文正在讨论的材料，我们继续分析", x0=100, y0=210),
        _line("并在下一行完成这一段正文。", x0=80, y0=240),
    ]
    book = _prepare_book(tmp_path / "ordinal-prose", lines)

    _build(book)

    elements = _article_text_elements(book.output_epub)
    assert [element.tag for element in elements] == [XHTML_P, XHTML_P]
    assert [_element_text(element) for element in elements] == [
        "前一段正文在这里结束。",
        "第三篇是正文正在讨论的材料，我们继续分析并在下一行完成这一段正文。",
    ]
    _assert_text_once(elements, [line["text"] for line in lines])


def test_spaced_list_continuation_stays_in_body(tmp_path: Path) -> None:
    lines = [
        _line("列表之前的正文在这里结束。", x0=80, y0=150),
        _line("甲基金、乙基金、丙基金、", x0=100, y0=250),
        _line("随后在基线续行完成这段正文。", x0=80, y0=310),
    ]
    book = _prepare_book(tmp_path / "spaced-list", lines)

    _build(book)

    elements = _article_text_elements(book.output_epub)
    assert [element.tag for element in elements] == [XHTML_P, XHTML_P]
    assert [_element_text(element) for element in elements] == [
        "列表之前的正文在这里结束。",
        "甲基金、乙基金、丙基金、随后在基线续行完成这段正文。",
    ]
    _assert_text_once(elements, [line["text"] for line in lines])


def test_isolated_heading_with_internal_separator_remains_heading(
    tmp_path: Path,
) -> None:
    lines = [
        _line("甲类、乙类与丙类", x0=80, x1=260, y0=150),
        _line("标题之后的正文从这里开始，", x0=100, y0=210),
        _line("并在基线续行完成这一段正文。", x0=80, y0=240),
    ]
    book = _prepare_book(tmp_path / "internal-separator-heading", lines)

    _build(book)

    elements = _article_text_elements(book.output_epub)
    assert [element.tag for element in elements] == [XHTML_H2, XHTML_P]
    assert [_element_text(element) for element in elements] == [
        "甲类、乙类与丙类",
        "标题之后的正文从这里开始，并在基线续行完成这一段正文。",
    ]
    _assert_text_once(elements, [line["text"] for line in lines])


def test_long_spaced_line_with_internal_separator_stays_in_body(
    tmp_path: Path,
) -> None:
    lines = [
        _line(
            "我们分析一段较长的正文内容，其中仍有尚未讲完的部分",
            x0=100,
            y0=150,
        ),
        _line("下一行沿正文基线继续展开，", x0=80, y0=210),
        _line("并在这里完成这一段正文。", x0=80, y0=240),
    ]
    book = _prepare_book(tmp_path / "long-internal-separator-prose", lines)

    _build(book)

    elements = _article_text_elements(book.output_epub)
    assert [element.tag for element in elements] == [XHTML_P]
    assert [_element_text(element) for element in elements] == [
        "我们分析一段较长的正文内容，其中仍有尚未讲完的部分"
        "下一行沿正文基线继续展开，并在这里完成这一段正文。"
    ]
    _assert_text_once(elements, [line["text"] for line in lines])


def test_numbered_list_continuation_stays_in_body(tmp_path: Path) -> None:
    lines = [
        _line("编号正文之前的段落结束。", x0=80, y0=180),
        _line("1.第一类情况仍在正文中，", x0=100, y0=210),
        _line("下一行沿正文基线完成这一项。", x0=80, y0=240),
    ]
    book = _prepare_book(tmp_path / "numbered-list-continuation", lines)

    _build(book)

    elements = _article_text_elements(book.output_epub)
    assert [element.tag for element in elements] == [XHTML_P, XHTML_P]
    assert [_element_text(element) for element in elements] == [
        "编号正文之前的段落结束。",
        "1.第一类情况仍在正文中，下一行沿正文基线完成这一项。",
    ]
    _assert_text_once(elements, [line["text"] for line in lines])
