from __future__ import annotations

import json
import importlib.util
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "report_epub_baseline.py"
BUILD_SCRIPT = (
    ROOT
    / "skills"
    / "document-processing"
    / "scan-pdf-to-text-epub"
    / "scripts"
    / "build_epub.py"
)
VALIDATE_SCRIPT = (
    ROOT
    / "skills"
    / "document-processing"
    / "scan-pdf-to-text-epub"
    / "scripts"
    / "validate_epub.py"
)
PAGE_WIDTH = 600
PAGE_HEIGHT = 800


def write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def png_chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


def write_page_png(path: Path) -> None:
    rows = bytearray()
    for y in range(PAGE_HEIGHT):
        rows.append(0)
        for x in range(PAGE_WIDTH):
            in_visual = 100 <= x < 500 and 300 <= y < 500
            if in_visual:
                pixel = (30 + x % 40, 55 + y % 50, 90 + (x + y) % 60)
            else:
                pixel = (250, 250, 250)
            rows.extend(pixel)

    png = b"\x89PNG\r\n\x1a\n"
    png += png_chunk(
        b"IHDR",
        struct.pack(">IIBBBBB", PAGE_WIDTH, PAGE_HEIGHT, 8, 2, 0, 0, 0),
    )
    png += png_chunk(b"IDAT", zlib.compress(bytes(rows), level=6))
    png += png_chunk(b"IEND", b"")
    path.write_bytes(png)


def line(
    text: str,
    y0: int,
    y1: int,
    *,
    x0: int = 80,
    x1: int = 520,
) -> dict[str, object]:
    return {"text": text, "x0": x0, "y0": y0, "x1": x1, "y1": y1}


@dataclass(frozen=True)
class MinimalBook:
    inspection: Path
    config: Path
    manifest: Path
    output_epub: Path
    title: str
    private_text: str


def minimal_inspection() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "page_count": 3,
        "visual_candidates": [],
        "article_candidates": [],
    }


def minimal_config() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "articles": [],
        "visuals": [],
        "ignored_visual_candidates": [],
        "skip_pages": [],
        "text_checks": [],
        "forbidden_text": [],
    }


def create_minimal_book(root: Path, *, broken_manifest: bool = False, invalid_epub: bool = False) -> MinimalBook:
    pages_dir = root / "pages"
    output_dir = root / "output"
    pages_dir.mkdir(parents=True)
    output_dir.mkdir()

    title = "私有测试标题不应输出"
    private_text = "私有测试正文不应输出"
    forbidden_text = "私有图中文字不应输出"
    page_image = pages_dir / "page-0001.png"
    page_text = pages_dir / "page-0001.json"
    write_page_png(page_image)
    write_json(
        page_text,
        {
            "page": 1,
            "pdf_width": PAGE_WIDTH,
            "pdf_height": PAGE_HEIGHT,
            "lines": [
                line(title, 80, 100),
                line(private_text, 160, 182),
                line(forbidden_text, 370, 390, x0=140, x1=460),
                line("私有测试视觉之后的正文内容不应输出", 550, 572),
                line("1", 760, 780, x0=290, x1=310),
            ],
        },
    )

    manifest = root / "manifest.json"
    write_json(
        manifest,
        {
            "page_count": 1,
            "source_pdf": str(root / "private-source.pdf"),
            "work_dir": str(root),
            "selected_text_source": "rapidocr",
            "pages": [
                {
                    "page": 1,
                    "image": str(page_image),
                    "text": str(page_text),
                    "pdf_width": PAGE_WIDTH,
                    "pdf_height": PAGE_HEIGHT,
                    "text_source": "rapidocr",
                }
            ],
        },
    )

    inspection = root / "inspection.json"
    write_json(
        inspection,
        {
            "schema_version": 1,
            "page_count": 1,
            "visual_candidates": [{"candidate_id": "visual-001", "caption": forbidden_text}],
            "article_candidates": [],
        },
    )

    output_epub = output_dir / "private-test.epub"
    output_txt = output_dir / "private-test.txt"
    config = {
        "schema_version": 1,
        "manifest": str(root / "missing-manifest.json") if broken_manifest else str(manifest),
        "inspection": str(inspection),
        "output_epub": str(output_epub),
        "output_txt": str(output_txt),
        "metadata": {
            "title": title,
            "creator": "私有测试作者不应输出",
            "language": "zh-CN",
        },
        "publication": {
            "identifier": "urn:uuid:22222222-3333-4444-8555-666666666666",
            "modified_utc": "2026-08-30T00:00:00Z",
        },
        "page_offset": 0,
        "content_start_page": 1,
        "content_end_page": 1,
        "skip_pages": [],
        "running_headers": [title],
        "header_patterns": [],
        "footer_patterns": [],
        "note_patterns": [],
        "replacements": {},
        "front_matter": [],
        "articles": [
            {
                "title": "私有测试章节不应输出",
                "date": "",
                "start_page": 1,
                "end_page": 1,
                "strip_opening": False,
            }
        ],
        "chunk_size": 20,
        "visuals": [
            {
                "candidate_id": "visual-001",
                "enabled": True,
                "id": "figure-001",
                "kind": "figure",
                "page": 1,
                "caption": "私有测试视觉图注不应输出",
                "region": [300, 520],
                "crop": [100, 300, 500, 500],
            }
        ],
        "ignored_visual_candidates": [],
        "text_checks": [{"page": 1, "contains": private_text}],
        "forbidden_text": [forbidden_text],
    }
    config_path = root / "book-config.json"
    write_json(config_path, config)
    if invalid_epub:
        output_epub.write_bytes(b"not-an-epub")

    return MinimalBook(inspection, config_path, manifest, output_epub, title, private_text)


def run_report(
    inspection: Any,
    config: Any,
    manifest: Any | None = None,
    *,
    invalid_inspection: str | None = None,
    extra_args: list[str] | None = None,
) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory(prefix="epub-baseline-private-") as directory:
        root = Path(directory)
        inspection_path = root / "inspection.json"
        config_path = root / "book-config.json"
        write_json(config_path, config)
        if invalid_inspection is None:
            write_json(inspection_path, inspection)
        else:
            inspection_path.write_text(invalid_inspection, encoding="utf-8")

        command = [sys.executable, str(SCRIPT), str(inspection_path), str(config_path)]
        if manifest is not None:
            manifest_path = root / "manifest.json"
            write_json(manifest_path, manifest)
            command.append(str(manifest_path))
        command.extend(extra_args or [])
        return subprocess.run(
            command,
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )


def run_minimal_book(
    *extra_args: str,
    broken_manifest: bool = False,
    invalid_epub: bool = False,
) -> tuple[subprocess.CompletedProcess[str], tuple[str, ...]]:
    with tempfile.TemporaryDirectory(prefix="epub-baseline-private-book-") as directory:
        root = Path(directory)
        book = create_minimal_book(
            root,
            broken_manifest=broken_manifest,
            invalid_epub=invalid_epub,
        )
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                str(book.inspection),
                str(book.config),
                str(book.manifest),
                *extra_args,
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        return result, (book.title, book.private_text, str(root))


def load_report_module():
    spec = importlib.util.spec_from_file_location("report_epub_baseline_under_test", SCRIPT)
    if spec is None or spec.loader is None:
        raise AssertionError("could not load report_epub_baseline.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def rewrite_epub_member(path: Path, member: str, replacements: dict[bytes, bytes]) -> None:
    temporary = path.with_name(path.name + ".rewrite")
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(
        temporary, "w", compression=zipfile.ZIP_STORED
    ) as target:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename == member:
                for old, new in replacements.items():
                    data = data.replace(old, new)
            target.writestr(info, data)
    temporary.replace(path)


def build_and_validate_minimal_book(root: Path) -> MinimalBook:
    book = create_minimal_book(root)
    built = subprocess.run(
        [sys.executable, str(BUILD_SCRIPT), str(book.config)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if built.returncode != 0:
        raise AssertionError(built.stdout + built.stderr)
    return book


class ReportEpubBaselineTests(unittest.TestCase):
    def test_reports_only_stable_aggregate_metrics(self) -> None:
        inspection = {
            "schema_version": 1,
            "page_count": 3,
            "manifest": "C:/private/源书/manifest.json",
            "visual_candidates": [
                {
                    "candidate_id": "visual-002",
                    "caption": "不应输出的图注",
                    "nearby_lines": ["不应输出的正文"],
                },
                {"candidate_id": "visual-001", "caption": "另一条图注"},
            ],
            "article_candidates": [{"title_guess": "不应输出的章节标题"}],
        }
        config = {
            "schema_version": 1,
            "manifest": "C:/private/源书/manifest.json",
            "inspection": "C:/private/源书/inspection.json",
            "output_epub": "C:/private/源书/不应输出.epub",
            "metadata": {
                "title": "不应输出的书名",
                "creator": "不应输出的作者",
                "publisher": "不应输出的出版社",
            },
            "articles": [{"title": "章节一"}, {"title": "章节二"}],
            "visuals": [
                {"id": "figure-01", "enabled": True, "caption": "不应输出的视觉图注"},
                {"id": "figure-02", "enabled": False, "caption": "不应输出的禁用图注"},
            ],
            "ignored_visual_candidates": ["visual-001"],
            "skip_pages": [2],
            "text_checks": [{"page": 1, "contains": "不应输出的正文检查"}],
            "forbidden_text": ["不应输出的 OCR 片段"],
        }
        manifest = {
            "schema_version": 1,
            "source_pdf": "C:/private/源书/不应输出.pdf",
            "work_dir": "C:/private/源书/work",
            "page_count": 3,
            "selected_text_source": "rapidocr",
            "pages": [
                {"page": 1, "text_source": "rapidocr", "text": "不应输出的 OCR 片段"},
                {"page": 2, "text_source": "rapidocr"},
                {"page": 3, "text_source": "embedded"},
            ],
        }

        result = run_report(inspection, config, manifest)

        self.assertEqual(result.returncode, 0, result.stderr)
        expected = {
            "article_candidate_count": 1,
            "chapter_count": 2,
            "check_count": 2,
            "configured_visual_count": 2,
            "enabled_visual_count": 1,
            "forbidden_text_check_count": 1,
            "ignored_visual_candidate_count": 1,
            "ocr_mode": "rapidocr",
            "ocr_page_mode_counts": {"embedded": 1, "rapidocr": 2},
            "page_count": 3,
            "skip_page_count": 1,
            "text_check_count": 1,
            "visual_candidate_count": 2,
        }
        self.assertEqual(json.loads(result.stdout), expected)
        self.assertEqual(
            result.stdout,
            json.dumps(expected, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        )
        for private_value in (
            "不应输出的书名",
            "不应输出的作者",
            "不应输出的图注",
            "不应输出的正文",
            "不应输出的 OCR 片段",
            "C:/private/源书",
        ):
            self.assertNotIn(private_value, result.stdout)
            self.assertNotIn(private_value, result.stderr)

    def test_omitting_manifest_keeps_summary_stable_without_ocr_mode(self) -> None:
        result = run_report(minimal_inspection(), minimal_config())

        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual(summary["page_count"], 3)
        self.assertIsNone(summary["ocr_mode"])
        self.assertEqual(summary["ocr_page_mode_counts"], {})

    def test_run_build_and_verify_reports_measured_time_and_degraded_status(self) -> None:
        result, sensitive_values = run_minimal_book("--run-build", "--verify-epub")

        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads(result.stdout)
        self.assertIsInstance(summary["build_seconds"], float)
        self.assertGreaterEqual(summary["build_seconds"], 0)
        self.assertEqual(summary["validation_status"], "degraded")
        for private_value in sensitive_values:
            self.assertNotIn(private_value, result.stdout)
            self.assertNotIn(private_value, result.stderr)

    def test_verify_epub_reads_external_status_without_leaking_temporary_report_path(
        self,
    ) -> None:
        result, sensitive_values = run_minimal_book("--run-build", "--verify-epub")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["validation_status"], "degraded")
        self.assertNotIn("external-validation.json", result.stdout)
        self.assertNotIn("external-validation.json", result.stderr)
        for private_value in sensitive_values:
            self.assertNotIn(private_value, result.stdout)
            self.assertNotIn(private_value, result.stderr)

    def test_verify_epub_maps_structured_pass_status_without_reading_stdout(self) -> None:
        module = load_report_module()
        captured: dict[str, object] = {}

        def fake_run_tool(script, config_path, label, extra_args=()):
            captured["args"] = tuple(extra_args)
            report_path = Path(extra_args[1])
            report_path.write_text('{"status": "pass"}\n', encoding="utf-8")

        with tempfile.TemporaryDirectory(prefix="epub-baseline-verify-test-") as directory:
            config_path = Path(directory) / "book-config.json"
            with patch.object(module, "run_tool", side_effect=fake_run_tool):
                self.assertEqual(module.verify_epub(config_path), "passed")

        self.assertEqual(captured["args"][0], "--external-report")
        self.assertFalse(Path(captured["args"][1]).exists())

    def test_verify_epub_maps_structured_degraded_status(self) -> None:
        module = load_report_module()

        def fake_run_tool(script, config_path, label, extra_args=()):
            Path(extra_args[1]).write_text('{"status": "degraded"}\n', encoding="utf-8")

        with tempfile.TemporaryDirectory(prefix="epub-baseline-verify-test-") as directory:
            config_path = Path(directory) / "book-config.json"
            with patch.object(module, "run_tool", side_effect=fake_run_tool):
                self.assertEqual(module.verify_epub(config_path), "degraded")

    def test_validator_checks_navigation_shape_and_spine_targets(self) -> None:
        cases = (
            (b"epub:type='toc'", b"epub:type='landmarks'", "toc"),
            (b"<ol>", b"<ul>", "ol"),
            (b"article-001.xhtml", b"style.css", "spine"),
        )
        for index, (old, new, expected) in enumerate(cases, start=1):
            with self.subTest(case=index):
                with tempfile.TemporaryDirectory(prefix="epub-baseline-nav-test-") as directory:
                    book = build_and_validate_minimal_book(Path(directory))
                    rewrite_epub_member(book.output_epub, "EPUB/nav.xhtml", {old: new})
                    result = subprocess.run(
                        [sys.executable, str(VALIDATE_SCRIPT), str(book.config)],
                        cwd=ROOT,
                        capture_output=True,
                        text=True,
                        check=False,
                    )

                self.assertNotEqual(result.returncode, 0)
                self.assertIn(expected, result.stdout.lower())

    def test_build_failure_reports_only_a_non_private_error(self) -> None:
        result, sensitive_values = run_minimal_book("--run-build", broken_manifest=True)

        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("ERROR: EPUB build failed", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        for private_value in sensitive_values:
            self.assertNotIn(private_value, result.stdout)
            self.assertNotIn(private_value, result.stderr)

    def test_validation_failure_never_reports_passed(self) -> None:
        result, sensitive_values = run_minimal_book("--verify-epub", invalid_epub=True)

        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("ERROR: EPUB validation failed", result.stderr)
        self.assertNotIn("passed", result.stdout.lower() + result.stderr.lower())
        for private_value in sensitive_values:
            self.assertNotIn(private_value, result.stdout)
            self.assertNotIn(private_value, result.stderr)

    def test_manual_build_time_and_validation_status_are_rejected(self) -> None:
        result = run_report(
            minimal_inspection(),
            minimal_config(),
            extra_args=[
                "--build-seconds",
                "1.7074",
                "--validation-status",
                "passed",
            ],
        )

        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("ERROR: invalid command-line arguments", result.stderr)
        self.assertNotIn("1.7074", result.stderr)

    def test_missing_required_field_is_a_clear_non_private_error(self) -> None:
        inspection = minimal_inspection()
        del inspection["visual_candidates"]

        result = run_report(inspection, minimal_config())

        self.assertEqual(result.returncode, 2)
        self.assertIn(
            "inspection input missing required field: visual_candidates", result.stderr
        )
        self.assertNotIn("inspection.json", result.stderr)

    def test_invalid_json_is_a_clear_non_private_error(self) -> None:
        result = run_report(
            minimal_inspection(),
            minimal_config(),
            invalid_inspection='{"page_count":',
        )

        self.assertEqual(result.returncode, 2)
        self.assertIn("inspection input contains invalid JSON", result.stderr)
        self.assertNotIn("inspection.json", result.stderr)

    def test_invalid_manifest_mode_is_rejected_without_echoing_input(self) -> None:
        manifest = {
            "page_count": 3,
            "selected_text_source": "标题和正文不应回显",
        }

        result = run_report(minimal_inspection(), minimal_config(), manifest)

        self.assertEqual(result.returncode, 2)
        self.assertIn("manifest input has unsupported selected_text_source", result.stderr)
        self.assertNotIn("标题和正文不应回显", result.stderr)


if __name__ == "__main__":
    unittest.main()
