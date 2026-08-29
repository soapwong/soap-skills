#!/usr/bin/env python3
from __future__ import annotations

import argparse
import html
import json
import posixpath
import re
import sys
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps


SENTENCE_END = re.compile(r"[。！？；：]([”’）】》〕])?$")


@dataclass(frozen=True)
class Visual:
    id: str
    kind: str
    page: int
    caption: str
    region_top: float
    region_bottom: float
    crop: tuple[float, float, float, float]

    @property
    def file(self) -> str:
        return f"visual-{self.id}.png"


@dataclass
class Segment:
    text: str
    source_page: int | None = None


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


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build a reflowable EPUB from prepared positioned text and reviewed visuals."
    )
    parser.add_argument("config", type=Path)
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


def is_heading(text: str) -> bool:
    value = compact(text)
    if not value:
        return False
    if len(value) <= 18 and not re.search(r"[，。？！；：]", value):
        return True
    if re.fullmatch(r"\d+(?:\.\s*\d+)+\s*.+", text) and len(value) <= 50:
        return True
    if re.fullmatch(r"[（(][一二三四五六七八九十]+[）)].+", value) and len(value) <= 50:
        return True
    if re.match(r"^[一二三四五六七八九十]+、", value) and len(value) <= 55:
        return True
    return False


def paragraphize(lines: list[dict[str, Any]], replacements: dict[str, str]) -> list[str]:
    paragraphs: list[str] = []
    current: list[str] = []
    for line in sorted(lines, key=lambda item: (item["y0"], item["x0"])):
        text = normalize_text(line["text"], replacements)
        if not text:
            continue
        if is_heading(text):
            if current:
                paragraphs.append(normalize_text("".join(current), replacements))
                current = []
            paragraphs.append(text)
            continue
        current.append(text)
        if SENTENCE_END.search(text):
            paragraphs.append(normalize_text("".join(current), replacements))
            current = []
    if current:
        paragraphs.append(normalize_text("".join(current), replacements))
    return [paragraph for paragraph in paragraphs if paragraph]


def clean_lines(
    payload: dict[str, Any],
    config: dict[str, Any],
    known_titles: set[str],
) -> list[dict[str, Any]]:
    height = float(payload["pdf_height"])
    header_patterns = [re.compile(pattern) for pattern in config.get("header_patterns", [])]
    footer_patterns = [re.compile(pattern) for pattern in config.get("footer_patterns", [])]
    cleaned: list[dict[str, Any]] = []
    for line in payload.get("lines", []):
        text = line["text"].strip()
        value = compact(text)
        if not value:
            continue
        near_top = float(line["y0"]) < height * 0.14
        near_bottom = float(line["y1"]) > height * 0.91
        if re.fullmatch(r"\d{1,4}", value) and (near_top or near_bottom):
            continue
        core = re.sub(r"^\d{1,4}|\d{1,4}$", "", value)
        if near_top and core in known_titles:
            continue
        if near_top and any(pattern.search(text) for pattern in header_patterns):
            continue
        if near_bottom and any(pattern.search(text) for pattern in footer_patterns):
            continue
        cleaned.append(line)
    return cleaned


def parse_visuals(config: dict[str, Any], pages: dict[int, dict[str, Any]]) -> list[Visual]:
    visuals: list[Visual] = []
    seen: set[str] = set()
    for item in config.get("visuals", []):
        if not item.get("enabled", False):
            continue
        visual_id = item["id"]
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", visual_id):
            raise ValueError(f"Invalid visual id: {visual_id}")
        if visual_id in seen:
            raise ValueError(f"Duplicate visual id: {visual_id}")
        seen.add(visual_id)
        if item.get("kind") not in {"figure", "table"}:
            raise ValueError(f"Invalid visual kind for {visual_id}")
        region = item.get("region", [])
        crop = item.get("crop", [])
        if len(region) != 2 or any(value is None for value in region):
            raise ValueError(f"Review and set text region for {visual_id}")
        if len(crop) != 4 or any(value is None for value in crop):
            raise ValueError(f"Review and set crop box for {visual_id}")
        page = int(item["page"])
        if page not in pages:
            raise ValueError(f"Visual page does not exist: {visual_id} page {page}")
        page_width = float(pages[page]["pdf_width"])
        page_height = float(pages[page]["pdf_height"])
        left, top, right, bottom = (float(value) for value in crop)
        if not (0 <= left < right <= page_width and 0 <= top < bottom <= page_height):
            raise ValueError(f"Crop is outside the page for {visual_id}")
        if ((right - left) * (bottom - top)) / (page_width * page_height) > 0.75:
            raise ValueError(f"Crop is page-sized for {visual_id}; whole-page images are forbidden")
        visuals.append(
            Visual(
                visual_id,
                item["kind"],
                page,
                item["caption"].strip(),
                float(region[0]),
                float(region[1]),
                (left, top, right, bottom),
            )
        )
    return sorted(visuals, key=lambda visual: (visual.page, visual.region_top))


def page_items(
    page_number: int,
    payload: dict[str, Any],
    visuals: list[Visual],
    config: dict[str, Any],
    known_titles: set[str],
) -> list[str | Visual]:
    lines = clean_lines(payload, config, known_titles)
    replacements = config.get("replacements", {})
    result: list[str | Visual] = []
    cursor = 0.0
    for visual in [item for item in visuals if item.page == page_number]:
        band = [
            line
            for line in lines
            if cursor <= (float(line["y0"]) + float(line["y1"])) / 2 < visual.region_top
        ]
        result.extend(paragraphize(band, replacements))
        result.append(visual)
        cursor = visual.region_bottom
    final_band = [
        line
        for line in lines
        if cursor <= (float(line["y0"]) + float(line["y1"])) / 2
    ]
    result.extend(paragraphize(final_band, replacements))
    return result


def strip_opening(items: list[str | Visual], title: str, date: str) -> list[str | Visual]:
    positions = [(index, item) for index, item in enumerate(items[:10]) if isinstance(item, str)]
    if date:
        year_match = re.search(r"(?:19|20)\d{2}", date)
        for index, text in positions:
            if (date and compact(date) in compact(text)) or (
                year_match and year_match.group(0) in text
            ):
                remainder = ""
                close = max(text.find("）"), text.find(")"))
                if close >= 0:
                    remainder = text[close + 1 :].strip()
                result = items[index + 1 :]
                if remainder:
                    result.insert(0, remainder)
                return result
    title_value = compact(title)
    opening = ""
    for index, text in positions[:4]:
        opening += compact(text)
        if title_value and title_value in opening:
            return items[index + 1 :]
    return items


def block_kind(text: str) -> str:
    return "heading" if is_heading(text) else "paragraph"


def can_merge(previous: Block, text: str) -> bool:
    return previous.kind == "paragraph" and block_kind(text) == "paragraph" and not SENTENCE_END.search(previous.text)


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
    page_content: dict[int, list[str | Visual]],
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
            text, extracted_notes = split_note(item.strip(), note_patterns)
            notes.extend(extracted_notes)
            if not text:
                continue
            segment = Segment(text, page_number if first else None)
            if first and blocks and can_merge(blocks[-1], text):
                blocks[-1].segments.append(segment)
            else:
                blocks.append(Block(block_kind(text), [segment]))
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
    return Document(file, title, "".join(body), "\n\n".join(plain), epub_type, is_article)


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
<html xmlns='http://www.w3.org/1999/xhtml' xmlns:epub='http://www.idpf.org/2007/ops' lang='{html.escape(language)}' xml:lang='{html.escape(language)}'>
<head><title>{html.escape(document.title)}</title><link rel='stylesheet' href='style.css' type='text/css'/></head>
<body epub:type='{html.escape(document.epub_type)}'>{document.body}</body>
</html>"""


def crop_visuals(
    visuals: list[Visual], pages: dict[int, dict[str, Any]], work_dir: Path
) -> dict[str, bytes]:
    output_dir = work_dir / "visuals"
    output_dir.mkdir(parents=True, exist_ok=True)
    assets: dict[str, bytes] = {}
    for visual in visuals:
        page = pages[visual.page]
        with Image.open(page["image"]) as source:
            source = source.convert("RGB")
            scale_x = source.width / float(page["pdf_width"])
            scale_y = source.height / float(page["pdf_height"])
            left, top, right, bottom = visual.crop
            cropped = source.crop(
                (
                    round(left * scale_x),
                    round(top * scale_y),
                    round(right * scale_x),
                    round(bottom * scale_y),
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
            output = output_dir / visual.file
            cropped.save(output, format="PNG", optimize=True)
            assets[visual.file] = output.read_bytes()
    return assets


def write_epub(
    output: Path,
    metadata: dict[str, str],
    documents: list[Document],
    visual_assets: dict[str, bytes],
) -> None:
    language = metadata.get("language", "zh-CN")
    book_id = f"urn:uuid:{uuid.uuid4()}"
    modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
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
    nav = f"""<?xml version='1.0' encoding='utf-8'?>
<html xmlns='http://www.w3.org/1999/xhtml' xmlns:epub='http://www.idpf.org/2007/ops' lang='{language}' xml:lang='{language}'>
<head><title>目录</title><link rel='stylesheet' href='style.css' type='text/css'/></head>
<body><nav epub:type='toc' id='toc'><h1>目录</h1><ol>
<li><span>前置内容</span><ol>{front}</ol></li><li><span>正文</span><ol>{articles}</ol></li>
</ol></nav></body></html>"""
    nav_points = "".join(
        f"<navPoint id='nav-{index:03d}' playOrder='{index}'><navLabel><text>{html.escape(document.title)}</text></navLabel><content src='{document.file}'/></navPoint>"
        for index, document in enumerate(documents, start=1)
    )
    ncx = f"""<?xml version='1.0' encoding='utf-8'?>
<ncx xmlns='http://www.daisy.org/z3986/2005/ncx/' version='2005-1'><head><meta name='dtb:uid' content='{book_id}'/></head>
<docTitle><text>{html.escape(metadata['title'])}</text></docTitle><docAuthor><text>{html.escape(metadata.get('creator', ''))}</text></docAuthor><navMap>{nav_points}</navMap></ncx>"""
    optional_metadata = ""
    if metadata.get("publisher"):
        optional_metadata += f"<dc:publisher>{html.escape(metadata['publisher'])}</dc:publisher>"
    if metadata.get("date"):
        optional_metadata += f"<dc:date>{html.escape(metadata['date'])}</dc:date>"
    opf = f"""<?xml version='1.0' encoding='utf-8'?>
<package xmlns='http://www.idpf.org/2007/opf' version='3.0' unique-identifier='bookid' xml:lang='{language}'>
<metadata xmlns:dc='http://purl.org/dc/elements/1.1/'><dc:identifier id='bookid'>{book_id}</dc:identifier><dc:title>{html.escape(metadata['title'])}</dc:title><dc:creator>{html.escape(metadata.get('creator', ''))}</dc:creator><dc:language>{language}</dc:language>{optional_metadata}<meta property='dcterms:modified'>{modified}</meta></metadata>
<manifest><item id='nav' href='nav.xhtml' media-type='application/xhtml+xml' properties='nav'/><item id='ncx' href='toc.ncx' media-type='application/x-dtbncx+xml'/><item id='style' href='style.css' media-type='text/css'/>{manifest_documents}{manifest_images}</manifest>
<spine toc='ncx'>{spine}</spine></package>"""
    container = """<?xml version='1.0' encoding='UTF-8'?>
<container version='1.0' xmlns='urn:oasis:names:tc:opendocument:xmlns:container'><rootfiles><rootfile full-path='EPUB/package.opf' media-type='application/oebps-package+xml'/></rootfiles></container>"""
    css = """
body { font-family: serif; line-height: 1.75; margin: 0 6%; }
h1 { font-size: 1.45em; margin: 1.5em 0 0.8em; text-align: center; }
h2 { font-size: 1.08em; margin: 1.5em 0 0.65em; }
p { margin: 0.55em 0; text-indent: 2em; }
.title-page { min-height: 85vh; text-align: center; }
.title-page h1 { font-size: 1.8em; margin-top: 25%; }
.title-page p, .article-date { text-indent: 0; text-align: center; }
.title-page .author { font-size: 1.15em; margin-top: 2em; }
.title-page .publishers { margin-top: 35%; }
.provenance-note { border-top: 1px solid #999; border-bottom: 1px solid #999; font-size: 0.9em; margin: 1.2em 0; padding: 0.65em 0; }
.visual { break-inside: avoid; margin: 1.5em auto; max-width: 100%; page-break-inside: avoid; text-align: center; }
.visual img { display: block; height: auto; margin: 0 auto; max-width: 100%; }
.visual figcaption { font-size: 0.9em; margin: 0.65em 0; text-align: center; }
.visual.table figcaption { font-weight: bold; }
.contents { padding-left: 1.5em; }
.contents li { margin: 0.55em 0; }
.pagebreak { display: none; }
nav ol { line-height: 1.8; }
"""
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        archive.writestr("META-INF/container.xml", container)
        archive.writestr("EPUB/package.opf", opf)
        archive.writestr("EPUB/nav.xhtml", nav)
        archive.writestr("EPUB/toc.ncx", ncx)
        archive.writestr("EPUB/style.css", css)
        for document in documents:
            archive.writestr(f"EPUB/{document.file}", xhtml_document(document, language))
        for file, data in visual_assets.items():
            archive.writestr(f"EPUB/images/{file}", data)


def main() -> int:
    args = parse_args()
    config_path = args.config.resolve()
    config = json.loads(config_path.read_text(encoding="utf-8"))
    manifest_path = Path(config["manifest"])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    pages = {
        int(page["page"]): {**page, **json.loads(Path(page["text"]).read_text(encoding="utf-8"))}
        for page in manifest["pages"]
    }
    metadata = config["metadata"]
    if not metadata.get("title"):
        raise ValueError("metadata.title is required")
    content_start = int(config.get("content_start_page", 1))
    content_end = int(config.get("content_end_page", manifest["page_count"]))
    skip_pages = {int(page) for page in config.get("skip_pages", [])}
    visuals = parse_visuals(config, pages)
    known_titles = {compact(item) for item in config.get("running_headers", [])}
    known_titles.update(compact(article["title"]) for article in config.get("articles", []))
    page_content = {
        page_number: page_items(page_number, payload, visuals, config, known_titles)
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
    visual_assets = crop_visuals(visuals, pages, work_dir)
    output_epub = Path(config["output_epub"])
    output_txt = Path(config["output_txt"])
    output_txt.parent.mkdir(parents=True, exist_ok=True)
    output_txt.write_text(
        "\n\n\n".join(document.plain_text for document in documents), encoding="utf-8"
    )
    write_epub(output_epub, metadata, documents, visual_assets)
    print(f"wrote {output_epub}")
    print(f"wrote {output_txt}")
    print(
        f"documents {len(documents)}; articles {len(article_documents)}; visuals {len(visuals)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
