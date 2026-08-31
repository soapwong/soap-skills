"""Tests for the deterministic synthetic scan fixture factory."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

try:
    from PIL import Image as PillowImage
except ImportError:
    pytest.skip("Pillow is required for synthetic image fixtures", allow_module_level=True)
if not callable(getattr(PillowImage, "open", None)):
    pytest.skip("Pillow is required for synthetic image fixtures", allow_module_level=True)

from PIL import Image

from tests.support.fixture_factory import (
    KEY_PIXEL_POINTS,
    PAGE_SIZE,
    SCENARIOS,
    build_fixture,
)


def _payloads(bundle_root: Path, manifest: dict[str, object]) -> list[dict[str, object]]:
    payloads: list[dict[str, object]] = []
    for page in manifest["pages"]:  # type: ignore[index]
        page_info = page  # type: ignore[assignment]
        path = bundle_root / page_info["text"]
        payloads.append(json.loads(path.read_text(encoding="utf-8")))
    return payloads


def _pixel_signature(path: Path) -> tuple[tuple[int, int], tuple[tuple[int, int, int], ...]]:
    with Image.open(path) as image:
        return image.size, tuple(image.getpixel(point) for point in KEY_PIXEL_POINTS)


def test_factory_covers_required_scan_page_shapes(tmp_path: Path) -> None:
    bundle = build_fixture(tmp_path / "fixture")
    manifest = bundle.manifest

    assert manifest["page_count"] == 17
    assert manifest["page_size"] == list(PAGE_SIZE)
    assert set(manifest["scenarios"]) == set(SCENARIOS)
    assert {
        page["scenario"] for page in manifest["pages"]
    } == set(SCENARIOS)

    payloads = _payloads(bundle.root, manifest)
    assert len(payloads) == manifest["page_count"]
    assert {payload["scenario"] for payload in payloads} == set(SCENARIOS)

    for page, payload in zip(manifest["pages"], payloads):
        image_path = bundle.root / page["image"]
        text_path = bundle.root / page["text"]
        assert image_path.is_file()
        assert text_path.is_file()
        with Image.open(image_path) as image:
            assert image.size == PAGE_SIZE
            assert image.mode == "RGB"
        assert payload["page"] == page["page"]
        assert payload["pdf_width"] == PAGE_SIZE[0]
        assert payload["pdf_height"] == PAGE_SIZE[1]
        assert payload["image_width"] == PAGE_SIZE[0]
        assert payload["image_height"] == PAGE_SIZE[1]
        assert payload["text_source"] == "rapidocr"
        assert len(payload["lines"]) == page["line_count"]
        for line in payload["lines"]:
            assert 0 <= line["x0"] < line["x1"] <= PAGE_SIZE[0]
            assert 0 <= line["y0"] < line["y1"] <= PAGE_SIZE[1]
            assert 0 <= line["score"] <= 1


def test_fixture_records_layout_specific_expectations(tmp_path: Path) -> None:
    bundle = build_fixture(tmp_path / "fixture")
    payloads = _payloads(bundle.root, bundle.manifest)
    by_scenario = {payload["scenario"]: payload for payload in payloads}

    side_by_side = by_scenario["right-visual-left-text"]
    assert side_by_side["expectations"]["visual_regions"] == [[340, 180, 550, 430]]
    assert "图内标签" in side_by_side["expectations"]["must_exclude"]
    left_text = side_by_side["expectations"]["must_keep"]
    assert len(left_text) == 3
    assert all("左侧" in text or text == "左侧正文第三句。" for text in left_text)

    columns = by_scenario["two-column"]["expectations"]
    assert columns["column_bounds"] == [[45, 300], [320, 560]]
    assert columns["expected_reading_order"][0].startswith("双栏左栏")
    assert columns["expected_reading_order"][3].startswith("双栏右栏")

    heading = by_scenario["multiline-heading"]["expectations"]
    assert heading["heading_line_indexes"] == [0, 1]

    toc = by_scenario["table-of-contents"]["expectations"]
    assert toc["printed_page_numbers"] == [1, 18, 42]
    assert len(toc["toc_titles"]) == 3

    low_confidence = by_scenario["low-confidence-ocr"]
    assert low_confidence["expectations"]["low_confidence_threshold"] == 0.8
    assert [line["score"] for line in low_confidence["lines"][:2]] == [0.42, 0.51]

    captionless_photo = by_scenario["captionless-photo"]["expectations"]
    assert captionless_photo["gold_visuals"] == [
        {"kind": "figure", "box": [90, 230, 510, 560]}
    ]

    assert by_scenario["captionless-diagram"]["expectations"]["gold_visuals"][0][
        "kind"
    ] == "figure"
    assert by_scenario["captionless-table"]["expectations"]["gold_visuals"][0][
        "kind"
    ] == "table"
    assert by_scenario["captioned-figure"]["expectations"]["gold_visuals"][0][
        "caption"
    ] == "图一 合成示意图"
    assert by_scenario["captioned-text-panel"]["expectations"]["gold_visuals"][0][
        "caption"
    ] == "图四 合成文字面板"
    assert len(by_scenario["stacked-captioned-figures"]["expectations"]["gold_visuals"]) == 2
    assert len(by_scenario["diagonal-captionless-photos"]["expectations"]["gold_visuals"]) == 2
    assert by_scenario["boxed-prose"]["expectations"]["gold_visuals"] == []
    assert by_scenario["decorative-frame"]["expectations"]["gold_visuals"] == []

    repeated = [payload for payload in payloads if payload["scenario"] == "repeated-header-footer"]
    assert len(repeated) == 2
    assert {payload["expectations"]["repeat_key"] for payload in repeated} == {"合成扫描书"}
    assert [payload["expectations"]["footer_text"] for payload in repeated] == ["46", "47"]


def test_repeated_generation_has_identical_structure_pixels_and_json(tmp_path: Path) -> None:
    first = build_fixture(tmp_path / "first")
    second = build_fixture(tmp_path / "second")

    assert first.manifest == second.manifest
    first_pages = first.manifest["pages"]
    second_pages = second.manifest["pages"]
    assert len(first_pages) == len(second_pages)

    for first_page, second_page in zip(first_pages, second_pages):
        first_image = first.root / first_page["image"]
        second_image = second.root / second_page["image"]
        first_text = first.root / first_page["text"]
        second_text = second.root / second_page["text"]
        assert first_page == second_page
        assert _pixel_signature(first_image) == _pixel_signature(second_image)
        assert first_image.read_bytes() == second_image.read_bytes()
        assert json.loads(first_text.read_text(encoding="utf-8")) == json.loads(
            second_text.read_text(encoding="utf-8")
        )
