#!/usr/bin/env python3
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import html
import io
import json
import posixpath
import re
import sys
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import Any

from PIL import Image, ImageOps

from epub_publication import (
    Publication,
    isbn_onix_identifier_type,
    normalize_publication,
)
from text_flow import FlowGroup, PageFlow, build_page_flow
from visual_geometry import NormalizedVisual, line_is_excluded, normalize_visuals


SENTENCE_END = re.compile(r"[。！？；：]([”’）】》〕])?$")


Visual = NormalizedVisual


@dataclass
class Segment:
    text: str
    source_page: int | None = None


@dataclass(frozen=True)
class TextItem:
    text: str
    starts_paragraph: bool
    kind: str = "paragraph"


@dataclass
class Block:
    kind: str
    segments: list[Segment] = field(default_factory=list)
    visual: Visual | None = None
    source_page: int | None = None

    @property
    def text(self) -> str:
        if self.visual:
            return self.visual.caption
        return "".join(segment.text for segment in self.segments)


@dataclass
class Document:
    file: str
    title: str
    body: str
    plain_text: str
    epub_type: str
    is_article: bool = False
    page_numbers: list[int] = field(default_factory=list)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build a reflowable EPUB from prepared positioned text and reviewed visuals."
    )
    parser.add_argument("config", type=Path)
    parser.add_argument(
        "--visual-dpi",
        type=int,
        default=None,
        help="Optional higher DPI to render enabled visual pages on demand from source_pdf.",
    )
    parser.add_argument(
        "--verify-reproducible",
        action="store_true",
        help="Write a second copy to a temp directory and fail if EPUB or TXT SHA-256 differs.",
    )
    return parser.parse_args()


def compact(text: str) -> str:
    return "".join(text.split())


def normalize_text(text: str, replacements: dict[str, str]) -> str:
    text = text.strip()
    text = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", text)
    text = re.sub(r"\s+", " ", text)
    text = text.replace("( ", "(").replace(" )", ")")
    for old, new in replacements.items():
        text = text.replace(old, new)
    return text.strip()


def is_structured_heading(text: str) -> bool:
    value = compact(text)
    if not value:
        return False
    if re.fullmatch(
        r"[（(]?(?:19|20)\d{2}年(?:\d{1,2}月(?:\d{1,2}日)?)?[）)]?",
        value,
    ):
        return True
    if re.fullmatch(r"\d+(?:\.\s*\d+)+\s*.+", text) and len(value) <= 50:
        return True
    if (
        re.match(r"^\d+[.、]\s*.+", value)
        and len(value) <= 18
        and not re.search(r"[，,。！？；：]", value)
    ):
        return True
    if re.fullmatch(r"[（(][一二三四五六七八九十]+[）)].+", value) and len(value) <= 50:
        return True
    if re.match(r"^[一二三四五六七八九十]+、", value) and len(value) <= 55:
        return True
    if (
        re.match(
            r"^第[0-9一二三四五六七八九十百]+[章节篇卷部](?!是|为|讲|说|的|中|里)",
            value,
        )
        and len(value) <= 55
        and not re.search(r"[，,。！？；]", value)
    ):
        return True
    return False


def _quantile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def _heading_candidates(prepared: list[tuple[dict[str, Any], str]]) -> set[int]:
    if not prepared:
        return set()

    heights = [float(line["y1"]) - float(line["y0"]) for line, _ in prepared]
    typical_height = median(heights)
    if typical_height <= 0:
        return {
            index
            for index, (_, text) in enumerate(prepared)
            if is_structured_heading(text)
        }

    body_left = _quantile([float(line["x0"]) for line, _ in prepared], 0.25)
    body_right = _quantile([float(line["x1"]) for line, _ in prepared], 0.75)
    body_center = (body_left + body_right) / 2
    gaps = [
        max(0.0, float(next_line["y0"]) - float(line["y1"]))
        for (line, _), (next_line, _) in zip(prepared, prepared[1:])
    ]
    typical_gap = _quantile(gaps, 0.25) if gaps else 0.0
    gap_threshold = max(
        typical_height * 0.75,
        min(typical_gap * 1.8, typical_height * 1.5),
    )
    candidates: set[int] = set()

    for index, (line, text) in enumerate(prepared):
        if is_structured_heading(text):
            candidates.add(index)
            continue
        value = compact(text)
        if not value or len(value) > 80 or re.search(r"[。？！；：]", value):
            continue
        if re.search(r"[，、,]", value) and (
            len(value) > 18 or value.endswith(("，", "、", ","))
        ):
            continue

        left_inset = float(line["x0"]) - body_left
        right_inset = body_right - float(line["x1"])
        line_center = (float(line["x0"]) + float(line["x1"])) / 2
        centered = (
            left_inset >= typical_height * 0.75
            and right_inset >= typical_height * 0.75
            and abs(line_center - body_center) <= typical_height
        )
        taller = float(line["y1"]) - float(line["y0"]) >= typical_height * 1.15
        before_gap = (
            float(line["y0"]) - float(prepared[index - 1][0]["y1"])
            if index > 0
            else 0.0
        )
        after_gap = (
            float(prepared[index + 1][0]["y0"]) - float(line["y1"])
            if index + 1 < len(prepared)
            else 0.0
        )
        before_isolated = index > 0 and before_gap >= gap_threshold
        after_isolated = index + 1 < len(prepared) and after_gap >= gap_threshold
        isolated = before_isolated or after_isolated
        strongly_isolated = (
            (before_isolated and after_isolated)
            or (index == 0 and after_isolated)
            or (index + 1 == len(prepared) and before_isolated)
        )
        if strongly_isolated or sum((centered, taller, isolated)) >= 2:
            candidates.add(index)
    return candidates


def paragraphize(
    lines: list[dict[str, Any]], replacements: dict[str, str]
) -> list[TextItem]:
    paragraphs: list[TextItem] = []
    current: list[str] = []
    current_starts_paragraph = False
    prepared: list[tuple[dict[str, Any], str]] = []
    for line in lines:
        text = normalize_text(line["text"], replacements)
        if not text:
            continue
        prepared.append((line, text))

    heading_candidates = _heading_candidates(prepared)
    indentation_candidates, first_line_indented = _indentation_analysis(
        prepared, heading_candidates
    )
    indentation_mode = bool(indentation_candidates)
    for index, (line, text) in enumerate(prepared):
        if index in heading_candidates:
            if current:
                paragraphs.append(
                    TextItem(
                        normalize_text("".join(current), replacements),
                        current_starts_paragraph,
                    )
                )
                current = []
            paragraphs.append(TextItem(text, True, "heading"))
            continue
        if indentation_mode and index in indentation_candidates:
            if current:
                paragraphs.append(
                    TextItem(
                        normalize_text("".join(current), replacements),
                        current_starts_paragraph,
                    )
                )
                current = []
            current_starts_paragraph = True
            current.append(text)
            continue
        if not current:
            current_starts_paragraph = bool(paragraphs) or first_line_indented
        current.append(text)
        if not indentation_mode and SENTENCE_END.search(text):
            paragraphs.append(
                TextItem(
                    normalize_text("".join(current), replacements),
                    current_starts_paragraph,
                )
            )
            current = []
    if current:
        paragraphs.append(
            TextItem(
                normalize_text("".join(current), replacements),
                current_starts_paragraph,
            )
        )
    return [paragraph for paragraph in paragraphs if paragraph.text]


def _indentation_analysis(
    prepared: list[tuple[dict[str, Any], str]],
    heading_candidates: set[int],
) -> tuple[set[int], bool]:
    body = [
        (index, line)
        for index, (line, _) in enumerate(prepared)
        if index not in heading_candidates
    ]
    if not body:
        return set(), False

    typical_height = median(float(line["y1"]) - float(line["y0"]) for _, line in body)
    if typical_height <= 0:
        return set(), False

    baseline = min(float(line["x0"]) for _, line in body)
    baseline_tolerance = typical_height * 0.25
    baseline_count = sum(
        float(line["x0"]) <= baseline + baseline_tolerance for _, line in body
    )
    observed_candidates = {
        index
        for index, line in body
        if float(line["x0"]) - baseline >= typical_height * 0.75
    }
    first_line_indented = body[0][0] in observed_candidates and baseline_count >= 2
    if len(observed_candidates) < 2 or baseline_count < 2:
        return set(), first_line_indented
    return observed_candidates, first_line_indented


def clean_lines(
    payload: dict[str, Any],
    config: dict[str, Any],
    known_titles: set[str],
    *,
    header_patterns: list[re.Pattern[str]] | None = None,
    footer_patterns: list[re.Pattern[str]] | None = None,
    running_headers: set[str] | None = None,
) -> list[dict[str, Any]]:
    height = float(payload["pdf_height"])
    compiled_headers = (
        header_patterns
        if header_patterns is not None
        else [re.compile(pattern) for pattern in config.get("header_patterns", [])]
    )
    compiled_footers = (
        footer_patterns
        if footer_patterns is not None
        else [re.compile(pattern) for pattern in config.get("footer_patterns", [])]
    )
    cleaned: list[dict[str, Any]] = []
    running = (
        running_headers
        if running_headers is not None
        else {compact(item) for item in config.get("running_headers", [])}
    )
    for line in payload.get("lines", []):
        text = line["text"].strip()
        value = compact(text)
        if not value:
            continue
        y0 = float(line["y0"])
        y1 = float(line["y1"])
        near_top = y0 < height * 0.14
        near_bottom = y1 > height * 0.91
        midpoint = (y0 + y1) / 2
        configured_top = midpoint <= height * 0.15
        configured_bottom = midpoint >= height * 0.85
        if re.fullmatch(r"\d{1,4}", value) and (near_top or near_bottom):
            continue
        core = re.sub(r"^\d{1,4}|\d{1,4}$", "", value)
        if near_top and core in known_titles:
            continue
        if configured_top and core in running:
            continue
        if configured_top and any(pattern.search(text) for pattern in compiled_headers):
            continue
        if configured_bottom and any(pattern.search(text) for pattern in compiled_footers):
            continue
        cleaned.append(line)
    return cleaned


def parse_visuals(config: dict[str, Any], pages: dict[int, dict[str, Any]]) -> list[Visual]:
    return normalize_visuals(config, pages)


def _visual_group_indices(page_flow: PageFlow, visual: Visual) -> tuple[int, ...]:
    column_groups = [
        (index, group)
        for index, group in enumerate(page_flow.groups)
        if group.role == "column"
    ]
    if len(column_groups) == 1:
        return (column_groups[0][0],)

    return tuple(
        index
        for index, group in column_groups
        if _group_vertical_start(page_flow, index)
        <= visual.anchor_y
        < _group_vertical_end(page_flow, index)
        if _horizontal_overlap(group, visual.crop.left, visual.crop.right) > 0
    )


def _group_vertical_start(page_flow: PageFlow, group_index: int) -> float:
    for group in reversed(page_flow.groups[:group_index]):
        if group.role != "column":
            return max(line.y1 for line in group.lines)
    return 0.0


def _group_vertical_end(page_flow: PageFlow, group_index: int) -> float:
    for group in page_flow.groups[group_index + 1 :]:
        if group.role != "column":
            return min(line.y0 for line in group.lines)
    return float("inf")


def _horizontal_overlap(group: FlowGroup, left: float, right: float) -> float:
    group_left = min(line.x0 for line in group.lines)
    group_right = max(line.x1 for line in group.lines)
    return max(0.0, min(right, group_right) - max(left, group_left))


def _lines_in_band(
    lines: tuple[dict[str, Any], ...], start_y: float, end_y: float
) -> list[dict[str, Any]]:
    return [
        line
        for line in lines
        if start_y <= (float(line["y0"]) + float(line["y1"])) / 2 < end_y
    ]


def _group_items(
    lines: tuple[dict[str, Any], ...],
    visuals: list[Visual],
    replacements: dict[str, str],
    start_y: float = 0.0,
    end_y: float = float("inf"),
) -> list[TextItem | Visual]:
    result: list[TextItem | Visual] = []
    cursor = start_y
    for visual in visuals:
        if not start_y <= visual.anchor_y < end_y:
            continue
        band = _lines_in_band(lines, cursor, visual.anchor_y)
        result.extend(paragraphize(band, replacements))
        result.append(visual)
        cursor = visual.anchor_y
    final_band = _lines_in_band(lines, cursor, end_y)
    result.extend(paragraphize(final_band, replacements))
    return result


def _legacy_banded_page_items(
    filtered_lines: list[dict[str, Any]],
    visuals: list[Visual],
    replacements: dict[str, str],
) -> list[TextItem | Visual]:
    ordered_lines = tuple(
        line
        for _, line in sorted(
            enumerate(filtered_lines),
            key=lambda item: (
                float(item[1]["y0"]),
                float(item[1]["x0"]),
                item[0],
            ),
        )
    )
    result: list[TextItem | Visual] = []
    cursor = 0.0
    for visual in visuals:
        band = _lines_in_band(ordered_lines, cursor, visual.anchor_y)
        result.extend(paragraphize(band, replacements))
        result.append(visual)
        cursor = visual.anchor_y
    final_band = _lines_in_band(ordered_lines, cursor, float("inf"))
    result.extend(paragraphize(final_band, replacements))
    return result


def _assemble_page_items(
    page_flow: PageFlow,
    lines: list[dict[str, Any]],
    visuals: list[Visual],
    replacements: dict[str, str],
) -> list[TextItem | Visual]:
    grouped_lines = tuple(
        tuple(lines[line.source_index] for line in group.lines)
        for group in page_flow.groups
    )
    placements = [_visual_group_indices(page_flow, visual) for visual in visuals]
    if any(not indices for indices in placements):
        return _legacy_banded_page_items(lines, visuals, replacements)

    visuals_by_group: dict[int, list[Visual]] = {
        index: [] for index in range(len(page_flow.groups))
    }
    spanning_visuals: list[Visual] = []
    for visual, indices in zip(visuals, placements, strict=True):
        if len(indices) == 1:
            visuals_by_group[indices[0]].append(visual)
        else:
            spanning_visuals.append(visual)

    spanning_anchors = {visual.anchor_y for visual in spanning_visuals}
    if any(
        visual.anchor_y in spanning_anchors
        for group_visuals in visuals_by_group.values()
        for visual in group_visuals
    ):
        return _legacy_banded_page_items(lines, visuals, replacements)

    result: list[TextItem | Visual] = []
    start_y = 0.0
    for spanning_visual in spanning_visuals:
        for index, group_lines in enumerate(grouped_lines):
            result.extend(
                _group_items(
                    group_lines,
                    visuals_by_group[index],
                    replacements,
                    start_y,
                    spanning_visual.anchor_y,
                )
            )
        result.append(spanning_visual)
        start_y = spanning_visual.anchor_y
    for index, group_lines in enumerate(grouped_lines):
        result.extend(
            _group_items(
                group_lines,
                visuals_by_group[index],
                replacements,
                start_y,
            )
        )
    return result


def page_items(
    page_number: int,
    payload: dict[str, Any],
    visuals: list[Visual],
    config: dict[str, Any],
    known_titles: set[str],
    *,
    page_visuals: list[Visual] | None = None,
    header_patterns: list[re.Pattern[str]] | None = None,
    footer_patterns: list[re.Pattern[str]] | None = None,
    running_headers: set[str] | None = None,
    replacements: dict[str, str] | None = None,
) -> list[TextItem | Visual]:
    lines = clean_lines(
        payload,
        config,
        known_titles,
        header_patterns=header_patterns,
        footer_patterns=footer_patterns,
        running_headers=running_headers,
    )
    resolved_visuals = (
        page_visuals
        if page_visuals is not None
        else [item for item in visuals if item.page == page_number]
    )
    lines = [line for line in lines if not line_is_excluded(line, resolved_visuals)]
    page_flow = build_page_flow(payload["pdf_width"], payload["pdf_height"], lines)
    resolved_replacements = (
        replacements if replacements is not None else config.get("replacements", {})
    )
    return _assemble_page_items(page_flow, lines, resolved_visuals, resolved_replacements)


def strip_opening(
    items: list[TextItem | Visual], title: str, date: str
) -> list[TextItem | Visual]:
    positions = [
        (index, item)
        for index, item in enumerate(items[:10])
        if isinstance(item, TextItem)
    ]
    if date:
        year_match = re.search(r"(?:19|20)\d{2}", date)
        for index, item in positions:
            text = item.text
            if (date and compact(date) in compact(text)) or (
                year_match and year_match.group(0) in text
            ):
                remainder = ""
                close = max(text.find("）"), text.find(")"))
                if close >= 0:
                    remainder = text[close + 1 :].strip()
                result = items[index + 1 :]
                if remainder:
                    result.insert(0, TextItem(remainder, True))
                return result
    title_value = compact(title)
    opening = ""
    for index, item in positions[:4]:
        opening += compact(item.text)
        if title_value and title_value in opening:
            return items[index + 1 :]
    return items


def can_merge(previous: Block, item: TextItem) -> bool:
    return (
        previous.kind == "paragraph"
        and item.kind == "paragraph"
        and not SENTENCE_END.search(previous.text)
    )


def split_note(text: str, patterns: list[re.Pattern[str]]) -> tuple[str, list[str]]:
    for pattern in patterns:
        match = pattern.search(text)
        if not match:
            continue
        body = text[: match.start()].rstrip("* ")
        note = text[match.start() :].lstrip("* ")
        return body, [note] if note else []
    return text, []


def make_blocks(
    start_page: int,
    end_page: int,
    page_content: dict[int, list[TextItem | Visual]],
    skip_pages: set[int],
    strip_first: bool,
    title: str,
    date: str,
    note_patterns: list[re.Pattern[str]],
) -> tuple[list[Block], list[str]]:
    blocks: list[Block] = []
    notes: list[str] = []
    for page_number in range(start_page, end_page + 1):
        if page_number in skip_pages:
            continue
        items = list(page_content.get(page_number, []))
        if page_number == start_page and strip_first:
            items = strip_opening(items, title, date)
        first = True
        for item in items:
            if isinstance(item, Visual):
                blocks.append(Block("visual", visual=item, source_page=page_number if first else None))
                first = False
                continue
            text, extracted_notes = split_note(item.text.strip(), note_patterns)
            notes.extend(extracted_notes)
            if not text:
                continue
            segment = Segment(text, page_number if first else None)
            if (
                first
                and blocks
                and not item.starts_paragraph
                and can_merge(blocks[-1], item)
            ):
                blocks[-1].segments.append(segment)
            else:
                blocks.append(Block(item.kind, [segment]))
            first = False
    return blocks, notes


def pagebreak_markup(page_number: int, offset: int) -> str:
    printed = page_number + offset
    label = f"Original page {printed}"
    return (
        f"<span id='page-{page_number:04d}' class='pagebreak' epub:type='pagebreak' "
        f"role='doc-pagebreak' aria-label='{html.escape(label)}'></span>"
    )


def render_block(block: Block, offset: int) -> str:
    if block.visual:
        visual = block.visual
        marker = pagebreak_markup(block.source_page, offset) if block.source_page else ""
        image = f"<img src='images/{html.escape(visual.file)}' alt='{html.escape(visual.caption)}'/>"
        caption = f"<figcaption>{html.escape(visual.caption)}</figcaption>"
        content = caption + image if visual.kind == "table" else image + caption
        return f"{marker}<figure id='{visual.id}' class='visual {visual.kind}'>{content}</figure>"
    parts: list[str] = []
    for segment in block.segments:
        if segment.source_page is not None:
            parts.append(pagebreak_markup(segment.source_page, offset))
        parts.append(html.escape(segment.text))
    tag = "h2" if block.kind == "heading" else "p"
    return f"<{tag}>{''.join(parts)}</{tag}>"


def title_document(metadata: dict[str, str]) -> Document:
    publisher = metadata.get("publisher", "")
    publisher_markup = f"<p class='publishers'>{html.escape(publisher)}</p>" if publisher else ""
    body = (
        "<section class='title-page' epub:type='titlepage'>"
        f"<h1>{html.escape(metadata['title'])}</h1>"
        f"<p class='author'>{html.escape(metadata.get('creator', ''))}</p>"
        f"{publisher_markup}</section>"
    )
    plain = "\n".join(filter(None, (metadata["title"], metadata.get("creator", ""), publisher)))
    return Document("title.xhtml", metadata["title"], body, plain, "frontmatter titlepage")


def content_document(
    file: str,
    title: str,
    blocks: list[Block],
    offset: int,
    date: str = "",
    epub_type: str = "bodymatter",
    is_article: bool = False,
    notes: list[str] | None = None,
) -> Document:
    body = ["<article>", f"<h1>{html.escape(title)}</h1>"]
    plain = [title]
    if date:
        body.append(f"<p class='article-date'>{html.escape(date)}</p>")
        plain.append(date)
    for note in notes or []:
        body.append(f"<aside epub:type='note' class='provenance-note'>注：{html.escape(note)}</aside>")
        plain.append(f"注：{note}")
    body.extend(render_block(block, offset) for block in blocks)
    body.append("</article>")
    plain.extend(block.text for block in blocks)
    page_numbers: list[int] = []
    for block in blocks:
        if block.visual:
            if block.source_page is not None:
                page_numbers.append(block.source_page)
        else:
            for segment in block.segments:
                if segment.source_page is not None:
                    page_numbers.append(segment.source_page)
    return Document(
        file,
        title,
        "".join(body),
        "\n\n".join(plain),
        epub_type,
        is_article,
        page_numbers=page_numbers,
    )


def contents_document(documents: list[Document]) -> Document:
    articles = [document for document in documents if document.is_article]
    items = "".join(
        f"<li><a href='{document.file}'>{html.escape(document.title)}</a></li>"
        for document in articles
    )
    body = f"<section><h1>目录</h1><ol class='contents'>{items}</ol></section>"
    plain = "目录\n" + "\n".join(document.title for document in articles)
    return Document("contents.xhtml", "目录", body, plain, "frontmatter toc")


def xhtml_document(document: Document, language: str) -> str:
    return f"""<?xml version='1.0' encoding='utf-8'?>
<html xmlns='http://www.w3.org/1999/xhtml' xmlns:epub='http://www.idpf.org/2007/ops' lang='{html.escape(language, quote=True)}' xml:lang='{html.escape(language, quote=True)}'>
<head><title>{html.escape(document.title)}</title><link rel='stylesheet' href='style.css' type='text/css'/></head>
<body epub:type='{html.escape(document.epub_type)}'>{document.body}</body>
</html>"""


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _crop_source_image(
    source: Image.Image,
    pdf_width: float,
    pdf_height: float,
    page_visuals: list[Visual],
    output_dir: Path,
) -> list[tuple[Visual, bytes, str]]:
    results: list[tuple[Visual, bytes, str]] = []
    scale_x = source.width / pdf_width
    scale_y = source.height / pdf_height
    for visual in page_visuals:
        crop = visual.crop
        cropped = source.crop(
            (
                round(crop.left * scale_x),
                round(crop.top * scale_y),
                round(crop.right * scale_x),
                round(crop.bottom * scale_y),
            )
        )
        grayscale = cropped.convert("L")
        mask = grayscale.point(lambda value: 255 if value < 245 else 0)
        ink_box = mask.getbbox()
        if ink_box:
            margin = 12
            ink_box = (
                max(0, ink_box[0] - margin),
                max(0, ink_box[1] - margin),
                min(cropped.width, ink_box[2] + margin),
                min(cropped.height, ink_box[3] + margin),
            )
            cropped = cropped.crop(ink_box)
        cropped = ImageOps.expand(cropped, border=12, fill="white")
        if cropped.width < 200 or cropped.height < 60:
            raise ValueError(f"Visual crop is too small: {visual.id} {cropped.size}")
        buffer = io.BytesIO()
        cropped.save(buffer, format="PNG", optimize=True)
        data = buffer.getvalue()
        (output_dir / visual.file).write_bytes(data)
        results.append((visual, data, _sha256_bytes(data)))
    return results


def _crop_page_visuals(
    page: dict[str, Any],
    page_visuals: list[Visual],
    output_dir: Path,
) -> list[tuple[Visual, bytes, str]]:
    with Image.open(page["image"]) as raw_source:
        source = raw_source.convert("RGB")
        return _crop_source_image(
            source,
            float(page["pdf_width"]),
            float(page["pdf_height"]),
            page_visuals,
            output_dir,
        )


def _crop_pdf_pages_on_demand(
    source_pdf: Path,
    visual_dpi: int,
    pages: dict[int, dict[str, Any]],
    misses_by_page: dict[int, list[Visual]],
    output_dir: Path,
) -> list[list[tuple[Visual, bytes, str]]]:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(source_pdf)
    scale = visual_dpi / 72
    batches: list[list[tuple[Visual, bytes, str]]] = []
    try:
        for page_number, page_visuals in misses_by_page.items():
            pdf_page = doc[page_number - 1]
            try:
                bitmap = pdf_page.render(scale=scale)
                source = bitmap.to_pil().convert("RGB")
            finally:
                pdf_page.close()
            page = pages[page_number]
            batches.append(
                _crop_source_image(
                    source,
                    float(page["pdf_width"]),
                    float(page["pdf_height"]),
                    page_visuals,
                    output_dir,
                )
            )
    finally:
        doc.close()
    return batches


def crop_visuals(
    visuals: list[Visual],
    pages: dict[int, dict[str, Any]],
    work_dir: Path,
    *,
    source_pdf: Path | None = None,
    visual_dpi: int | None = None,
) -> dict[str, bytes]:
    output_dir = work_dir / "visuals"
    output_dir.mkdir(parents=True, exist_ok=True)
    if not visuals:
        return {}

    use_pdf_dpi = (
        visual_dpi is not None
        and visual_dpi > 0
        and source_pdf is not None
        and source_pdf.is_file()
    )
    if use_pdf_dpi:
        try:
            import pypdfium2  # noqa: F401
        except ImportError:
            use_pdf_dpi = False

    cache_path = output_dir / ".crop-cache.json"
    cache: dict[str, dict[str, Any]] = {}
    if cache_path.is_file():
        try:
            loaded = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cache = loaded
        except (OSError, UnicodeError, json.JSONDecodeError):
            cache = {}

    source_hashes: dict[int, str] = {}
    pdf_hash = _sha256_file(source_pdf) if use_pdf_dpi and source_pdf is not None else None
    assets: dict[str, bytes] = {}
    misses_by_page: dict[int, list[Visual]] = {}

    for visual in visuals:
        page_number = visual.page
        page = pages[page_number]
        if use_pdf_dpi:
            src_sig: Any = ["pdf", pdf_hash, visual_dpi]
        else:
            if page_number not in source_hashes:
                source_hashes[page_number] = _sha256_file(Path(page["image"]))
            src_sig = source_hashes[page_number]
        cache_key = [
            src_sig,
            float(page["pdf_width"]),
            float(page["pdf_height"]),
            [visual.crop.left, visual.crop.top, visual.crop.right, visual.crop.bottom],
        ]
        cached = cache.get(visual.file)
        output = output_dir / visual.file
        if (
            isinstance(cached, dict)
            and cached.get("key") == cache_key
            and isinstance(cached.get("output_sha256"), str)
            and output.is_file()
        ):
            data = output.read_bytes()
            if _sha256_bytes(data) == cached["output_sha256"]:
                assets[visual.file] = data
                continue
        misses_by_page.setdefault(page_number, []).append(visual)

    if misses_by_page:
        if use_pdf_dpi and source_pdf is not None and visual_dpi is not None:
            batches = _crop_pdf_pages_on_demand(
                source_pdf, visual_dpi, pages, misses_by_page, output_dir
            )
        else:
            page_items_list = list(misses_by_page.items())
            if len(page_items_list) > 1:
                with ThreadPoolExecutor(max_workers=min(4, len(page_items_list))) as executor:
                    batches = list(
                        executor.map(
                            lambda item: _crop_page_visuals(
                                pages[item[0]], item[1], output_dir
                            ),
                            page_items_list,
                        )
                    )
            else:
                page_number, page_visuals = page_items_list[0]
                batches = [_crop_page_visuals(pages[page_number], page_visuals, output_dir)]

        for batch in batches:
            for visual, data, output_sha256 in batch:
                page = pages[visual.page]
                assets[visual.file] = data
                src_sig = (
                    ["pdf", pdf_hash, visual_dpi]
                    if use_pdf_dpi
                    else source_hashes[visual.page]
                )
                cache[visual.file] = {
                    "key": [
                        src_sig,
                        float(page["pdf_width"]),
                        float(page["pdf_height"]),
                        [
                            visual.crop.left,
                            visual.crop.top,
                            visual.crop.right,
                            visual.crop.bottom,
                        ],
                    ],
                    "output_sha256": output_sha256,
                }
        cache_path.write_text(
            json.dumps(cache, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )

    return {visual.file: assets[visual.file] for visual in visuals}


def write_epub(
    output: Path,
    publication: Publication,
    documents: list[Document],
    visual_assets: dict[str, bytes],
    *,
    offset: int = 0,
) -> None:
    language = publication.language
    cover = publication.cover
    if cover is not None and cover.filename in visual_assets:
        raise ValueError(f"publication cover collides with visual asset: {cover.filename}")

    manifest_documents = "\n".join(
        f"<item id='doc-{index:03d}' href='{document.file}' media-type='application/xhtml+xml'/>"
        for index, document in enumerate(documents, start=1)
    )
    manifest_images = "\n".join(
        f"<item id='image-{index:03d}' href='images/{html.escape(file)}' media-type='image/png'/>"
        for index, file in enumerate(sorted(visual_assets), start=1)
    )
    spine = "\n".join(
        f"<itemref idref='doc-{index:03d}'/>" for index in range(1, len(documents) + 1)
    )
    front = "".join(
        f"<li><a href='{document.file}'>{html.escape(document.title)}</a></li>"
        for document in documents
        if not document.is_article
    )
    articles = "".join(
        f"<li><a href='{document.file}'>{html.escape(document.title)}</a></li>"
        for document in documents
        if document.is_article
    )
    seen_pages: set[int] = set()
    page_list_items: list[str] = []
    for document in documents:
        for page_number in document.page_numbers:
            if page_number in seen_pages:
                continue
            seen_pages.add(page_number)
            printed = page_number + offset
            page_list_items.append(
                f"<li><a href='{document.file}#page-{page_number:04d}'>{printed}</a></li>"
            )
    page_list_nav = (
        "<nav epub:type='page-list' id='page-list' hidden='hidden'>"
        f"<h1>页码</h1><ol>{''.join(page_list_items)}</ol></nav>"
        if page_list_items
        else ""
    )
    nav = f"""<?xml version='1.0' encoding='utf-8'?>
<html xmlns='http://www.w3.org/1999/xhtml' xmlns:epub='http://www.idpf.org/2007/ops' lang='{html.escape(language, quote=True)}' xml:lang='{html.escape(language, quote=True)}'>
<head><title>目录</title><link rel='stylesheet' href='style.css' type='text/css'/></head>
<body><nav epub:type='toc' id='toc' class='toc'><h1>目录</h1><ol>
<li><span>前置内容</span><ol>{front}</ol></li><li><span>正文</span><ol>{articles}</ol></li>
</ol></nav>{page_list_nav}</body></html>"""
    cover_item = ""
    cover_document_item = ""
    cover_spine_item = ""
    cover_document = None
    if cover is not None:
        cover_href = f"images/{html.escape(cover.filename, quote=True)}"
        cover_item = (
            f"<item id='cover-image' href='{cover_href}' "
            f"media-type='{cover.media_type}' properties='cover-image'/>"
        )
        if cover.visible:
            cover_document_item = (
                "<item id='cover' href='cover.xhtml' "
                "media-type='application/xhtml+xml'/>"
            )
            cover_spine_item = "<itemref idref='cover'/>"
            cover_document = f"""<?xml version='1.0' encoding='utf-8'?>
<html xmlns='http://www.w3.org/1999/xhtml' xmlns:epub='http://www.idpf.org/2007/ops' lang='{html.escape(language, quote=True)}' xml:lang='{html.escape(language, quote=True)}'>
<head><title>{html.escape(cover.alt)}</title><link rel='stylesheet' href='style.css' type='text/css'/></head>
<body epub:type='cover' class='cover-page'><img class='cover-image' src='{cover_href}' alt='{html.escape(cover.alt, quote=True)}'/></body>
</html>"""
    nav_points = "".join(
        f"<navPoint id='nav-{index:03d}' playOrder='{index}'><navLabel><text>{html.escape(document.title)}</text></navLabel><content src='{document.file}'/></navPoint>"
        for index, document in enumerate(documents, start=1)
    )
    ncx_creator = publication.creator or ""
    ncx = f"""<?xml version='1.0' encoding='utf-8'?>
<ncx xmlns='http://www.daisy.org/z3986/2005/ncx/' version='2005-1'><head><meta name='dtb:uid' content='{html.escape(publication.identifier, quote=True)}'/></head>
<docTitle><text>{html.escape(publication.title)}</text></docTitle><docAuthor><text>{html.escape(ncx_creator)}</text></docAuthor><navMap>{nav_points}</navMap></ncx>"""
    metadata_items = [
        f"<dc:identifier id='bookid'>{html.escape(publication.identifier)}</dc:identifier>",
        f"<dc:title>{html.escape(publication.title)}</dc:title>",
    ]
    if publication.creator:
        metadata_items.append(
            f"<dc:creator id='creator'>{html.escape(publication.creator)}</dc:creator>"
        )
    metadata_items.append(f"<dc:language>{html.escape(language)}</dc:language>")
    if publication.publisher:
        metadata_items.append(f"<dc:publisher>{html.escape(publication.publisher)}</dc:publisher>")
    if publication.date:
        metadata_items.append(f"<dc:date>{html.escape(publication.date)}</dc:date>")
    if publication.isbn:
        identifier_type = isbn_onix_identifier_type(publication.isbn)
        metadata_items.append(
            f"<dc:identifier id='isbn'>{html.escape(publication.isbn)}</dc:identifier>"
        )
        metadata_items.append(
            "<meta refines='#isbn' property='identifier-type' "
            f"scheme='onix:codelist5'>{identifier_type}</meta>"
        )
    if publication.source_identifier:
        metadata_items.append(
            f"<dc:source>{html.escape(publication.source_identifier)}</dc:source>"
        )
    for index, contributor in enumerate(publication.contributors, start=1):
        contributor_id = f"contributor-{index:03d}"
        metadata_items.append(
            f"<dc:contributor id='{contributor_id}'>{html.escape(contributor.name)}</dc:contributor>"
        )
        if contributor.role:
            metadata_items.append(
                f"<meta refines='#{contributor_id}' property='role' "
                f"scheme='marc:relators'>{html.escape(contributor.role)}</meta>"
            )
        if contributor.file_as:
            metadata_items.append(
                f"<meta refines='#{contributor_id}' property='file-as'>"
                f"{html.escape(contributor.file_as)}</meta>"
            )
    metadata_items.append(
        f"<meta property='dcterms:modified'>{html.escape(publication.modified_utc)}</meta>"
    )
    metadata = "".join(metadata_items)
    opf = f"""<?xml version='1.0' encoding='utf-8'?>
<package xmlns='http://www.idpf.org/2007/opf' version='3.0' unique-identifier='bookid' xml:lang='{html.escape(language, quote=True)}'>
<metadata xmlns:dc='http://purl.org/dc/elements/1.1/' xmlns:dcterms='http://purl.org/dc/terms/'>{metadata}</metadata>
<manifest>{cover_item}{cover_document_item}<item id='nav' href='nav.xhtml' media-type='application/xhtml+xml' properties='nav'/><item id='ncx' href='toc.ncx' media-type='application/x-dtbncx+xml'/><item id='style' href='style.css' media-type='text/css'/>{manifest_documents}{manifest_images}</manifest>
<spine toc='ncx'>{cover_spine_item}{spine}</spine></package>"""
    container = """<?xml version='1.0' encoding='UTF-8'?>
<container version='1.0' xmlns='urn:oasis:names:tc:opendocument:xmlns:container'><rootfiles><rootfile full-path='EPUB/package.opf' media-type='application/oebps-package+xml'/></rootfiles></container>"""
    css = """
body {
  font-family: serif;
  line-height: 1.75;
  margin: 0 6%;
  line-break: strict;
  overflow-wrap: anywhere;
  word-break: normal;
  word-wrap: break-word;
}
article {
  orphans: 3;
  widows: 3;
}
h1, h2, h3, h4, h5, h6 {
  break-after: avoid-page;
  break-inside: avoid-page;
  page-break-after: avoid;
  page-break-inside: avoid;
  text-indent: 0;
}
h1 { font-size: 1.45em; margin: 1.5em 0 0.8em; text-align: center; }
h2 { font-size: 1.08em; margin: 1.5em 0 0.65em; }
p {
  margin: 0.55em 0;
  orphans: 3;
  text-align: justify;
  text-indent: 2em;
  text-justify: inter-ideograph;
  widows: 3;
}
.article-date, .contents, .contents *, .toc, .toc *, .provenance-note, .visual figcaption, .title-page p { text-indent: 0; }
.title-page { min-height: 85vh; text-align: center; }
.title-page h1 { font-size: 1.8em; margin-top: 25%; }
.title-page p, .article-date { text-indent: 0; text-align: center; }
.title-page .author { font-size: 1.15em; margin-top: 2em; }
.title-page .publishers { margin-top: 35%; }
.provenance-note { border-top: 1px solid #999; border-bottom: 1px solid #999; font-size: 0.9em; margin: 1.2em 0; padding: 0.65em 0; text-align: left; }
figure, table, .visual { break-inside: avoid-page; page-break-inside: avoid; }
.visual { margin: 1.5em auto; max-width: 100%; text-align: center; }
.visual img { display: block; height: auto; margin: 0 auto; max-width: 100%; }
.visual figcaption { font-size: 0.9em; margin: 0.65em 0; text-align: center; text-indent: 0; }
.visual.table figcaption { font-weight: bold; }
.contents { padding-left: 1.5em; }
.contents li { margin: 0.55em 0; }
.pagebreak { display: none; }
body.cover-page { margin: 0; overflow: hidden; padding: 0; text-align: center; }
.cover-page .cover-image { display: block; height: 100vh; margin: 0 auto; max-height: 100vh; max-width: 100%; object-fit: contain; width: 100%; }
nav ol { line-height: 1.8; }
"""
    members: dict[str, bytes] = {
        "META-INF/container.xml": container.encode("utf-8"),
        "EPUB/package.opf": opf.encode("utf-8"),
        "EPUB/nav.xhtml": nav.encode("utf-8"),
        "EPUB/toc.ncx": ncx.encode("utf-8"),
        "EPUB/style.css": css.encode("utf-8"),
    }
    if cover is not None:
        members[f"EPUB/images/{cover.filename}"] = cover.data
        if cover_document is not None:
            members["EPUB/cover.xhtml"] = cover_document.encode("utf-8")
    for document in documents:
        members[f"EPUB/{document.file}"] = xhtml_document(document, language).encode("utf-8")
    for file, data in visual_assets.items():
        members[f"EPUB/images/{file}"] = data

    def zip_info(name: str) -> zipfile.ZipInfo:
        info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_STORED
        info.create_system = 0
        info.create_version = 20
        info.extract_version = 20
        info.flag_bits = 0
        info.volume = 0
        info.internal_attr = 0
        info.external_attr = 0
        info.extra = b""
        info.comment = b""
        return info

    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
        archive.writestr(zip_info("mimetype"), b"application/epub+zip")
        for name in sorted(members):
            archive.writestr(zip_info(name), members[name])


def validate_structure_ranges(
    config: dict[str, Any],
    content_start: int,
    content_end: int,
) -> None:
    if content_start > content_end:
        raise ValueError(
            f"content_start_page ({content_start}) must be <= content_end_page ({content_end})"
        )
    for index, section in enumerate(config.get("front_matter", [])):
        start = int(section["start_page"])
        end = int(section["end_page"])
        if start < content_start or end > content_end or start > end:
            raise ValueError(
                f"front_matter[{index}] ({start}..{end}) must satisfy "
                f"content_start_page ({content_start}) <= start_page <= end_page <= "
                f"content_end_page ({content_end})"
            )
    prev_start: int | None = None
    for index, article in enumerate(config.get("articles", [])):
        start = int(article["start_page"])
        if start < content_start or start > content_end:
            raise ValueError(
                f"articles[{index}] start_page ({start}) must be within "
                f"[{content_start}, {content_end}]"
            )
        if prev_start is not None and start <= prev_start:
            raise ValueError(
                f"articles[{index}] start_page ({start}) must be strictly greater than "
                f"previous start_page ({prev_start}) to preserve reading order"
            )
        prev_start = start
        if article.get("end_page") is not None:
            end = int(article["end_page"])
            if end < start or end > content_end:
                raise ValueError(
                    f"articles[{index}] end_page ({end}) must satisfy "
                    f"start_page ({start}) <= end_page <= content_end_page ({content_end})"
                )


def _write_outputs(
    output_epub: Path,
    output_txt: Path,
    publication: Publication,
    documents: list[Document],
    visual_assets: dict[str, bytes],
    *,
    offset: int,
) -> None:
    output_txt.parent.mkdir(parents=True, exist_ok=True)
    output_txt.write_text(
        "\n\n\n".join(document.plain_text for document in documents), encoding="utf-8"
    )
    write_epub(output_epub, publication, documents, visual_assets, offset=offset)


def _build_main() -> int:
    args = parse_args()
    config_path = args.config.resolve()
    config = json.loads(config_path.read_text(encoding="utf-8"))
    manifest_path = Path(config["manifest"])
    if not manifest_path.is_absolute():
        manifest_path = config_path.parent / manifest_path
    manifest_path = manifest_path.resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    pages: dict[int, dict[str, Any]] = {}
    for page in manifest["pages"]:
        text_path = Path(page["text"])
        if not text_path.is_absolute():
            text_path = manifest_path.parent / text_path
        image_path = Path(page["image"])
        if not image_path.is_absolute():
            image_path = manifest_path.parent / image_path
        payload = json.loads(text_path.read_text(encoding="utf-8"))
        merged_page = {**payload, **page}
        merged_page["text"] = str(text_path)
        merged_page["image"] = str(image_path)
        pages[int(page["page"])] = merged_page
    publication_manifest = {**manifest, "pages": list(pages.values())}
    try:
        publication = normalize_publication(
            config,
            publication_manifest,
            config_dir=config_path.parent,
            manifest_dir=manifest_path.parent,
        )
    except (KeyError, OSError, TypeError, ValueError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1
    metadata = config["metadata"]
    content_start = int(config.get("content_start_page", 1))
    content_end = int(config.get("content_end_page", manifest["page_count"]))
    skip_pages = {int(page) for page in config.get("skip_pages", [])}
    validate_structure_ranges(config, content_start, content_end)
    try:
        visuals = parse_visuals(config, pages)
    except (KeyError, TypeError, ValueError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1
    known_titles = {compact(item) for item in config.get("running_headers", [])}
    known_titles.update(compact(article["title"]) for article in config.get("articles", []))
    header_patterns = [re.compile(pattern) for pattern in config.get("header_patterns", [])]
    footer_patterns = [re.compile(pattern) for pattern in config.get("footer_patterns", [])]
    running_headers = {compact(item) for item in config.get("running_headers", [])}
    replacements = config.get("replacements", {})
    visuals_by_page: dict[int, list[Visual]] = {}
    for visual in visuals:
        visuals_by_page.setdefault(visual.page, []).append(visual)
    page_content = {
        page_number: page_items(
            page_number,
            payload,
            visuals,
            config,
            known_titles,
            page_visuals=visuals_by_page.get(page_number, []),
            header_patterns=header_patterns,
            footer_patterns=footer_patterns,
            running_headers=running_headers,
            replacements=replacements,
        )
        for page_number, payload in pages.items()
        if content_start <= page_number <= content_end
    }

    documents = [title_document(metadata)]
    offset = int(config.get("page_offset", 0))
    note_patterns = [re.compile(pattern) for pattern in config.get("note_patterns", [])]
    for index, section in enumerate(config.get("front_matter", []), start=1):
        blocks, notes = make_blocks(
            int(section["start_page"]),
            int(section["end_page"]),
            page_content,
            skip_pages,
            bool(section.get("strip_opening", True)),
            section["title"],
            "",
            note_patterns,
        )
        documents.append(
            content_document(
                f"front-{index:02d}.xhtml",
                section["title"],
                blocks,
                offset,
                epub_type="frontmatter",
                notes=notes,
            )
        )

    articles = config.get("articles", [])
    article_documents: list[Document] = []
    if articles:
        for index, article in enumerate(articles, start=1):
            start = int(article["start_page"])
            if article.get("end_page") is not None:
                end = int(article["end_page"])
            elif index < len(articles):
                end = int(articles[index]["start_page"]) - 1
            else:
                end = content_end
            blocks, notes = make_blocks(
                start,
                end,
                page_content,
                skip_pages,
                bool(article.get("strip_opening", True)),
                article["title"],
                article.get("date", ""),
                note_patterns,
            )
            article_documents.append(
                content_document(
                    f"article-{index:03d}.xhtml",
                    article["title"],
                    blocks,
                    offset,
                    article.get("date", ""),
                    is_article=True,
                    notes=notes,
                )
            )
    else:
        chunk_size = int(config.get("chunk_size", 20))
        starts = range(content_start, content_end + 1, chunk_size)
        for index, start in enumerate(starts, start=1):
            end = min(content_end, start + chunk_size - 1)
            title = f"第 {start + offset} 至 {end + offset} 页"
            blocks, notes = make_blocks(
                start,
                end,
                page_content,
                skip_pages,
                False,
                title,
                "",
                note_patterns,
            )
            article_documents.append(
                content_document(
                    f"article-{index:03d}.xhtml",
                    title,
                    blocks,
                    offset,
                    is_article=True,
                    notes=notes,
                )
            )
    documents.append(contents_document(article_documents))
    documents.extend(article_documents)

    work_dir = Path(manifest["work_dir"])
    if not work_dir.is_absolute():
        work_dir = manifest_path.parent / work_dir
    raw_source_pdf = manifest.get("source_pdf")
    source_pdf: Path | None = None
    if isinstance(raw_source_pdf, str) and raw_source_pdf.strip():
        candidate_pdf = Path(raw_source_pdf)
        source_pdf = (
            candidate_pdf
            if candidate_pdf.is_absolute()
            else manifest_path.parent / candidate_pdf
        ).resolve()
    visual_dpi = (
        args.visual_dpi
        if args.visual_dpi is not None
        else config.get("visual_dpi")
    )
    if visual_dpi is not None:
        visual_dpi = int(visual_dpi)
    visual_assets = crop_visuals(
        visuals,
        pages,
        work_dir,
        source_pdf=source_pdf,
        visual_dpi=visual_dpi,
    )
    output_epub = Path(config["output_epub"])
    if not output_epub.is_absolute():
        output_epub = config_path.parent / output_epub
    output_txt = Path(config["output_txt"])
    if not output_txt.is_absolute():
        output_txt = config_path.parent / output_txt
    _write_outputs(
        output_epub,
        output_txt,
        publication,
        documents,
        visual_assets,
        offset=offset,
    )
    print(f"wrote {output_epub}")
    print(f"wrote {output_txt}")
    print(
        f"documents {len(documents)}; articles {len(article_documents)}; visuals {len(visuals)}"
    )
    if args.verify_reproducible:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_root = Path(tmp_dir)
            second_epub = tmp_root / output_epub.name
            second_txt = tmp_root / output_txt.name
            _write_outputs(
                second_epub,
                second_txt,
                publication,
                documents,
                visual_assets,
                offset=offset,
            )
            epub_sha_a = _sha256_file(output_epub)
            epub_sha_b = _sha256_file(second_epub)
            txt_sha_a = _sha256_file(output_txt)
            txt_sha_b = _sha256_file(second_txt)
            if epub_sha_a != epub_sha_b or txt_sha_a != txt_sha_b:
                raise ValueError(
                    "non-reproducible build output: "
                    f"epub({epub_sha_a} != {epub_sha_b}) txt({txt_sha_a} != {txt_sha_b})"
                )
            print(f"reproducible OK (epub={epub_sha_a}, txt={txt_sha_a})")
    return 0


def main() -> int:
    try:
        return _build_main()
    except (IndexError, KeyError, OSError, TypeError, UnicodeError, ValueError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
