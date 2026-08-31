from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw


REPO_ROOT = Path(__file__).resolve().parents[1]
SUGGEST_SCRIPT = (
    REPO_ROOT
    / "skills"
    / "document-processing"
    / "scan-pdf-to-text-epub"
    / "scripts"
    / "suggest_structure.py"
)


def _write_json(path: Path, value: object) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _line(text: str, top: int, *, left: int = 70, right: int = 530) -> dict[str, Any]:
    return {
        "text": text,
        "x0": left,
        "y0": top,
        "x1": right,
        "y1": top + 22,
        "score": 0.97,
    }


def _page_lines(page: int) -> list[dict[str, Any]]:
    if page == 2:
        return [
            _line("目录", 70, left=250, right=350),
            _line("第一章 起点 ........ 1", 150),
            _line("第二章 方法 ........ 5", 195),
            _line("第三章 收束 ........ 9", 240),
        ]
    if page == 4:
        return [_line("第一章 起点", 90), _line("第一章正文内容。", 170)]
    if page == 8:
        return [
            _line("第二章", 88, right=260),
            _line("方法", 120, right=220),
            _line("第二章正文内容。", 180),
        ]
    if page == 12:
        return [_line("第三章 收束", 90), _line("第三章正文内容。", 170)]
    return [_line(f"第{page}页合成正文内容。", 160)]


def _build_structure_fixture(
    tmp_path: Path, *, page_count: int = 12
) -> tuple[Path, tuple[Path, ...]]:
    root = tmp_path / "synthetic-structure-book"
    text_dir = root / "text"
    image_dir = root / "pages"
    text_dir.mkdir(parents=True)
    image_dir.mkdir(parents=True)

    pages: list[dict[str, Any]] = []
    inputs: list[Path] = []
    for page in range(1, page_count + 1):
        text_path = text_dir / f"page-{page:04d}.json"
        image_path = image_dir / f"page-{page:04d}.png"
        _write_json(
            text_path,
            {
                "page": page,
                "pdf_width": 600,
                "pdf_height": 800,
                "text_source": "rapidocr",
                "lines": _page_lines(page),
            },
        )
        image = Image.new("RGB", (600, 800), "white")
        draw = ImageDraw.Draw(image)
        for line in _page_lines(page):
            draw.rectangle(
                (
                    line["x0"],
                    line["y0"],
                    line["x1"],
                    line["y1"],
                ),
                fill=(32, 32, 32),
            )
        image.save(image_path, format="PNG")
        pages.append(
            {
                "page": page,
                "text": f"text/{text_path.name}",
                "image": f"pages/{image_path.name}",
                "text_source": "rapidocr",
                "pdf_width": 600,
                "pdf_height": 800,
            }
        )
        inputs.extend((text_path, image_path))

    source_pdf = root / "synthetic-source.pdf"
    source_pdf.write_bytes(b"%PDF-1.4 synthetic fixture\n")
    inspection_path = root / "inspection.json"
    _write_json(
        inspection_path,
        {"schema_version": 2, "visual_candidates": []},
    )
    manifest_path = root / "manifest.json"
    _write_json(
        manifest_path,
        {
            "schema_version": 1,
            "source_pdf": str(source_pdf),
            "work_dir": str(root),
            "page_count": len(pages),
            "pages": pages,
        },
    )
    config_path = root / "book-config.json"
    _write_json(
        config_path,
        {
            "schema_version": 2,
            "manifest": "manifest.json",
            "inspection": "inspection.json",
            "output_epub": str(root / "synthetic.epub"),
            "output_txt": str(root / "synthetic.txt"),
            "page_offset": 0,
            "content_start_page": 1,
            "content_end_page": page_count,
            "skip_pages": [],
            "running_headers": [],
            "header_patterns": [],
            "footer_patterns": [],
            "articles": [],
            "ignored_structure_candidates": [],
        },
    )
    inputs.extend((source_pdf, inspection_path, manifest_path, config_path))
    return config_path, tuple(inputs)


def _rewrite_toc_with_split_title_and_page_boxes(config_path: Path) -> None:
    toc_path = config_path.parent / "text" / "page-0002.json"
    toc = json.loads(toc_path.read_text(encoding="utf-8"))
    toc["lines"] = [
        _line("目录", 70, left=250, right=350),
        _line("第一章 起点", 150, left=70, right=350),
        _line("1", 154, left=470, right=510),
        _line("第二章 方法", 195, left=70, right=350),
        _line("5", 199, left=470, right=510),
        _line("第三章 收束", 240, left=70, right=350),
        _line("9", 244, left=470, right=510),
    ]
    _write_json(toc_path, toc)


def _rewrite_toc_with_narrow_split_title_and_page_boxes(config_path: Path) -> None:
    toc_path = config_path.parent / "text" / "page-0002.json"
    toc = json.loads(toc_path.read_text(encoding="utf-8"))
    toc["lines"] = [
        _line("目录", 70, left=250, right=350),
        _line("第一章 起点", 150, left=70, right=450),
        _line("1", 154, left=460, right=500),
        _line("第二章 方法", 195, left=70, right=450),
        _line("5", 199, left=460, right=500),
        _line("第三章 收束", 240, left=70, right=450),
        _line("9", 244, left=460, right=500),
    ]
    _write_json(toc_path, toc)


def _rewrite_toc_with_offset_outlier(config_path: Path) -> None:
    toc_path = config_path.parent / "text" / "page-0002.json"
    toc = json.loads(toc_path.read_text(encoding="utf-8"))
    toc["lines"] = [
        _line("目录", 70, left=250, right=350),
        _line("第一章 起点 ........ 1", 150),
        _line("第二章 方法 ........ 5", 195),
        _line("第三章 收束 ........ 9", 240),
        _line("第四章 终点 ........ 14", 285),
    ]
    _write_json(toc_path, toc)
    for page, title in (
        (4, "第一章 起点"),
        (8, "第二章 方法"),
        (12, "第三章 收束"),
        (16, "第四章 终点"),
    ):
        page_path = config_path.parent / "text" / f"page-{page:04d}.json"
        payload = json.loads(page_path.read_text(encoding="utf-8"))
        payload["lines"] = [_line(title, 90), _line(f"{title}正文内容。", 170)]
        _write_json(page_path, payload)


def _rewrite_fixture_with_repeated_margins(config_path: Path) -> None:
    toc_path = config_path.parent / "text" / "page-0002.json"
    toc = json.loads(toc_path.read_text(encoding="utf-8"))
    toc["lines"] = [
        _line("第二页普通正文内容。", 250),
        _line("正文区保留的普通文字。", 310),
    ]
    _write_json(toc_path, toc)

    for page in range(3, 13):
        page_path = config_path.parent / "text" / f"page-{page:04d}.json"
        payload = json.loads(page_path.read_text(encoding="utf-8"))
        payload["lines"] = [
            _line("合成结构书", 40, left=220, right=380),
            *payload["lines"],
            _line("正文区重复短句。", 360),
            _line(str(page - 3), 720, left=280, right=320),
        ]
        _write_json(page_path, payload)


def _rewrite_fixture_with_blank_and_non_content_pages(config_path: Path) -> None:
    blank_text_path = config_path.parent / "text" / "page-0003.json"
    blank_text = json.loads(blank_text_path.read_text(encoding="utf-8"))
    blank_text["lines"] = []
    _write_json(blank_text_path, blank_text)
    Image.new("RGB", (600, 800), "white").save(
        config_path.parent / "pages" / "page-0003.png",
        format="PNG",
    )

    sparse_text_path = config_path.parent / "text" / "page-0005.json"
    sparse_text = json.loads(sparse_text_path.read_text(encoding="utf-8"))
    sparse_text["lines"] = [
        _line("稀疏页标题", 200),
        _line("少量文字", 240),
    ]
    _write_json(sparse_text_path, sparse_text)
    sparse_image = Image.new("RGB", (600, 800), "white")
    sparse_draw = ImageDraw.Draw(sparse_image)
    sparse_draw.rectangle((100, 200, 150, 204), fill=(240, 240, 240))
    sparse_draw.rectangle((100, 240, 135, 244), fill=(240, 240, 240))
    sparse_image.save(
        config_path.parent / "pages" / "page-0005.png",
        format="PNG",
    )


def _run_suggestions(
    config_path: Path,
    *,
    json_output: Path | None = None,
    markdown_output: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    python = os.environ.get("SCAN_PDF_EPUB_PYTHON", sys.executable)
    command = [python, str(SUGGEST_SCRIPT), str(config_path)]
    if json_output is not None:
        command.extend(["--json-output", str(json_output)])
    if markdown_output is not None:
        command.extend(["--markdown-output", str(markdown_output)])
    return subprocess.run(
        command,
        cwd=REPO_ROOT,
        capture_output=True,
        check=False,
        encoding="utf-8",
        errors="replace",
        text=True,
    )


def _assert_review_order(report: dict[str, Any]) -> None:
    candidates = report["candidates"]
    by_id = {candidate["candidate_id"]: candidate for candidate in candidates}
    pending_ids = report["review_order"]["pending"]
    by_page_ids = report["review_order"]["by_page"]
    assert set(pending_ids) == {
        candidate["candidate_id"]
        for candidate in candidates
        if candidate["status"] == "pending"
    }
    assert set(by_page_ids) == set(by_id)

    pending_keys = [
        (
            -by_id[candidate_id]["confidence"],
            by_id[candidate_id]["kind"],
            by_id[candidate_id]["source_pages"][0],
            candidate_id,
        )
        for candidate_id in pending_ids
    ]
    page_keys = [
        (
            by_id[candidate_id]["source_pages"][0],
            by_id[candidate_id]["kind"],
            candidate_id,
        )
        for candidate_id in by_page_ids
    ]
    assert pending_keys == sorted(pending_keys)
    assert page_keys == sorted(page_keys)


def test_cli_suggests_toc_articles_and_consistent_page_offset(tmp_path: Path) -> None:
    config_path, input_paths = _build_structure_fixture(tmp_path)
    input_bytes = {path: path.read_bytes() for path in input_paths}

    first = _run_suggestions(config_path)
    assert first.returncode == 0, (
        f"command failed: {first.returncode}\nstdout:\n{first.stdout}\nstderr:\n{first.stderr}"
    )
    assert first.stderr == ""

    review_dir = config_path.parent / "review"
    json_path = review_dir / "structure-suggestions.json"
    markdown_path = review_dir / "structure-suggestions.md"
    first_json = json_path.read_bytes()
    first_markdown = markdown_path.read_bytes()
    report = json.loads(first_json)
    markdown = first_markdown.decode("utf-8")

    assert report["schema_version"] == 1
    assert set(report) == {"schema_version", "summary", "candidates", "review_order"}
    assert report["summary"]["page_count"] == 12
    assert report["summary"]["candidate_count"] == len(report["candidates"])

    candidate_ids = [candidate["candidate_id"] for candidate in report["candidates"]]
    assert len(candidate_ids) == len(set(candidate_ids))
    for candidate in report["candidates"]:
        assert {
            "candidate_id",
            "kind",
            "confidence",
            "status",
            "source_pages",
            "reason_codes",
            "proposed_change",
            "evidence",
        } <= set(candidate)
        assert candidate["candidate_id"].startswith("structure-")
        assert 0 <= candidate["confidence"] <= 1
        assert candidate["status"] == "pending"
        assert candidate["source_pages"] == sorted(set(candidate["source_pages"]))
        assert candidate["source_pages"]
        assert candidate["reason_codes"]
        assert set(candidate["proposed_change"]) == {"field", "operation", "value"}

    toc = next(candidate for candidate in report["candidates"] if candidate["kind"] == "toc_page")
    assert toc["source_pages"] == [2]
    assert toc["proposed_change"] == {
        "field": "skip_pages",
        "operation": "add",
        "value": 2,
    }

    offset = next(
        candidate for candidate in report["candidates"] if candidate["kind"] == "page_offset"
    )
    assert offset["proposed_change"] == {
        "field": "page_offset",
        "operation": "set",
        "value": -3,
    }

    articles = [
        candidate for candidate in report["candidates"] if candidate["kind"] == "article"
    ]
    article_values = [candidate["proposed_change"]["value"] for candidate in articles]
    assert [value["title"] for value in article_values] == [
        "第一章 起点",
        "第二章 方法",
        "第三章 收束",
    ]
    assert [value["start_page"] for value in article_values] == [4, 8, 12]
    assert [value["end_page"] for value in article_values] == [7, 11, 12]
    assert all(candidate["proposed_change"]["field"] == "articles" for candidate in articles)
    assert all(candidate["proposed_change"]["operation"] == "upsert" for candidate in articles)

    _assert_review_order(report)
    assert "## 待处理" in markdown
    assert "## 按页复核" in markdown
    assert all(candidate_id in markdown for candidate_id in candidate_ids)

    second = _run_suggestions(config_path)
    assert second.returncode == 0, second.stderr
    assert second.stdout == first.stdout
    assert json_path.read_bytes() == first_json
    assert markdown_path.read_bytes() == first_markdown
    for path, expected in input_bytes.items():
        assert path.read_bytes() == expected

    report_text = (first_json + first_markdown).decode("utf-8")
    normalized_report = re.sub(r"[\\/]+", "/", report_text).lower()
    normalized_root = re.sub(r"[\\/]+", "/", str(config_path.parent.resolve())).lower()
    assert normalized_root not in normalized_report
    assert not re.search(r"\b(?:19|20)\d{2}[-/]\d{1,2}[-/]\d{1,2}\b", report_text)
    for marker in ("generated_at", "created_at", "timestamp"):
        assert marker not in report_text.lower()


def test_cli_assembles_split_toc_boxes_for_articles(tmp_path: Path) -> None:
    config_path, _ = _build_structure_fixture(tmp_path)
    _rewrite_toc_with_split_title_and_page_boxes(config_path)

    result = _run_suggestions(config_path)
    assert result.returncode == 0, (
        f"command failed: {result.returncode}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    report = json.loads(
        (config_path.parent / "review" / "structure-suggestions.json").read_text(
            encoding="utf-8"
        )
    )

    toc = next(
        (candidate for candidate in report["candidates"] if candidate["kind"] == "toc_page"),
        None,
    )
    assert toc is not None, report
    assert toc["proposed_change"] == {
        "field": "skip_pages",
        "operation": "add",
        "value": 2,
    }

    offset = next(
        (
            candidate
            for candidate in report["candidates"]
            if candidate["kind"] == "page_offset"
        ),
        None,
    )
    assert offset is not None, report
    assert offset["proposed_change"] == {
        "field": "page_offset",
        "operation": "set",
        "value": -3,
    }

    articles = [
        candidate
        for candidate in report["candidates"]
        if candidate["kind"] == "article"
    ]
    article_values = [candidate["proposed_change"]["value"] for candidate in articles]
    assert [(value["title"], value["start_page"]) for value in article_values] == [
        ("第一章 起点", 4),
        ("第二章 方法", 8),
        ("第三章 收束", 12),
    ]


def test_cli_assembles_narrow_split_toc_boxes_for_articles(tmp_path: Path) -> None:
    config_path, _ = _build_structure_fixture(tmp_path)
    _rewrite_toc_with_narrow_split_title_and_page_boxes(config_path)

    result = _run_suggestions(config_path)
    assert result.returncode == 0, (
        f"command failed: {result.returncode}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    report = json.loads(
        (config_path.parent / "review" / "structure-suggestions.json").read_text(
            encoding="utf-8"
        )
    )

    articles = [
        candidate
        for candidate in report["candidates"]
        if candidate["kind"] == "article"
    ]
    article_values = [candidate["proposed_change"]["value"] for candidate in articles]
    assert [(value["title"], value["start_page"]) for value in article_values] == [
        ("第一章 起点", 4),
        ("第二章 方法", 8),
        ("第三章 收束", 12),
    ]


def test_cli_uses_only_exactly_consistent_toc_offset_matches(
    tmp_path: Path,
) -> None:
    config_path, _ = _build_structure_fixture(tmp_path, page_count=16)
    _rewrite_toc_with_offset_outlier(config_path)

    result = _run_suggestions(config_path)
    assert result.returncode == 0, (
        f"command failed: {result.returncode}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    report = json.loads(
        (config_path.parent / "review" / "structure-suggestions.json").read_text(
            encoding="utf-8"
        )
    )

    offset = next(
        candidate
        for candidate in report["candidates"]
        if candidate["kind"] == "page_offset"
    )
    evidence = offset["evidence"]
    assert evidence["match_count"] == 3
    assert evidence["offset_support"] == 3
    assert evidence["offset_consistency"] == 0.75
    assert offset["source_pages"] == [2, 4, 8, 12]

    articles = [
        candidate
        for candidate in report["candidates"]
        if candidate["kind"] == "article"
    ]
    article_values = [candidate["proposed_change"]["value"] for candidate in articles]
    assert [(value["title"], value["start_page"]) for value in article_values] == [
        ("第一章 起点", 4),
        ("第二章 方法", 8),
        ("第三章 收束", 12),
    ]
    assert not any(value["title"] == "第四章 终点" for value in article_values)


def test_cli_rejects_same_custom_report_path_without_changing_inputs(
    tmp_path: Path,
) -> None:
    config_path, input_paths = _build_structure_fixture(tmp_path)
    input_bytes = {path: path.read_bytes() for path in input_paths}
    same_path = tmp_path / "custom-report.out"

    result = _run_suggestions(
        config_path,
        json_output=same_path,
        markdown_output=same_path,
    )

    assert result.returncode == 2
    assert "different paths" in result.stderr
    assert not same_path.exists()
    for path, expected in input_bytes.items():
        assert path.read_bytes() == expected


@pytest.mark.parametrize(
    "protected_name",
    [
        "config",
        "manifest",
        "ocr",
        "page_image",
        "source_pdf",
        "inspection",
        "output_epub",
        "output_txt",
    ],
)
def test_cli_rejects_protected_custom_report_paths_without_changing_inputs(
    tmp_path: Path,
    protected_name: str,
) -> None:
    config_path, input_paths = _build_structure_fixture(tmp_path)
    input_bytes = {path: path.read_bytes() for path in input_paths}
    protected_paths = {
        "config": config_path,
        "manifest": config_path.parent / "manifest.json",
        "ocr": config_path.parent / "text" / "page-0001.json",
        "page_image": config_path.parent / "pages" / "page-0001.png",
        "source_pdf": config_path.parent / "synthetic-source.pdf",
        "inspection": config_path.parent / "inspection.json",
        "output_epub": config_path.parent / "synthetic.epub",
        "output_txt": config_path.parent / "synthetic.txt",
    }
    safe_markdown_path = tmp_path / "safe-report.md"

    result = _run_suggestions(
        config_path,
        json_output=protected_paths[protected_name],
        markdown_output=safe_markdown_path,
    )

    assert result.returncode == 2
    assert "must not overwrite" in result.stderr
    assert not safe_markdown_path.exists()
    for path, expected in input_bytes.items():
        assert path.read_bytes() == expected


def test_cli_suggests_position_aware_repeated_margin_candidates(tmp_path: Path) -> None:
    config_path, _ = _build_structure_fixture(tmp_path)
    _rewrite_fixture_with_repeated_margins(config_path)

    result = _run_suggestions(config_path)
    assert result.returncode == 0, (
        f"command failed: {result.returncode}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    report = json.loads(
        (config_path.parent / "review" / "structure-suggestions.json").read_text(
            encoding="utf-8"
        )
    )

    candidates = report["candidates"]
    assert {candidate["kind"] for candidate in candidates} == {
        "running_header",
        "footer_pattern",
        "page_offset",
    }
    assert not any(
        candidate["kind"] in {"toc_page", "article"} for candidate in candidates
    )

    by_kind = {candidate["kind"]: candidate for candidate in candidates}
    expected_pages = list(range(3, 13))
    for candidate in candidates:
        assert candidate["status"] == "pending"
        assert candidate["source_pages"] == expected_pages
        assert candidate["reason_codes"]
        assert candidate["evidence"]
        assert any(
            isinstance(value, (int, float, list, dict))
            for value in candidate["evidence"].values()
        )

    assert by_kind["running_header"]["proposed_change"] == {
        "field": "running_headers",
        "operation": "add",
        "value": "合成结构书",
    }

    footer_change = by_kind["footer_pattern"]["proposed_change"]
    assert footer_change["field"] == "footer_patterns"
    assert footer_change["operation"] == "add"
    footer_pattern = footer_change["value"]
    assert isinstance(footer_pattern, str)
    assert footer_pattern.startswith("^")
    assert footer_pattern.endswith("$")
    assert all(
        re.fullmatch(footer_pattern, str(page - 3)) is not None
        for page in range(3, 13)
    )
    assert re.fullmatch(footer_pattern, "12345") is None
    assert re.fullmatch(footer_pattern, "1a") is None
    assert re.fullmatch(footer_pattern, "１２") is None

    assert by_kind["page_offset"]["proposed_change"] == {
        "field": "page_offset",
        "operation": "set",
        "value": -3,
    }


def test_cli_preserves_structure_candidate_decisions_across_runs(
    tmp_path: Path,
) -> None:
    config_path, _ = _build_structure_fixture(tmp_path)
    _rewrite_fixture_with_repeated_margins(config_path)

    first = _run_suggestions(config_path)
    assert first.returncode == 0, (
        f"command failed: {first.returncode}\nstdout:\n{first.stdout}\nstderr:\n{first.stderr}"
    )
    review_path = config_path.parent / "review" / "structure-suggestions.json"
    first_report = json.loads(review_path.read_text(encoding="utf-8"))
    first_by_kind = {
        candidate["kind"]: candidate for candidate in first_report["candidates"]
    }

    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["running_headers"] = [
        "\u3000\u5408\u6210\u3000\u7ed3\u6784\u4e66\u00a0"
    ]
    config["page_offset"] = -3
    config["footer_patterns"] = [r"^[0-9]{1,4} $"]
    config["ignored_structure_candidates"] = [
        first_by_kind["footer_pattern"]["candidate_id"]
    ]
    _write_json(config_path, config)
    configured_bytes = config_path.read_bytes()

    second = _run_suggestions(config_path)
    assert second.returncode == 0, (
        f"command failed: {second.returncode}\nstdout:\n{second.stdout}\nstderr:\n{second.stderr}"
    )
    second_report = json.loads(review_path.read_text(encoding="utf-8"))
    second_by_kind = {
        candidate["kind"]: candidate for candidate in second_report["candidates"]
    }

    assert {
        kind: candidate["candidate_id"] for kind, candidate in second_by_kind.items()
    } == {
        kind: candidate["candidate_id"] for kind, candidate in first_by_kind.items()
    }
    assert second_by_kind["running_header"]["status"] == "configured"
    assert second_by_kind["page_offset"]["status"] == "configured"
    assert second_by_kind["footer_pattern"]["status"] == "ignored"
    assert config_path.read_bytes() == configured_bytes


def test_cli_suggests_blank_and_non_content_pages_without_body_false_positives(
    tmp_path: Path,
) -> None:
    config_path, _ = _build_structure_fixture(tmp_path)
    _rewrite_fixture_with_blank_and_non_content_pages(config_path)

    result = _run_suggestions(config_path)
    assert result.returncode == 0, (
        f"command failed: {result.returncode}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    report = json.loads(
        (config_path.parent / "review" / "structure-suggestions.json").read_text(
            encoding="utf-8"
        )
    )

    by_kind = {
        candidate["kind"]: candidate
        for candidate in report["candidates"]
        if candidate["kind"] in {"blank_page", "non_content_page"}
    }
    assert set(by_kind) == {"blank_page", "non_content_page"}
    assert by_kind["blank_page"]["source_pages"] == [3]
    assert by_kind["non_content_page"]["source_pages"] == [5]
    for kind, candidate in by_kind.items():
        assert candidate["status"] == "pending"
        assert candidate["proposed_change"] == {
            "field": "skip_pages",
            "operation": "add",
            "value": candidate["source_pages"][0],
        }
        assert set(candidate["reason_codes"]) >= {
            "low_ink",
            "low_ocr" if kind == "blank_page" else "sparse_ocr",
        }
        assert candidate["evidence"]
        assert all(
            isinstance(value, (int, float))
            for value in candidate["evidence"].values()
        )

    assert not any(
        candidate["kind"] in {"blank_page", "non_content_page"}
        and any(page not in {3, 5} for page in candidate["source_pages"])
        for candidate in report["candidates"]
    )
