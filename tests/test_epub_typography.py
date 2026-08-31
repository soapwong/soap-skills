from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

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
XHTML = "{http://www.w3.org/1999/xhtml}"

if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from support.end_to_end_book import EndToEndBook, create_end_to_end_book


def _runtime_python() -> str:
    for variable in ("SCAN_PDF_EPUB_PYTHON", "PYTHON"):
        value = os.environ.get(variable)
        if value:
            return value
    return sys.executable


def _run_build(book: EndToEndBook) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_runtime_python(), str(BUILD_SCRIPT), str(book.config)],
        cwd=REPO_ROOT,
        capture_output=True,
        check=False,
        encoding="utf-8",
        errors="replace",
        text=True,
    )


def _write_config(book: EndToEndBook, config: dict[str, object]) -> None:
    book.config.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _read_member(book: EndToEndBook, name: str) -> bytes:
    with zipfile.ZipFile(book.output_epub) as archive:
        return archive.read(name)


def _rule(css: str, selector: str) -> str:
    match = re.search(
        rf"(?m)^[ \t]*{re.escape(selector)}\s*\{{(?P<body>[^}}]*)\}}",
        css,
    )
    assert match is not None, f"missing CSS rule: {selector}"
    return match.group("body")


def test_chinese_reflow_css_has_stable_reading_contract(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")

    result = _run_build(book)

    assert result.returncode == 0, result.stdout + result.stderr
    css = _read_member(book, "EPUB/style.css").decode("utf-8")
    body = _rule(css, "body")
    paragraph = _rule(css, "p")
    article = _rule(css, "article")

    assert "line-height: 1.75;" in body
    assert "line-break: strict;" in body
    assert "word-break: normal;" in body
    assert "overflow-wrap: anywhere;" in body
    assert "word-wrap: break-word;" in body
    assert "text-align: justify;" in paragraph
    assert "text-justify: inter-ideograph;" in paragraph
    assert "text-indent: 2em;" in paragraph
    assert "widows: 3;" in paragraph
    assert "orphans: 3;" in paragraph
    assert "widows: 3;" in article
    assert "orphans: 3;" in article
    assert "letter-spacing" not in css.lower()
    assert "@font-face" not in css.lower()
    assert "@import" not in css.lower()
    assert "url(" not in css.lower()

    heading = _rule(css, "h1, h2, h3, h4, h5, h6")
    assert "text-indent: 0;" in heading
    assert "break-after: avoid-page;" in heading
    assert "page-break-after: avoid;" in heading
    assert "break-inside: avoid-page;" in heading
    assert "page-break-inside: avoid;" in heading

    non_body_text = _rule(
        css,
        ".article-date, .contents, .contents *, .toc, .toc *, .provenance-note, .visual figcaption, .title-page p",
    )
    assert "text-indent: 0;" in non_body_text
    assert "text-indent: 0;" in _rule(css, ".visual figcaption")

    visual = _rule(css, "figure, table, .visual")
    assert "break-inside: avoid-page;" in visual
    assert "page-break-inside: avoid;" in visual
    assert ".pagebreak {" in css
    assert "display: none;" in _rule(css, ".pagebreak")

    article_xhtml = ET.fromstring(_read_member(book, "EPUB/article-001.xhtml"))
    article_body = article_xhtml.find(f"{XHTML}body/{XHTML}article")
    assert article_body is not None
    assert article_body.find(f"{XHTML}h1") is not None
    assert article_body.find(f"{XHTML}p[@class='article-date']") is not None
    assert article_body.find(f".//{XHTML}figcaption") is not None

    nav_xhtml = ET.fromstring(_read_member(book, "EPUB/nav.xhtml"))
    toc = nav_xhtml.find(f"{XHTML}body/{XHTML}nav")
    assert toc is not None
    assert toc.attrib.get("class") == "toc"


@pytest.mark.parametrize("cover_source", ["page", "file"])
def test_visible_cover_has_explicit_layout_class_and_contained_image(
    tmp_path: Path, cover_source: str
) -> None:
    book = create_end_to_end_book(tmp_path / cover_source)
    config = json.loads(book.config.read_text(encoding="utf-8"))
    if cover_source == "page":
        config["publication"]["cover"] = {
            "source": {"kind": "page", "page": 1, "crop": [0, 0, 600, 800]},
            "visible": True,
        }
    else:
        cover_path = book.root / "source-cover.png"
        cover_path.write_bytes(book.page_images[0].read_bytes())
        config["publication"]["cover"] = {
            "source": {"kind": "file", "path": cover_path.name},
            "visible": True,
        }
    _write_config(book, config)

    result = _run_build(book)

    assert result.returncode == 0, result.stdout + result.stderr
    cover_xhtml = ET.fromstring(_read_member(book, "EPUB/cover.xhtml"))
    body = cover_xhtml.find(f"{XHTML}body")
    assert body is not None
    assert body.attrib.get("class") == "cover-page"
    image = body.find(f"{XHTML}img")
    assert image is not None
    assert image.attrib.get("class") == "cover-image"
    assert image.attrib.get("alt") == "最小端到端测试封面"

    css = _read_member(book, "EPUB/style.css").decode("utf-8")
    cover_page = _rule(css, "body.cover-page")
    cover_image = _rule(css, ".cover-page .cover-image")
    assert "margin: 0;" in cover_page
    assert "padding: 0;" in cover_page
    assert "overflow: hidden;" in cover_page
    assert "max-width: 100%;" in cover_image
    assert "max-height: 100vh;" in cover_image
    assert "object-fit: contain;" in cover_image


def test_typography_keeps_txt_and_css_bytes_stable_across_output_paths(
    tmp_path: Path,
) -> None:
    book = create_end_to_end_book(tmp_path / "book")

    first = _run_build(book)
    assert first.returncode == 0, first.stdout + first.stderr
    first_txt = book.output_txt.read_bytes()
    first_css = _read_member(book, "EPUB/style.css")

    config = json.loads(book.config.read_text(encoding="utf-8"))
    second_epub = book.root / "another-output" / "book.epub"
    second_txt = book.root / "another-output" / "book.txt"
    config["output_epub"] = str(second_epub)
    config["output_txt"] = str(second_txt)
    _write_config(book, config)

    second = _run_build(book)
    assert second.returncode == 0, second.stdout + second.stderr
    assert second_txt.read_bytes() == first_txt
    with zipfile.ZipFile(second_epub) as archive:
        assert archive.read("EPUB/style.css") == first_css
