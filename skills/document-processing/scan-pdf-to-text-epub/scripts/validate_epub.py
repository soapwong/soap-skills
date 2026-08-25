#!/usr/bin/env python3
from __future__ import annotations

import argparse
import io
import json
import posixpath
import re
import sys
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from PIL import Image


CONTAINER_NS = "{urn:oasis:names:tc:opendocument:xmlns:container}"
DC_NS = "{http://purl.org/dc/elements/1.1/}"
NCX_NS = "{http://www.daisy.org/z3986/2005/ncx/}"
OPF_NS = "{http://www.idpf.org/2007/opf}"
XHTML_NS = "{http://www.w3.org/1999/xhtml}"


class ValidationError(Exception):
    pass


def check(condition: bool, message: str) -> None:
    if not condition:
        raise ValidationError(message)


def compact(text: str) -> str:
    return "".join(text.split())


def element_text(element: ET.Element | None) -> str:
    return "" if element is None else "".join(element.itertext()).strip()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate a generated text EPUB and its visuals.")
    parser.add_argument("config", type=Path)
    return parser.parse_args()


def target_path(source: str, reference: str) -> tuple[str, str]:
    target, _, fragment = reference.partition("#")
    if not target:
        return source, fragment
    return posixpath.normpath(posixpath.join(posixpath.dirname(source), target)), fragment


def validate_reference(
    archive: zipfile.ZipFile,
    parsed: dict[str, ET.Element],
    source: str,
    reference: str,
) -> None:
    check(":" not in reference, f"external reference is not allowed: {source} -> {reference}")
    target, fragment = target_path(source, reference)
    check(target in archive.namelist(), f"missing reference: {source} -> {reference}")
    if fragment:
        check(target in parsed, f"cannot inspect fragment target: {reference}")
        ids = {element.attrib.get("id") for element in parsed[target].iter()}
        check(fragment in ids, f"missing fragment: {source} -> {reference}")


def parse_archive(
    archive: zipfile.ZipFile,
) -> tuple[str, ET.Element, dict[str, ET.Element]]:
    entries = archive.infolist()
    check(entries and entries[0].filename == "mimetype", "mimetype must be the first entry")
    check(entries[0].compress_type == zipfile.ZIP_STORED, "mimetype must be stored")
    check(archive.read("mimetype") == b"application/epub+zip", "invalid mimetype")
    check(archive.testzip() is None, "the EPUB ZIP contains damaged data")
    parsed: dict[str, ET.Element] = {}
    for name in archive.namelist():
        if name.endswith((".xml", ".opf", ".ncx", ".xhtml")):
            try:
                parsed[name] = ET.fromstring(archive.read(name))
            except ET.ParseError as error:
                raise ValidationError(f"invalid XML/XHTML: {name}: {error}") from error
    container = parsed.get("META-INF/container.xml")
    check(container is not None, "missing META-INF/container.xml")
    rootfile = container.find(f".//{CONTAINER_NS}rootfile")
    check(rootfile is not None, "container.xml has no rootfile")
    package_path = rootfile.attrib.get("full-path", "")
    check(package_path in parsed, "package.opf referenced by container.xml is missing")
    return package_path, parsed[package_path], parsed


def validate_package(
    archive: zipfile.ZipFile,
    package_path: str,
    package: ET.Element,
    metadata: dict[str, str],
    visual_count: int,
) -> tuple[list[str], dict[str, str]]:
    check(
        element_text(package.find(f".//{OPF_NS}metadata/{DC_NS}title")) == metadata["title"],
        "title metadata mismatch",
    )
    check(
        element_text(package.find(f".//{OPF_NS}metadata/{DC_NS}creator"))
        == metadata.get("creator", ""),
        "creator metadata mismatch",
    )
    manifest_items = package.findall(f".//{OPF_NS}manifest/{OPF_NS}item")
    ids = [item.attrib.get("id", "") for item in manifest_items]
    check(len(ids) == len(set(ids)), "duplicate manifest id")
    manifest = {item.attrib["id"]: item.attrib["href"] for item in manifest_items}
    package_dir = posixpath.dirname(package_path)
    paths = {
        posixpath.normpath(posixpath.join(package_dir, item.attrib["href"]))
        for item in manifest_items
    }
    for path in paths:
        check(path in archive.namelist(), f"manifest resource is missing: {path}")
    actual = {name for name in archive.namelist() if name.startswith(f"{package_dir}/")}
    check(actual == paths | {package_path}, "undeclared or unpacked EPUB resource")
    images = [
        item for item in manifest_items if item.attrib.get("media-type", "").startswith("image/")
    ]
    check(len(images) == visual_count, "manifest image count does not match reviewed visuals")
    check(all(item.attrib.get("media-type") == "image/png" for item in images), "non-PNG visual")
    spine_ids = [
        item.attrib.get("idref", "")
        for item in package.findall(f".//{OPF_NS}spine/{OPF_NS}itemref")
    ]
    check(all(item_id in manifest for item_id in spine_ids), "spine references missing manifest id")
    spine_paths = [
        posixpath.normpath(posixpath.join(package_dir, manifest[item_id]))
        for item_id in spine_ids
    ]
    return spine_paths, manifest


def expected_visuals(config: dict[str, Any]) -> list[dict[str, Any]]:
    return [visual for visual in config.get("visuals", []) if visual.get("enabled", False)]


def validate_documents(
    archive: zipfile.ZipFile,
    parsed: dict[str, ET.Element],
    spine_paths: list[str],
    config: dict[str, Any],
    manifest: dict[str, Any],
) -> str:
    body_parts: list[str] = []
    figures: dict[str, ET.Element] = {}
    for path in spine_paths:
        check(path in parsed, f"spine XHTML is not parseable: {path}")
        root = parsed[path]
        body = root.find(f"{XHTML_NS}body")
        check(body is not None, f"XHTML has no body: {path}")
        body_parts.append("".join(body.itertext()))
        for figure in root.findall(f".//{XHTML_NS}figure"):
            figure_id = figure.attrib.get("id", "")
            check(figure_id not in figures, f"duplicate figure id: {figure_id}")
            figures[figure_id] = figure
        for element in root.iter():
            if element.attrib.get("href"):
                validate_reference(archive, parsed, path, element.attrib["href"])
            if element.attrib.get("src"):
                validate_reference(archive, parsed, path, element.attrib["src"])

    visuals = expected_visuals(config)
    check(set(figures) == {visual["id"] for visual in visuals}, "figure set mismatch")
    page_map = {int(page["page"]): page for page in manifest["pages"]}
    for visual in visuals:
        figure = figures[visual["id"]]
        classes = figure.attrib.get("class", "").split()
        check("visual" in classes and visual["kind"] in classes, f"wrong kind: {visual['id']}")
        caption = figure.find(f"{XHTML_NS}figcaption")
        check(compact(element_text(caption)) == compact(visual["caption"]), f"caption mismatch: {visual['id']}")
        image = figure.find(f"{XHTML_NS}img")
        check(image is not None, f"missing image element: {visual['id']}")
        check(image.attrib.get("alt") == visual["caption"], f"alt text mismatch: {visual['id']}")
        source_path, _ = target_path("EPUB/article.xhtml", image.attrib.get("src", ""))
        check(source_path in archive.namelist(), f"missing image data: {visual['id']}")
        data = archive.read(source_path)
        check(len(data) >= 1000, f"image is empty or implausibly small: {visual['id']}")
        try:
            with Image.open(io.BytesIO(data)) as source:
                width, height = source.size
                image_format = source.format
                source.verify()
        except Exception as error:
            raise ValidationError(f"invalid image {visual['id']}: {error}") from error
        check(image_format == "PNG" and width >= 200 and height >= 60, f"bad image dimensions: {visual['id']}")
        with Image.open(page_map[int(visual["page"])]["image"]) as page_image:
            check(
                width < page_image.width * 0.95 or height < page_image.height * 0.95,
                f"page-sized image is forbidden: {visual['id']}",
            )

    for content in parsed["EPUB/toc.ncx"].findall(f".//{NCX_NS}content"):
        validate_reference(archive, parsed, "EPUB/toc.ncx", content.attrib.get("src", ""))

    articles = config.get("articles", [])
    for index, article in enumerate(articles, start=1):
        path = f"EPUB/article-{index:03d}.xhtml"
        check(path in parsed, f"missing article document: {path}")
        root = parsed[path]
        check(element_text(root.find(f".//{XHTML_NS}h1")) == article["title"], f"article title mismatch: {index}")
        date = article.get("date", "")
        actual_date = element_text(root.find(f".//{XHTML_NS}p[@class='article-date']"))
        check(actual_date == date, f"article date mismatch: {index}")

    body_text = "\n".join(body_parts)
    txt_path = Path(config["output_txt"])
    check(compact(body_text) == compact(txt_path.read_text(encoding="utf-8")), "TXT and EPUB body differ")
    for item in config.get("text_checks", []):
        expected = item if isinstance(item, str) else item["contains"]
        check(compact(expected) in compact(body_text), f"required searchable text is missing: {expected}")
    for forbidden in config.get("forbidden_text", []):
        check(compact(forbidden) not in compact(body_text), f"forbidden OCR leakage found: {forbidden}")
    return body_text


def validate_candidate_coverage(config: dict[str, Any]) -> None:
    inspection_path = config.get("inspection")
    if not inspection_path:
        return
    inspection = json.loads(Path(inspection_path).read_text(encoding="utf-8"))
    candidates = {
        candidate["candidate_id"] for candidate in inspection.get("visual_candidates", [])
    }
    handled = {
        visual.get("candidate_id")
        for visual in config.get("visuals", [])
        if visual.get("enabled", False) and visual.get("candidate_id")
    }
    ignored = set(config.get("ignored_visual_candidates", []))
    check(candidates == handled | ignored, "some detected visual candidates are neither embedded nor ignored")


def validate_text_samples(
    body_text: str, config: dict[str, Any], manifest: dict[str, Any]
) -> int:
    searchable = compact(body_text)
    pages = manifest["pages"]
    start = int(config.get("content_start_page", 1))
    end = int(config.get("content_end_page", manifest["page_count"]))
    skipped = {int(page) for page in config.get("skip_pages", [])}
    available = [page for page in pages if start <= int(page["page"]) <= end and int(page["page"]) not in skipped]
    if not available:
        raise ValidationError("no content pages available for sampling")
    count = min(12, len(available))
    indexes = sorted({round(index * (len(available) - 1) / max(1, count - 1)) for index in range(count)})
    checked = 0
    for index in indexes:
        page = available[index]
        payload = json.loads(Path(page["text"]).read_text(encoding="utf-8"))
        candidates: list[str] = []
        for line in payload.get("lines", []):
            value = compact(line["text"])
            if re.fullmatch(r"\d{1,4}", value):
                continue
            candidates.extend(re.findall(r"[\u3400-\u9fff]{9,}", value))
        if candidates and any(candidate in searchable for candidate in candidates):
            checked += 1
    check(checked >= max(1, len(indexes) - 2), f"only {checked}/{len(indexes)} sampled pages matched searchable text")
    return checked


def validate_with_ebooklib(epub_path: Path, expected_images: int) -> bool:
    try:
        import ebooklib
        from ebooklib import epub
    except ImportError:
        print("WARN: ebooklib is unavailable; skipped independent parser check")
        return False
    try:
        book = epub.read_epub(str(epub_path))
    except Exception as error:
        raise ValidationError(f"ebooklib could not read EPUB: {error}") from error
    images = list(book.get_items_of_type(ebooklib.ITEM_IMAGE))
    check(len(images) == expected_images, "ebooklib image count mismatch")
    return True


def main() -> int:
    args = parse_args()
    config = json.loads(args.config.resolve().read_text(encoding="utf-8"))
    manifest = json.loads(Path(config["manifest"]).read_text(encoding="utf-8"))
    epub_path = Path(config["output_epub"])
    visuals = expected_visuals(config)
    try:
        with zipfile.ZipFile(epub_path) as archive:
            package_path, package, parsed = parse_archive(archive)
            spine_paths, _ = validate_package(
                archive, package_path, package, config["metadata"], len(visuals)
            )
            body_text = validate_documents(
                archive, parsed, spine_paths, config, manifest
            )
        validate_candidate_coverage(config)
        sample_count = validate_text_samples(body_text, config, manifest)
        independently_parsed = validate_with_ebooklib(epub_path, len(visuals))
    except (ValidationError, KeyError, ValueError, zipfile.BadZipFile) as error:
        print(f"FAIL: {error}")
        return 1
    parser_status = (
        "independent parsing is valid"
        if independently_parsed
        else "independent parser check was skipped"
    )
    print(
        f"PASS: EPUB structure, searchable text, {len(visuals)} visuals, candidate coverage, "
        f"{sample_count} sampled pages; {parser_status}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
