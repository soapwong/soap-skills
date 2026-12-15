#!/usr/bin/env python3
"""Build deterministic, reviewable book-structure suggestions."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import unicodedata
from typing import Any, Iterable, Mapping

from PIL import Image


TOC_HEADINGS = {"目录", "目次", "contents"}
TOC_ENTRY_PATTERN = re.compile(
    r"^\s*(?P<title>.+?)(?:\s*[.．。…·_\-]{2,}\s*|\s{2,})(?P<page>[0-9０-９]{1,4})\s*$",
    re.IGNORECASE,
)
ASCII_PAGE_NUMBER_PATTERN = re.compile(r"[0-9]{1,4}")
PAGE_NUMBER_FOOTER_PATTERN = r"^[0-9]{1,4}$"
KIND_RANK = {
    "toc_page": 0,
    "page_offset": 1,
    "article": 2,
    "running_header": 3,
    "footer_pattern": 4,
    "blank_page": 5,
    "non_content_page": 6,
}


class StructureSuggestionError(ValueError):
    """Raised when structure suggestions cannot be built safely."""


@dataclass(frozen=True)
class BookPage:
    page: int
    lines: tuple[dict[str, Any], ...]
    pdf_width: float
    pdf_height: float
    image_path: Path | None = None


@dataclass(frozen=True)
class LoadedBook:
    config: dict[str, Any]
    pages: tuple[BookPage, ...]
    work_dir: Path
    page_count: int
    protected_paths: frozenset[Path]


@dataclass(frozen=True)
class TocEntry:
    title: str
    printed_page: int
    line_indexes: tuple[int, ...]


@dataclass(frozen=True)
class TocPage:
    page: int
    entries: tuple[TocEntry, ...]


@dataclass(frozen=True)
class TitleMatch:
    entry: TocEntry
    toc_page: int
    pdf_page: int
    line_indexes: tuple[int, ...]
    similarity: float

    @property
    def offset(self) -> int:
        return self.entry.printed_page - self.pdf_page


def _read_json(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        detail = error.strerror or error.__class__.__name__
        raise StructureSuggestionError(f"cannot read {label}: {detail}") from error
    except UnicodeError as error:
        raise StructureSuggestionError(f"cannot decode {label} as UTF-8") from error
    except json.JSONDecodeError as error:
        raise StructureSuggestionError(
            f"invalid JSON in {label} at line {error.lineno}, column {error.colno}"
        ) from error
    if not isinstance(value, dict):
        raise StructureSuggestionError(f"{label} root must be an object")
    return value


def _required_path(base_dir: Path, value: Any, field_name: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise StructureSuggestionError(f"{field_name} must be a non-empty path")
    path = Path(value)
    return (path if path.is_absolute() else base_dir / path).resolve()


def _optional_path(base_dir: Path, value: Any) -> Path | None:
    if not isinstance(value, str) or not value.strip():
        return None
    path = Path(value)
    return (path if path.is_absolute() else base_dir / path).resolve()


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool):
        raise StructureSuggestionError(f"{label} must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise StructureSuggestionError(f"{label} must be a finite number") from error
    if not math.isfinite(number):
        raise StructureSuggestionError(f"{label} must be a finite number")
    return number


def _load_book(config_path: Path) -> LoadedBook:
    config_path = config_path.resolve()
    config = _read_json(config_path, "book config")
    manifest_path = _required_path(config_path.parent, config.get("manifest"), "manifest")
    manifest = _read_json(manifest_path, "manifest")
    protected_paths = {config_path, manifest_path}

    for field_name in ("inspection", "output_epub", "output_txt"):
        path = _optional_path(config_path.parent, config.get(field_name))
        if path is not None:
            protected_paths.add(path)
    source_pdf = _optional_path(manifest_path.parent, manifest.get("source_pdf"))
    if source_pdf is not None:
        protected_paths.add(source_pdf)

    raw_pages = manifest.get("pages")
    if not isinstance(raw_pages, list):
        raise StructureSuggestionError("manifest.pages must be a list")
    pages: list[BookPage] = []
    seen_pages: set[int] = set()
    for position, raw_page in enumerate(raw_pages, start=1):
        if not isinstance(raw_page, dict):
            raise StructureSuggestionError(
                f"manifest.pages[{position - 1}] must be an object"
            )
        try:
            page_number = int(raw_page.get("page", position))
        except (TypeError, ValueError) as error:
            raise StructureSuggestionError("page number must be an integer") from error
        if page_number in seen_pages:
            raise StructureSuggestionError(f"duplicate page number in manifest: {page_number}")
        seen_pages.add(page_number)

        text_path = _required_path(manifest_path.parent, raw_page.get("text"), "page.text")
        protected_paths.add(text_path)
        image_path = _optional_path(manifest_path.parent, raw_page.get("image"))
        if image_path is not None:
            protected_paths.add(image_path)
        payload = _read_json(text_path, f"OCR page {page_number}")
        raw_lines = payload.get("lines", [])
        if not isinstance(raw_lines, list):
            raise StructureSuggestionError(
                f"OCR lines must be a list for page {page_number}"
            )
        lines: list[dict[str, Any]] = []
        for line_index, raw_line in enumerate(raw_lines):
            if not isinstance(raw_line, dict):
                raise StructureSuggestionError(
                    f"OCR line must be an object at page {page_number}, line {line_index}"
                )
            lines.append(raw_line)
        pdf_width = _number(
            payload.get("pdf_width", raw_page.get("pdf_width")),
            f"PDF width for page {page_number}",
        )
        pdf_height = _number(
            payload.get("pdf_height", raw_page.get("pdf_height")),
            f"PDF height for page {page_number}",
        )
        if pdf_width <= 0 or pdf_height <= 0:
            raise StructureSuggestionError(
                f"PDF dimensions must be positive for page {page_number}"
            )
        pages.append(
            BookPage(
                page=page_number,
                lines=tuple(lines),
                pdf_width=pdf_width,
                pdf_height=pdf_height,
                image_path=image_path,
            )
        )

    pages.sort(key=lambda page: page.page)
    try:
        page_count = int(manifest.get("page_count", len(pages)))
    except (TypeError, ValueError) as error:
        raise StructureSuggestionError("manifest.page_count must be an integer") from error
    work_dir_value = manifest.get("work_dir", ".")
    if not isinstance(work_dir_value, str):
        raise StructureSuggestionError("manifest.work_dir must be a path")
    work_dir = Path(work_dir_value)
    if not work_dir.is_absolute():
        work_dir = manifest_path.parent / work_dir
    return LoadedBook(
        config=config,
        pages=tuple(pages),
        work_dir=work_dir.resolve(),
        page_count=page_count,
        protected_paths=frozenset(protected_paths),
    )


def _line_text(line: Mapping[str, Any]) -> str:
    value = line.get("text", "")
    return value if isinstance(value, str) else str(value)


def _display_text(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split()).strip()


def _identity_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return "".join(character for character in normalized if character.isalnum())


def _assembled_rows(page: BookPage) -> list[tuple[str, tuple[int, ...]]]:
    positioned: list[
        tuple[int, Mapping[str, Any], tuple[float, float, float, float]]
    ] = []
    for line_index, line in enumerate(page.lines):
        geometry = _line_geometry(line)
        if geometry is not None and _display_text(_line_text(line)):
            positioned.append((line_index, line, geometry))
    positioned.sort(
        key=lambda item: ((item[2][1] + item[2][3]) / 2, item[2][0], item[0])
    )

    groups: list[dict[str, Any]] = []
    for item in positioned:
        _line_index, _line, box = item
        best_group: dict[str, Any] | None = None
        best_overlap = 0.0
        for group in groups:
            overlap = min(float(group["bottom"]), box[3]) - max(
                float(group["top"]), box[1]
            )
            group_height = float(group["bottom"]) - float(group["top"])
            overlap_ratio = overlap / min(group_height, box[3] - box[1])
            if overlap_ratio >= 0.45 and overlap_ratio > best_overlap:
                best_group = group
                best_overlap = overlap_ratio
        if best_group is None:
            groups.append({"top": box[1], "bottom": box[3], "items": [item]})
            continue
        best_group["top"] = min(float(best_group["top"]), box[1])
        best_group["bottom"] = max(float(best_group["bottom"]), box[3])
        best_group["items"].append(item)

    rows: list[tuple[str, tuple[int, ...]]] = []
    for group in sorted(groups, key=lambda item: (item["top"], item["bottom"])):
        items = sorted(group["items"], key=lambda item: (item[2][0], item[0]))
        parts: list[str] = []
        previous_right: float | None = None
        for position, (_line_index, line, box) in enumerate(items):
            text = _display_text(_line_text(line))
            if previous_right is not None:
                gap = box[0] - previous_right
                terminal_page_number = (
                    position == len(items) - 1
                    and ASCII_PAGE_NUMBER_PATTERN.fullmatch(text) is not None
                )
                parts.append(
                    "  "
                    if terminal_page_number or gap >= page.pdf_width * 0.08
                    else " "
                )
            parts.append(text)
            previous_right = box[2]
        rows.append(("".join(parts), tuple(item[0] for item in items)))
    return rows


def _toc_pages(pages: Iterable[BookPage]) -> list[TocPage]:
    candidates: list[TocPage] = []
    for page in pages:
        rows = _assembled_rows(page)
        heading_found = any(_identity_text(text) in TOC_HEADINGS for text, _ in rows)
        if not heading_found:
            continue
        entries: list[TocEntry] = []
        for text, line_indexes in rows:
            text = unicodedata.normalize("NFKC", text)
            match = TOC_ENTRY_PATTERN.fullmatch(text)
            if not match:
                continue
            title = _display_text(match.group("title")).strip(".．。…·_- ")
            if not _identity_text(title):
                continue
            entries.append(
                TocEntry(
                    title=title,
                    printed_page=int(match.group("page")),
                    line_indexes=line_indexes,
                )
            )
        if len(entries) >= 2:
            candidates.append(TocPage(page=page.page, entries=tuple(entries)))
    return sorted(candidates, key=lambda candidate: (-len(candidate.entries), candidate.page))


def _line_geometry(line: Mapping[str, Any]) -> tuple[float, float, float, float] | None:
    try:
        values = tuple(float(line[key]) for key in ("x0", "y0", "x1", "y1"))
    except (KeyError, TypeError, ValueError):
        return None
    if not all(math.isfinite(value) for value in values):
        return None
    x0, y0, x1, y1 = values
    if x1 <= x0 or y1 <= y0:
        return None
    return x0, y0, x1, y1


def _heading_options(page: BookPage) -> list[tuple[str, tuple[int, ...]]]:
    eligible: list[tuple[int, Mapping[str, Any], tuple[float, float, float, float]]] = []
    for index, line in enumerate(page.lines):
        geometry = _line_geometry(line)
        text = _display_text(_line_text(line))
        if geometry is None or not text or geometry[1] > page.pdf_height * 0.35:
            continue
        eligible.append((index, line, geometry))

    options: list[tuple[str, tuple[int, ...]]] = []
    for index, line, _geometry in eligible:
        text = _display_text(_line_text(line))
        if len(_identity_text(text)) <= 40:
            options.append((text, (index,)))
    for left, right in zip(eligible, eligible[1:]):
        left_index, left_line, left_box = left
        right_index, right_line, right_box = right
        gap = right_box[1] - left_box[3]
        median_height = (left_box[3] - left_box[1] + right_box[3] - right_box[1]) / 2
        same_column = abs(left_box[0] - right_box[0]) <= page.pdf_width * 0.20
        if gap < 0 or gap > median_height * 1.6 or not same_column:
            continue
        combined = f"{_display_text(_line_text(left_line))} {_display_text(_line_text(right_line))}"
        if len(_identity_text(combined)) <= 40:
            options.append((combined, (left_index, right_index)))
    return options


def _entry_matches(
    book: LoadedBook,
    toc: TocPage,
    *,
    toc_pages: Iterable[TocPage] | None = None,
) -> list[TitleMatch]:
    resolved_toc_pages = toc_pages if toc_pages is not None else _toc_pages(book.pages)
    toc_page_numbers = {candidate.page for candidate in resolved_toc_pages}
    options_by_page = {
        page.page: [
            (identity_text, line_indexes)
            for option_text, line_indexes in _heading_options(page)
            if (identity_text := _identity_text(option_text))
        ]
        for page in book.pages
        if page.page not in toc_page_numbers
    }
    matches: list[TitleMatch] = []
    previous_page = 0
    for entry in toc.entries:
        target = _identity_text(entry.title)
        if not target:
            continue
        minimum = 0.95 if len(target) <= 4 else 0.86
        scored: list[tuple[float, int, tuple[int, ...]]] = []
        matcher = SequenceMatcher(None, target, "", autojunk=False)
        for page_number, options in options_by_page.items():
            if page_number <= previous_page:
                continue
            best_for_page: tuple[float, tuple[int, ...]] | None = None
            for option, line_indexes in options:
                matcher.set_seq2(option)
                floor = max(minimum, best_for_page[0]) if best_for_page is not None else minimum
                if matcher.quick_ratio() < floor:
                    continue
                score = matcher.ratio()
                if best_for_page is None or score > best_for_page[0]:
                    best_for_page = (score, line_indexes)
            if best_for_page is not None:
                scored.append((best_for_page[0], page_number, best_for_page[1]))
        scored.sort(key=lambda item: (-item[0], item[1], item[2]))
        if not scored:
            continue
        score, page_number, line_indexes = scored[0]
        if score < minimum:
            continue
        if len(scored) > 1 and scored[1][0] >= score - 0.03 and scored[1][1] != page_number:
            continue
        matches.append(
            TitleMatch(
                entry=entry,
                toc_page=toc.page,
                pdf_page=page_number,
                line_indexes=line_indexes,
                similarity=score,
            )
        )
        previous_page = page_number
    return matches


def _stable_id(kind: str, identity: Mapping[str, Any]) -> str:
    payload = json.dumps(
        {"kind": kind, **identity},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()[:12]
    return f"structure-{kind.replace('_', '-')}-{digest}"


def _change_is_configured(config: Mapping[str, Any], change: Mapping[str, Any]) -> bool:
    field = change["field"]
    operation = change["operation"]
    value = change["value"]
    if operation == "set":
        return config.get(field) == value
    if field == "running_headers":
        configured = config.get(field, [])
        return isinstance(configured, list) and any(
            _identity_text(str(item)) == _identity_text(str(value))
            for item in configured
        )
    if field in {"skip_pages", "footer_patterns"}:
        configured = config.get(field, [])
        return isinstance(configured, list) and value in configured
    if field == "articles" and isinstance(value, dict):
        configured = config.get("articles", [])
        if not isinstance(configured, list):
            return False
        return any(
            isinstance(article, dict)
            and _identity_text(str(article.get("title", "")))
            == _identity_text(str(value.get("title", "")))
            and article.get("start_page") == value.get("start_page")
            for article in configured
        )
    return False


def _candidate(
    *,
    book: LoadedBook,
    kind: str,
    identity: Mapping[str, Any],
    confidence: float,
    source_pages: Iterable[int],
    reason_codes: Iterable[str],
    proposed_change: Mapping[str, Any],
    evidence: Mapping[str, Any],
) -> dict[str, Any]:
    candidate_id = _stable_id(kind, identity)
    ignored = book.config.get("ignored_structure_candidates", [])
    configured = _change_is_configured(book.config, proposed_change)
    status = "configured" if configured else "pending"
    if not configured and isinstance(ignored, list) and candidate_id in ignored:
        status = "ignored"
    return {
        "candidate_id": candidate_id,
        "kind": kind,
        "confidence": round(max(0.0, min(1.0, confidence)), 5),
        "status": status,
        "source_pages": sorted(set(int(page) for page in source_pages)),
        "reason_codes": sorted(set(str(reason) for reason in reason_codes)),
        "proposed_change": dict(proposed_change),
        "evidence": dict(evidence),
    }


def _toc_candidates(book: LoadedBook) -> list[dict[str, Any]]:
    toc_pages = _toc_pages(book.pages)
    if not toc_pages:
        return []
    toc = toc_pages[0]
    matches = _entry_matches(book, toc, toc_pages=toc_pages)
    candidates = [
        _candidate(
            book=book,
            kind="toc_page",
            identity={"page": toc.page},
            confidence=min(0.99, 0.70 + len(toc.entries) * 0.08),
            source_pages=[toc.page],
            reason_codes=["toc_heading", "toc_entries"],
            proposed_change={
                "field": "skip_pages",
                "operation": "add",
                "value": toc.page,
            },
            evidence={
                "entry_count": len(toc.entries),
                "line_indexes": sorted(
                    {
                        line_index
                        for entry in toc.entries
                        for line_index in entry.line_indexes
                    }
                ),
            },
        )
    ]
    if len(matches) < 2:
        return candidates

    offset_counts = Counter(match.offset for match in matches)
    inferred_offset, support = sorted(
        offset_counts.items(), key=lambda item: (-item[1], item[0])
    )[0]
    consistent = [match for match in matches if match.offset == inferred_offset]
    consistency = len(consistent) / len(matches)
    if len(consistent) < 2 or consistency < 0.67:
        return candidates

    source_pages = [toc.page, *(match.pdf_page for match in consistent)]
    candidates.append(
        _candidate(
            book=book,
            kind="page_offset",
            identity={"value": inferred_offset},
            confidence=sum(match.similarity for match in consistent)
            / len(consistent)
            * consistency,
            source_pages=source_pages,
            reason_codes=["toc_title_matches", "consistent_printed_page_offset"],
            proposed_change={
                "field": "page_offset",
                "operation": "set",
                "value": inferred_offset,
            },
            evidence={
                "match_count": len(consistent),
                "offset_support": support,
                "offset_consistency": round(consistency, 5),
            },
        )
    )

    consistent.sort(key=lambda match: match.pdf_page)
    content_end = int(book.config.get("content_end_page", book.page_count))
    for index, match in enumerate(consistent):
        end_page = (
            consistent[index + 1].pdf_page - 1
            if index + 1 < len(consistent)
            else content_end
        )
        value = {
            "title": match.entry.title,
            "start_page": match.pdf_page,
            "end_page": end_page,
            "strip_opening": True,
        }
        candidates.append(
            _candidate(
                book=book,
                kind="article",
                identity={
                    "title": _identity_text(match.entry.title),
                    "start_page": match.pdf_page,
                },
                confidence=match.similarity * consistency,
                source_pages=[toc.page, match.pdf_page],
                reason_codes=["toc_entry", "title_match", "offset_consistent"],
                proposed_change={
                    "field": "articles",
                    "operation": "upsert",
                    "value": value,
                },
                evidence={
                    "toc_page": toc.page,
                    "toc_line_indexes": list(match.entry.line_indexes),
                    "printed_page": match.entry.printed_page,
                    "matched_page": match.pdf_page,
                    "matched_line_indexes": list(match.line_indexes),
                    "similarity": round(match.similarity, 5),
                },
            )
        )
    return candidates


def _margin_candidates(book: LoadedBook) -> list[dict[str, Any]]:
    fixed_groups: defaultdict[tuple[str, int, str], list[dict[str, Any]]] = defaultdict(list)
    numeric_groups: defaultdict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    for page in book.pages:
        for line_index, line in enumerate(page.lines):
            geometry = _line_geometry(line)
            text = _display_text(_line_text(line))
            if geometry is None or not text:
                continue
            midpoint_y = (geometry[1] + geometry[3]) / 2
            y_ratio = midpoint_y / page.pdf_height
            if y_ratio <= 0.15:
                zone = "header"
            elif y_ratio >= 0.85:
                zone = "footer"
            else:
                continue
            position_bucket = min(33, int(y_ratio / 0.03))
            normalized = unicodedata.normalize("NFKC", text)
            occurrence = {
                "page": page.page,
                "line_index": line_index,
                "text": normalized,
                "y_ratio": y_ratio,
            }
            if ASCII_PAGE_NUMBER_PATTERN.fullmatch(normalized):
                occurrence["number"] = int(normalized)
                occurrence["offset"] = int(normalized) - page.page
                numeric_groups[(zone, position_bucket)].append(occurrence)
            else:
                fixed_groups[(zone, position_bucket, normalized.casefold())].append(
                    occurrence
                )

    candidates: list[dict[str, Any]] = []
    minimum_fixed_pages = max(4, math.ceil(book.page_count * 0.02))
    for (zone, bucket, normalized), occurrences in sorted(fixed_groups.items()):
        pages = sorted({int(item["page"]) for item in occurrences})
        if len(pages) < minimum_fixed_pages:
            continue
        display_text = str(occurrences[0]["text"])
        y_values = [float(item["y_ratio"]) for item in occurrences]
        coverage = len(pages) / max(1, book.page_count)
        if zone == "header":
            kind = "running_header"
            change = {
                "field": "running_headers",
                "operation": "add",
                "value": display_text,
            }
        else:
            kind = "footer_pattern"
            change = {
                "field": "footer_patterns",
                "operation": "add",
                "value": f"^{re.escape(display_text)}$",
            }
        candidates.append(
            _candidate(
                book=book,
                kind=kind,
                identity={"zone": zone, "bucket": bucket, "text": normalized},
                confidence=min(0.99, 0.60 + coverage * 0.35),
                source_pages=pages,
                reason_codes=["repeated_margin_text", "position_bucket"],
                proposed_change=change,
                evidence={
                    "zone": zone,
                    "position_bucket": bucket,
                    "page_count": len(pages),
                    "line_count": len(occurrences),
                    "page_coverage": round(coverage, 5),
                    "median_y_ratio": round(statistics.median(y_values), 5),
                    "y_spread": round(max(y_values) - min(y_values), 5),
                },
            )
        )

    minimum_sequence_pages = max(6, math.ceil(book.page_count * 0.02))
    for (zone, bucket), occurrences in sorted(numeric_groups.items()):
        if zone != "footer":
            continue
        offset_counts = Counter(int(item["offset"]) for item in occurrences)
        inferred_offset, _count = sorted(
            offset_counts.items(), key=lambda item: (-item[1], item[0])
        )[0]
        consistent = [
            item for item in occurrences if int(item["offset"]) == inferred_offset
        ]
        pages = sorted({int(item["page"]) for item in consistent})
        coverage = len(pages) / max(1, book.page_count)
        consistency = len(consistent) / len(occurrences)
        if (
            len(pages) < minimum_sequence_pages
            or coverage < 0.10
            or consistency < 0.85
        ):
            continue
        y_values = [float(item["y_ratio"]) for item in consistent]
        shared_evidence = {
            "zone": zone,
            "position_bucket": bucket,
            "page_count": len(pages),
            "line_count": len(consistent),
            "page_coverage": round(coverage, 5),
            "inferred_offset": inferred_offset,
            "offset_consistency": round(consistency, 5),
            "median_y_ratio": round(statistics.median(y_values), 5),
        }
        candidates.append(
            _candidate(
                book=book,
                kind="footer_pattern",
                identity={
                    "zone": zone,
                    "bucket": bucket,
                    "pattern": PAGE_NUMBER_FOOTER_PATTERN,
                },
                confidence=min(0.99, 0.55 + coverage * 0.25 + consistency * 0.20),
                source_pages=pages,
                reason_codes=["page_number_sequence", "position_bucket"],
                proposed_change={
                    "field": "footer_patterns",
                    "operation": "add",
                    "value": PAGE_NUMBER_FOOTER_PATTERN,
                },
                evidence=shared_evidence,
            )
        )
        candidates.append(
            _candidate(
                book=book,
                kind="page_offset",
                identity={"value": inferred_offset},
                confidence=min(0.99, 0.55 + coverage * 0.25 + consistency * 0.20),
                source_pages=pages,
                reason_codes=[
                    "footer_page_sequence",
                    "consistent_printed_page_offset",
                ],
                proposed_change={
                    "field": "page_offset",
                    "operation": "set",
                    "value": inferred_offset,
                },
                evidence=shared_evidence,
            )
        )
    return candidates


def _ocr_page_counts(page: BookPage) -> tuple[int, int]:
    nonempty_lines = [
        _display_text(_line_text(line))
        for line in page.lines
        if _display_text(_line_text(line))
    ]
    collapsed_text = _display_text(" ".join(nonempty_lines))
    return len(nonempty_lines), len(collapsed_text)


def _page_image_evidence(
    page: BookPage,
    *,
    line_count: int,
    char_count: int,
) -> dict[str, int | float] | None:
    if page.image_path is None or not page.image_path.exists():
        return None

    try:
        with Image.open(page.image_path) as image:
            grayscale = image.convert("L")
            width, height = grayscale.size
            longest_edge = max(width, height)
            if longest_edge <= 0:
                raise ValueError("image has no pixels")
            scale = min(1.0, 160 / longest_edge)
            thumbnail_size = (
                max(1, round(width * scale)),
                max(1, round(height * scale)),
            )
            if thumbnail_size != grayscale.size:
                grayscale = grayscale.resize(
                    thumbnail_size,
                    resample=(
                        Image.Resampling.LANCZOS
                        if hasattr(Image, "Resampling")
                        else Image.LANCZOS
                    ),
                )
            histogram = grayscale.histogram()
            pixel_count = sum(histogram)
            if pixel_count <= 0:
                raise ValueError("image has no pixels")
            ink_ratio_lt_245 = sum(histogram[:245]) / pixel_count
            ink_ratio_lt_230 = sum(histogram[:230]) / pixel_count
    except Exception as error:
        raise StructureSuggestionError(
            f"cannot decode page image for page {page.page}"
        ) from error

    return {
        "nonempty_line_count": line_count,
        "collapsed_char_count": char_count,
        "ink_ratio_lt_245": ink_ratio_lt_245,
        "ink_ratio_lt_230": ink_ratio_lt_230,
        "thumbnail_width": grayscale.width,
        "thumbnail_height": grayscale.height,
    }


def _image_candidates(book: LoadedBook) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for page in book.pages:
        line_count, char_count = _ocr_page_counts(page)
        if line_count > 4 or char_count > 60:
            continue
        evidence = _page_image_evidence(
            page,
            line_count=line_count,
            char_count=char_count,
        )
        if evidence is None:
            continue

        ink_ratio_lt_245 = float(evidence["ink_ratio_lt_245"])
        ink_ratio_lt_230 = float(evidence["ink_ratio_lt_230"])
        common_change = {
            "field": "skip_pages",
            "operation": "add",
            "value": page.page,
        }
        if (
            ink_ratio_lt_245 <= 0.010
            and ink_ratio_lt_230 <= 0.005
            and line_count <= 1
            and char_count <= 20
        ):
            candidates.append(
                _candidate(
                    book=book,
                    kind="blank_page",
                    identity={"page": page.page},
                    confidence=0.95,
                    source_pages=[page.page],
                    reason_codes=["low_ink", "low_ocr"],
                    proposed_change=common_change,
                    evidence=evidence,
                )
            )
            continue
        if (
            ink_ratio_lt_245 <= 0.015
            and ink_ratio_lt_230 <= 0.010
            and line_count <= 4
            and char_count <= 60
        ):
            candidates.append(
                _candidate(
                    book=book,
                    kind="non_content_page",
                    identity={"page": page.page},
                    confidence=0.80,
                    source_pages=[page.page],
                    reason_codes=["low_ink", "sparse_ocr"],
                    proposed_change=common_change,
                    evidence=evidence,
                )
            )
    return candidates


def _merge_candidates(candidates: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for candidate in candidates:
        candidate_id = candidate["candidate_id"]
        if candidate_id not in merged:
            merged[candidate_id] = candidate
            continue
        existing = merged[candidate_id]
        if (
            existing["kind"] != candidate["kind"]
            or existing["proposed_change"] != candidate["proposed_change"]
        ):
            raise StructureSuggestionError(
                f"conflicting structure candidate identity: {candidate_id}"
            )
        existing["confidence"] = max(
            float(existing["confidence"]), float(candidate["confidence"])
        )
        existing["source_pages"] = sorted(
            set(existing["source_pages"]) | set(candidate["source_pages"])
        )
        existing["reason_codes"] = sorted(
            set(existing["reason_codes"]) | set(candidate["reason_codes"])
        )
        existing["evidence"] = {
            "signals": [existing["evidence"], candidate["evidence"]]
        }
    return list(merged.values())


def _candidate_sort_key(candidate: Mapping[str, Any]) -> tuple[Any, ...]:
    value = candidate["proposed_change"]["value"]
    if candidate["kind"] == "article" and isinstance(value, dict):
        detail = int(value["start_page"])
    elif candidate["kind"] in {"toc_page", "blank_page", "non_content_page"}:
        detail = int(candidate["source_pages"][0])
    else:
        detail = str(value)
    return (
        KIND_RANK.get(str(candidate["kind"]), 99),
        detail,
        str(candidate["candidate_id"]),
    )


def build_report(config_path: str | Path) -> tuple[LoadedBook, dict[str, Any]]:
    """Load one book and return the first deterministic structure suggestions."""

    book = _load_book(Path(config_path))
    candidates = sorted(
        _merge_candidates(
            [*_toc_candidates(book), *_margin_candidates(book), *_image_candidates(book)]
        ),
        key=_candidate_sort_key,
    )
    by_kind = Counter(candidate["kind"] for candidate in candidates)
    by_status = Counter(candidate["status"] for candidate in candidates)
    pending = sorted(
        (candidate for candidate in candidates if candidate["status"] == "pending"),
        key=lambda candidate: (
            -candidate["confidence"],
            candidate["kind"],
            candidate["source_pages"][0],
            candidate["candidate_id"],
        ),
    )
    by_page = sorted(
        candidates,
        key=lambda candidate: (
            candidate["source_pages"][0],
            candidate["kind"],
            candidate["candidate_id"],
        ),
    )
    return book, {
        "schema_version": 1,
        "summary": {
            "page_count": book.page_count,
            "candidate_count": len(candidates),
            "by_kind": dict(sorted(by_kind.items())),
            "by_status": {
                status: by_status.get(status, 0)
                for status in ("pending", "configured", "ignored")
            },
        },
        "candidates": candidates,
        "review_order": {
            "pending": [candidate["candidate_id"] for candidate in pending],
            "by_page": [candidate["candidate_id"] for candidate in by_page],
        },
    }


def _markdown_text(value: Any) -> str:
    return str(value).replace("\r", " ").replace("\n", " ").replace("`", "'")


def _candidate_markdown(candidate: Mapping[str, Any]) -> str:
    change = candidate["proposed_change"]
    value = json.dumps(change["value"], ensure_ascii=False, sort_keys=True)
    return (
        f"- `{candidate['candidate_id']}` | 类型：`{candidate['kind']}` | "
        f"状态：{candidate['status']} | 置信度：{float(candidate['confidence']):.2f} | "
        f"源页：{', '.join(str(page) for page in candidate['source_pages'])} | "
        f"建议：`{change['operation']} {change['field']}` = {_markdown_text(value)}"
    )


def render_markdown(report: Mapping[str, Any]) -> str:
    summary = report["summary"]
    by_id = {candidate["candidate_id"]: candidate for candidate in report["candidates"]}
    lines = [
        "# 书籍结构建议",
        "",
        f"- 页面数：{summary['page_count']}",
        f"- 候选数：{summary['candidate_count']}",
        f"- 待处理：{summary['by_status']['pending']}",
        "",
        "## 待处理",
        "",
    ]
    for candidate_id in report["review_order"]["pending"]:
        lines.append(_candidate_markdown(by_id[candidate_id]))
    if not report["review_order"]["pending"]:
        lines.append("- 无待处理候选")
    lines.extend(["", "## 按页复核", ""])
    for candidate_id in report["review_order"]["by_page"]:
        lines.append(_candidate_markdown(by_id[candidate_id]))
    if not report["review_order"]["by_page"]:
        lines.append("- 无候选")
    return "\n".join(lines) + "\n"


def write_report(
    config_path: str | Path,
    *,
    json_output: str | Path | None = None,
    markdown_output: str | Path | None = None,
) -> tuple[Path, Path]:
    book, report = build_report(config_path)
    json_path = (
        Path(json_output)
        if json_output is not None
        else book.work_dir / "review" / "structure-suggestions.json"
    ).resolve()
    markdown_path = (
        Path(markdown_output)
        if markdown_output is not None
        else book.work_dir / "review" / "structure-suggestions.md"
    ).resolve()
    if json_path == markdown_path:
        raise StructureSuggestionError("JSON and Markdown reports must use different paths")
    if json_path in book.protected_paths or markdown_path in book.protected_paths:
        raise StructureSuggestionError("report output must not overwrite a book input or output")
    json_path.parent.mkdir(parents=True, exist_ok=True)
    markdown_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    markdown_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, markdown_path
