#!/usr/bin/env python3
"""Convert audited Markdown + images/ into a clean, validated, reproducible EPUB 3."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import html
from html.parser import HTMLParser
import json
import posixpath
import re
import sys
import uuid
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import unquote
from xml.etree import ElementTree as ET

from PIL import Image


HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
FENCE_RE = re.compile(r"^(\s*)(`{3,}|~{3,})(.*)$")
HR_RE = re.compile(r"^\s*(?:[-*_]\s*){3,}$")
UL_RE = re.compile(r"^\s*[-*+]\s+(.*)$")
OL_RE = re.compile(r"^\s*\d+[.)]\s+(.*)$")
MD_IMG_STANDALONE_RE = re.compile(r"^\s*!\[([^\]]*)\]\(([^)]+)\)\s*$")
HTML_IMG_STANDALONE_RE = re.compile(r"^\s*(<img\b[^>]*>)\s*$", re.IGNORECASE)
MD_TABLE_SEP_RE = re.compile(r"^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*:?-{3,}:?\s*\|?\s*$")
PDF_PAGE_MARKER_RE = re.compile(r"^\s*<!--\s*pdf-page:\s*(\d+)\s*-->\s*$")
PRINT_PAGE_MARKER_RE = re.compile(
    r"^\s*<!--\s*print-page:\s*([A-Za-z0-9ivxlcdmIVXLCDM-]+)\s*-->\s*$"
)
URL_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
INLINE_TOKEN_RE = re.compile(
    r"(`[^`]+`)"
    r"|(!\[[^\]]*\]\([^)]+\))"
    r"|(\[[^\]]+\]\([^)]+\))"
    r"|(<img\b[^>]*>)"
    r"|(\*\*[^*\n]+?\*\*)"
    r"|(~~[^~\n]+?~~)"
    r"|(\*[^*\n]+?\*)"
    r"|(\$(?!\s)[^$\n]+?(?<!\s)\$(?!\d))"
)

HTML_VOID_TAGS = frozenset({"br", "hr", "img", "col", "wbr"})
ALLOWED_TABLE_TAGS = frozenset(
    {
        "table",
        "caption",
        "colgroup",
        "col",
        "thead",
        "tbody",
        "tfoot",
        "tr",
        "th",
        "td",
        "br",
        "strong",
        "b",
        "em",
        "i",
        "code",
        "sub",
        "sup",
        "span",
        "p",
        "img",
    }
)
ALLOWED_TABLE_ATTRS = frozenset(
    {"colspan", "rowspan", "align", "valign", "src", "alt", "class"}
)

MIME_BY_FORMAT = {
    "PNG": ("png", "image/png"),
    "JPEG": ("jpg", "image/jpeg"),
    "GIF": ("gif", "image/gif"),
    "WEBP": ("webp", "image/webp"),
}

EPUB_CSS = """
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
h1 { font-size: 1.45em; margin: 1.4em 0 0.8em; text-align: center; }
h2 { font-size: 1.2em; margin: 1.3em 0 0.6em; }
h3 { font-size: 1.08em; margin: 1.1em 0 0.5em; }
p {
  margin: 0.55em 0;
  orphans: 3;
  text-align: justify;
  text-indent: 2em;
  text-justify: inter-ideograph;
  widows: 3;
}
blockquote {
  border-left: 3px solid #999;
  color: #444;
  margin: 1em 0 1em 0.5em;
  padding: 0.2em 0 0.2em 1em;
}
blockquote p { text-indent: 0; }
pre, code {
  font-family: monospace;
  font-size: 0.9em;
}
pre {
  background: #f5f5f5;
  border: 1px solid #ddd;
  overflow-x: auto;
  padding: 0.7em 0.9em;
  text-indent: 0;
  white-space: pre-wrap;
}
ul, ol {
  margin: 0.6em 0 0.6em 1.5em;
  padding-left: 1em;
}
li { margin: 0.25em 0; }
figure.visual {
  break-inside: avoid-page;
  margin: 1.3em auto;
  max-width: 100%;
  page-break-inside: avoid;
  text-align: center;
}
figure.visual img, img {
  display: block;
  height: auto;
  margin: 0 auto;
  max-width: 100%;
}
figure.visual figcaption {
  font-size: 0.9em;
  margin-top: 0.5em;
  text-align: center;
  text-indent: 0;
}
table {
  border-collapse: collapse;
  font-size: 0.9em;
  margin: 1.1em auto;
  max-width: 100%;
  width: 100%;
}
th, td {
  border: 1px solid #bbb;
  padding: 0.35em 0.5em;
  text-align: left;
  vertical-align: top;
}
th {
  background: #f2f2f2;
  font-weight: bold;
}
.math-block {
  font-family: serif;
  font-style: italic;
  margin: 0.9em 0;
  text-align: center;
  text-indent: 0;
}
.math-inline {
  font-family: serif;
  font-style: italic;
}
.title-page { min-height: 85vh; text-align: center; }
.title-page h1 { font-size: 1.8em; margin-top: 25%; }
.title-page p { text-align: center; text-indent: 0; }
.title-page .author { font-size: 1.15em; margin-top: 1.8em; }
.title-page .publishers { margin-top: 30%; }
body.cover-page { margin: 0; overflow: hidden; padding: 0; text-align: center; }
.cover-page .cover-image {
  display: block;
  height: 100vh;
  margin: 0 auto;
  max-height: 100vh;
  max-width: 100%;
  object-fit: contain;
  width: 100%;
}
.pagebreak { display: none; }
.pagebreak-visible {
  color: #777;
  font-size: 0.78em;
  margin: 0 0.25em;
  user-select: none;
}
nav ol { line-height: 1.8; }
"""


@dataclass
class TocHeading:
    level: int
    title: str
    file: str
    anchor_id: str


@dataclass
class PageBreakEntry:
    file: str
    anchor_id: str
    label: str


@dataclass
class Chapter:
    file: str
    title: str
    xhtml_body: str
    plain_text: str
    is_front: bool = False
    headings: list[TocHeading] | None = None
    page_breaks: list[PageBreakEntry] | None = None


class _RenderContext:
    def __init__(
        self,
        *,
        chapter_file: str,
        page_offset: int,
        show_page_numbers: bool,
        used_page_ids: set[str],
    ) -> None:
        self.chapter_file = chapter_file
        self.page_offset = page_offset
        self.show_page_numbers = show_page_numbers
        self.used_page_ids = used_page_ids
        self.heading_counter = 0
        self.headings: list[TocHeading] = []
        self.page_breaks: list[PageBreakEntry] = []

    def next_heading_id(self, level: int, title: str) -> str:
        self.heading_counter += 1
        stem = self.chapter_file.removesuffix(".xhtml")
        anchor_id = f"{stem}-h-{self.heading_counter:04d}"
        self.headings.append(
            TocHeading(
                level=level,
                title=title,
                file=self.chapter_file,
                anchor_id=anchor_id,
            )
        )
        return anchor_id

    def emit_pagebreak(self, *, pdf_page: int | None = None, print_label: str | None = None) -> str:
        if pdf_page is not None:
            printed = pdf_page + self.page_offset
            if printed > 0:
                label = str(printed)
                base_id = f"page-{printed}"
            else:
                label = f"pdf-{pdf_page}"
                base_id = f"pdf-page-{pdf_page}"
        else:
            label = str(print_label or "")
            slug = re.sub(r"[^A-Za-z0-9_-]+", "-", label).strip("-") or "p"
            base_id = f"page-{slug}"

        anchor_id = base_id
        suffix = 2
        while anchor_id in self.used_page_ids:
            anchor_id = f"{base_id}-{suffix}"
            suffix += 1
        self.used_page_ids.add(anchor_id)
        self.page_breaks.append(
            PageBreakEntry(file=self.chapter_file, anchor_id=anchor_id, label=label)
        )
        if self.show_page_numbers:
            return (
                f"<span id='{html.escape(anchor_id, quote=True)}' "
                "class='pagebreak-visible' epub:type='pagebreak' "
                f"role='doc-pagebreak' aria-label='{html.escape(label, quote=True)}'>"
                f"[{html.escape(label)}]</span>"
            )
        return (
            f"<span id='{html.escape(anchor_id, quote=True)}' "
            "class='pagebreak' epub:type='pagebreak' "
            f"role='doc-pagebreak' aria-label='{html.escape(label, quote=True)}'></span>"
        )


class _AssetRegistry:
    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir.resolve()
        self.by_source: dict[Path, tuple[str, str, bytes]] = {}
        self.used_names: set[str] = set()

    def register_image(self, raw_src: str) -> str:
        if _is_remote_or_data(raw_src):
            return raw_src
        rel = unquote(raw_src.strip()).replace("\\", "/")
        resolved = (self.base_dir / rel).resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"Referenced image not found: {raw_src}")
        if resolved in self.by_source:
            return f"images/{self.by_source[resolved][0]}"

        data = resolved.read_bytes()
        with Image.open(resolved) as img:
            img_format = img.format or ""
            img.verify()
        if img_format not in MIME_BY_FORMAT:
            raise ValueError(f"Unsupported image format {img_format!r}: {resolved.name}")
        ext, media_type = MIME_BY_FORMAT[img_format]
        safe_stem = re.sub(r"[^a-zA-Z0-9._-]+", "-", resolved.stem).strip("-.") or "img"
        candidate = f"{safe_stem}.{ext}"
        if candidate in self.used_names:
            digest = hashlib.sha1(data).hexdigest()[:8]
            candidate = f"{safe_stem}-{digest}.{ext}"
        self.used_names.add(candidate)
        self.by_source[resolved] = (candidate, media_type, data)
        return f"images/{candidate}"


class _XhtmlTableSanitizer(HTMLParser):
    def __init__(self, assets: _AssetRegistry) -> None:
        super().__init__(convert_charrefs=True)
        self.assets = assets
        self.out: list[str] = []
        self.stack: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag not in ALLOWED_TABLE_TAGS:
            return
        rendered_attrs: list[str] = []
        for name, value in attrs:
            attr = name.lower()
            if attr not in ALLOWED_TABLE_ATTRS or value is None:
                continue
            if tag == "img" and attr == "src":
                value = self.assets.register_image(value)
            rendered_attrs.append(f"{attr}='{html.escape(value, quote=True)}'")
        if tag == "img" and not any(a.startswith("alt=") for a in rendered_attrs):
            rendered_attrs.append("alt=''")
        attr_str = (" " + " ".join(rendered_attrs)) if rendered_attrs else ""
        if tag in HTML_VOID_TAGS:
            self.out.append(f"<{tag}{attr_str}/>")
        else:
            self.stack.append(tag)
            self.out.append(f"<{tag}{attr_str}>")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag not in ALLOWED_TABLE_TAGS:
            return
        if tag in HTML_VOID_TAGS:
            self.handle_starttag(tag, attrs)
        else:
            self.handle_starttag(tag, attrs)
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in HTML_VOID_TAGS or tag not in ALLOWED_TABLE_TAGS:
            return
        if tag in self.stack:
            while self.stack:
                top = self.stack.pop()
                self.out.append(f"</{top}>")
                if top == tag:
                    break

    def handle_data(self, data: str) -> None:
        self.out.append(html.escape(data))

    def close_remaining(self) -> str:
        while self.stack:
            self.out.append(f"</{self.stack.pop()}>")
        return "".join(self.out)


def _sanitize_html_table(raw_html: str, assets: _AssetRegistry) -> str:
    parser = _XhtmlTableSanitizer(assets)
    parser.feed(raw_html)
    parser.close()
    return parser.close_remaining()


def _is_remote_or_data(target: str) -> bool:
    stripped = target.strip()
    if not stripped or stripped.startswith(("#", "data:")):
        return True
    if len(stripped) >= 2 and stripped[1] == ":" and stripped[0].isalpha():
        return False
    return bool(URL_SCHEME_RE.match(stripped))


def _split_md_target(raw_target: str) -> str:
    text = raw_target.strip()
    if text.startswith("<"):
        end = text.find(">")
        if end > 0:
            return text[1:end]
    match = re.match(r'^(\S+)\s+["\'].*["\']$', text)
    if match:
        return match.group(1)
    return text


def _parse_html_img(raw_tag: str) -> tuple[str, str]:
    src_match = re.search(r"\bsrc\s*=\s*(['\"])([^'\"]+)\1", raw_tag, re.IGNORECASE)
    alt_match = re.search(r"\balt\s*=\s*(['\"])([^'\"]*)\1", raw_tag, re.IGNORECASE)
    src = src_match.group(2).strip() if src_match else ""
    alt = alt_match.group(2).strip() if alt_match else ""
    return alt, src


def _render_inline(text: str, assets: _AssetRegistry) -> str:
    parts: list[str] = []
    pos = 0
    for match in INLINE_TOKEN_RE.finditer(text):
        if match.start() > pos:
            parts.append(html.escape(text[pos : match.start()]))
        token = match.group(0)
        if match.group(1):  # `code`
            parts.append(f"<code>{html.escape(token[1:-1])}</code>")
        elif match.group(2):  # ![alt](src)
            inner = re.match(r"^!\[([^\]]*)\]\(([^)]+)\)$", token)
            assert inner is not None
            alt = inner.group(1).strip()
            src = assets.register_image(_split_md_target(inner.group(2)))
            parts.append(
                f"<img src='{html.escape(src, quote=True)}' alt='{html.escape(alt, quote=True)}'/>"
            )
        elif match.group(3):  # [label](href)
            inner = re.match(r"^\[([^\]]+)\]\(([^)]+)\)$", token)
            assert inner is not None
            label = inner.group(1)
            href = _split_md_target(inner.group(2))
            parts.append(
                f"<a href='{html.escape(href, quote=True)}'>{_render_inline(label, assets)}</a>"
            )
        elif match.group(4):  # <img ...>
            alt, src = _parse_html_img(token)
            if src:
                href = assets.register_image(src)
                parts.append(
                    f"<img src='{html.escape(href, quote=True)}' alt='{html.escape(alt, quote=True)}'/>"
                )
        elif match.group(5):  # **bold**
            parts.append(f"<strong>{_render_inline(token[2:-2], assets)}</strong>")
        elif match.group(6):  # ~~del~~
            parts.append(f"<del>{_render_inline(token[2:-2], assets)}</del>")
        elif match.group(7):  # *italic*
            parts.append(f"<em>{_render_inline(token[1:-1], assets)}</em>")
        elif match.group(8):  # $math$
            parts.append(f"<span class='math-inline'>{html.escape(token[1:-1])}</span>")
        pos = match.end()
    if pos < len(text):
        parts.append(html.escape(text[pos:]))
    return "".join(parts)


def _split_pipe_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _render_blocks(
    lines: list[str],
    assets: _AssetRegistry,
    ctx: _RenderContext | None = None,
) -> tuple[str, str]:
    html_parts: list[str] = []
    plain_parts: list[str] = []
    index = 0
    total = len(lines)

    while index < total:
        line = lines[index]
        stripped = line.strip()
        if not stripped:
            index += 1
            continue

        # Fenced code block
        fence_match = FENCE_RE.match(line)
        if fence_match:
            fence_char = fence_match.group(2)[0]
            fence_len = len(fence_match.group(2))
            index += 1
            code_lines: list[str] = []
            while index < total:
                end_match = FENCE_RE.match(lines[index])
                if (
                    end_match
                    and end_match.group(2)[0] == fence_char
                    and len(end_match.group(2)) >= fence_len
                    and not end_match.group(3).strip()
                ):
                    index += 1
                    break
                code_lines.append(lines[index])
                index += 1
            code_text = "\n".join(code_lines)
            html_parts.append(f"<pre><code>{html.escape(code_text)}</code></pre>")
            plain_parts.append(code_text)
            continue

        # Display math $$ ... $$
        if stripped.startswith("$$"):
            if len(stripped) > 4 and stripped.endswith("$$"):
                math_text = stripped[2:-2].strip()
                index += 1
            else:
                index += 1
                math_lines: list[str] = []
                while index < total and not lines[index].strip().endswith("$$"):
                    math_lines.append(lines[index])
                    index += 1
                if index < total:
                    tail = lines[index].strip()[:-2].strip()
                    if tail:
                        math_lines.append(tail)
                    index += 1
                math_text = "\n".join(math_lines).strip()
            html_parts.append(f"<p class='math-block'>{html.escape(math_text)}</p>")
            plain_parts.append(math_text)
            continue

        # Raw HTML <table> ... </table>
        if re.match(r"^\s*<table\b", line, re.IGNORECASE):
            table_lines = [line]
            if not re.search(r"</table>", line, re.IGNORECASE):
                index += 1
                while index < total:
                    table_lines.append(lines[index])
                    if re.search(r"</table>", lines[index], re.IGNORECASE):
                        index += 1
                        break
                    index += 1
            else:
                index += 1
            raw_table = "\n".join(table_lines)
            clean_table = _sanitize_html_table(raw_table, assets)
            html_parts.append(clean_table)
            plain_text = re.sub(r"<[^>]+>", " ", clean_table)
            plain_parts.append(" ".join(plain_text.split()))
            continue

        # Page markers (<!-- pdf-page: N --> or <!-- print-page: P -->)
        pdf_marker = PDF_PAGE_MARKER_RE.match(line)
        if pdf_marker:
            if ctx is not None:
                html_parts.append(ctx.emit_pagebreak(pdf_page=int(pdf_marker.group(1))))
            index += 1
            continue

        print_marker = PRINT_PAGE_MARKER_RE.match(line)
        if print_marker:
            if ctx is not None:
                html_parts.append(ctx.emit_pagebreak(print_label=print_marker.group(1)))
            index += 1
            continue

        # Heading
        heading_match = HEADING_RE.match(line)
        if heading_match:
            level = len(heading_match.group(1))
            title = heading_match.group(2).strip()
            if ctx is not None:
                heading_id = ctx.next_heading_id(level, title)
                html_parts.append(
                    f"<h{level} id='{html.escape(heading_id, quote=True)}'>"
                    f"{_render_inline(title, assets)}</h{level}>"
                )
            else:
                html_parts.append(f"<h{level}>{_render_inline(title, assets)}</h{level}>")
            plain_parts.append(title)
            index += 1
            continue

        # Horizontal rule
        if HR_RE.match(line):
            html_parts.append("<hr/>")
            index += 1
            continue

        # Standalone Markdown or HTML image
        md_img = MD_IMG_STANDALONE_RE.match(line)
        if md_img:
            alt = md_img.group(1).strip()
            src = assets.register_image(_split_md_target(md_img.group(2)))
            cap = f"<figcaption>{html.escape(alt)}</figcaption>" if alt else ""
            html_parts.append(
                f"<figure class='visual'><img src='{html.escape(src, quote=True)}' "
                f"alt='{html.escape(alt, quote=True)}'/>{cap}</figure>"
            )
            if alt:
                plain_parts.append(alt)
            index += 1
            continue

        html_img = HTML_IMG_STANDALONE_RE.match(line)
        if html_img:
            alt, src = _parse_html_img(html_img.group(1))
            if src:
                href = assets.register_image(src)
                cap = f"<figcaption>{html.escape(alt)}</figcaption>" if alt else ""
                html_parts.append(
                    f"<figure class='visual'><img src='{html.escape(href, quote=True)}' "
                    f"alt='{html.escape(alt, quote=True)}'/>{cap}</figure>"
                )
                if alt:
                    plain_parts.append(alt)
            index += 1
            continue

        # Markdown pipe table
        if (
            "|" in line
            and index + 1 < total
            and MD_TABLE_SEP_RE.match(lines[index + 1])
        ):
            headers = _split_pipe_row(line)
            index += 2
            body_rows: list[list[str]] = []
            while index < total and "|" in lines[index] and lines[index].strip():
                body_rows.append(_split_pipe_row(lines[index]))
                index += 1
            th_html = "".join(f"<th>{_render_inline(cell, assets)}</th>" for cell in headers)
            tr_html = "".join(
                "<tr>"
                + "".join(f"<td>{_render_inline(cell, assets)}</td>" for cell in row)
                + "</tr>"
                for row in body_rows
            )
            html_parts.append(
                f"<table><thead><tr>{th_html}</tr></thead><tbody>{tr_html}</tbody></table>"
            )
            plain_parts.append(" | ".join(headers))
            for row in body_rows:
                plain_parts.append(" | ".join(row))
            continue

        # Blockquote
        if stripped.startswith(">"):
            quote_lines: list[str] = []
            while index < total and lines[index].strip().startswith(">"):
                quote_lines.append(re.sub(r"^\s*>\s?", "", lines[index]))
                index += 1
            inner_html, inner_plain = _render_blocks(quote_lines, assets)
            html_parts.append(f"<blockquote>{inner_html}</blockquote>")
            if inner_plain:
                plain_parts.append(inner_plain)
            continue

        # Unordered list
        if UL_RE.match(line):
            items: list[str] = []
            while index < total and (m := UL_RE.match(lines[index])):
                items.append(m.group(1).strip())
                index += 1
            li_html = "".join(f"<li>{_render_inline(item, assets)}</li>" for item in items)
            html_parts.append(f"<ul>{li_html}</ul>")
            plain_parts.extend(items)
            continue

        # Ordered list
        if OL_RE.match(line):
            items = []
            while index < total and (m := OL_RE.match(lines[index])):
                items.append(m.group(1).strip())
                index += 1
            li_html = "".join(f"<li>{_render_inline(item, assets)}</li>" for item in items)
            html_parts.append(f"<ol>{li_html}</ol>")
            plain_parts.extend(items)
            continue

        # Paragraph
        para_lines: list[str] = [stripped]
        index += 1
        while index < total:
            nxt = lines[index]
            nxt_stripped = nxt.strip()
            if (
                not nxt_stripped
                or FENCE_RE.match(nxt)
                or HEADING_RE.match(nxt)
                or HR_RE.match(nxt)
                or UL_RE.match(nxt)
                or OL_RE.match(nxt)
                or nxt_stripped.startswith((">", "$$"))
                or bool(PDF_PAGE_MARKER_RE.match(nxt))
                or bool(PRINT_PAGE_MARKER_RE.match(nxt))
                or re.match(r"^\s*<table\b", nxt, re.IGNORECASE)
                or MD_IMG_STANDALONE_RE.match(nxt)
                or HTML_IMG_STANDALONE_RE.match(nxt)
                or (
                    "|" in nxt
                    and index + 1 < total
                    and MD_TABLE_SEP_RE.match(lines[index + 1])
                )
            ):
                break
            para_lines.append(nxt_stripped)
            index += 1
        joined = " ".join(para_lines)
        joined = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", joined)
        html_parts.append(f"<p>{_render_inline(joined, assets)}</p>")
        plain_parts.append(joined)

    return "".join(html_parts), "\n\n".join(plain_parts)


def _split_chapters(
    md_text: str,
    split_level: int,
    default_title: str,
    assets: _AssetRegistry,
    *,
    page_offset: int = 0,
    show_page_numbers: bool = False,
) -> list[Chapter]:
    lines = md_text.splitlines()
    split_indices: list[tuple[int, str]] = []
    in_fence = False
    for idx, line in enumerate(lines):
        if FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = HEADING_RE.match(line)
        if m and len(m.group(1)) == split_level:
            split_indices.append((idx, m.group(2).strip()))

    used_page_ids: set[str] = set()
    chapters: list[Chapter] = []
    if not split_indices:
        ctx = _RenderContext(
            chapter_file="chapter-001.xhtml",
            page_offset=page_offset,
            show_page_numbers=show_page_numbers,
            used_page_ids=used_page_ids,
        )
        body_html, plain = _render_blocks(lines, assets, ctx)
        chapters.append(
            Chapter(
                file="chapter-001.xhtml",
                title=default_title,
                xhtml_body=f"<article>{body_html}</article>",
                plain_text=plain,
                headings=ctx.headings,
                page_breaks=ctx.page_breaks,
            )
        )
        return chapters

    first_idx = split_indices[0][0]
    front_lines = lines[:first_idx]
    if any(line.strip() for line in front_lines):
        front_ctx = _RenderContext(
            chapter_file="front.xhtml",
            page_offset=page_offset,
            show_page_numbers=show_page_numbers,
            used_page_ids=used_page_ids,
        )
        front_html, front_plain = _render_blocks(front_lines, assets, front_ctx)
        if front_html:
            chapters.append(
                Chapter(
                    file="front.xhtml",
                    title="前置内容",
                    xhtml_body=f"<article>{front_html}</article>",
                    plain_text=front_plain,
                    is_front=True,
                    headings=front_ctx.headings,
                    page_breaks=front_ctx.page_breaks,
                )
            )

    for num, (start_idx, chap_title) in enumerate(split_indices, start=1):
        end_idx = split_indices[num][0] if num < len(split_indices) else len(lines)
        section_lines = lines[start_idx:end_idx]
        chap_file = f"chapter-{num:03d}.xhtml"
        chap_ctx = _RenderContext(
            chapter_file=chap_file,
            page_offset=page_offset,
            show_page_numbers=show_page_numbers,
            used_page_ids=used_page_ids,
        )
        body_html, plain = _render_blocks(section_lines, assets, chap_ctx)
        chapters.append(
            Chapter(
                file=chap_file,
                title=chap_title,
                xhtml_body=f"<article>{body_html}</article>",
                plain_text=plain,
                headings=chap_ctx.headings,
                page_breaks=chap_ctx.page_breaks,
            )
        )
    return chapters


def _xhtml_wrap(title: str, language: str, body: str, epub_type: str) -> str:
    return (
        "<?xml version='1.0' encoding='utf-8'?>\n"
        f"<html xmlns='http://www.w3.org/1999/xhtml' xmlns:epub='http://www.idpf.org/2007/ops' "
        f"lang='{html.escape(language, quote=True)}' xml:lang='{html.escape(language, quote=True)}'>\n"
        f"<head><title>{html.escape(title)}</title>"
        "<link rel='stylesheet' href='style.css' type='text/css'/></head>\n"
        f"<body epub:type='{html.escape(epub_type, quote=True)}'>{body}</body>\n</html>"
    )


def _build_nested_nav_ol(
    chapters: list[Chapter], toc_max_depth: int
) -> str:
    entries: list[TocHeading] = []
    for chap in chapters:
        chap_headings = [
            h for h in (chap.headings or []) if h.level <= toc_max_depth
        ]
        if chap_headings:
            entries.extend(chap_headings)
        else:
            entries.append(
                TocHeading(level=1, title=chap.title, file=chap.file, anchor_id="")
            )

    if not entries:
        return "<ol></ol>"

    root_children: list[dict[str, Any]] = []
    stack: list[tuple[int, list[dict[str, Any]]]] = [(0, root_children)]
    for item in entries:
        node = {"heading": item, "children": []}
        while len(stack) > 1 and stack[-1][0] >= item.level:
            stack.pop()
        stack[-1][1].append(node)
        stack.append((item.level, node["children"]))

    def render_nodes(nodes: list[dict[str, Any]]) -> str:
        if not nodes:
            return ""
        items_html: list[str] = []
        for node in nodes:
            h: TocHeading = node["heading"]
            href = f"{h.file}#{h.anchor_id}" if h.anchor_id else h.file
            children_html = render_nodes(node["children"])
            items_html.append(
                f"<li><a href='{html.escape(href, quote=True)}'>{html.escape(h.title)}</a>{children_html}</li>"
            )
        return f"<ol>{''.join(items_html)}</ol>"

    return render_nodes(root_children)


def _build_nested_ncx_points(
    title: str, chapters: list[Chapter], toc_max_depth: int
) -> str:
    entries: list[TocHeading] = []
    for chap in chapters:
        chap_headings = [
            h for h in (chap.headings or []) if h.level <= toc_max_depth
        ]
        if chap_headings:
            entries.extend(chap_headings)
        else:
            entries.append(
                TocHeading(level=1, title=chap.title, file=chap.file, anchor_id="")
            )

    root_children: list[dict[str, Any]] = [
        {
            "heading": TocHeading(level=1, title=title, file="title.xhtml", anchor_id=""),
            "children": [],
        }
    ]
    stack: list[tuple[int, list[dict[str, Any]]]] = [(0, root_children)]
    for item in entries:
        node = {"heading": item, "children": []}
        while len(stack) > 1 and stack[-1][0] >= item.level:
            stack.pop()
        stack[-1][1].append(node)
        stack.append((item.level, node["children"]))

    play_counter = 0

    def render_points(nodes: list[dict[str, Any]]) -> str:
        nonlocal play_counter
        parts: list[str] = []
        for node in nodes:
            play_counter += 1
            h: TocHeading = node["heading"]
            href = f"{h.file}#{h.anchor_id}" if h.anchor_id else h.file
            children_xml = render_points(node["children"])
            parts.append(
                f"<navPoint id='nav-{play_counter:04d}' playOrder='{play_counter}'>"
                f"<navLabel><text>{html.escape(h.title)}</text></navLabel>"
                f"<content src='{html.escape(href, quote=True)}'/>"
                f"{children_xml}</navPoint>"
            )
        return "".join(parts)

    return render_points(root_children)


def _write_epub_archive(
    output_path: Path,
    *,
    meta: dict[str, Any],
    chapters: list[Chapter],
    assets: _AssetRegistry,
    cover_path: Path | None,
    toc_max_depth: int = 3,
) -> None:
    title = str(meta["title"])
    author = str(meta.get("author", "") or "")
    language = str(meta.get("language", "zh-CN") or "zh-CN")
    publisher = str(meta.get("publisher", "") or "")
    date = str(meta.get("date", "") or "")
    identifier = str(meta["identifier"])
    modified_utc = str(meta.get("modified_utc") or "2026-01-01T00:00:00Z")

    members: dict[str, bytes] = {}
    manifest_items: list[str] = [
        "<item id='nav' href='nav.xhtml' media-type='application/xhtml+xml' properties='nav'/>",
        "<item id='ncx' href='toc.ncx' media-type='application/x-dtbncx+xml'/>",
        "<item id='style' href='style.css' media-type='text/css'/>",
    ]
    spine_items: list[str] = []

    if cover_path is not None:
        cover_bytes = cover_path.read_bytes()
        with Image.open(cover_path) as img:
            fmt = img.format or ""
            img.verify()
        if fmt not in {"PNG", "JPEG"}:
            raise ValueError("Cover image must be PNG or JPEG")
        ext, media_type = MIME_BY_FORMAT[fmt]
        cover_href = f"images/cover.{ext}"
        members[f"EPUB/{cover_href}"] = cover_bytes
        manifest_items.append(
            f"<item id='cover-image' href='{cover_href}' media-type='{media_type}' properties='cover-image'/>"
        )
        manifest_items.append(
            "<item id='cover' href='cover.xhtml' media-type='application/xhtml+xml'/>"
        )
        spine_items.append("<itemref idref='cover'/>")
        cover_body = (
            f"<img class='cover-image' src='{cover_href}' "
            f"alt='{html.escape(title + '封面', quote=True)}'/>"
        )
        members["EPUB/cover.xhtml"] = _xhtml_wrap(
            f"{title}封面", language, cover_body, "cover"
        ).encode("utf-8")

    # Title page
    pub_markup = f"<p class='publishers'>{html.escape(publisher)}</p>" if publisher else ""
    author_markup = f"<p class='author'>{html.escape(author)}</p>" if author else ""
    title_body = (
        "<section class='title-page' epub:type='titlepage'>"
        f"<h1>{html.escape(title)}</h1>{author_markup}{pub_markup}</section>"
    )
    members["EPUB/title.xhtml"] = _xhtml_wrap(
        title, language, title_body, "frontmatter titlepage"
    ).encode("utf-8")
    manifest_items.append(
        "<item id='titlepage' href='title.xhtml' media-type='application/xhtml+xml'/>"
    )
    spine_items.append("<itemref idref='titlepage'/>")

    # Chapters
    for idx, chap in enumerate(chapters, start=1):
        item_id = f"chap-{idx:03d}"
        epub_type = "frontmatter" if chap.is_front else "bodymatter"
        members[f"EPUB/{chap.file}"] = _xhtml_wrap(
            chap.title, language, chap.xhtml_body, epub_type
        ).encode("utf-8")
        manifest_items.append(
            f"<item id='{item_id}' href='{chap.file}' media-type='application/xhtml+xml'/>"
        )
        spine_items.append(f"<itemref idref='{item_id}'/>")

    for idx, (_src, (filename, media_type, data)) in enumerate(
        sorted(assets.by_source.items(), key=lambda kv: kv[1][0]), start=1
    ):
        members[f"EPUB/images/{filename}"] = data
        manifest_items.append(
            f"<item id='img-{idx:03d}' href='images/{html.escape(filename, quote=True)}' "
            f"media-type='{media_type}'/>"
        )

    toc_ol = _build_nested_nav_ol(chapters, toc_max_depth)
    page_breaks = [
        pb for chap in chapters for pb in (chap.page_breaks or [])
    ]
    page_list_nav = ""
    if page_breaks:
        page_items_html = "".join(
            f"<li><a href='{html.escape(pb.file, quote=True)}#{html.escape(pb.anchor_id, quote=True)}'>"
            f"{html.escape(pb.label)}</a></li>"
            for pb in page_breaks
        )
        page_list_nav = (
            "<nav epub:type='page-list' id='page-list' hidden='hidden'>"
            f"<h1>页码</h1><ol>{page_items_html}</ol></nav>"
        )
    nav_body = (
        f"<nav epub:type='toc' id='toc' class='toc'><h1>目录</h1>{toc_ol}</nav>"
        f"{page_list_nav}"
    )
    members["EPUB/nav.xhtml"] = _xhtml_wrap("目录", language, nav_body, "frontmatter toc").encode(
        "utf-8"
    )
    ncx_map = _build_nested_ncx_points(title, chapters, toc_max_depth)
    members["EPUB/toc.ncx"] = (
        "<?xml version='1.0' encoding='utf-8'?>\n"
        "<ncx xmlns='http://www.daisy.org/z3986/2005/ncx/' version='2005-1'>"
        f"<head><meta name='dtb:uid' content='{html.escape(identifier, quote=True)}'/></head>"
        f"<docTitle><text>{html.escape(title)}</text></docTitle>"
        f"<docAuthor><text>{html.escape(author)}</text></docAuthor>"
        f"<navMap>{ncx_map}</navMap></ncx>"
    ).encode("utf-8")
    members["EPUB/style.css"] = EPUB_CSS.encode("utf-8")

    meta_tags = [
        f"<dc:identifier id='bookid'>{html.escape(identifier)}</dc:identifier>",
        f"<dc:title>{html.escape(title)}</dc:title>",
        f"<dc:language>{html.escape(language)}</dc:language>",
        f"<meta property='dcterms:modified'>{html.escape(modified_utc)}</meta>",
    ]
    if author:
        meta_tags.append(f"<dc:creator>{html.escape(author)}</dc:creator>")
    if publisher:
        meta_tags.append(f"<dc:publisher>{html.escape(publisher)}</dc:publisher>")
    if date:
        meta_tags.append(f"<dc:date>{html.escape(date)}</dc:date>")

    members["EPUB/package.opf"] = (
        "<?xml version='1.0' encoding='utf-8'?>\n"
        "<package xmlns='http://www.idpf.org/2007/opf' version='3.0' unique-identifier='bookid' "
        f"xml:lang='{html.escape(language, quote=True)}'>"
        "<metadata xmlns:dc='http://purl.org/dc/elements/1.1/' "
        f"xmlns:dcterms='http://purl.org/dc/terms/'>{''.join(meta_tags)}</metadata>"
        f"<manifest>{''.join(manifest_items)}</manifest>"
        f"<spine toc='ncx'>{''.join(spine_items)}</spine></package>"
    ).encode("utf-8")

    members["META-INF/container.xml"] = (
        "<?xml version='1.0' encoding='UTF-8'?>\n"
        "<container version='1.0' xmlns='urn:oasis:names:tc:opendocument:xmlns:container'>"
        "<rootfiles><rootfile full-path='EPUB/package.opf' "
        "media-type='application/oebps-package+xml'/></rootfiles></container>"
    ).encode("utf-8")

    def zip_info(name: str) -> zipfile.ZipInfo:
        info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_STORED
        info.create_system = 0
        info.create_version = 20
        info.extract_version = 20
        info.flag_bits = 0
        return info

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(
        output_path, "w", compression=zipfile.ZIP_STORED, allowZip64=True
    ) as archive:
        archive.writestr(zip_info("mimetype"), b"application/epub+zip")
        for name in sorted(members):
            archive.writestr(zip_info(name), members[name])


def validate_epub_file(epub_path: Path) -> None:
    with zipfile.ZipFile(epub_path) as archive:
        entries = archive.infolist()
        if not entries or entries[0].filename != "mimetype":
            raise ValueError("mimetype must be the first ZIP entry")
        if entries[0].compress_type != zipfile.ZIP_STORED:
            raise ValueError("mimetype must be stored uncompressed")
        if archive.read("mimetype") != b"application/epub+zip":
            raise ValueError("invalid mimetype payload")
        if archive.testzip() is not None:
            raise ValueError("EPUB ZIP archive is corrupted")

        names = set(archive.namelist())
        parsed: dict[str, ET.Element] = {}
        ids_by_file: dict[str, set[str]] = {}
        for name in sorted(names):
            if not name.endswith((".xml", ".opf", ".ncx", ".xhtml")):
                continue
            root = ET.fromstring(archive.read(name))
            parsed[name] = root
            if name.endswith(".xhtml"):
                ids_by_file[name] = {
                    el.attrib["id"] for el in root.iter() if "id" in el.attrib
                }

        for name, root in parsed.items():
            if name.endswith(".xhtml"):
                for elem in root.iter():
                    for attr in ("src", "href"):
                        ref = elem.attrib.get(attr)
                        if ref and not _is_remote_or_data(ref):
                            rel, _, frag = ref.partition("#")
                            target = (
                                name
                                if not rel
                                else posixpath.normpath(
                                    posixpath.join(posixpath.dirname(name), rel)
                                )
                            )
                            if target not in names:
                                raise ValueError(f"missing reference in {name}: {ref}")
                            if frag and frag not in ids_by_file.get(target, set()):
                                raise ValueError(f"missing fragment in {name}: {ref}")
            elif name.endswith(".ncx"):
                for content in root.findall(".//{http://www.daisy.org/z3986/2005/ncx/}content"):
                    ref = content.attrib.get("src", "")
                    if ref and not _is_remote_or_data(ref):
                        rel, _, frag = ref.partition("#")
                        target = posixpath.normpath(
                            posixpath.join(posixpath.dirname(name), rel)
                        )
                        if target not in names:
                            raise ValueError(f"missing NCX target: {ref}")
                        if frag and frag not in ids_by_file.get(target, set()):
                            raise ValueError(f"missing NCX fragment: {ref}")

        opf_root = ET.fromstring(archive.read("EPUB/package.opf"))
        for item in opf_root.findall("{http://www.idpf.org/2007/opf}manifest/{http://www.idpf.org/2007/opf}item"):
            href = item.attrib.get("href", "")
            target = posixpath.normpath(posixpath.join("EPUB", href))
            if target not in names:
                raise ValueError(f"missing manifest resource: {href}")

    try:
        from ebooklib import epub

        epub.read_epub(str(epub_path))
    except ImportError:
        pass


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Convert audited Markdown + images/ into a validated EPUB 3."
    )
    parser.add_argument("markdown", type=Path, help="Input Markdown file.")
    parser.add_argument("--meta", type=Path, help="Optional epub-meta.json path.")
    parser.add_argument("--output", type=Path, help="Output EPUB file path.")
    parser.add_argument("--output-txt", type=Path, help="Output companion TXT path.")
    parser.add_argument("--title", help="Override book title.")
    parser.add_argument("--author", help="Override book author.")
    parser.add_argument("--language", help="Override BCP-47 language (default: zh-CN).")
    parser.add_argument("--cover", type=Path, help="Optional cover PNG/JPEG path.")
    parser.add_argument("--split-level", type=int, help="Heading level to split chapters (1-6).")
    parser.add_argument("--toc-max-depth", type=int, help="Max heading depth in TOC (default: 3).")
    parser.add_argument("--page-offset", type=int, help="Printed page minus PDF page offset.")
    parser.add_argument(
        "--show-page-numbers",
        action="store_true",
        help="Render visible [page] markers inline in addition to epub:type='pagebreak'.",
    )
    parser.add_argument(
        "--no-validate",
        action="store_true",
        help="Skip built-in EPUB structure and ebooklib validation.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    md_path = args.markdown.resolve()
    if not md_path.is_file():
        raise SystemExit(f"Markdown file not found: {md_path}")

    md_text = md_path.read_text(encoding="utf-8")
    meta_path = (args.meta or md_path.parent / "epub-meta.json").resolve()
    meta: dict[str, Any] = {}
    if meta_path.is_file():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))

    if args.title:
        meta["title"] = args.title
    if not meta.get("title"):
        first_h1 = next(
            (m.group(2).strip() for line in md_text.splitlines() if (m := HEADING_RE.match(line)) and len(m.group(1)) == 1),
            None,
        )
        meta["title"] = first_h1 or md_path.stem
    if args.author is not None:
        meta["author"] = args.author
    if args.language is not None:
        meta["language"] = args.language
    if not meta.get("language"):
        meta["language"] = "zh-CN"
    if not meta.get("identifier"):
        digest = hashlib.sha256(md_text.encode("utf-8")).hexdigest()
        meta["identifier"] = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_OID, digest)}"
    if not meta.get("modified_utc"):
        meta["modified_utc"] = "2026-01-01T00:00:00Z"

    split_level = args.split_level if args.split_level is not None else meta.get("split_level")
    if split_level is None:
        h1_count = sum(1 for line in md_text.splitlines() if (m := HEADING_RE.match(line)) and len(m.group(1)) == 1)
        h2_count = sum(1 for line in md_text.splitlines() if (m := HEADING_RE.match(line)) and len(m.group(1)) == 2)
        split_level = 2 if (h1_count <= 1 and h2_count >= 2) else 1
    if not (1 <= int(split_level) <= 6):
        raise SystemExit(f"split_level must be between 1 and 6, got {split_level}")

    cover_path: Path | None = None
    raw_cover = str(args.cover) if args.cover else str(meta.get("cover", "") or "")
    if raw_cover.strip():
        candidate = Path(raw_cover)
        cover_path = (candidate if candidate.is_absolute() else md_path.parent / candidate).resolve()
        if not cover_path.is_file():
            raise SystemExit(f"Cover image not found: {cover_path}")

    page_offset = (
        args.page_offset
        if args.page_offset is not None
        else int(meta.get("page_offset", 0) or 0)
    )
    show_page_numbers = bool(
        args.show_page_numbers or meta.get("show_page_numbers", False)
    )
    toc_max_depth = (
        args.toc_max_depth
        if args.toc_max_depth is not None
        else int(meta["toc_max_depth"] if meta.get("toc_max_depth") is not None else 3)
    )
    if not (1 <= int(toc_max_depth) <= 6):
        raise SystemExit(f"toc_max_depth must be between 1 and 6, got {toc_max_depth}")

    assets = _AssetRegistry(md_path.parent)
    chapters = _split_chapters(
        md_text,
        int(split_level),
        str(meta["title"]),
        assets,
        page_offset=page_offset,
        show_page_numbers=show_page_numbers,
    )

    output_epub = (args.output or md_path.parent / f"{meta['title']}.epub").resolve()
    output_txt = (args.output_txt or output_epub.with_suffix(".txt")).resolve()

    _write_epub_archive(
        output_epub,
        meta=meta,
        chapters=chapters,
        assets=assets,
        cover_path=cover_path,
        toc_max_depth=toc_max_depth,
    )
    txt_body = "\n\n\n".join(
        f"{chap.title}\n\n{chap.plain_text}" for chap in chapters if chap.plain_text
    )
    output_txt.write_text(txt_body + "\n", encoding="utf-8", newline="\n")

    if not args.no_validate:
        validate_epub_file(output_epub)

    print(f"wrote {output_epub}")
    print(f"wrote {output_txt}")
    print(f"chapters {len(chapters)}; images {len(assets.by_source)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
