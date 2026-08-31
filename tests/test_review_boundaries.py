from __future__ import annotations

import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from support.end_to_end_book import EndToEndBook, create_end_to_end_book


TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
BUILD_SCRIPT = (
    REPO_ROOT
    / "skills"
    / "document-processing"
    / "scan-pdf-to-text-epub"
    / "scripts"
    / "build_epub.py"
)
VALIDATE_SCRIPT = (
    REPO_ROOT
    / "skills"
    / "document-processing"
    / "scan-pdf-to-text-epub"
    / "scripts"
    / "validate_epub.py"
)
XHTML_NAMESPACE = {"x": "http://www.w3.org/1999/xhtml"}
XHTML_H1 = "{http://www.w3.org/1999/xhtml}h1"
XHTML_P = "{http://www.w3.org/1999/xhtml}p"
XHTML_ASIDE = "{http://www.w3.org/1999/xhtml}aside"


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


def _write_page_lines(path: Path, lines: list[dict[str, object]]) -> None:
    page = json.loads(path.read_text(encoding="utf-8"))
    page["lines"] = lines
    path.write_text(json.dumps(page, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _configure_text_only_article(
    book: EndToEndBook,
    *,
    title: str,
    date: str = "",
    end_page: int,
    text_checks: list[dict[str, object]],
    note_patterns: list[str],
) -> None:
    config = json.loads(book.config.read_text(encoding="utf-8"))
    config.update(
        content_end_page=end_page,
        running_headers=[],
        visuals=[],
        ignored_visual_candidates=["visual-001"],
        note_patterns=note_patterns,
        text_checks=text_checks,
        forbidden_text=[],
    )
    config["articles"][0].update(
        title=title,
        date=date,
        start_page=1,
        end_page=end_page,
        strip_opening=False,
    )
    book.config.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _run_cli(script: Path, config: Path) -> subprocess.CompletedProcess[str]:
    command = [_runtime_python(), str(script), str(config)]
    result = subprocess.run(
        command,
        cwd=REPO_ROOT,
        capture_output=True,
        check=False,
        encoding="utf-8",
        errors="replace",
        text=True,
    )
    assert result.returncode == 0, (
        f"{subprocess.list2cmdline(command)}\n"
        f"--- stdout ---\n{result.stdout}\n"
        f"--- stderr ---\n{result.stderr}"
    )
    return result


def _build_and_validate(book: EndToEndBook) -> None:
    _run_cli(BUILD_SCRIPT, book.config)
    _run_cli(VALIDATE_SCRIPT, book.config)


def _article(book: EndToEndBook) -> ET.Element:
    with zipfile.ZipFile(book.output_epub) as archive:
        root = ET.fromstring(archive.read("EPUB/article-001.xhtml"))
    article = root.find(".//x:article", XHTML_NAMESPACE)
    assert article is not None
    return article


def _element_text(element: ET.Element) -> str:
    return "".join(element.itertext())


def test_unconfigured_margin_text_is_searchable_once_in_the_body(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    body_before = "正文左侧第一段已经完成。"
    margin_text = "旁栏提示未配置时仍需保留一次"
    body_after = "正文右侧第二段继续完成。"
    _write_page_lines(
        book.page_text[0],
        [
            _line(body_before, x0=80, y0=180),
            _line(margin_text, x0=20, x1=70, y0=210),
            _line(body_after, x0=80, y0=240),
            _line("1", x0=290, x1=310, y0=760),
        ],
    )
    _configure_text_only_article(
        book,
        title="边界保留测试",
        end_page=1,
        text_checks=[
            {"page": 1, "contains": body_before},
            {"page": 1, "contains": margin_text},
            {"page": 1, "contains": body_after},
        ],
        note_patterns=[],
    )

    _build_and_validate(book)

    article = _article(book)
    direct_children = list(article)
    margin_owners = [
        child for child in direct_children if margin_text in _element_text(child)
    ]
    assert [child.tag for child in margin_owners] == [XHTML_P]
    assert not article.findall(".//x:aside", XHTML_NAMESPACE)
    article_text = _element_text(article)
    assert article_text.count(margin_text) == 1
    txt = book.output_txt.read_text(encoding="utf-8")
    assert txt.count(margin_text) == 1
    assert body_before in article_text
    assert body_after in article_text


def test_configured_page_bottom_source_moves_after_title_and_keeps_pagebreaks(
    tmp_path: Path,
) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    body_before = "正文段落在页底来源之前结束。"
    source_note = "资料来源：合成资料甲"
    continuation = "下一页正文在分页后继续完成。"
    _write_page_lines(
        book.page_text[0],
        [
            _line(body_before, x0=80, y0=180),
            _line(source_note, x0=80, y0=730),
            _line("1", x0=290, x1=310, y0=760),
        ],
    )
    _write_page_lines(
        book.page_text[1],
        [
            _line(continuation, x0=80, y0=180),
            _line("2", x0=290, x1=310, y0=760),
        ],
    )
    _configure_text_only_article(
        book,
        title="页底来源边界测试",
        date="2026年8月30日",
        end_page=2,
        text_checks=[
            {"page": 1, "contains": body_before},
            {"page": 2, "contains": continuation},
        ],
        note_patterns=[r"^资料来源：.*$"],
    )

    _build_and_validate(book)

    article = _article(book)
    direct_children = list(article)
    assert direct_children[0].tag == XHTML_H1
    assert direct_children[1].tag == XHTML_P
    assert direct_children[1].attrib.get("class") == "article-date"
    asides = [child for child in direct_children if child.tag == XHTML_ASIDE]
    assert len(asides) == 1
    assert direct_children.index(asides[0]) == 2
    assert _element_text(asides[0]) == f"注：{source_note}"

    paragraphs = [child for child in direct_children if child.tag == XHTML_P]
    paragraph_text = "".join(_element_text(paragraph) for paragraph in paragraphs)
    assert source_note not in paragraph_text
    assert body_before in paragraph_text
    assert continuation in paragraph_text
    assert [
        marker.attrib["id"]
        for marker in article.findall(".//x:span[@class='pagebreak']", XHTML_NAMESPACE)
    ] == ["page-0001", "page-0002"]

    article_text = _element_text(article)
    assert article_text.count(source_note) == 1
    txt = book.output_txt.read_text(encoding="utf-8")
    assert txt.count(source_note) == 1
