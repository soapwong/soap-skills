from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

try:
    from PIL import Image as PillowImage
except ImportError:
    pytest.skip("Pillow is required for CLI image fixtures", allow_module_level=True)
if not callable(getattr(PillowImage, "open", None)):
    pytest.skip("Pillow is required for CLI image fixtures", allow_module_level=True)

from support.end_to_end_book import create_end_to_end_book
from support.fixture_factory import build_fixture


REPO_ROOT = TESTS_DIR.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "document-processing" / "scan-pdf-to-text-epub" / "scripts"
BUILD_SCRIPT = SCRIPTS_DIR / "build_epub.py"
INSPECT_SCRIPT = SCRIPTS_DIR / "inspect_scan.py"
REVIEW_SCRIPT = SCRIPTS_DIR / "review_visuals.py"
VALIDATE_SCRIPT = SCRIPTS_DIR / "validate_epub.py"


def _runtime_python() -> str:
    for variable in ("SCAN_PDF_EPUB_PYTHON", "PYTHON"):
        value = os.environ.get(variable)
        if value:
            return value
    return sys.executable


def _run_cli(
    script: Path,
    args: list[Path | str],
    *,
    cwd: Path,
    python_executable: str,
) -> subprocess.CompletedProcess[str]:
    command = [python_executable, str(script), *(str(arg) for arg in args)]
    try:
        result = subprocess.run(
            command,
            cwd=cwd,
            capture_output=True,
            check=False,
            encoding="utf-8",
            errors="replace",
            text=True,
        )
    except OSError as error:
        pytest.fail(
            f"could not start subprocess: {subprocess.list2cmdline(command)}\n"
            "--- stdout ---\n\n"
            f"--- stderr ---\n{error}"
        )
    if result.returncode:
        pytest.fail(
            "subprocess failed with exit code "
            f"{result.returncode}: {subprocess.list2cmdline(command)}\n"
            f"--- stdout ---\n{result.stdout}\n"
            f"--- stderr ---\n{result.stderr}"
        )
    return result


def _read_json(path: Path) -> dict[str, object]:
    return json.loads(path.read_text(encoding="utf-8"))


def _compact(text: str) -> str:
    return "".join(text.split())


def _intersection_over_union(first: list[float], second: list[float]) -> float:
    left = max(first[0], second[0])
    top = max(first[1], second[1])
    right = min(first[2], second[2])
    bottom = min(first[3], second[3])
    intersection = max(0.0, right - left) * max(0.0, bottom - top)
    first_area = (first[2] - first[0]) * (first[3] - first[1])
    second_area = (second[2] - second[0]) * (second[3] - second[1])
    return intersection / (first_area + second_area - intersection)


def _assert_png(path: Path) -> tuple[int, int]:
    assert path.is_file(), f"missing PNG output: {path}"
    with PillowImage.open(path) as image:
        assert image.format == "PNG"
        assert image.width > 0
        assert image.height > 0
        return image.size


def test_inspect_scan_writes_publication_options_and_build_accepts_config(
    tmp_path: Path,
) -> None:
    bundle = build_fixture(tmp_path / "fixture")
    (bundle.root / "synthetic-scan.pdf").write_bytes(b"%PDF-1.4 publication fixture\n")
    python_executable = _runtime_python()
    publication_id = "urn:uuid:11111111-2222-4333-8444-555555555555"
    modified_utc = "2026-08-30T00:00:00Z"

    _run_cli(
        INSPECT_SCRIPT,
        [
            bundle.manifest_path,
            "--publication-id",
            publication_id,
            "--modified-utc",
            modified_utc,
        ],
        cwd=bundle.root,
        python_executable=python_executable,
    )

    config_path = bundle.root / "book-config.json"
    config = _read_json(config_path)
    assert config["publication"] == {
        "identifier": publication_id,
        "modified_utc": modified_utc,
    }
    build_result = _run_cli(
        BUILD_SCRIPT,
        [config_path],
        cwd=bundle.root,
        python_executable=python_executable,
    )
    assert "wrote" in build_result.stdout
    assert Path(config["output_epub"]).is_file()
    assert Path(config["output_txt"]).is_file()


def test_inspect_scan_generates_content_stable_identifier_without_path_leakage(
    tmp_path: Path,
) -> None:
    source_bytes = b"%PDF-1.4 same source bytes\n"
    first = build_fixture(tmp_path / "first" / "fixture")
    second = build_fixture(tmp_path / "second" / "fixture")
    first_source = first.root / "synthetic-scan.pdf"
    second_source = second.root / "synthetic-scan.pdf"
    first_source.write_bytes(source_bytes)
    second_source.write_bytes(source_bytes)
    os.utime(first_source, (1, 1))
    os.utime(second_source, (2, 2))
    first_cwd = tmp_path / "working-directory-a"
    second_cwd = tmp_path / "working-directory-b"
    first_cwd.mkdir()
    second_cwd.mkdir()
    python_executable = _runtime_python()

    first_result = _run_cli(
        INSPECT_SCRIPT,
        [first.manifest_path],
        cwd=first_cwd,
        python_executable=python_executable,
    )
    _run_cli(
        INSPECT_SCRIPT,
        [second.manifest_path],
        cwd=second_cwd,
        python_executable=python_executable,
    )

    first_publication = _read_json(first.root / "book-config.json")["publication"]
    second_publication = _read_json(second.root / "book-config.json")["publication"]
    first_identifier = first_publication["identifier"]
    assert first_identifier == second_publication["identifier"]
    assert re.fullmatch(
        r"urn:uuid:[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}",
        first_identifier,
    )
    assert str(tmp_path) not in first_identifier
    assert first_publication["modified_utc"] == ""
    assert "WARNING" in first_result.stdout
    assert "--modified-utc was not provided" in first_result.stdout
    assert "publication.modified_utc is empty" in first_result.stdout


def test_inspect_scan_fallback_identifier_hashes_page_content_without_paths(
    tmp_path: Path,
) -> None:
    first = build_fixture(tmp_path / "first" / "fixture")
    relocated = build_fixture(tmp_path / "relocated" / "fixture")
    changed = build_fixture(tmp_path / "changed" / "fixture")
    for bundle in (first, relocated, changed):
        assert not (bundle.root / bundle.manifest["source_pdf"]).exists()

    for page in relocated.manifest["pages"]:
        os.utime(relocated.root / page["image"], (3, 3))
        os.utime(relocated.root / page["text"], (4, 4))

    changed_text = changed.root / changed.manifest["pages"][0]["text"]
    changed_payload = _read_json(changed_text)
    changed_payload["publication_identity_marker"] = "different page content"
    changed_text.write_text(
        json.dumps(changed_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    python_executable = _runtime_python()
    for bundle in (first, relocated, changed):
        _run_cli(
            INSPECT_SCRIPT,
            [bundle.manifest_path],
            cwd=bundle.root,
            python_executable=python_executable,
        )

    first_identifier = _read_json(first.root / "book-config.json")["publication"][
        "identifier"
    ]
    relocated_identifier = _read_json(relocated.root / "book-config.json")[
        "publication"
    ]["identifier"]
    changed_identifier = _read_json(changed.root / "book-config.json")["publication"][
        "identifier"
    ]
    assert first_identifier == relocated_identifier
    assert first_identifier != changed_identifier
    assert str(tmp_path) not in first_identifier
    assert str(tmp_path) not in changed_identifier


def test_inspect_scan_generates_parseable_review_artifacts(tmp_path: Path) -> None:
    bundle = build_fixture(tmp_path / "fixture")
    python_executable = _runtime_python()

    result = _run_cli(
        INSPECT_SCRIPT,
        [
            bundle.manifest_path,
            "--modified-utc",
            "2026-08-30T00:00:00Z",
        ],
        cwd=bundle.root,
        python_executable=python_executable,
    )

    inspection_path = bundle.root / "inspection.json"
    config_path = bundle.root / "book-config.json"
    review_dir = bundle.root / "review"
    all_pages_dir = review_dir / "all-pages"
    assert "wrote" in result.stdout
    assert inspection_path.is_file()
    assert config_path.is_file()
    assert review_dir.is_dir()
    assert all_pages_dir.is_dir()

    inspection = _read_json(inspection_path)
    assert inspection["schema_version"] == 2
    assert inspection["page_count"] == bundle.manifest["page_count"]
    visual_candidates = inspection["visual_candidates"]
    article_candidates = inspection["article_candidates"]
    assert isinstance(visual_candidates, list)
    assert isinstance(article_candidates, list)

    page_numbers = {page["page"] for page in bundle.manifest["pages"]}
    candidate_ids: set[str] = set()
    for candidate in visual_candidates:
        assert isinstance(candidate, dict)
        assert isinstance(candidate["candidate_id"], str)
        assert candidate["candidate_id"] not in candidate_ids
        candidate_ids.add(candidate["candidate_id"])
        assert candidate["page"] in page_numbers
        assert candidate["kind"] in {"figure", "table"}
        assert isinstance(candidate["box"], list)
        assert len(candidate["box"]) == 4
        assert 0.0 <= candidate["confidence"] <= 1.0
        assert isinstance(candidate["reasons"], list)
        assert candidate["reasons"]
        assert isinstance(candidate["signals"], dict)
        if candidate["caption_bbox"] is not None:
            assert isinstance(candidate["caption_bbox"], list)
            assert len(candidate["caption_bbox"]) == 4
        assert isinstance(candidate["nearby_lines"], list)

    captionless_page = next(
        page["page"]
        for page in bundle.manifest["pages"]
        if page["scenario"] == "captionless-photo"
    )
    captionless_candidates = [
        candidate for candidate in visual_candidates if candidate["page"] == captionless_page
    ]
    assert len(captionless_candidates) == 1
    captionless_candidate = captionless_candidates[0]
    assert captionless_candidate["caption"] == ""
    assert captionless_candidate["kind"] == "figure"
    assert "non_text_ink" in captionless_candidate["reasons"]

    candidates_by_scenario = {
        page["scenario"]: [
            candidate for candidate in visual_candidates if candidate["page"] == page["page"]
        ]
        for page in bundle.manifest["pages"]
    }
    assert len(candidates_by_scenario["captionless-table"]) == 1
    assert candidates_by_scenario["captionless-table"][0]["kind"] == "table"
    assert "grid_structure" in candidates_by_scenario["captionless-table"][0]["reasons"]
    assert len(candidates_by_scenario["captioned-figure"]) == 1
    captioned = candidates_by_scenario["captioned-figure"][0]
    assert captioned["caption"] == "图一 合成示意图"
    assert {"caption_pattern", "non_text_ink"} <= set(captioned["reasons"])
    assert len(candidates_by_scenario["captioned-text-panel"]) == 1
    assert candidates_by_scenario["captioned-text-panel"][0]["caption"] == "图四 合成文字面板"
    assert "caption_pattern" in candidates_by_scenario["captioned-text-panel"][0]["reasons"]
    stacked = candidates_by_scenario["stacked-captioned-figures"]
    assert len(stacked) == 2
    assert {candidate["caption"] for candidate in stacked} == {
        "图5-2 上方浅色折线图",
        "图5-3 下方深色折线图",
    }
    diagonal = candidates_by_scenario["diagonal-captionless-photos"]
    assert len(diagonal) == 2
    assert all(candidate["caption"] == "" for candidate in diagonal)
    assert candidates_by_scenario["boxed-prose"] == []
    assert candidates_by_scenario["decorative-frame"] == []

    gold_visuals: list[dict[str, object]] = []
    for page in bundle.manifest["pages"]:
        payload = _read_json(bundle.root / page["text"])
        for expected in payload["expectations"].get("gold_visuals", []):
            gold_visuals.append({"page": page["page"], **expected})

    unmatched = set(range(len(visual_candidates)))
    matches = 0
    for gold in gold_visuals:
        compatible = [
            (index, _intersection_over_union(gold["box"], candidate["box"]))
            for index, candidate in enumerate(visual_candidates)
            if index in unmatched
            and candidate["page"] == gold["page"]
            and candidate["kind"] == gold["kind"]
        ]
        if compatible:
            best_index, best_iou = max(compatible, key=lambda item: item[1])
            if best_iou >= 0.35:
                unmatched.remove(best_index)
                matches += 1
    recall = matches / len(gold_visuals)
    precision = matches / len(visual_candidates)
    assert recall >= 0.9
    assert precision >= 0.5

    for candidate in article_candidates:
        assert isinstance(candidate, dict)
        assert candidate["page"] in page_numbers
        assert isinstance(candidate["title_guess"], str)
        assert isinstance(candidate["date"], str)
        assert isinstance(candidate["context"], list)

    config = _read_json(config_path)
    assert config["schema_version"] == 2
    assert Path(config["manifest"]).resolve() == bundle.manifest_path.resolve()
    assert Path(config["inspection"]).resolve() == inspection_path.resolve()
    assert config["content_end_page"] == bundle.manifest["page_count"]
    assert config["footer_patterns"] == []
    assert config["ignored_structure_candidates"] == []
    visuals = config["visuals"]
    assert isinstance(visuals, list)
    assert {
        visual["candidate_id"] for visual in visuals
    } == candidate_ids
    candidates_by_id = {
        candidate["candidate_id"]: candidate for candidate in visual_candidates
    }
    for visual in visuals:
        assert isinstance(visual, dict)
        candidate = candidates_by_id[visual["candidate_id"]]
        assert visual["enabled"] is False
        assert visual["id"] == visual["candidate_id"]
        assert visual["kind"] == candidate["kind"]
        assert visual["page"] == candidate["page"]
        assert visual["caption"] == candidate["caption"]
        expected_exclusions = [candidate["box"]]
        if candidate["caption_bbox"] is not None:
            expected_exclusions.append(candidate["caption_bbox"])
        assert visual["text_exclusion_boxes"] == expected_exclusions
        assert visual["anchor_y"] == candidate["box"][1]
        assert "region" not in visual
        assert visual["crop"] == candidate["box"]

    expected_all_page_sheets = math.ceil(bundle.manifest["page_count"] / 20)
    all_page_sheets = sorted(all_pages_dir.glob("pages-*.png"))
    assert len(all_page_sheets) == expected_all_page_sheets
    for sheet in all_page_sheets:
        _assert_png(sheet)

    candidate_page_sheets = sorted((review_dir / "candidate-pages").glob("*.png"))
    assert len(candidate_page_sheets) == len(
        {candidate["page"] for candidate in visual_candidates}
    )
    right_visual_page = next(
        page for page in bundle.manifest["pages"] if page["scenario"] == "right-visual-left-text"
    )
    right_visual_candidate = next(
        candidate
        for candidate in visual_candidates
        if candidate["page"] == right_visual_page["page"]
    )
    annotated_path = review_dir / "candidate-pages" / f"page-{right_visual_page['page']:04d}.png"
    payload = _read_json(bundle.root / right_visual_page["text"])
    with PillowImage.open(annotated_path).convert("RGB") as annotated:
        annotated_width = annotated.width
        scale_y = annotated.height / payload["pdf_height"]
        label_top = max(0, round(right_visual_candidate["box"][1] * scale_y) - 18)
        label_pixels = [
            (x, annotated.getpixel((x, y)))
            for y in range(label_top, min(annotated.height, label_top + 16))
            for x in range(annotated.width)
        ]
    label_x_coordinates = [
        x
        for x, (red, green, blue) in label_pixels
        if red < 30 and 95 <= green < 120 and blue < 85
    ]
    assert label_x_coordinates
    assert max(label_x_coordinates) < annotated_width - 4

    candidate_contact_sheets = sorted(review_dir.glob("visual-candidates-*.png"))
    expected_candidate_sheets = math.ceil(len(candidate_page_sheets) / 12)
    assert len(candidate_contact_sheets) == expected_candidate_sheets
    for sheet in candidate_contact_sheets:
        _assert_png(sheet)

    # Feed the same multi-layout fixture through the production build and
    # validation CLIs. Visual candidates stay disabled until Phase 1 can
    # configure two-dimensional exclusion boxes, so they are explicitly
    # recorded as reviewed and ignored for this baseline build.
    config["ignored_visual_candidates"] = sorted(candidate_ids)
    config["running_headers"] = ["合成扫描书"]
    config_path.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    build_result = _run_cli(
        BUILD_SCRIPT,
        [config_path],
        cwd=bundle.root,
        python_executable=python_executable,
    )
    validate_result = _run_cli(
        VALIDATE_SCRIPT,
        [config_path],
        cwd=bundle.root,
        python_executable=python_executable,
    )
    assert "visuals 0" in build_result.stdout
    assert "PASS: EPUB structure" in validate_result.stdout

    output_txt = Path(config["output_txt"])
    output_epub = Path(config["output_epub"])
    assert output_txt.is_file()
    assert output_epub.is_file()
    searchable = output_txt.read_text(encoding="utf-8")
    compact_searchable = _compact(searchable)

    payloads = {
        page["scenario"]: _read_json(bundle.root / page["text"])
        for page in bundle.manifest["pages"]
        if page["scenario"] != "repeated-header-footer"
    }
    for scenario in (
        "single-column",
        "two-column",
        "multiline-heading",
        "table-of-contents",
        "low-confidence-ocr",
    ):
        for line in payloads[scenario]["lines"]:
            assert _compact(line["text"]) in compact_searchable
    expected_column_order = payloads["two-column"]["expectations"][
        "expected_reading_order"
    ]
    column_positions = [
        compact_searchable.index(_compact(text)) for text in expected_column_order
    ]
    assert column_positions == sorted(column_positions)
    for text in payloads["right-visual-left-text"]["expectations"]["must_keep"]:
        assert _compact(text) in compact_searchable
    assert _compact("合成扫描书") not in compact_searchable


def test_review_visuals_generates_contact_sheet_after_build(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    python_executable = _runtime_python()

    build_result = _run_cli(
        BUILD_SCRIPT,
        [book.config],
        cwd=REPO_ROOT,
        python_executable=python_executable,
    )
    assert "visuals 1" in build_result.stdout
    visual_path = book.root / "visuals" / book.visual_filename
    _assert_png(visual_path)

    review_result = _run_cli(
        REVIEW_SCRIPT,
        [book.config],
        cwd=REPO_ROOT,
        python_executable=python_executable,
    )

    review_dir = book.root / "review" / "generated-visuals"
    sheets = sorted(review_dir.glob("visuals-*.png"))
    assert "visuals: 1" in review_result.stdout
    assert len(sheets) == 1
    width, height = _assert_png(sheets[0])
    assert width >= 620
    assert height >= 460


def test_inspect_scan_preserves_reviewed_candidate_ids_and_config(tmp_path: Path) -> None:
    bundle = build_fixture(tmp_path / "fixture")
    python_executable = _runtime_python()
    _run_cli(
        INSPECT_SCRIPT,
        [bundle.manifest_path],
        cwd=bundle.root,
        python_executable=python_executable,
    )

    inspection_path = bundle.root / "inspection.json"
    config_path = bundle.root / "book-config.json"
    inspection = _read_json(inspection_path)
    first = inspection["visual_candidates"][0]
    original_id = first["candidate_id"]
    reviewed_id = "visual-reviewed-001"
    first["candidate_id"] = reviewed_id
    first["box"] = [value + 6 for value in first["box"]]
    inspection_path.write_text(
        json.dumps(inspection, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    previous_inspection_bytes = inspection_path.read_bytes()

    config = _read_json(config_path)
    config["visuals"][0]["candidate_id"] = reviewed_id
    config["visuals"][0]["id"] = "manually-reviewed-figure"
    config["ignored_visual_candidates"] = [reviewed_id]
    config["footer_patterns"] = [r"^页码\\s+\\d+$"]
    config["ignored_structure_candidates"] = ["footer-pattern-p0007"]
    config["review_note"] = "preserve this manual decision"
    config_path.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    config_before = config_path.read_bytes()
    review_dir = bundle.root / "review"
    stale_candidate_page = review_dir / "candidate-pages" / "page-9999.png"
    stale_candidate_sheet = review_dir / "visual-candidates-99.png"
    stale_all_pages_sheet = review_dir / "all-pages" / "pages-99.png"
    for stale_path in (
        stale_candidate_page,
        stale_candidate_sheet,
        stale_all_pages_sheet,
    ):
        stale_path.write_bytes(b"stale generated review image")

    result = _run_cli(
        INSPECT_SCRIPT,
        [
            bundle.manifest_path,
            "--publication-id",
            "urn:uuid:33333333-4444-4555-8666-777777777777",
            "--modified-utc",
            "2026-08-30T02:00:00Z",
        ],
        cwd=tmp_path,
        python_executable=python_executable,
    )

    assert "kept existing config" in result.stdout
    assert config_path.read_bytes() == config_before
    rerun = _read_json(inspection_path)
    rerun_ids = {candidate["candidate_id"] for candidate in rerun["visual_candidates"]}
    assert reviewed_id in rerun_ids
    assert original_id not in rerun_ids
    assert not stale_candidate_page.exists()
    assert not stale_candidate_sheet.exists()
    assert not stale_all_pages_sheet.exists()
    history_dir = review_dir / "history"
    assert len(list(history_dir.glob("inspection-*/candidate-pages/page-9999.png"))) == 1
    assert len(list(history_dir.glob("inspection-*/visual-candidates-99.png"))) == 1
    assert len(list(history_dir.glob("inspection-*/all-pages/pages-99.png"))) == 1
    archived_inspections = list(history_dir.glob("inspection-*/inspection.json"))
    assert len(archived_inspections) == 1
    assert archived_inspections[0].read_bytes() == previous_inspection_bytes


def test_inspect_scan_assigns_unique_ids_to_duplicate_captions(tmp_path: Path) -> None:
    bundle = build_fixture(tmp_path / "fixture")
    stacked_page = next(
        page
        for page in bundle.manifest["pages"]
        if page["scenario"] == "stacked-captioned-figures"
    )
    payload_path = bundle.root / stacked_page["text"]
    payload = _read_json(payload_path)
    caption_lines = [line for line in payload["lines"] if line["text"].startswith("图5-")]
    assert len(caption_lines) == 2
    caption_lines[1]["text"] = caption_lines[0]["text"]
    payload_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    _run_cli(
        INSPECT_SCRIPT,
        [bundle.manifest_path],
        cwd=tmp_path,
        python_executable=_runtime_python(),
    )

    inspection_path = bundle.root / "inspection.json"
    inspection = _read_json(inspection_path)
    candidates = [
        candidate
        for candidate in inspection["visual_candidates"]
        if candidate["page"] == stacked_page["page"]
    ]
    assert len(candidates) == 2
    assert {candidate["caption"] for candidate in candidates} == {
        caption_lines[0]["text"]
    }
    assert len({candidate["candidate_id"] for candidate in candidates}) == 2
    ids_by_top = {
        candidate["box"][1]: candidate["candidate_id"] for candidate in candidates
    }

    _run_cli(
        INSPECT_SCRIPT,
        [bundle.manifest_path],
        cwd=tmp_path,
        python_executable=_runtime_python(),
    )
    rerun_candidates = [
        candidate
        for candidate in _read_json(inspection_path)["visual_candidates"]
        if candidate["page"] == stacked_page["page"]
    ]
    assert {
        candidate["box"][1]: candidate["candidate_id"]
        for candidate in rerun_candidates
    } == ids_by_top


def test_inspect_scan_keeps_side_by_side_individual_captions_separate(
    tmp_path: Path,
) -> None:
    bundle = build_fixture(tmp_path / "fixture")
    figure_page = next(
        page
        for page in bundle.manifest["pages"]
        if page["scenario"] == "captioned-figure"
    )
    payload_path = bundle.root / figure_page["text"]
    payload = _read_json(payload_path)
    caption_index = next(
        index for index, line in enumerate(payload["lines"]) if line["text"].startswith("图一")
    )
    payload["lines"][caption_index] = {
        "text": "图二 左侧图片",
        "x0": 100.0,
        "y0": 500.0,
        "x1": 280.0,
        "y1": 522.0,
        "score": 0.98,
    }
    payload["lines"].insert(
        caption_index + 1,
        {
            "text": "图三 右侧图片",
            "x0": 320.0,
            "y0": 500.0,
            "x1": 500.0,
            "y1": 522.0,
            "score": 0.98,
        },
    )
    payload_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    _run_cli(
        INSPECT_SCRIPT,
        [bundle.manifest_path],
        cwd=tmp_path,
        python_executable=_runtime_python(),
    )

    candidates = [
        candidate
        for candidate in _read_json(bundle.root / "inspection.json")["visual_candidates"]
        if candidate["page"] == figure_page["page"]
    ]
    assert {candidate["caption"] for candidate in candidates} == {
        "图二 左侧图片",
        "图三 右侧图片",
    }
    assert len(candidates) == 2
    assert all(candidate["box"][2] - candidate["box"][0] < 300 for candidate in candidates)


def test_inspect_scan_binds_table_caption_to_region_below(tmp_path: Path) -> None:
    bundle = build_fixture(tmp_path / "fixture")
    table_page = next(
        page
        for page in bundle.manifest["pages"]
        if page["scenario"] == "captionless-table"
    )
    payload_path = bundle.root / table_page["text"]
    payload = _read_json(payload_path)
    payload["lines"].insert(
        1,
        {
            "text": "表一 合成数据表",
            "x0": 180.0,
            "y0": 165.0,
            "x1": 420.0,
            "y1": 187.0,
            "score": 0.98,
        },
    )
    payload_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    _run_cli(
        INSPECT_SCRIPT,
        [bundle.manifest_path],
        cwd=tmp_path,
        python_executable=_runtime_python(),
    )

    candidates = [
        candidate
        for candidate in _read_json(bundle.root / "inspection.json")["visual_candidates"]
        if candidate["page"] == table_page["page"]
    ]
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate["kind"] == "table"
    assert candidate["caption"] == "表一 合成数据表"
    assert candidate["box"][1] >= candidate["caption_bbox"][3]


def test_inspect_scan_archives_config_before_explicit_overwrite(tmp_path: Path) -> None:
    bundle = build_fixture(tmp_path / "fixture")
    python_executable = _runtime_python()
    _run_cli(
        INSPECT_SCRIPT,
        [bundle.manifest_path],
        cwd=tmp_path,
        python_executable=python_executable,
    )
    config_path = bundle.root / "book-config.json"
    config = _read_json(config_path)
    config["review_note"] = "manually reviewed config must remain recoverable"
    config_path.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    reviewed_bytes = config_path.read_bytes()

    result = _run_cli(
        INSPECT_SCRIPT,
        [
            bundle.manifest_path,
            "--overwrite-config",
            "--publication-id",
            "urn:uuid:22222222-3333-4444-8555-666666666666",
            "--modified-utc",
            "2026-08-30T01:00:00Z",
        ],
        cwd=tmp_path,
        python_executable=python_executable,
    )

    assert "archived existing config" in result.stdout
    assert "review_note" not in _read_json(config_path)
    backups = list((bundle.root / "config-history").glob("book-config-*.json"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == reviewed_bytes
