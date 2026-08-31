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
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from support.end_to_end_book import EndToEndBook, create_end_to_end_book


REPO_ROOT = TESTS_DIR.parent
BUILD_SCRIPT = (
    REPO_ROOT
    / "skills"
    / "document-processing"
    / "scan-pdf-to-text-epub"
    / "scripts"
    / "build_epub.py"
)
XHTML_NAMESPACE = {"x": "http://www.w3.org/1999/xhtml"}


def _runtime_python() -> str:
    for variable in ("SCAN_PDF_EPUB_PYTHON", "PYTHON"):
        value = os.environ.get(variable)
        if value:
            return value
    return sys.executable


def _line(text: str, x0: int, y0: int) -> dict[str, object]:
    return {"text": text, "x0": x0, "y0": y0, "x1": 520, "y1": y0 + 22}


def _prepare_book(
    root: Path,
    previous_page_text: str,
    next_page_lines: list[dict[str, object]],
) -> EndToEndBook:
    book = create_end_to_end_book(root)
    page_one = json.loads(book.page_text[0].read_text(encoding="utf-8"))
    page_two = json.loads(book.page_text[1].read_text(encoding="utf-8"))
    page_one["lines"] = [_line(previous_page_text, 80, 150)]
    page_two["lines"] = next_page_lines
    book.page_text[0].write_text(
        json.dumps(page_one, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    book.page_text[1].write_text(
        json.dumps(page_two, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    config = json.loads(book.config.read_text(encoding="utf-8"))
    config["content_end_page"] = 2
    config["visuals"] = []
    config["text_checks"] = []
    config["forbidden_text"] = []
    article = config["articles"][0]
    article.update(
        title="跨页段落测试",
        date="",
        start_page=1,
        end_page=2,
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
        pytest.fail(f"could not start EPUB build CLI: {error}")
    assert result.returncode == 0, result.stdout + result.stderr


def _article_paragraphs(book: EndToEndBook) -> list[ET.Element]:
    with zipfile.ZipFile(book.output_epub) as archive:
        article = ET.fromstring(archive.read("EPUB/article-001.xhtml"))
    return [
        element
        for element in article.findall(".//x:p", XHTML_NAMESPACE)
        if element.attrib.get("class") != "article-date"
    ]


def _element_text(element: ET.Element) -> str:
    return "".join(element.itertext())


def _pagebreaks(element: ET.Element) -> list[ET.Element]:
    return [
        child
        for child in element.findall(".//x:span", XHTML_NAMESPACE)
        if child.attrib.get("class") == "pagebreak"
    ]


def test_baseline_page_start_continues_paragraph_and_keeps_pagebreaks_inside_it(
    tmp_path: Path,
) -> None:
    previous = "前页正文内容将在下一页继续完成这一段，"
    continuation = "下一页正文继续完成前页尚未结束的段落。"
    book = _prepare_book(
        tmp_path / "book",
        previous,
        [_line(continuation, 80, 150)],
    )

    _build(book)

    paragraphs = _article_paragraphs(book)
    assert [_element_text(paragraph) for paragraph in paragraphs] == [
        previous + continuation
    ]
    assert len(_pagebreaks(paragraphs[0])) == 2


def test_indented_page_start_begins_new_paragraph_after_unfinished_previous_page(
    tmp_path: Path,
) -> None:
    previous = "前页正文内容将在下一页继续完成这一段，"
    new_paragraph_first = "下一页新段落的首行明确带有缩进，"
    new_paragraph_second = "新段落的后续正文内容在本页继续，"
    new_paragraph_third = "并在保持正文基线的第三行结束。"
    book = _prepare_book(
        tmp_path / "book",
        previous,
        [
            _line(new_paragraph_first, 120, 150),
            _line(new_paragraph_second, 80, 180),
            _line(new_paragraph_third, 80, 210),
        ],
    )

    _build(book)

    paragraphs = _article_paragraphs(book)
    assert [_element_text(paragraph) for paragraph in paragraphs] == [
        previous,
        new_paragraph_first + new_paragraph_second + new_paragraph_third,
    ]
    assert len(_pagebreaks(paragraphs[0])) == 1
    assert len(_pagebreaks(paragraphs[1])) == 1
