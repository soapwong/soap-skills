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
SCRIPTS_DIR = (
    REPO_ROOT
    / "skills"
    / "document-processing"
    / "scan-pdf-to-text-epub"
    / "scripts"
)
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from text_flow import build_page_flow
from support.end_to_end_book import EndToEndBook, create_end_to_end_book


BUILD_SCRIPT = SCRIPTS_DIR / "build_epub.py"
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
    x1: int,
    height: int = 22,
) -> dict[str, object]:
    return {"text": text, "x0": x0, "y0": y0, "x1": x1, "y1": y0 + height}


def _sidebar_scenario_lines() -> list[dict[str, object]]:
    return [
        _line("主栏上段第一行。", x0=80, y0=150, x1=520),
        _line("主栏上段第二行。", x0=80, y0=185, x1=520),
        _line("侧栏第一行。", x0=15, y0=250, x1=60),
        _line("侧栏第二行。", x0=15, y0=274, x1=60),
        _line("主栏下段第一行。", x0=80, y0=360, x1=520),
        _line("主栏下段第二行。", x0=80, y0=395, x1=520),
    ]


def _overlapping_sidebar_scenario_lines() -> list[dict[str, object]]:
    return [
        _line("主体第一行。", x0=80, y0=150, x1=520),
        _line("主体第二行。", x0=80, y0=185, x1=520),
        _line("S1", x0=15, y0=185, x1=60),
        _line("S2", x0=15, y0=209, x1=60),
        _line("主体第三行。", x0=80, y0=220, x1=520),
        _line("主体第四行。", x0=80, y0=255, x1=520),
        _line("主体第五行。", x0=80, y0=290, x1=520),
        _line("主体第六行。", x0=80, y0=325, x1=520),
    ]


def _discontinuous_sidebar_scenario_lines() -> list[dict[str, object]]:
    return [
        _line("主体第一行。", x0=80, y0=100, x1=520),
        _line("主体第二行。", x0=80, y0=170, x1=520),
        _line("主体第三行。", x0=80, y0=240, x1=520),
        _line("主体第四行。", x0=80, y0=310, x1=520),
        _line("主体第五行。", x0=80, y0=380, x1=520),
        _line("主体第六行。", x0=80, y0=450, x1=520),
        _line("S1", x0=15, y0=100, x1=60),
        _line("S2", x0=15, y0=700, x1=60),
    ]


def _expected_sidebar_text() -> list[str]:
    return [
        "主栏上段第一行。",
        "主栏上段第二行。",
        "侧栏第一行。",
        "侧栏第二行。",
        "主栏下段第一行。",
        "主栏下段第二行。",
    ]


def _expected_overlapping_sidebar_text() -> list[str]:
    return [
        "主体第一行。",
        "S1",
        "主体第二行。",
        "S2",
        "主体第三行。",
        "主体第四行。",
        "主体第五行。",
        "主体第六行。",
    ]


def _expected_discontinuous_sidebar_text() -> list[str]:
    return [
        "S1",
        "主体第一行。",
        "主体第二行。",
        "主体第三行。",
        "主体第四行。",
        "主体第五行。",
        "主体第六行。",
        "S2",
    ]


def test_build_page_flow_interleaves_a_middle_sidebar_with_the_main_column() -> None:
    lines = _sidebar_scenario_lines()

    flow = build_page_flow(600, 800, lines)

    assert flow.layout == "sidebar"
    assert [(group.role, group.column) for group in flow.groups] == [
        ("column", 0),
        ("sidebar", None),
        ("column", 0),
    ]
    assert [
        [line.text for line in group.lines]
        for group in flow.groups
    ] == [
        ["主栏上段第一行。", "主栏上段第二行。"],
        ["侧栏第一行。", "侧栏第二行。"],
        ["主栏下段第一行。", "主栏下段第二行。"],
    ]

    source_indices = [
        line.source_index for group in flow.groups for line in group.lines
    ]
    assert len(source_indices) == len(lines)
    assert len(set(source_indices)) == len(lines)
    assert sorted(source_indices) == list(range(len(lines)))


def test_build_page_flow_falls_back_to_single_column_for_overlapping_sidebar() -> None:
    lines = _overlapping_sidebar_scenario_lines()

    flow = build_page_flow(600, 800, lines)

    assert flow.layout == "single-column"
    assert [(group.role, group.column) for group in flow.groups] == [("column", 0)]
    assert [
        line.text for group in flow.groups for line in group.lines
    ] == _expected_overlapping_sidebar_text()

    source_indices = [
        line.source_index for group in flow.groups for line in group.lines
    ]
    assert len(source_indices) == len(lines)
    assert len(set(source_indices)) == len(lines)
    assert sorted(source_indices) == list(range(len(lines)))


def test_build_page_flow_falls_back_for_discontinuous_sidebar_shape() -> None:
    lines = _discontinuous_sidebar_scenario_lines()

    flow = build_page_flow(600, 800, lines)

    assert flow.layout == "single-column"
    assert [(group.role, group.column) for group in flow.groups] == [("column", 0)]
    assert [
        line.text for group in flow.groups for line in group.lines
    ] == _expected_discontinuous_sidebar_text()

    source_indices = [
        line.source_index for group in flow.groups for line in group.lines
    ]
    assert len(source_indices) == len(lines)
    assert len(set(source_indices)) == len(lines)
    assert sorted(source_indices) == list(range(len(lines)))


def _prepare_sidebar_book(
    root: Path, lines: list[dict[str, object]] | None = None
) -> EndToEndBook:
    book = create_end_to_end_book(root)
    page = json.loads(book.page_text[0].read_text(encoding="utf-8"))
    page["lines"] = lines if lines is not None else _sidebar_scenario_lines()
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
        title="侧栏顺序测试",
        date="",
        start_page=1,
        end_page=1,
        strip_opening=False,
    )
    book.config.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return book


def _build_with_public_cli(book: EndToEndBook) -> None:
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


def _article_text(epub: Path) -> list[str]:
    with zipfile.ZipFile(epub) as archive:
        article = ET.fromstring(archive.read("EPUB/article-001.xhtml"))
    article_element = article.find(".//x:article", XHTML_NAMESPACE)
    assert article_element is not None
    return [
        "".join(element.itertext())
        for element in list(article_element)
        if element.tag in {XHTML_P, XHTML_H2}
        and element.attrib.get("class") != "article-date"
    ]


def _assert_text_once_in_order(text: str, expected: list[str]) -> None:
    assert all(text.count(value) == 1 for value in expected)
    positions = [text.index(value) for value in expected]
    assert positions == sorted(positions)


def test_build_epub_cli_preserves_middle_sidebar_order_in_xhtml_and_txt(
    tmp_path: Path,
) -> None:
    book = _prepare_sidebar_book(tmp_path / "sidebar-book")
    expected = _expected_sidebar_text()

    _build_with_public_cli(book)

    assert _article_text(book.output_epub) == expected
    txt = book.output_txt.read_text(encoding="utf-8")
    _assert_text_once_in_order(txt, expected)


def test_build_epub_cli_falls_back_for_overlapping_sidebar_in_xhtml_and_txt(
    tmp_path: Path,
) -> None:
    book = _prepare_sidebar_book(
        tmp_path / "overlapping-sidebar-book",
        _overlapping_sidebar_scenario_lines(),
    )
    expected = _expected_overlapping_sidebar_text()

    _build_with_public_cli(book)

    xhtml_text = "".join(_article_text(book.output_epub))
    _assert_text_once_in_order(xhtml_text, expected)
    txt = book.output_txt.read_text(encoding="utf-8")
    _assert_text_once_in_order(txt, expected)
