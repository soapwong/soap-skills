#!/usr/bin/env python3
"""Build deterministic, local OCR quality reports.

The public surface is intentionally small.  This module owns all input
loading, path resolution, heuristics, ordering, replacement evidence, and
Markdown rendering so the command-line adapter stays thin.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
import unicodedata
from typing import Any, Iterable, Mapping


DEFAULT_LOW_CONFIDENCE_THRESHOLD = 0.80
HIGH_CONFIDENCE_RISK_THRESHOLD = 0.50
RISK_RANK = {"high": 0, "medium": 1, "low": 2}
RULE_SEVERITY = {
    "garbled_text": "high",
    "missing_confidence": "medium",
    "rare_character": "medium",
    "long_number": "medium",
    "duplicate_line": "medium",
    "mixed_cjk_latin": "low",
}
RULES = (
    "low_confidence",
    "garbled_text",
    "missing_confidence",
    "rare_character",
    "long_number",
    "duplicate_line",
    "mixed_cjk_latin",
)

_LONG_NUMBER_PATTERN = re.compile(r"[0-9０-９]{12,}")
_CJK_RANGE = r"\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
_MIXED_CJK_LATIN_PATTERN = re.compile(
    rf"(?:[{_CJK_RANGE}][A-Za-z]|[A-Za-z][{_CJK_RANGE}])"
)
_GARBLED_PATTERN = re.compile(
    r"\ufffd|\ufffc|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]"
)


class QualityReportError(ValueError):
    """Raised when the configured OCR inputs cannot form a report."""


@dataclass(frozen=True)
class LoadedBook:
    config: dict[str, Any]
    pages: list[dict[str, Any]]
    work_dir: Path
    page_count: int
    protected_paths: frozenset[Path]


def _read_json(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        detail = error.strerror or error.__class__.__name__
        raise QualityReportError(f"cannot read {label}: {detail}") from error
    except UnicodeError as error:
        raise QualityReportError(f"cannot decode {label} as UTF-8") from error
    except json.JSONDecodeError as error:
        raise QualityReportError(
            f"invalid JSON in {label} at line {error.lineno}, column {error.colno}"
        ) from error
    if not isinstance(value, dict):
        raise QualityReportError(f"{label} root must be an object")
    return value


def _resolve_json_path(base_dir: Path, value: Any, field_name: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise QualityReportError(f"{field_name} must be a non-empty path")
    path = Path(value)
    return path if path.is_absolute() else base_dir / path


def _optional_path(base_dir: Path, value: Any) -> Path | None:
    if not isinstance(value, str) or not value.strip():
        return None
    path = Path(value)
    return (path if path.is_absolute() else base_dir / path).resolve()


def _page_number(raw_page: Mapping[str, Any], fallback: int) -> int:
    value = raw_page.get("page", fallback)
    try:
        return int(value)
    except (TypeError, ValueError) as error:
        raise QualityReportError(f"page number is not an integer: {value!r}") from error


def _text_source(payload: Mapping[str, Any], page: Mapping[str, Any]) -> str:
    for candidate in (payload.get("text_source"), page.get("text_source")):
        if isinstance(candidate, str) and candidate.strip():
            normalized = candidate.strip().casefold()
            return normalized if normalized in {"rapidocr", "embedded"} else "unknown"
    return "unknown"


def _load_book(config_path: Path) -> LoadedBook:
    config_path = config_path.resolve()
    config = _read_json(config_path, "book config")
    manifest_path = _resolve_json_path(
        config_path.parent, config.get("manifest"), "manifest"
    ).resolve()
    manifest = _read_json(manifest_path, "manifest")
    protected_paths = {config_path, manifest_path}
    for field_name in ("inspection", "output_epub", "output_txt"):
        path = _optional_path(config_path.parent, config.get(field_name))
        if path is not None:
            protected_paths.add(path)
    source_pdf = _optional_path(manifest_path.parent, manifest.get("source_pdf"))
    if source_pdf is not None:
        protected_paths.add(source_pdf)

    raw_pages = manifest.get("pages", [])
    if not isinstance(raw_pages, list):
        raise QualityReportError("manifest.pages must be a list")

    pages: list[dict[str, Any]] = []
    seen_page_numbers: set[int] = set()
    for position, raw_page in enumerate(raw_pages, start=1):
        if not isinstance(raw_page, dict):
            raise QualityReportError(f"manifest.pages[{position - 1}] must be an object")
        page_number = _page_number(raw_page, position)
        if page_number in seen_page_numbers:
            raise QualityReportError(f"duplicate page number in manifest: {page_number}")
        seen_page_numbers.add(page_number)
        text_path = _resolve_json_path(
            manifest_path.parent, raw_page.get("text"), "page.text"
        ).resolve()
        protected_paths.add(text_path)
        image_path = _optional_path(manifest_path.parent, raw_page.get("image"))
        if image_path is not None:
            protected_paths.add(image_path)
        payload = _read_json(text_path, f"OCR page {page_number}")
        lines = payload.get("lines", [])
        if not isinstance(lines, list):
            raise QualityReportError(f"OCR lines must be a list for page {page_number}")
        for line_index, line in enumerate(lines):
            if not isinstance(line, dict):
                raise QualityReportError(
                    f"OCR line must be an object at page {page_number}, line {line_index}"
                )
            _line_box(line, page=page_number, line_index=line_index)
        pages.append(
            {
                "page": page_number,
                "lines": lines,
                "text_source": _text_source(payload, raw_page),
            }
        )

    pages.sort(key=lambda item: item["page"])
    work_dir_value = manifest.get("work_dir", ".")
    if not isinstance(work_dir_value, str):
        raise QualityReportError("manifest.work_dir must be a path")
    work_dir = Path(work_dir_value)
    if not work_dir.is_absolute():
        work_dir = manifest_path.parent / work_dir
    raw_page_count = manifest.get("page_count", len(pages))
    try:
        page_count = int(raw_page_count)
    except (TypeError, ValueError) as error:
        raise QualityReportError("manifest.page_count must be an integer") from error
    return LoadedBook(
        config=config,
        pages=pages,
        work_dir=work_dir.resolve(),
        page_count=page_count,
        protected_paths=frozenset(protected_paths),
    )


def _line_text(line: Mapping[str, Any]) -> str:
    value = line.get("text", "")
    return value if isinstance(value, str) else str(value)


def _line_box(
    line: Mapping[str, Any], *, page: int | None = None, line_index: int | None = None
) -> list[int | float]:
    box = [line.get(key) for key in ("x0", "y0", "x1", "y1")]
    location = ""
    if page is not None and line_index is not None:
        location = f" at page {page}, line {line_index}"
    if any(
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
        for value in box
    ):
        raise QualityReportError(f"OCR line box must contain four finite numbers{location}")
    if float(box[2]) <= float(box[0]) or float(box[3]) <= float(box[1]):
        raise QualityReportError(f"OCR line box must have positive width and height{location}")
    return box


def _validate_low_confidence_threshold(value: float) -> float:
    if isinstance(value, bool):
        raise QualityReportError("low-confidence threshold must be between 0 and 1")
    try:
        threshold = float(value)
    except (TypeError, ValueError) as error:
        raise QualityReportError(
            "low-confidence threshold must be between 0 and 1"
        ) from error
    if not math.isfinite(threshold) or not 0 <= threshold <= 1:
        raise QualityReportError("low-confidence threshold must be between 0 and 1")
    return threshold


def _line_score(line: Mapping[str, Any]) -> float | None:
    for key in ("score", "confidence"):
        if key not in line or line[key] is None:
            continue
        try:
            value = float(line[key])
        except (TypeError, ValueError):
            return None
        if not math.isfinite(value) or not 0 <= value <= 1:
            return None
        return value
    return None


def _is_rare_character(character: str) -> bool:
    codepoint = ord(character)
    if codepoint >= 0x20000:
        return True
    if 0x3400 <= codepoint <= 0x4DBF:
        return True
    if unicodedata.category(character) in {"Cn", "Co"}:
        return True
    return False


def _has_rare_character(text: str) -> bool:
    return any(_is_rare_character(character) for character in text)


def _normalized_line_text(text: str) -> str:
    return " ".join(text.split())


def _duplicate_indexes(lines: list[Any]) -> set[int]:
    indexes_by_text: defaultdict[str, list[int]] = defaultdict(list)
    for index, raw_line in enumerate(lines):
        if not isinstance(raw_line, dict):
            continue
        text = _normalized_line_text(_line_text(raw_line))
        if text:
            indexes_by_text[text].append(index)
    duplicates: set[int] = set()
    for indexes in indexes_by_text.values():
        if len(indexes) > 1:
            duplicates.update(indexes)
    return duplicates


def _finding_id(page: int, line_index: int, rule: str) -> str:
    return f"p{page:04d}-l{line_index:04d}-{rule}"


def _make_finding(
    *,
    page: int,
    line_index: int,
    line: Mapping[str, Any],
    text_source: str,
    rule: str,
    severity: str,
    score: float | None,
) -> dict[str, Any]:
    finding: dict[str, Any] = {
        "finding_id": _finding_id(page, line_index, rule),
        "rule": rule,
        "severity": severity,
        "page": page,
        "line_index": line_index,
        "box": _line_box(line),
        "text_source": text_source,
        "text": _line_text(line),
    }
    if score is not None:
        finding["score"] = score
    return finding


def _line_findings(
    page: int,
    line_index: int,
    line: Mapping[str, Any],
    text_source: str,
    duplicate: bool,
    low_confidence_threshold: float,
) -> list[dict[str, Any]]:
    text = _line_text(line)
    if not text.strip():
        return []
    score = _line_score(line)
    findings: list[dict[str, Any]] = []
    if score is not None and score < low_confidence_threshold:
        severity = "high" if score < HIGH_CONFIDENCE_RISK_THRESHOLD else "medium"
        findings.append(
            _make_finding(
                page=page,
                line_index=line_index,
                line=line,
                text_source=text_source,
                rule="low_confidence",
                severity=severity,
                score=score,
            )
        )
    if _GARBLED_PATTERN.search(text):
        findings.append(
            _make_finding(
                page=page,
                line_index=line_index,
                line=line,
                text_source=text_source,
                rule="garbled_text",
                severity=RULE_SEVERITY["garbled_text"],
                score=score,
            )
        )
    if score is None:
        findings.append(
            _make_finding(
                page=page,
                line_index=line_index,
                line=line,
                text_source=text_source,
                rule="missing_confidence",
                severity=RULE_SEVERITY["missing_confidence"],
                score=score,
            )
        )
    if _has_rare_character(text):
        findings.append(
            _make_finding(
                page=page,
                line_index=line_index,
                line=line,
                text_source=text_source,
                rule="rare_character",
                severity=RULE_SEVERITY["rare_character"],
                score=score,
            )
        )
    if _LONG_NUMBER_PATTERN.search(text):
        findings.append(
            _make_finding(
                page=page,
                line_index=line_index,
                line=line,
                text_source=text_source,
                rule="long_number",
                severity=RULE_SEVERITY["long_number"],
                score=score,
            )
        )
    if duplicate:
        findings.append(
            _make_finding(
                page=page,
                line_index=line_index,
                line=line,
                text_source=text_source,
                rule="duplicate_line",
                severity=RULE_SEVERITY["duplicate_line"],
                score=score,
            )
        )
    if _MIXED_CJK_LATIN_PATTERN.search(text):
        findings.append(
            _make_finding(
                page=page,
                line_index=line_index,
                line=line,
                text_source=text_source,
                rule="mixed_cjk_latin",
                severity=RULE_SEVERITY["mixed_cjk_latin"],
                score=score,
            )
        )
    return findings


def _findings(
    pages: Iterable[Mapping[str, Any]], low_confidence_threshold: float
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for page in pages:
        page_number = int(page["page"])
        lines = list(page["lines"])
        duplicate_indexes = _duplicate_indexes(lines)
        for line_index, raw_line in enumerate(lines):
            if not isinstance(raw_line, dict):
                continue
            findings.extend(
                _line_findings(
                    page_number,
                    line_index,
                    raw_line,
                    str(page["text_source"]),
                    line_index in duplicate_indexes,
                    low_confidence_threshold,
                )
            )
    return sorted(
        findings,
        key=lambda finding: (
            finding["page"],
            finding["line_index"],
            RISK_RANK[finding["severity"]],
            finding["rule"],
        ),
    )


def _replacement_entries(
    replacements: Any, pages: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    if replacements is None:
        replacements = {}
    if not isinstance(replacements, dict):
        raise QualityReportError("replacements must be an object")

    entries: list[dict[str, Any]] = []
    ordered_pages = sorted(pages, key=lambda item: int(item["page"]))
    for raw_old_text, raw_new_text in sorted(replacements.items(), key=lambda item: str(item[0])):
        old_text = raw_old_text if isinstance(raw_old_text, str) else str(raw_old_text)
        new_text = raw_new_text if isinstance(raw_new_text, str) else str(raw_new_text)
        matches: list[dict[str, Any]] = []
        hit_count = 0
        if old_text:
            for page in ordered_pages:
                page_number = int(page["page"])
                for line_index, raw_line in enumerate(page["lines"]):
                    if not isinstance(raw_line, dict):
                        continue
                    occurrence_count = _line_text(raw_line).count(old_text)
                    if occurrence_count:
                        hit_count += occurrence_count
                        matches.append(
                            {
                                "page": page_number,
                                "line_index": line_index,
                                "box": _line_box(raw_line),
                                "occurrence_count": occurrence_count,
                            }
                        )
        entries.append(
            {
                "old_text": old_text,
                "new_text": new_text,
                "hit_count": hit_count,
                "pages": sorted({match["page"] for match in matches}),
                "matches": matches,
            }
        )
    return entries


def _summary(
    page_count: int,
    pages: Iterable[Mapping[str, Any]],
    findings: list[dict[str, Any]],
    low_confidence_threshold: float,
) -> dict[str, Any]:
    pages = list(pages)
    by_rule = Counter(finding["rule"] for finding in findings)
    by_severity = Counter(finding["severity"] for finding in findings)
    by_text_source = Counter()
    for page in pages:
        by_text_source[str(page["text_source"])] += len(page["lines"])
    return {
        "page_count": page_count,
        "line_count": sum(len(page["lines"]) for page in pages),
        "finding_count": len(findings),
        "thresholds": {
            "low_confidence": low_confidence_threshold,
            "high_risk": HIGH_CONFIDENCE_RISK_THRESHOLD,
        },
        "by_text_source": dict(sorted(by_text_source.items())),
        "by_rule": {rule: by_rule.get(rule, 0) for rule in RULES},
        "by_severity": {
            severity: by_severity.get(severity, 0)
            for severity in ("high", "medium", "low")
        },
    }


def _review_order(findings: list[dict[str, Any]]) -> dict[str, list[str]]:
    by_risk = sorted(
        findings,
        key=lambda finding: (
            RISK_RANK[finding["severity"]],
            finding["page"],
            finding["line_index"],
            finding["rule"],
        ),
    )
    by_page = sorted(
        findings,
        key=lambda finding: (
            finding["page"],
            finding["line_index"],
            RISK_RANK[finding["severity"]],
            finding["rule"],
        ),
    )
    return {
        "by_risk": [finding["finding_id"] for finding in by_risk],
        "by_page": [finding["finding_id"] for finding in by_page],
    }


def _build_loaded_report(
    book: LoadedBook, low_confidence_threshold: float
) -> dict[str, Any]:
    findings = _findings(book.pages, low_confidence_threshold)
    return {
        "schema_version": 1,
        "summary": _summary(
            book.page_count, book.pages, findings, low_confidence_threshold
        ),
        "findings": findings,
        "replacements": _replacement_entries(
            book.config.get("replacements", {}), book.pages
        ),
        "review_order": _review_order(findings),
    }


def _prepare_report(
    config_path: str | Path, low_confidence_threshold: float
) -> tuple[LoadedBook, dict[str, Any]]:
    threshold = _validate_low_confidence_threshold(low_confidence_threshold)
    book = _load_book(Path(config_path))
    return book, _build_loaded_report(book, threshold)


def build_report(
    config_path: str | Path,
    *,
    low_confidence_threshold: float = DEFAULT_LOW_CONFIDENCE_THRESHOLD,
) -> dict[str, Any]:
    """Load a book configuration and return its deterministic quality report."""

    _book, report = _prepare_report(config_path, low_confidence_threshold)
    return report


def _markdown_text(value: Any) -> str:
    text = str(value).replace("\r", " ").replace("\n", " ")
    return text.replace("`", "'")


def _finding_markdown(finding: Mapping[str, Any]) -> str:
    score = ""
    if "score" in finding:
        score = f" | 置信度：{float(finding['score']):.2f}"
    return (
        f"- `{finding['finding_id']}` | 规则：`{finding['rule']}` | "
        f"风险：{finding['severity']} | 第 {finding['page']} 页第 "
        f"{int(finding['line_index']) + 1} 行 | 来源：{_markdown_text(finding['text_source'])}"
        f"{score} | 文本：{_markdown_text(finding.get('text', ''))}"
    )


def render_markdown(report: Mapping[str, Any]) -> str:
    """Render a report without adding nondeterministic metadata."""

    summary = report["summary"]
    source_summary = "、".join(
        f"{source} {line_count} 行"
        for source, line_count in summary.get("by_text_source", {}).items()
    ) or "无"
    lines = [
        "# OCR 质量报告",
        "",
        f"- 页面数：{summary['page_count']}",
        f"- OCR 行数：{summary.get('line_count', 0)}",
        f"- 风险发现：{summary['finding_count']}",
        f"- 低置信度阈值：{float(summary['thresholds']['low_confidence']):.2f}",
        f"- OCR 来源：{source_summary}",
        "",
        "## 按风险复核",
        "",
    ]
    findings_by_id = {finding["finding_id"]: finding for finding in report["findings"]}
    for finding_id in report["review_order"]["by_risk"]:
        lines.append(_finding_markdown(findings_by_id[finding_id]))
    if not report["review_order"]["by_risk"]:
        lines.append("- 无发现")

    lines.extend(["", "## 按页复核", ""])
    for finding_id in report["review_order"]["by_page"]:
        lines.append(_finding_markdown(findings_by_id[finding_id]))
    if not report["review_order"]["by_page"]:
        lines.append("- 无发现")

    lines.extend(["", "## 替换证据", ""])
    for replacement in report["replacements"]:
        lines.append(
            f"- `{_markdown_text(replacement['old_text'])}` -> "
            f"`{_markdown_text(replacement['new_text'])}`："
            f"命中 {replacement['hit_count']} 次，页码："
            f"{', '.join(str(page) for page in replacement['pages']) or '无'}"
        )
        for match in replacement["matches"]:
            lines.append(
                f"  - 第 {match['page']} 页第 {int(match['line_index']) + 1} 行，框："
                f"{match['box']}，本行 {match['occurrence_count']} 次"
            )
    if not report["replacements"]:
        lines.append("- 无配置替换")
    return "\n".join(lines) + "\n"


def write_report(
    config_path: str | Path,
    *,
    json_output: str | Path | None = None,
    markdown_output: str | Path | None = None,
    low_confidence_threshold: float = DEFAULT_LOW_CONFIDENCE_THRESHOLD,
) -> tuple[Path, Path]:
    """Write JSON and Markdown reports and return their paths."""

    config_path = Path(config_path).resolve()
    book, report = _prepare_report(config_path, low_confidence_threshold)

    json_path = (
        Path(json_output)
        if json_output is not None
        else book.work_dir / "review" / "ocr-quality.json"
    )
    markdown_path = (
        Path(markdown_output)
        if markdown_output is not None
        else book.work_dir / "review" / "ocr-quality.md"
    )
    json_path = json_path.resolve()
    markdown_path = markdown_path.resolve()
    if json_path == markdown_path:
        raise QualityReportError("JSON and Markdown reports must use different paths")
    if json_path in book.protected_paths or markdown_path in book.protected_paths:
        raise QualityReportError("report output must not overwrite a book input or output")
    json_path.parent.mkdir(parents=True, exist_ok=True)
    markdown_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    markdown_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, markdown_path
