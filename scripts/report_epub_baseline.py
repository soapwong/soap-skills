#!/usr/bin/env python3
"""Emit a deterministic, privacy-preserving EPUB conversion baseline summary.

The input files contain book metadata, paths, OCR text, and image captions.  This
tool deliberately reads only the fields needed for aggregate counts and emits a
fixed allowlist of numeric metrics plus controlled OCR mode names.

Usage::

    python scripts/report_epub_baseline.py inspection.json book-config.json [manifest.json]
    python scripts/report_epub_baseline.py inspection.json book-config.json --manifest manifest.json
    python scripts/report_epub_baseline.py inspection.json book-config.json --manifest manifest.json --run-build --verify-epub
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any, NoReturn, Sequence


OCR_MODES = frozenset(("embedded", "rapidocr"))
REQUIRED_INSPECTION_LISTS = ("visual_candidates", "article_candidates")
REQUIRED_CONFIG_LISTS = (
    "articles",
    "visuals",
    "ignored_visual_candidates",
    "skip_pages",
    "text_checks",
    "forbidden_text",
)
REPO_ROOT = Path(__file__).resolve().parents[1]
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


class InputError(ValueError):
    """An input file is unreadable or does not match the summary contract."""


class ToolExecutionError(RuntimeError):
    """A child conversion tool failed without exposing its private output."""


class PrivacyArgumentParser(argparse.ArgumentParser):
    """Keep argparse from echoing arbitrary command-line values on errors."""

    def error(self, message: str) -> NoReturn:
        raise InputError("invalid command-line arguments")


def load_json(path: Path, label: str) -> dict[str, Any]:
    """Load one JSON object without exposing the caller's path in errors."""

    try:
        with path.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
    except FileNotFoundError as error:
        raise InputError(f"{label} input could not be read") from error
    except UnicodeDecodeError as error:
        raise InputError(f"{label} input is not valid UTF-8") from error
    except json.JSONDecodeError as error:
        raise InputError(
            f"{label} input contains invalid JSON at line {error.lineno}, column {error.colno}"
        ) from error
    except OSError as error:
        raise InputError(f"{label} input could not be read") from error

    if not isinstance(value, dict):
        raise InputError(f"{label} input must be a JSON object")
    return value


def require_field(payload: dict[str, Any], field: str, label: str) -> Any:
    if field not in payload:
        raise InputError(f"{label} input missing required field: {field}")
    return payload[field]


def require_list(payload: dict[str, Any], field: str, label: str) -> list[Any]:
    value = require_field(payload, field, label)
    if not isinstance(value, list):
        raise InputError(f"{label} input field '{field}' must be an array")
    return value


def require_nonnegative_int(payload: dict[str, Any], field: str, label: str) -> int:
    value = require_field(payload, field, label)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise InputError(f"{label} input field '{field}' must be a non-negative integer")
    return value


def validate_visuals(visuals: list[Any]) -> int:
    enabled_count = 0
    for index, visual in enumerate(visuals, start=1):
        if not isinstance(visual, dict):
            raise InputError(f"book-config input field 'visuals' item {index} must be an object")
        enabled = visual.get("enabled", False)
        if not isinstance(enabled, bool):
            raise InputError(
                f"book-config input field 'visuals' item {index} field 'enabled' must be boolean"
            )
        if enabled:
            enabled_count += 1
    return enabled_count


def validate_ocr_mode(value: Any, field: str) -> str:
    if not isinstance(value, str) or value not in OCR_MODES:
        raise InputError(f"manifest input has unsupported {field}")
    return value


def manifest_metrics(manifest: dict[str, Any], expected_page_count: int) -> tuple[str, dict[str, int]]:
    manifest_page_count = require_nonnegative_int(manifest, "page_count", "manifest")
    if manifest_page_count != expected_page_count:
        raise InputError("manifest input page_count does not match inspection input page_count")

    ocr_mode = validate_ocr_mode(
        require_field(manifest, "selected_text_source", "manifest"),
        "selected_text_source",
    )
    pages = manifest.get("pages")
    if pages is None:
        return ocr_mode, {}
    if not isinstance(pages, list):
        raise InputError("manifest input field 'pages' must be an array")
    if len(pages) != manifest_page_count:
        raise InputError("manifest input field 'pages' length does not match page_count")

    modes: Counter[str] = Counter()
    for index, page in enumerate(pages, start=1):
        if not isinstance(page, dict):
            raise InputError(f"manifest input field 'pages' item {index} must be an object")
        page_mode = validate_ocr_mode(
            require_field(page, "text_source", "manifest"),
            "page text_source",
        )
        modes[page_mode] += 1
    return ocr_mode, dict(sorted(modes.items()))


def build_summary(
    inspection_path: Path,
    config_path: Path,
    manifest_path: Path | None = None,
) -> dict[str, Any]:
    """Build the fixed aggregate summary exposed by the CLI."""

    inspection = load_json(inspection_path, "inspection")
    config = load_json(config_path, "book-config")
    page_count = require_nonnegative_int(inspection, "page_count", "inspection")
    inspection_lists = {
        field: require_list(inspection, field, "inspection")
        for field in REQUIRED_INSPECTION_LISTS
    }
    config_lists = {
        field: require_list(config, field, "book-config")
        for field in REQUIRED_CONFIG_LISTS
    }

    ocr_mode: str | None = None
    ocr_page_mode_counts: dict[str, int] = {}
    if manifest_path is not None:
        manifest = load_json(manifest_path, "manifest")
        ocr_mode, ocr_page_mode_counts = manifest_metrics(manifest, page_count)

    enabled_visual_count = validate_visuals(config_lists["visuals"])
    text_check_count = len(config_lists["text_checks"])
    forbidden_text_check_count = len(config_lists["forbidden_text"])

    # Every value is derived from a whitelisted field.  In particular, no input
    # object is copied into the result, which prevents metadata and OCR leakage.
    return {
        "article_candidate_count": len(inspection_lists["article_candidates"]),
        "chapter_count": len(config_lists["articles"]),
        "check_count": text_check_count + forbidden_text_check_count,
        "configured_visual_count": len(config_lists["visuals"]),
        "enabled_visual_count": enabled_visual_count,
        "forbidden_text_check_count": forbidden_text_check_count,
        "ignored_visual_candidate_count": len(config_lists["ignored_visual_candidates"]),
        "ocr_mode": ocr_mode,
        "ocr_page_mode_counts": ocr_page_mode_counts,
        "page_count": page_count,
        "skip_page_count": len(config_lists["skip_pages"]),
        "text_check_count": text_check_count,
        "visual_candidate_count": len(inspection_lists["visual_candidates"]),
    }


def run_tool(
    script: Path,
    config_path: Path,
    label: str,
    extra_args: Sequence[str] = (),
) -> None:
    """Run a conversion tool while keeping all child output private."""

    command = [sys.executable, str(script), str(config_path), *extra_args]
    try:
        result = subprocess.run(
            command,
            cwd=REPO_ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except (OSError, ValueError) as error:
        raise ToolExecutionError(f"{label} could not be started") from error
    if result.returncode:
        raise ToolExecutionError(f"{label} failed (exit code {result.returncode})")


def run_build(config_path: Path) -> float:
    """Build one book and return the measured wall-clock duration in seconds."""

    started = time.perf_counter()
    run_tool(BUILD_SCRIPT, config_path, "EPUB build")
    return round(time.perf_counter() - started, 3)


def verify_epub(config_path: Path) -> str:
    """Validate an EPUB produced from one book configuration."""

    with tempfile.TemporaryDirectory(prefix="epub-baseline-verify-") as directory:
        report_path = Path(directory) / "external-validation.json"
        run_tool(
            VALIDATE_SCRIPT,
            config_path,
            "EPUB validation",
            ("--external-report", str(report_path)),
        )
        try:
            with report_path.open("r", encoding="utf-8") as handle:
                report = json.load(handle)
        except (FileNotFoundError, OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ToolExecutionError("EPUB validation report could not be read") from error
        if not isinstance(report, dict):
            raise ToolExecutionError("EPUB validation report has an invalid status")
        status = report.get("status")
        if status == "pass":
            return "passed"
        if status == "degraded":
            return "degraded"
        raise ToolExecutionError("EPUB validation report has an invalid status")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = PrivacyArgumentParser(
        description="Report privacy-preserving aggregate metrics for an EPUB conversion."
    )
    parser.add_argument("inspection", type=Path, metavar="INSPECTION_JSON")
    parser.add_argument("book_config", type=Path, metavar="BOOK_CONFIG_JSON")
    parser.add_argument("manifest", type=Path, nargs="?", metavar="MANIFEST_JSON")
    parser.add_argument("--manifest", dest="manifest_option", type=Path, metavar="PATH")
    parser.add_argument(
        "--run-build",
        action="store_true",
        help="build the configured EPUB with the current Python interpreter",
    )
    parser.add_argument(
        "--verify-epub",
        action="store_true",
        help="validate the configured EPUB with the repository validator",
    )
    args = parser.parse_args(argv)
    if args.manifest is not None and args.manifest_option is not None:
        parser.error("manifest supplied twice")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = parse_args(argv)
        inspection_path = args.inspection.resolve()
        config_path = args.book_config.resolve()
        manifest_path = args.manifest_option or args.manifest
        if manifest_path is not None:
            manifest_path = manifest_path.resolve()
        summary = build_summary(inspection_path, config_path, manifest_path)
        if args.run_build:
            summary["build_seconds"] = run_build(config_path)
        if args.verify_epub:
            summary["validation_status"] = verify_epub(config_path)
    except (InputError, ToolExecutionError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2 if isinstance(error, InputError) else 1

    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
