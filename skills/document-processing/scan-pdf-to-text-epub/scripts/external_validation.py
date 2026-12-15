"""Run independent EPUB validators and write a deterministic status report.

This module deliberately has no dependency on the repository's internal EPUB
validator.  It is a release-time boundary for tools which read the final EPUB
from disk, and its report contains only stable, path-free evidence.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.metadata
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Mapping, Sequence
from xml.etree import ElementTree as ET


REPORT_SCHEMA_VERSION = 1
EXPECTED_EPUBCHECK_VERSION = "5.3.0"
EXPECTED_EBOOKLIB_VERSION = "0.20"
DEFAULT_TIMEOUT_SECONDS = 120.0
EPUB_NS = "http://www.idpf.org/2007/ops"
XHTML_NS = "http://www.w3.org/1999/xhtml"

ToolStatus = Literal["pass", "fail", "skipped", "error"]


class ValidationInputError(Exception):
    """Raised when the requested final EPUB or report cannot be used."""


@dataclass(frozen=True)
class ToolResult:
    tool: str
    version: str
    version_source: Literal["detected", "expected"]
    status: ToolStatus
    reason: str
    exit_code: int | None
    command_summary: str
    details: Mapping[str, int] | None = None
    exception_type: str | None = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "command_summary": self.command_summary,
            "exit_code": self.exit_code,
            "reason": self.reason,
            "status": self.status,
            "tool": self.tool,
            "version": self.version,
            "version_source": self.version_source,
        }
        if self.details is not None:
            result["details"] = dict(self.details)
        if self.exception_type is not None:
            result["exception_type"] = self.exception_type
        return result


@dataclass(frozen=True)
class ValidationReport:
    epub_sha256: str
    epubcheck: ToolResult
    ebooklib: ToolResult
    require_epubcheck: bool

    @property
    def status(self) -> Literal["pass", "degraded", "fail"]:
        statuses = {self.epubcheck.status, self.ebooklib.status}
        if statuses & {"fail", "error"}:
            return "fail"
        if "skipped" in statuses:
            return "degraded"
        return "pass"

    @property
    def blocking(self) -> bool:
        if self.epubcheck.status in {"fail", "error"} or self.ebooklib.status in {
            "fail",
            "error",
        }:
            return True
        if not self.require_epubcheck:
            return False
        return self.epubcheck.status != "pass" or self.ebooklib.status != "pass"

    def to_dict(self) -> dict[str, Any]:
        return {
            "ebooklib": self.ebooklib.to_dict(),
            "epub": {"sha256": self.epub_sha256},
            "epubcheck": self.epubcheck.to_dict(),
            "schema_version": REPORT_SCHEMA_VERSION,
            "status": self.status,
            "summary": {
                "blocking": self.blocking,
                "require_epubcheck": self.require_epubcheck,
                "status": self.status,
            },
        }


EPUBCHECK_COMMAND_SUMMARY = (
    "java -jar <epubcheck-jar> <epub> --json <epubcheck-report> --failonwarnings"
)
EBOOKLIB_COMMAND_SUMMARY = "ebooklib.epub.read_epub(<epub>)"
EPUBCHECK_COUNT_FIELDS = ("nFatal", "nError", "nWarning", "nUsage")
SAFE_EXCEPTION_TYPE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}\Z")


def _normalized_exception_type(error: BaseException) -> str:
    """Return only a bounded, path-free exception class name."""

    try:
        name = type(error).__name__
    except Exception:
        return "Exception"
    if not isinstance(name, str):
        return "Exception"
    normalized = name.strip()
    if SAFE_EXCEPTION_TYPE.fullmatch(normalized) is None:
        return "Exception"
    return normalized


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
    except OSError as error:
        raise ValidationInputError("epub_read_failed") from error
    return digest.hexdigest()


def _resolved_path(value: str | os.PathLike[str]) -> Path:
    try:
        return Path(value).expanduser().resolve()
    except (OSError, RuntimeError, TypeError) as error:
        raise ValidationInputError("invalid_path") from error


def _same_path(first: Path, second: Path) -> bool:
    try:
        return first.resolve() == second.resolve()
    except (OSError, RuntimeError):
        return os.path.normcase(os.path.abspath(first)) == os.path.normcase(
            os.path.abspath(second)
        )


def _find_java(java: str | os.PathLike[str] | None) -> str | None:
    if java is None:
        return shutil.which("java")

    candidate = os.fspath(java)
    if not candidate:
        return None
    candidate_path = Path(candidate)
    if candidate_path.is_file():
        return candidate
    if len(candidate_path.parts) == 1:
        return shutil.which(candidate)
    return None


def _skipped_epubcheck(reason: str) -> ToolResult:
    return ToolResult(
        tool="EPUBCheck",
        version=EXPECTED_EPUBCHECK_VERSION,
        version_source="expected",
        status="skipped",
        reason=reason,
        exit_code=None,
        command_summary=EPUBCHECK_COMMAND_SUMMARY,
    )


def _read_epubcheck_report(path: Path) -> tuple[dict[str, int] | None, str | None]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, "report_missing"
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None, "report_invalid"

    if not isinstance(payload, dict):
        return None, "report_invalid"
    checker = payload.get("checker")
    if not isinstance(checker, dict):
        return None, "report_invalid"
    if checker.get("checkerVersion") != EXPECTED_EPUBCHECK_VERSION:
        return None, "version_mismatch"

    counts: dict[str, int] = {}
    for name in EPUBCHECK_COUNT_FIELDS:
        value = checker.get(name)
        if type(value) is not int or value < 0:
            return None, "report_invalid"
        counts[name] = value
    return counts, None


def _run_epubcheck(
    epub_path: Path,
    *,
    java: str | os.PathLike[str] | None,
    epubcheck_jar: str | os.PathLike[str] | None,
    timeout_seconds: float,
) -> ToolResult:
    java_command = _find_java(java)
    if java_command is None:
        return _skipped_epubcheck("java_not_found")

    if epubcheck_jar is None:
        return _skipped_epubcheck("epubcheck_jar_not_provided")
    jar_path = _resolved_path(epubcheck_jar)
    if not jar_path.is_file():
        return _skipped_epubcheck("epubcheck_jar_not_found")

    try:
        with tempfile.TemporaryDirectory(prefix="epubcheck-") as temporary_directory:
            json_path = Path(temporary_directory) / "epubcheck.json"
            command = [
                java_command,
                "-jar",
                str(jar_path),
                str(epub_path),
                "--json",
                str(json_path),
                "--failonwarnings",
            ]
            completed = subprocess.run(
                command,
                capture_output=True,
                check=False,
                encoding="utf-8",
                errors="replace",
                text=True,
                timeout=timeout_seconds,
            )
            counts, report_error = _read_epubcheck_report(json_path)
    except subprocess.TimeoutExpired as error:
        return ToolResult(
            tool="EPUBCheck",
            version=EXPECTED_EPUBCHECK_VERSION,
            version_source="expected",
            status="fail",
            reason="timeout",
            exit_code=None,
            command_summary=EPUBCHECK_COMMAND_SUMMARY,
            exception_type=_normalized_exception_type(error),
        )
    except (OSError, ValueError) as error:
        return ToolResult(
            tool="EPUBCheck",
            version=EXPECTED_EPUBCHECK_VERSION,
            version_source="expected",
            status="error",
            reason="execution_error",
            exit_code=None,
            command_summary=EPUBCHECK_COMMAND_SUMMARY,
            exception_type=_normalized_exception_type(error),
        )

    if report_error is not None:
        return ToolResult(
            tool="EPUBCheck",
            version=EXPECTED_EPUBCHECK_VERSION,
            version_source="expected",
            status="error",
            reason=report_error,
            exit_code=completed.returncode,
            command_summary=EPUBCHECK_COMMAND_SUMMARY,
        )

    assert counts is not None
    if any(counts[name] for name in ("nFatal", "nError", "nWarning")):
        status: ToolStatus = "fail"
        reason = "issues_reported"
    elif completed.returncode != 0:
        status = "fail"
        reason = "nonzero_exit"
    else:
        status = "pass"
        reason = "validated_report"
    return ToolResult(
        tool="EPUBCheck",
        version=EXPECTED_EPUBCHECK_VERSION,
        version_source="detected",
        status=status,
        reason=reason,
        exit_code=completed.returncode,
        command_summary=EPUBCHECK_COMMAND_SUMMARY,
        details=counts,
    )


def _ebooklib_version(module: Any) -> tuple[str, Literal["detected", "expected"]]:
    module_version = getattr(module, "__version__", None)
    if isinstance(module_version, str) and module_version.strip():
        return module_version.strip(), "detected"
    try:
        return importlib.metadata.version("EbookLib"), "detected"
    except importlib.metadata.PackageNotFoundError:
        return EXPECTED_EBOOKLIB_VERSION, "expected"


def _ebooklib_failure(
    version: str,
    version_source: Literal["detected", "expected"],
    reason: str,
    details: Mapping[str, int],
    *,
    exception_type: str | None = None,
) -> ToolResult:
    return ToolResult(
        tool="ebooklib",
        version=version,
        version_source=version_source,
        status="fail",
        reason=reason,
        exit_code=None,
        command_summary=EBOOKLIB_COMMAND_SUMMARY,
        details=details,
        exception_type=exception_type,
    )


def _ebook_item_properties(item: Any) -> set[str]:
    properties = getattr(item, "properties", ())
    if isinstance(properties, str):
        return set(properties.split())
    try:
        return {value for value in properties if isinstance(value, str)}
    except TypeError:
        return set()


def _ebook_item_id(item: Any) -> str | None:
    getter = getattr(item, "get_id", None)
    try:
        value = getter() if callable(getter) else getattr(item, "id", None)
    except Exception:
        return None
    return value if isinstance(value, str) and value else None


def _ebook_spine_id(entry: Any) -> str | None:
    if isinstance(entry, (tuple, list)) and entry:
        value = entry[0]
    elif isinstance(entry, str):
        value = entry
    else:
        value = getattr(entry, "id", None)
    return value if isinstance(value, str) and value else None


def _ebook_item_content(item: Any) -> bytes | None:
    getter = getattr(item, "get_content", None)
    if not callable(getter):
        return None
    content = getter()
    if isinstance(content, bytes):
        return content
    if isinstance(content, bytearray):
        return bytes(content)
    if isinstance(content, memoryview):
        return content.tobytes()
    if isinstance(content, str):
        return content.encode("utf-8")
    return None


def _ebook_toc_navs(root: ET.Element) -> list[ET.Element]:
    toc_attribute = f"{{{EPUB_NS}}}type"
    nav_tag = f"{{{XHTML_NS}}}nav"
    return [
        element
        for element in root.iter()
        if element.tag == nav_tag
        and "toc" in element.attrib.get(toc_attribute, "").split()
    ]


def _ebook_has_body(root: ET.Element) -> bool:
    body_tag = f"{{{XHTML_NS}}}body"
    return any(element.tag == body_tag for element in root.iter())


def _run_ebooklib(epub_path: Path) -> ToolResult:
    try:
        import ebooklib
        from ebooklib import epub
    except ImportError:
        return ToolResult(
            tool="ebooklib",
            version=EXPECTED_EBOOKLIB_VERSION,
            version_source="expected",
            status="skipped",
            reason="ebooklib_not_installed",
            exit_code=None,
            command_summary=EBOOKLIB_COMMAND_SUMMARY,
        )

    version, version_source = _ebooklib_version(ebooklib)
    try:
        book = epub.read_epub(str(epub_path))
        spine_value = getattr(book, "spine", None)
        spine = list(spine_value) if spine_value else []
        documents = list(book.get_items_of_type(ebooklib.ITEM_DOCUMENT))
        images = list(book.get_items_of_type(ebooklib.ITEM_IMAGE))
    except Exception as error:
        return ToolResult(
            tool="ebooklib",
            version=version,
            version_source=version_source,
            status="fail",
            reason="parse_error",
            exit_code=None,
            command_summary=EBOOKLIB_COMMAND_SUMMARY,
            exception_type=_normalized_exception_type(error),
        )

    details: dict[str, int] = {
        "document_count": len(documents),
        "image_count": len(images),
        "nav_count": 0,
        "readable_nav_count": 0,
        "readable_document_count": 0,
        "readable_body_document_count": 0,
        "readable_image_count": 0,
        "spine_count": len(spine),
        "spine_document_count": 0,
        "readable_spine_document_count": 0,
        "readable_spine_body_document_count": 0,
        "toc_count": 0,
    }
    document_records: list[tuple[str | None, bool, bool, bool]] = []
    document_ids: set[str] = set()
    for document in documents:
        item_id = _ebook_item_id(document)
        if item_id is not None:
            document_ids.add(item_id)
        is_nav = "nav" in _ebook_item_properties(document)
        is_readable = False
        has_body = False
        try:
            content = _ebook_item_content(document)
        except Exception as error:
            return _ebooklib_failure(
                version,
                version_source,
                "content_read_error",
                details,
                exception_type=_normalized_exception_type(error),
            )
        if content:
            is_readable = True
            details["readable_document_count"] += 1
            try:
                root = ET.fromstring(content)
            except (ET.ParseError, UnicodeError) as error:
                return _ebooklib_failure(
                    version,
                    version_source,
                    "document_parse_error",
                    details,
                    exception_type=_normalized_exception_type(error),
                )
            toc_navs = _ebook_toc_navs(root)
            details["toc_count"] += len(toc_navs)
            is_nav = is_nav or bool(toc_navs)
            has_body = _ebook_has_body(root)
        if is_nav:
            details["nav_count"] += 1
            if is_readable:
                details["readable_nav_count"] += 1
        if is_readable and not is_nav and has_body:
            details["readable_body_document_count"] += 1
        document_records.append((item_id, is_nav, is_readable, has_body))

    for image in images:
        try:
            content = _ebook_item_content(image)
        except Exception:
            continue
        if content:
            details["readable_image_count"] += 1

    spine_ids = [_ebook_spine_id(entry) for entry in spine]
    details["spine_document_count"] = sum(
        1 for item_id in spine_ids if item_id is not None and item_id in document_ids
    )
    readable_by_id = {
        item_id: (is_nav, is_readable, has_body)
        for item_id, is_nav, is_readable, has_body in document_records
        if item_id is not None
    }
    details["readable_spine_document_count"] = sum(
        1
        for item_id in spine_ids
        if item_id is not None
        and item_id in readable_by_id
        and readable_by_id[item_id][1]
    )
    details["readable_spine_body_document_count"] = sum(
        1
        for item_id in spine_ids
        if item_id is not None
        and item_id in readable_by_id
        and readable_by_id[item_id][1]
        and not readable_by_id[item_id][0]
        and readable_by_id[item_id][2]
    )

    if not spine:
        return _ebooklib_failure(version, version_source, "empty_spine", details)

    if not documents:
        return _ebooklib_failure(version, version_source, "no_document_items", details)

    if details["spine_document_count"] != len(spine):
        return _ebooklib_failure(version, version_source, "spine_document_mismatch", details)

    if not details["readable_document_count"]:
        return _ebooklib_failure(version, version_source, "no_readable_documents", details)

    if details["nav_count"] == 0:
        return _ebooklib_failure(version, version_source, "no_nav_document", details)
    if details["nav_count"] > 1:
        return _ebooklib_failure(version, version_source, "multiple_nav_documents", details)
    if details["toc_count"] == 0:
        return _ebooklib_failure(version, version_source, "no_toc_nav", details)
    if details["toc_count"] > 1:
        return _ebooklib_failure(version, version_source, "multiple_toc_navs", details)
    if details["readable_body_document_count"] == 0:
        return _ebooklib_failure(version, version_source, "no_readable_body_documents", details)
    if details["readable_spine_body_document_count"] == 0:
        return _ebooklib_failure(version, version_source, "no_readable_spine_documents", details)
    if details["image_count"] and details["readable_image_count"] == 0:
        return _ebooklib_failure(version, version_source, "no_readable_images", details)

    return ToolResult(
        tool="ebooklib",
        version=version,
        version_source=version_source,
        status="pass",
        reason="parsed_final_epub",
        exit_code=None,
        command_summary=EBOOKLIB_COMMAND_SUMMARY,
        details=details,
    )


def run_external_validation(
    epub_path: str | os.PathLike[str],
    *,
    java: str | os.PathLike[str] | None = None,
    epubcheck_jar: str | os.PathLike[str] | None = None,
    report_path: str | os.PathLike[str] | None = None,
    require_epubcheck: bool = False,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> ValidationReport:
    """Validate one final EPUB and optionally write its deterministic report."""

    if timeout_seconds <= 0:
        raise ValidationInputError("timeout_must_be_positive")
    final_epub = _resolved_path(epub_path)
    if not final_epub.is_file():
        raise ValidationInputError("epub_not_found")

    if report_path is not None:
        report_target = _resolved_path(report_path)
        if _same_path(final_epub, report_target):
            raise ValidationInputError("report_must_differ_from_epub")

    with ThreadPoolExecutor(max_workers=2) as executor:
        sha_future = executor.submit(_sha256, final_epub)
        epubcheck_future = executor.submit(
            _run_epubcheck,
            final_epub,
            java=java,
            epubcheck_jar=epubcheck_jar,
            timeout_seconds=timeout_seconds,
        )
        ebooklib_future = executor.submit(_run_ebooklib, final_epub)
        report = ValidationReport(
            epub_sha256=sha_future.result(),
            epubcheck=epubcheck_future.result(),
            ebooklib=ebooklib_future.result(),
            require_epubcheck=require_epubcheck,
        )
    if report_path is not None:
        write_report(report, report_path)
    return report


def write_report(
    report: ValidationReport | Mapping[str, Any],
    report_path: str | os.PathLike[str],
) -> None:
    """Write a stable, sorted JSON representation without environment paths."""

    payload = report.to_dict() if isinstance(report, ValidationReport) else dict(report)
    target = _resolved_path(report_path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    except (OSError, TypeError, ValueError) as error:
        raise ValidationInputError("report_write_failed") from error


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run EPUBCheck and ebooklib against one final EPUB."
    )
    parser.add_argument("epub", type=Path, help="final EPUB file")
    parser.add_argument(
        "--java",
        type=Path,
        help="Java executable used for EPUBCheck",
    )
    parser.add_argument(
        "--epubcheck-jar",
        type=Path,
        help="EPUBCheck jar; missing files are reported as skipped",
    )
    parser.add_argument(
        "--report",
        type=Path,
        help="deterministic JSON report path",
    )
    parser.add_argument(
        "--require-epubcheck",
        action="store_true",
        help="release gate: require both EPUBCheck and ebooklib to pass; skipped/fail/error block",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help="EPUBCheck timeout in seconds",
    )
    return parser.parse_args(argv)


def _default_report_path(epub_path: Path) -> Path:
    return epub_path.with_name(f"{epub_path.stem}.external-validation.json")


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    report_path = args.report or _default_report_path(args.epub)
    try:
        report = run_external_validation(
            args.epub,
            java=args.java,
            epubcheck_jar=args.epubcheck_jar,
            report_path=report_path,
            require_epubcheck=args.require_epubcheck,
            timeout_seconds=args.timeout,
        )
    except ValidationInputError as error:
        print(f"ERROR: external validation could not run ({error})", file=sys.stderr)
        return 2

    if report.blocking:
        print("FAIL: external validation is blocked")
        return 1
    if report.status == "pass":
        print("PASS: external validation completed")
    elif report.status == "fail":
        print("WARN: external validation recorded a tool failure")
    else:
        print("WARN: external validation completed with skipped checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
