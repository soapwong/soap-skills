from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
REPORT_SCRIPT = (
    REPO_ROOT
    / "skills"
    / "document-processing"
    / "scan-pdf-to-text-epub"
    / "scripts"
    / "report_ocr_quality.py"
)
RISK_RANK = {"high": 0, "medium": 1, "low": 2}
EXPECTED_RULE_SEVERITY = {
    "low_confidence": "high",
    "garbled_text": "high",
    "missing_confidence": "medium",
    "rare_character": "medium",
    "long_number": "medium",
    "duplicate_line": "medium",
    "mixed_cjk_latin": "low",
}
MISSING = object()


@dataclass(frozen=True)
class QualityFixture:
    root: Path
    config_path: Path
    manifest_path: Path
    ocr_paths: tuple[Path, ...]
    lines_by_page: dict[int, list[dict[str, Any]]]


def _runtime_python() -> str:
    return os.environ.get("SCAN_PDF_EPUB_PYTHON", sys.executable)


def _write_json(path: Path, value: object) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _line(text: str, top: int, *, score: float | object = MISSING) -> dict[str, Any]:
    box = [60, top, 540, top + 18]
    line: dict[str, Any] = {
        "text": text,
        "x0": box[0],
        "y0": box[1],
        "x1": box[2],
        "y1": box[3],
    }
    if score is not MISSING:
        line["score"] = score
    return line


def _build_quality_fixture(tmp_path: Path) -> QualityFixture:
    root = tmp_path / "synthetic-ocr-quality-book"
    config_dir = root / "config"
    manifest_dir = root / "manifest-data"
    ocr_dir = manifest_dir / "ocr"
    config_dir.mkdir(parents=True)
    ocr_dir.mkdir(parents=True)

    page_lines = {
        1: [
            _line("低置信度行", 100, score=0.49),
            _line("乱码�片段", 125, score=0.95),
            _line("中等置信度行", 150, score=0.79),
            _line("边界置信度行", 175, score=0.50),
            _line("缺失置信度行", 200),
            _line("罕见字𠀀", 225, score=0.96),
            _line("异常数字123456789012345678901234567890", 250, score=0.96),
            _line("中英文粘连ABC", 275, score=0.96),
            _line("重复行证据", 300, score=0.96),
            _line("重复行证据", 325, score=0.96),
            _line("这里有错别字需要复核", 350, score=0.96),
        ],
        2: [
            _line("内嵌文本层含罕见字𠀀", 100, score=0.96),
            _line("第二页错别字", 125, score=0.96),
            _line("内嵌文本层正常", 150, score=0.96),
        ],
    }
    text_sources = {1: "rapidocr", 2: "embedded"}
    ocr_paths: list[Path] = []
    pages: list[dict[str, Any]] = []
    for page_number, lines in page_lines.items():
        ocr_path = ocr_dir / f"page-{page_number:03d}.json"
        _write_json(
            ocr_path,
            {
                "page": page_number,
                "pdf_width": 600,
                "pdf_height": 800,
                "text_source": text_sources[page_number],
                "lines": lines,
            },
        )
        ocr_paths.append(ocr_path)
        pages.append(
            {
                "page": page_number,
                "text": f"ocr/page-{page_number:03d}.json",
                "text_source": text_sources[page_number],
                "pdf_width": 600,
                "pdf_height": 800,
            }
        )

    manifest_path = manifest_dir / "manifest.json"
    _write_json(
        manifest_path,
        {
            "schema_version": 1,
            "page_count": 2,
            "selected_text_source": "rapidocr",
            "source_pdf": str(root / "private-source.pdf"),
            "work_dir": str(root),
            "pages": pages,
        },
    )
    config_path = config_dir / "book-config.json"
    _write_json(
        config_path,
        {
            "schema_version": 2,
            "manifest": "../manifest-data/manifest.json",
            "replacements": {
                "错别字": "正确字",
                "未出现": "不会命中",
            },
        },
    )
    return QualityFixture(
        root=root,
        config_path=config_path,
        manifest_path=manifest_path,
        ocr_paths=tuple(ocr_paths),
        lines_by_page=page_lines,
    )


def _run_report(
    config_path: Path, *arguments: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_runtime_python(), str(REPORT_SCRIPT), *arguments, str(config_path)],
        cwd=REPO_ROOT,
        capture_output=True,
        check=False,
        encoding="utf-8",
        errors="replace",
        text=True,
    )


def _set_page_lines(
    fixture: QualityFixture, page_number: int, lines: list[dict[str, Any]]
) -> None:
    ocr_path = fixture.ocr_paths[page_number - 1]
    payload = json.loads(ocr_path.read_text(encoding="utf-8"))
    payload["lines"] = lines
    _write_json(ocr_path, payload)
    fixture.lines_by_page[page_number] = lines


def _assert_no_absolute_path(text: str, path: Path) -> None:
    normalized_text = re.sub(r"[\\/]+", "/", text).lower()
    normalized_path = re.sub(r"[\\/]+", "/", str(path.resolve())).lower()
    assert normalized_path not in normalized_text


def _line_box(line: dict[str, Any]) -> list[int]:
    return [line["x0"], line["y0"], line["x1"], line["y1"]]


def _assert_review_order(report: dict[str, Any]) -> None:
    findings = report["findings"]
    findings_by_id = {finding["finding_id"]: finding for finding in findings}
    finding_ids = set(findings_by_id)
    review_order = report["review_order"]
    assert set(review_order["by_risk"]) == finding_ids
    assert set(review_order["by_page"]) == finding_ids

    by_risk = [findings_by_id[finding_id] for finding_id in review_order["by_risk"]]
    by_page = [findings_by_id[finding_id] for finding_id in review_order["by_page"]]
    risk_keys = [
        (RISK_RANK[finding["severity"]], finding["page"], finding["line_index"], finding["rule"])
        for finding in by_risk
    ]
    page_keys = [
        (finding["page"], finding["line_index"], RISK_RANK[finding["severity"]], finding["rule"])
        for finding in by_page
    ]
    assert risk_keys == sorted(risk_keys)
    assert page_keys == sorted(page_keys)


def _assert_markdown_has_both_entries(markdown: str, report: dict[str, Any]) -> None:
    risk_heading = "## 按风险复核"
    page_heading = "## 按页复核"
    assert risk_heading in markdown
    assert page_heading in markdown
    risk_section = markdown.split(risk_heading, 1)[1].split(page_heading, 1)[0]
    page_section = markdown.split(page_heading, 1)[1]
    finding_ids = [finding["finding_id"] for finding in report["findings"]]
    assert finding_ids
    assert all(finding_id in risk_section for finding_id in finding_ids)
    assert all(finding_id in page_section for finding_id in finding_ids)

    risk_order = report["review_order"]["by_risk"]
    page_order = report["review_order"]["by_page"]
    assert [risk_section.index(finding_id) for finding_id in risk_order] == sorted(
        risk_section.index(finding_id) for finding_id in risk_order
    )
    assert [page_section.index(finding_id) for finding_id in page_order] == sorted(
        page_section.index(finding_id) for finding_id in page_order
    )


def test_report_ocr_quality_emits_deterministic_actionable_report(tmp_path: Path) -> None:
    fixture = _build_quality_fixture(tmp_path)
    input_paths = (fixture.config_path, fixture.manifest_path, *fixture.ocr_paths)
    input_bytes_before = {path: path.read_bytes() for path in input_paths}

    first_result = _run_report(fixture.config_path)
    assert first_result.returncode == 0, (
        f"report command failed: {first_result.returncode}\n"
        f"stdout:\n{first_result.stdout}\n"
        f"stderr:\n{first_result.stderr}"
    )
    assert first_result.stderr == ""
    assert "ocr-quality.json" in first_result.stdout
    assert "ocr-quality.md" in first_result.stdout

    json_path = fixture.root / "review" / "ocr-quality.json"
    markdown_path = fixture.root / "review" / "ocr-quality.md"
    first_json_bytes = json_path.read_bytes()
    first_markdown_bytes = markdown_path.read_bytes()
    report = json.loads(first_json_bytes)
    markdown = first_markdown_bytes.decode("utf-8")

    assert report["schema_version"] == 1
    assert {"summary", "findings", "replacements", "review_order"} <= set(report)
    assert report["summary"]["page_count"] == 2
    assert report["summary"]["finding_count"] == len(report["findings"])

    findings = report["findings"]
    assert findings
    assert {finding["severity"] for finding in findings} == {"high", "medium", "low"}
    observed_rule_severity = {
        (finding["rule"], finding["severity"]) for finding in findings
    }
    assert set(EXPECTED_RULE_SEVERITY.items()) <= observed_rule_severity

    source_by_page = {1: "rapidocr", 2: "embedded"}
    for finding in findings:
        assert {
            "finding_id",
            "rule",
            "severity",
            "page",
            "line_index",
            "box",
            "text_source",
        } <= set(finding)
        assert isinstance(finding["finding_id"], str) and finding["finding_id"]
        assert finding["page"] in fixture.lines_by_page
        assert isinstance(finding["line_index"], int)
        line = fixture.lines_by_page[finding["page"]][finding["line_index"]]
        assert finding["box"] == _line_box(line)
        assert len(finding["box"]) == 4
        assert all(
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
            for value in finding["box"]
        )
        assert finding["box"][0] < finding["box"][2]
        assert finding["box"][1] < finding["box"][3]
        assert finding["text_source"] == source_by_page[finding["page"]]
        if "score" in finding:
            assert 0 <= finding["score"] <= 1
        if "text" in finding:
            assert isinstance(finding["text"], str)

    assert len({finding["finding_id"] for finding in findings}) == len(findings)
    low_049 = next(
        finding
        for finding in findings
        if finding["rule"] == "low_confidence" and finding["line_index"] == 0
    )
    low_079 = next(
        finding
        for finding in findings
        if finding["rule"] == "low_confidence" and finding["line_index"] == 2
    )
    boundary_050 = next(
        finding
        for finding in findings
        if finding["rule"] == "low_confidence" and finding["line_index"] == 3
    )
    assert (low_049["severity"], low_049["score"]) == ("high", 0.49)
    assert (low_079["severity"], low_079["score"]) == ("medium", 0.79)
    assert (boundary_050["severity"], boundary_050["score"]) == ("medium", 0.50)
    assert any(
        finding["rule"] == "missing_confidence" and finding["line_index"] == 4
        for finding in findings
    )
    assert any(
        finding["rule"] == "garbled_text" and finding["severity"] == "high"
        for finding in findings
    )
    assert any(
        finding["rule"] == "rare_character" and finding["text_source"] == "embedded"
        for finding in findings
    )
    assert any(
        finding["rule"] == "duplicate_line"
        and finding["page"] == 1
        and finding["line_index"] in {8, 9}
        for finding in findings
    )

    _assert_review_order(report)
    _assert_markdown_has_both_entries(markdown, report)

    replacements = report["replacements"]
    assert [entry["old_text"] for entry in replacements] == ["未出现", "错别字"]
    zero_hit, hit = replacements
    assert zero_hit["new_text"] == "不会命中"
    assert zero_hit["hit_count"] == 0
    assert zero_hit["pages"] == []
    assert zero_hit["matches"] == []
    assert hit["old_text"] == "错别字"
    assert hit["new_text"] == "正确字"
    assert hit["hit_count"] == 2
    assert hit["pages"] == [1, 2]
    assert [match["page"] for match in hit["matches"]] == [1, 2]
    assert [match["line_index"] for match in hit["matches"]] == [10, 1]
    assert hit["matches"][0]["box"] == _line_box(fixture.lines_by_page[1][10])
    assert hit["matches"][1]["box"] == _line_box(fixture.lines_by_page[2][1])

    second_result = _run_report(fixture.config_path)
    assert second_result.returncode == 0, second_result.stderr
    assert second_result.stderr == ""
    assert second_result.stdout == first_result.stdout
    assert json_path.read_bytes() == first_json_bytes
    assert markdown_path.read_bytes() == first_markdown_bytes

    for path, expected_bytes in input_bytes_before.items():
        assert path.read_bytes() == expected_bytes

    report_text = (first_json_bytes + first_markdown_bytes).decode("utf-8")
    normalized_report = re.sub(r"[\\/]+", "/", report_text).lower()
    normalized_root = re.sub(r"[\\/]+", "/", str(fixture.root.resolve())).lower()
    assert normalized_root not in normalized_report
    assert not re.search(r"\\b(?:19|20)\\d{2}[-/]\\d{1,2}[-/]\\d{1,2}\\b", report_text)
    for marker in ("generated_at", "created_at", "timestamp"):
        assert marker not in report_text.lower()


def test_cli_mixed_cjk_latin_only_reports_direct_adjacency(tmp_path: Path) -> None:
    fixture = _build_quality_fixture(tmp_path)
    lines = [dict(line) for line in fixture.lines_by_page[1]]
    lines.extend(
        [
            _line("中文 ABC", 400, score=0.96),
            _line("中文、ABC", 425, score=0.96),
            _line("中文123ABC", 450, score=0.96),
            _line("ABC中文", 475, score=0.96),
        ]
    )
    _set_page_lines(fixture, 1, lines)

    result = _run_report(fixture.config_path)
    assert result.returncode == 0, result.stderr
    report = json.loads(
        (fixture.root / "review" / "ocr-quality.json").read_text(encoding="utf-8")
    )

    mixed_findings = [
        finding
        for finding in report["findings"]
        if finding["rule"] == "mixed_cjk_latin"
    ]
    assert [finding["text"] for finding in mixed_findings] == [
        "中英文粘连ABC",
        "ABC中文",
    ]


def test_cli_replacement_counts_all_occurrences_in_each_line(tmp_path: Path) -> None:
    fixture = _build_quality_fixture(tmp_path)
    lines = [dict(line) for line in fixture.lines_by_page[1]]
    lines[10]["text"] = "错别字和错别字"
    _set_page_lines(fixture, 1, lines)

    result = _run_report(fixture.config_path)
    assert result.returncode == 0, result.stderr
    report = json.loads(
        (fixture.root / "review" / "ocr-quality.json").read_text(encoding="utf-8")
    )
    replacement = next(
        entry for entry in report["replacements"] if entry["old_text"] == "错别字"
    )

    assert replacement["hit_count"] == 3
    assert replacement["pages"] == [1, 2]
    assert [
        (match["page"], match["occurrence_count"])
        for match in replacement["matches"]
    ] == [(1, 2), (2, 1)]


def test_cli_summary_counts_lines_by_ocr_text_source(tmp_path: Path) -> None:
    fixture = _build_quality_fixture(tmp_path)

    result = _run_report(fixture.config_path)
    assert result.returncode == 0, result.stderr
    report = json.loads(
        (fixture.root / "review" / "ocr-quality.json").read_text(encoding="utf-8")
    )

    assert report["summary"]["by_text_source"] == {
        "embedded": 3,
        "rapidocr": 11,
    }


def test_cli_duplicate_line_only_reports_same_page_repetition(tmp_path: Path) -> None:
    fixture = _build_quality_fixture(tmp_path)
    page_one_lines = [dict(line) for line in fixture.lines_by_page[1]]
    page_two_lines = [dict(line) for line in fixture.lines_by_page[2]]
    page_one_lines.append(_line("跨页重复页眉", 400, score=0.96))
    page_two_lines.append(_line("跨页重复页眉", 175, score=0.96))
    _set_page_lines(fixture, 1, page_one_lines)
    _set_page_lines(fixture, 2, page_two_lines)

    result = _run_report(fixture.config_path)
    assert result.returncode == 0, result.stderr
    report = json.loads(
        (fixture.root / "review" / "ocr-quality.json").read_text(encoding="utf-8")
    )

    duplicate_texts = {
        finding["text"]
        for finding in report["findings"]
        if finding["rule"] == "duplicate_line"
    }
    assert duplicate_texts == {"重复行证据"}


def test_cli_low_confidence_threshold_can_override_default(tmp_path: Path) -> None:
    fixture = _build_quality_fixture(tmp_path)

    result = _run_report(
        fixture.config_path,
        "--low-confidence-threshold",
        "0.50",
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(
        (fixture.root / "review" / "ocr-quality.json").read_text(encoding="utf-8")
    )

    low_confidence = [
        finding
        for finding in report["findings"]
        if finding["rule"] == "low_confidence"
    ]
    assert [(finding["page"], finding["line_index"]) for finding in low_confidence] == [
        (1, 0)
    ]


@pytest.mark.parametrize("threshold", ["-0.01", "1.01"])
def test_cli_rejects_low_confidence_threshold_outside_range(
    tmp_path: Path, threshold: str
) -> None:
    fixture = _build_quality_fixture(tmp_path)

    result = _run_report(
        fixture.config_path,
        "--low-confidence-threshold",
        threshold,
    )
    assert result.returncode == 2
    assert result.stdout == ""
    assert "threshold" in result.stderr.lower()
    assert not (fixture.root / "review" / "ocr-quality.json").exists()
    assert not (fixture.root / "review" / "ocr-quality.md").exists()


@pytest.mark.parametrize(
    "invalid_box_kind",
    ["zero-area", "non-finite", "non-numeric", "missing-coordinate"],
)
def test_cli_rejects_invalid_finding_boxes(
    tmp_path: Path, invalid_box_kind: str
) -> None:
    fixture = _build_quality_fixture(tmp_path)
    lines = [dict(line) for line in fixture.lines_by_page[1]]
    if invalid_box_kind == "zero-area":
        lines[0]["x1"] = lines[0]["x0"]
    elif invalid_box_kind == "non-finite":
        lines[0]["x1"] = float("nan")
    elif invalid_box_kind == "non-numeric":
        lines[0]["x1"] = "not-a-number"
    else:
        del lines[0]["y1"]
    _set_page_lines(fixture, 1, lines)

    result = _run_report(fixture.config_path)
    assert result.returncode == 2
    assert result.stdout == ""
    assert "box" in result.stderr.lower()
    _assert_no_absolute_path(result.stdout + result.stderr, fixture.root)
    assert not (fixture.root / "review" / "ocr-quality.json").exists()
    assert not (fixture.root / "review" / "ocr-quality.md").exists()


@pytest.mark.parametrize("input_kind", ["invalid", "missing"])
def test_cli_json_input_errors_do_not_expose_absolute_paths(
    tmp_path: Path, input_kind: str
) -> None:
    config_path = tmp_path / "book-config.json"
    if input_kind == "invalid":
        config_path.write_text("{ invalid json", encoding="utf-8")

    result = _run_report(config_path)
    assert result.returncode == 2
    assert result.stdout == ""
    assert result.stderr.lower().startswith("error:")
    assert any(
        keyword in result.stderr.lower()
        for keyword in ("json", "read", "missing", "not found", "exist")
    )
    _assert_no_absolute_path(result.stdout + result.stderr, tmp_path)


@pytest.mark.parametrize("output_option", ["--json-output", "--markdown-output"])
@pytest.mark.parametrize("input_kind", ["config", "manifest", "ocr-1", "ocr-2"])
def test_cli_rejects_report_output_overwriting_input(
    tmp_path: Path, output_option: str, input_kind: str
) -> None:
    fixture = _build_quality_fixture(tmp_path)
    input_paths = (fixture.config_path, fixture.manifest_path, *fixture.ocr_paths)
    input_bytes_before = {path: path.read_bytes() for path in input_paths}
    input_path = {
        "config": fixture.config_path,
        "manifest": fixture.manifest_path,
        "ocr-1": fixture.ocr_paths[0],
        "ocr-2": fixture.ocr_paths[1],
    }[input_kind]
    other_output = fixture.root / "review" / (
        "ocr-quality.md"
        if output_option == "--json-output"
        else "ocr-quality.json"
    )

    result = _run_report(fixture.config_path, output_option, str(input_path))

    assert result.returncode == 2
    assert result.stdout == ""
    assert not other_output.exists()
    _assert_no_absolute_path(result.stderr, fixture.root)
    for path, expected_bytes in input_bytes_before.items():
        assert path.read_bytes() == expected_bytes


def test_cli_rejects_same_json_and_markdown_output_path(tmp_path: Path) -> None:
    fixture = _build_quality_fixture(tmp_path)
    input_paths = (fixture.config_path, fixture.manifest_path, *fixture.ocr_paths)
    input_bytes_before = {path: path.read_bytes() for path in input_paths}
    shared_output = fixture.root / "review" / "same-report"

    result = _run_report(
        fixture.config_path,
        "--json-output",
        str(shared_output),
        "--markdown-output",
        str(shared_output),
    )

    assert result.returncode == 2
    assert result.stdout == ""
    assert not shared_output.exists()
    _assert_no_absolute_path(result.stderr, fixture.root)
    for path, expected_bytes in input_bytes_before.items():
        assert path.read_bytes() == expected_bytes


def _set_absolute_text_source(fixture: QualityFixture, source_location: str) -> None:
    absolute_source = str(fixture.root.resolve())
    if source_location == "ocr-payload":
        ocr_path = fixture.ocr_paths[0]
        payload = json.loads(ocr_path.read_text(encoding="utf-8"))
        payload["text_source"] = absolute_source
        _write_json(ocr_path, payload)
        return

    ocr_path = fixture.ocr_paths[0]
    payload = json.loads(ocr_path.read_text(encoding="utf-8"))
    payload.pop("text_source", None)
    _write_json(ocr_path, payload)

    manifest = json.loads(fixture.manifest_path.read_text(encoding="utf-8"))
    manifest["pages"][0]["text_source"] = absolute_source
    _write_json(fixture.manifest_path, manifest)


@pytest.mark.parametrize("source_location", ["ocr-payload", "manifest"])
def test_cli_normalizes_absolute_text_sources_in_report(
    tmp_path: Path, source_location: str
) -> None:
    fixture = _build_quality_fixture(tmp_path)
    _set_absolute_text_source(fixture, source_location)

    result = _run_report(fixture.config_path)

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    json_path = fixture.root / "review" / "ocr-quality.json"
    markdown_path = fixture.root / "review" / "ocr-quality.md"
    report_bytes = json_path.read_bytes()
    markdown_bytes = markdown_path.read_bytes()
    report = json.loads(report_bytes)

    assert report["summary"]["by_text_source"] == {
        "embedded": 3,
        "unknown": 11,
    }
    affected_findings = [
        finding for finding in report["findings"] if finding["page"] == 1
    ]
    assert affected_findings
    assert {finding["text_source"] for finding in affected_findings} == {"unknown"}
    report_text = (report_bytes + markdown_bytes).decode("utf-8")
    _assert_no_absolute_path(report_text, fixture.root)
