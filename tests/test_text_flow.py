from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = REPO_ROOT / "tests"
SCRIPTS_DIR = (
    REPO_ROOT
    / "skills"
    / "document-processing"
    / "scan-pdf-to-text-epub"
    / "scripts"
)
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from text_flow import build_page_flow
from support.fixture_factory import build_fixture


def _flow_line(
    text: str,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
) -> dict[str, object]:
    return {"text": text, "x0": x0, "y0": y0, "x1": x1, "y1": y1}


def _scenario_payload(tmp_path: Path, scenario: str) -> dict[str, object]:
    bundle = build_fixture(tmp_path / "fixture")
    page_info = next(
        page for page in bundle.manifest["pages"] if page["scenario"] == scenario
    )
    return json.loads((bundle.root / page_info["text"]).read_text(encoding="utf-8"))


def test_build_page_flow_preserves_two_column_reading_order(tmp_path: Path) -> None:
    payload = _scenario_payload(tmp_path, "two-column")

    flow = build_page_flow(
        payload["pdf_width"],
        payload["pdf_height"],
        payload["lines"],
    )

    assert flow.layout == "two-column"
    assert [group.column for group in flow.groups] == [0, 1]
    assert [
        line.text for group in flow.groups for line in group.lines
    ] == payload["expectations"]["expected_reading_order"]

    source_indices = [
        line.source_index for group in flow.groups for line in group.lines
    ]
    assert sorted(source_indices) == list(range(len(payload["lines"])))


def test_build_page_flow_falls_back_to_single_column(tmp_path: Path) -> None:
    payload = _scenario_payload(tmp_path, "single-column")

    flow = build_page_flow(
        payload["pdf_width"],
        payload["pdf_height"],
        payload["lines"],
    )

    assert flow.layout == "single-column"
    assert [group.column for group in flow.groups] == [0]
    assert [line.text for line in flow.groups[0].lines] == payload["expectations"][
        "expected_reading_order"
    ]


def test_build_page_flow_keeps_spanning_heading_before_columns(tmp_path: Path) -> None:
    payload = _scenario_payload(tmp_path, "two-column")
    heading = {
        "text": "跨栏标题",
        "x0": 55.0,
        "y0": 120.0,
        "x1": 550.0,
        "y1": 145.0,
    }
    lines = [heading, *payload["lines"]]

    flow = build_page_flow(
        payload["pdf_width"],
        payload["pdf_height"],
        lines,
    )

    assert flow.layout == "two-column"
    assert [(group.role, group.column) for group in flow.groups] == [
        ("spanning", None),
        ("column", 0),
        ("column", 1),
    ]
    assert [
        line.text for group in flow.groups for line in group.lines
    ] == [heading["text"], *payload["expectations"]["expected_reading_order"]]
    assert sorted(
        line.source_index for group in flow.groups for line in group.lines
    ) == list(range(len(lines)))


def test_build_page_flow_splits_columns_around_middle_spanning_line() -> None:
    lines = [
        _flow_line("UL-1", 50, 90, 250, 110),
        _flow_line("UR-1", 350, 90, 550, 110),
        _flow_line("UL-2", 50, 130, 250, 150),
        _flow_line("UR-2", 350, 130, 550, 150),
        _flow_line("SPAN", 40, 250, 560, 275),
        _flow_line("LL-1", 50, 400, 250, 420),
        _flow_line("LR-1", 350, 400, 550, 420),
        _flow_line("LL-2", 50, 440, 250, 460),
        _flow_line("LR-2", 350, 440, 550, 460),
    ]

    flow = build_page_flow(600, 800, lines)

    assert flow.layout == "two-column"
    assert [(group.role, group.column) for group in flow.groups] == [
        ("column", 0),
        ("column", 1),
        ("spanning", None),
        ("column", 0),
        ("column", 1),
    ]
    assert [
        line.text for group in flow.groups for line in group.lines
    ] == ["UL-1", "UL-2", "UR-1", "UR-2", "SPAN", "LL-1", "LL-2", "LR-1", "LR-2"]

    source_indices = [
        line.source_index for group in flow.groups for line in group.lines
    ]
    assert len(source_indices) == len(lines)
    assert len(set(source_indices)) == len(lines)
    assert sorted(source_indices) == list(range(len(lines)))


def test_build_page_flow_keeps_spanning_line_after_columns() -> None:
    lines = [
        _flow_line("UL-1", 50, 90, 250, 110),
        _flow_line("UR-1", 350, 90, 550, 110),
        _flow_line("UL-2", 50, 130, 250, 150),
        _flow_line("UR-2", 350, 130, 550, 150),
        _flow_line("SPAN-AFTER", 40, 250, 560, 275),
    ]

    flow = build_page_flow(600, 800, lines)

    assert flow.layout == "two-column"
    assert [(group.role, group.column) for group in flow.groups] == [
        ("column", 0),
        ("column", 1),
        ("spanning", None),
    ]
    assert [
        line.text for group in flow.groups for line in group.lines
    ] == ["UL-1", "UL-2", "UR-1", "UR-2", "SPAN-AFTER"]

    source_indices = [
        line.source_index for group in flow.groups for line in group.lines
    ]
    assert len(source_indices) == len(lines)
    assert len(set(source_indices)) == len(lines)
    assert sorted(source_indices) == list(range(len(lines)))


def test_build_page_flow_preserves_column_identity_in_one_sided_segment() -> None:
    lines = [
        _flow_line("UPPER-LEFT-1", 50, 90, 250, 110),
        _flow_line("UPPER-LEFT-2", 50, 130, 250, 150),
        _flow_line("SPAN", 40, 250, 560, 275),
        _flow_line("LOWER-LEFT-1", 50, 400, 250, 420),
        _flow_line("LOWER-RIGHT-1", 350, 400, 550, 420),
        _flow_line("LOWER-LEFT-2", 50, 440, 250, 460),
        _flow_line("LOWER-RIGHT-2", 350, 440, 550, 460),
        _flow_line("LOWER-RIGHT-3", 350, 480, 550, 500),
    ]

    flow = build_page_flow(600, 800, lines)

    assert flow.layout == "two-column"
    assert [(group.role, group.column) for group in flow.groups] == [
        ("column", 0),
        ("spanning", None),
        ("column", 0),
        ("column", 1),
    ]
    assert [
        [line.text for line in group.lines]
        for group in flow.groups
    ] == [
        ["UPPER-LEFT-1", "UPPER-LEFT-2"],
        ["SPAN"],
        ["LOWER-LEFT-1", "LOWER-LEFT-2"],
        ["LOWER-RIGHT-1", "LOWER-RIGHT-2", "LOWER-RIGHT-3"],
    ]

    source_indices = [
        line.source_index for group in flow.groups for line in group.lines
    ]
    assert len(source_indices) == len(lines)
    assert len(set(source_indices)) == len(lines)
    assert sorted(source_indices) == list(range(len(lines)))
