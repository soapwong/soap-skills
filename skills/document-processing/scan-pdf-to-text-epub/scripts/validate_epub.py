#!/usr/bin/env python3
from __future__ import annotations

import argparse
import io
import json
import posixpath
import re
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping
from xml.etree import ElementTree as ET

from PIL import Image

from epub_publication import (
    Publication,
    isbn_onix_identifier_type,
    normalize_publication,
)
from external_validation import ValidationInputError, run_external_validation
from visual_geometry import NormalizedVisual, normalize_visuals


CONTAINER_NS = "{urn:oasis:names:tc:opendocument:xmlns:container}"
DC_NS = "{http://purl.org/dc/elements/1.1/}"
NCX_NS = "{http://www.daisy.org/z3986/2005/ncx/}"
OPF_NS = "{http://www.idpf.org/2007/opf}"
EPUB_NS = "{http://www.idpf.org/2007/ops}"
XHTML_NS = "{http://www.w3.org/1999/xhtml}"
FIXED_ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
MIMETYPE = "mimetype"
CONTAINER_PATH = "META-INF/container.xml"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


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
    parser.add_argument("--java", type=Path, help="Java executable used for EPUBCheck")
    parser.add_argument(
        "--epubcheck-jar", type=Path, help="EPUBCheck jar used for external validation"
    )
    parser.add_argument(
        "--external-report", type=Path, help="deterministic external validation report path"
    )
    parser.add_argument(
        "--require-epubcheck",
        action="store_true",
        help="release gate: require both EPUBCheck and ebooklib to pass; skipped/fail/error block",
    )
    parser.add_argument(
        "--skip-external",
        action="store_true",
        help="skip EPUBCheck and ebooklib during iterative tuning (cannot combine with --require-epubcheck)",
    )
    return parser.parse_args()


def _resolved_path(value: Any, base_dir: Path, field: str) -> Path:
    if not isinstance(value, (str, Path)) or not str(value).strip():
        raise ValidationError(f"{field} must be a non-empty path")
    path = Path(value)
    if not path.is_absolute():
        path = base_dir / path
    try:
        return path.resolve()
    except (OSError, RuntimeError) as error:
        raise ValidationError(f"could not resolve {field}") from error


@dataclass(frozen=True)
class LoadedInputs:
    config_path: Path
    config: dict[str, Any]
    manifest_path: Path
    manifest: dict[str, Any]
    publication: Publication
    protected_paths: frozenset[Path]


def _optional_resolved_path(value: Any, base_dir: Path) -> Path | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, (str, Path)):
        return None
    return _resolved_path(value, base_dir, "book input")


def _load_inputs(config_path: Path) -> tuple[LoadedInputs, dict[int, dict[str, Any]]]:
    config_path = config_path.resolve()
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValidationError("book config must be an object")
    manifest_path = _resolved_path(config.get("manifest"), config_path.parent, "manifest")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValidationError("manifest must be an object")

    pages: dict[int, dict[str, Any]] = {}
    raw_pages = manifest["pages"]
    if not isinstance(raw_pages, list):
        raise ValidationError("manifest.pages must be a list")
    for page in raw_pages:
        if not isinstance(page, Mapping):
            raise ValidationError("manifest page must be an object")
        text_path = Path(page["text"])
        if not text_path.is_absolute():
            text_path = manifest_path.parent / text_path
        image_path = Path(page["image"])
        if not image_path.is_absolute():
            image_path = manifest_path.parent / image_path
        if "pdf_width" in page and "pdf_height" in page:
            merged_page = dict(page)
        else:
            payload = json.loads(text_path.read_text(encoding="utf-8"))
            if not isinstance(payload, Mapping):
                raise ValidationError("OCR page payload must be an object")
            merged_page = {**payload, **page}
        merged_page["text"] = str(text_path)
        merged_page["image"] = str(image_path)
        pages[int(page["page"])] = merged_page

    publication_manifest = {**manifest, "pages": list(pages.values())}
    publication = normalize_publication(
        config,
        publication_manifest,
        config_dir=config_path.parent,
        manifest_dir=manifest_path.parent,
    )

    protected: set[Path] = {config_path, manifest_path}
    for field_name in ("inspection", "output_epub", "output_txt", "source_pdf"):
        path = _optional_resolved_path(config.get(field_name), config_path.parent)
        if path is not None:
            protected.add(path)
    source_pdf = _optional_resolved_path(manifest.get("source_pdf"), manifest_path.parent)
    if source_pdf is not None:
        protected.add(source_pdf)
    for page in pages.values():
        for field_name in ("text", "image"):
            path = _optional_resolved_path(page.get(field_name), manifest_path.parent)
            if path is not None:
                protected.add(path)
    raw_publication = config.get("publication")
    if isinstance(raw_publication, Mapping):
        raw_cover = raw_publication.get("cover")
        if isinstance(raw_cover, Mapping):
            raw_source = raw_cover.get("source")
            if isinstance(raw_source, Mapping) and raw_source.get("kind") == "file":
                cover_path = _optional_resolved_path(
                    raw_source.get("path"), config_path.parent
                )
                if cover_path is not None:
                    protected.add(cover_path)
    return (
        LoadedInputs(
            config_path=config_path,
            config=config,
            manifest_path=manifest_path,
            manifest=publication_manifest,
            publication=publication,
            protected_paths=frozenset(protected),
        ),
        pages,
    )


def _validate_external_report_path(report_path: Path, protected_paths: frozenset[Path]) -> None:
    target = _resolved_path(report_path, Path.cwd(), "external report")
    if target in protected_paths:
        raise ValidationError("external report must not overwrite a book input or output")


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
    *,
    archive_names: set[str] | None = None,
) -> None:
    check(
        isinstance(reference, str) and reference != "",
        f"empty reference is not allowed: {source}",
    )
    reference_target = reference.split("#", 1)[0]
    check(
        ":" not in reference_target and not reference_target.startswith("/"),
        f"external reference is not allowed: {source} -> {reference}",
    )
    target, fragment = target_path(source, reference)
    check(
        target not in {"", ".", ".."} and not target.startswith("../"),
        f"reference escapes EPUB container: {source} -> {reference}",
    )
    names = archive_names if archive_names is not None else set(archive.namelist())
    check(target in names, f"missing reference: {source} -> {reference}")
    if fragment:
        check(target in parsed, f"cannot inspect fragment target: {reference}")
        ids = {element.attrib.get("id") for element in parsed[target].iter()}
        check(fragment in ids, f"missing fragment: {source} -> {reference}")


def validate_xhtml_references(
    archive: zipfile.ZipFile,
    parsed: dict[str, ET.Element],
    path: str,
    *,
    archive_names: set[str] | None = None,
) -> None:
    root = parsed[path]
    for element in root.iter():
        for attribute in ("href", "src"):
            reference = element.attrib.get(attribute)
            if reference is not None:
                validate_reference(
                    archive, parsed, path, reference, archive_names=archive_names
                )


CSS_WHITESPACE = {" ", "\t", "\n", "\r", "\f"}
CSS_HEX_DIGITS = set("0123456789abcdefABCDEF")


def _is_css_name_char(value: str) -> bool:
    return value.isalnum() or value in {"-", "_"} or ord(value) >= 128


def _consume_css_escape(css: str, index: int, path: str) -> tuple[str, int]:
    check(index < len(css) and css[index] == "\\", f"invalid CSS escape: {path}")
    index += 1
    check(index < len(css), f"unterminated CSS escape: {path}")
    if css[index] in "\r\n\f":
        if css[index] == "\r" and index + 1 < len(css) and css[index + 1] == "\n":
            return "", index + 2
        return "", index + 1
    if css[index] not in CSS_HEX_DIGITS:
        return css[index], index + 1

    start = index
    while index < len(css) and index - start < 6 and css[index] in CSS_HEX_DIGITS:
        index += 1
    codepoint = int(css[start:index], 16)
    if index < len(css) and css[index] in CSS_WHITESPACE:
        if css[index] == "\r" and index + 1 < len(css) and css[index + 1] == "\n":
            index += 2
        else:
            index += 1
    if codepoint == 0 or codepoint > 0x10FFFF or 0xD800 <= codepoint <= 0xDFFF:
        return "\ufffd", index
    return chr(codepoint), index


def _consume_css_name(css: str, index: int, path: str) -> tuple[str, int]:
    characters: list[str] = []
    while index < len(css):
        value = css[index]
        if _is_css_name_char(value):
            characters.append(value)
            index += 1
        elif css.startswith("/*", index):
            index = _skip_css_comment(css, index, path)
        elif value == "\\":
            escaped, index = _consume_css_escape(css, index, path)
            characters.append(escaped)
        else:
            break
    return "".join(characters), index


def _skip_css_comment(css: str, index: int, path: str) -> int:
    end = css.find("*/", index + 2)
    check(end >= 0, f"unterminated CSS comment: {path}")
    return end + 2


def _skip_css_ignorable(css: str, index: int, path: str) -> int:
    while index < len(css):
        if css[index] in CSS_WHITESPACE:
            index += 1
        elif css.startswith("/*", index):
            index = _skip_css_comment(css, index, path)
        else:
            break
    return index


def _consume_css_string(css: str, index: int, path: str) -> tuple[str, int]:
    quote = css[index]
    characters: list[str] = []
    index += 1
    while index < len(css):
        value = css[index]
        if value == quote:
            return "".join(characters), index + 1
        if value == "\\":
            escaped, index = _consume_css_escape(css, index, path)
            characters.append(escaped)
            continue
        check(value not in "\r\n\f", f"unterminated CSS string: {path}")
        characters.append(value)
        index += 1
    raise ValidationError(f"unterminated CSS string: {path}")


def _consume_css_url(css: str, index: int, path: str) -> tuple[str, int]:
    check(index < len(css) and css[index] == "(", f"invalid CSS url(): {path}")
    index = _skip_css_ignorable(css, index + 1, path)
    if index >= len(css):
        raise ValidationError(f"unterminated CSS url(): {path}")
    if css[index] in {"'", '"'}:
        reference, index = _consume_css_string(css, index, path)
        index = _skip_css_ignorable(css, index, path)
        check(index < len(css) and css[index] == ")", f"invalid CSS url(): {path}")
        return reference, index + 1

    characters: list[str] = []
    while index < len(css):
        value = css[index]
        if value == ")":
            return "".join(characters), index + 1
        if css.startswith("/*", index):
            index = _skip_css_comment(css, index, path)
            continue
        if value == "\\":
            escaped, index = _consume_css_escape(css, index, path)
            characters.append(escaped)
            continue
        if value in {"'", '"', "("}:
            raise ValidationError(f"invalid unquoted CSS url(): {path}")
        if value in CSS_WHITESPACE:
            index = _skip_css_ignorable(css, index, path)
            check(index < len(css) and css[index] == ")", f"invalid CSS url(): {path}")
            return "".join(characters), index + 1
        characters.append(value)
        index += 1
    raise ValidationError(f"unterminated CSS url(): {path}")


def _scan_css_references(css: str, path: str) -> list[str]:
    """Scan the CSS reference syntax without attempting to parse full CSS."""
    references: list[str] = []
    index = 0
    while index < len(css):
        value = css[index]
        if css.startswith("/*", index):
            index = _skip_css_comment(css, index, path)
            continue
        if value in {"'", '"'}:
            _, index = _consume_css_string(css, index, path)
            continue
        if value == "@":
            name, next_index = _consume_css_name(css, index + 1, path)
            if name.casefold() == "import":
                target_index = _skip_css_ignorable(css, next_index, path)
                if target_index < len(css) and css[target_index] in {"'", '"'}:
                    reference, index = _consume_css_string(css, target_index, path)
                    references.append(reference)
                    continue
            index = next_index if next_index > index else index + 1
            continue
        if _is_css_name_char(value) or value == "\\":
            name, next_index = _consume_css_name(css, index, path)
            if name.casefold() == "url":
                function_index = _skip_css_ignorable(css, next_index, path)
                if function_index < len(css) and css[function_index] == "(":
                    reference, index = _consume_css_url(css, function_index, path)
                    references.append(reference)
                    continue
            index = next_index if next_index > index else index + 1
            continue
        index += 1
    return references


def _validate_css_references(
    archive: zipfile.ZipFile,
    parsed: dict[str, ET.Element],
    manifest_paths: set[str],
    path: str,
    *,
    archive_names: set[str] | None = None,
) -> None:
    try:
        css = archive.read(path).decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValidationError(f"CSS resource is not valid UTF-8: {path}") from error
    for reference in _scan_css_references(css, path):
        validate_reference(
            archive, parsed, path, reference, archive_names=archive_names
        )
        target, _ = target_path(path, reference)
        check(
            target in manifest_paths,
            f"CSS reference is not declared in manifest: {path} -> {reference}",
        )


def validate_navigation(
    archive: zipfile.ZipFile,
    parsed: dict[str, ET.Element],
    nav_path: str,
    spine_paths: list[str],
    *,
    archive_names: set[str] | None = None,
) -> None:
    root = parsed[nav_path]
    toc_attribute = f"{EPUB_NS}type"
    toc_navs = [
        element
        for element in root.iter()
        if element.tag == f"{XHTML_NS}nav"
        and "toc" in element.attrib.get(toc_attribute, "").split()
    ]
    check(len(toc_navs) == 1, "navigation document must contain exactly one toc nav")
    toc = toc_navs[0]
    check(
        toc.find(f".//{XHTML_NS}ol") is not None,
        "navigation toc must contain an ol",
    )
    links = [element for element in toc.iter() if element.tag == f"{XHTML_NS}a"]
    check(links, "navigation toc must contain links")
    for link in links:
        reference = link.attrib.get("href", "")
        validate_reference(
            archive, parsed, nav_path, reference, archive_names=archive_names
        )
        target, _ = target_path(nav_path, reference)
        check(target in spine_paths, "navigation toc link must target a spine document")


def parse_archive(
    archive: zipfile.ZipFile,
) -> tuple[str, ET.Element, dict[str, ET.Element]]:
    entries = archive.infolist()
    names = [entry.filename for entry in entries]
    check(entries and names[0] == MIMETYPE, "mimetype must be the first entry")
    check(len(names) == len(set(names)), "duplicate ZIP member name")
    check(names[1:] == sorted(names[1:]), "ZIP members after mimetype must be sorted")
    check(archive.comment == b"", "ZIP archive comment must be empty")
    for entry in entries:
        check(
            entry.date_time == FIXED_ZIP_TIMESTAMP,
            f"ZIP member has a non-deterministic timestamp: {entry.filename}",
        )
        check(entry.extra == b"", f"ZIP member has an extra field: {entry.filename}")
        check(entry.comment == b"", f"ZIP member has a comment: {entry.filename}")
        check(
            entry.compress_type == zipfile.ZIP_STORED,
            f"ZIP member compression is not fixed to stored: {entry.filename}",
        )
    check(entries[0].compress_type == zipfile.ZIP_STORED, "mimetype must be stored")
    check(archive.read(MIMETYPE) == b"application/epub+zip", "invalid mimetype")
    check(archive.testzip() is None, "the EPUB ZIP contains damaged data")
    parsed: dict[str, ET.Element] = {}
    for name in names:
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
    check(":" not in package_path and "\\" not in package_path, "invalid package rootfile path")
    package_path = posixpath.normpath(package_path)
    check(
        package_path not in {"", ".", ".."} and not package_path.startswith("../"),
        "invalid package rootfile path",
    )
    check(package_path in parsed, "package.opf referenced by container.xml is missing")
    return package_path, parsed[package_path], parsed


def _validate_optional_metadata(
    metadata: ET.Element, tag: str, expected: str | None
) -> None:
    elements = metadata.findall(f"{DC_NS}{tag}")
    if expected is None:
        check(not elements, f"unexpected {tag} metadata")
        return
    check(len(elements) == 1, f"{tag} metadata count mismatch")
    check(element_text(elements[0]) == expected, f"{tag} metadata mismatch")


def _refinements(metadata: ET.Element, target_id: str, property_name: str) -> list[ET.Element]:
    return [
        element
        for element in metadata.findall(f"{OPF_NS}meta")
        if element.attrib.get("refines") == f"#{target_id}"
        and element.attrib.get("property") == property_name
    ]


def _validate_publication_metadata(
    metadata: ET.Element, package: ET.Element, publication: Publication
) -> None:
    identifiers = metadata.findall(f"{DC_NS}identifier")
    identifier_ids = [element.attrib.get("id", "") for element in identifiers]
    check(all(identifier_ids), "dc:identifier must have an id")
    check(len(identifier_ids) == len(set(identifier_ids)), "duplicate metadata id")
    unique_identifier = package.attrib.get("unique-identifier", "")
    check(unique_identifier != "", "package unique-identifier is missing")
    primary = [
        element for element in identifiers if element.attrib.get("id") == unique_identifier
    ]
    check(len(primary) == 1, "package unique-identifier does not target dc:identifier")
    check(
        element_text(primary[0]) == publication.identifier,
        "package unique-identifier does not match publication.identifier",
    )
    expected_identifier_count = 1 + (publication.isbn is not None)
    check(
        len(identifiers) == expected_identifier_count,
        "dc:identifier metadata count mismatch",
    )

    if publication.isbn is not None:
        isbn_elements = [
            element
            for element in identifiers
            if element_text(element) == publication.isbn
            and element.attrib.get("id") != unique_identifier
        ]
        check(len(isbn_elements) == 1, "ISBN metadata mismatch")
        isbn_id = isbn_elements[0].attrib["id"]
        isbn_refinements = _refinements(metadata, isbn_id, "identifier-type")
        check(len(isbn_refinements) == 1, "ISBN identifier-type refinement mismatch")
        check(
            element_text(isbn_refinements[0])
            == isbn_onix_identifier_type(publication.isbn),
            "ISBN identifier-type mismatch",
        )
        check(
            isbn_refinements[0].attrib.get("scheme") == "onix:codelist5",
            "ISBN identifier-type scheme mismatch",
        )
    else:
        check(
            not _refinements(metadata, "isbn", "identifier-type"),
            "unexpected ISBN refinement",
        )

    sources = metadata.findall(f"{DC_NS}source")
    if publication.source_identifier is None:
        check(not sources, "unexpected source identifier")
    else:
        check(len(sources) == 1, "source identifier metadata count mismatch")
        check(
            element_text(sources[0]) == publication.source_identifier,
            "source identifier metadata mismatch",
        )

    contributors = metadata.findall(f"{DC_NS}contributor")
    check(len(contributors) == len(publication.contributors), "contributor metadata count mismatch")
    for index, (element, expected) in enumerate(
        zip(contributors, publication.contributors), start=1
    ):
        contributor_id = element.attrib.get("id", "")
        expected_id = f"contributor-{index:03d}"
        check(contributor_id == expected_id, f"contributor id mismatch: {index}")
        check(element_text(element) == expected.name, f"contributor metadata mismatch: {index}")
        role = _refinements(metadata, contributor_id, "role")
        if expected.role is None:
            check(not role, f"unexpected contributor role refinement: {index}")
        else:
            check(len(role) == 1, f"contributor role refinement mismatch: {index}")
            check(element_text(role[0]) == expected.role, f"contributor role mismatch: {index}")
            check(
                role[0].attrib.get("scheme") == "marc:relators",
                f"contributor role scheme mismatch: {index}",
            )
        file_as = _refinements(metadata, contributor_id, "file-as")
        if expected.file_as is None:
            check(not file_as, f"unexpected contributor file-as refinement: {index}")
        else:
            check(len(file_as) == 1, f"contributor file-as refinement mismatch: {index}")
            check(element_text(file_as[0]) == expected.file_as, f"contributor file-as mismatch: {index}")

    modified = [
        element
        for element in metadata.findall(f"{OPF_NS}meta")
        if element.attrib.get("property") == "dcterms:modified"
    ]
    check(len(modified) == 1, "dcterms:modified must occur exactly once")
    check(
        element_text(modified[0]) == publication.modified_utc,
        "dcterms:modified does not match publication.modified_utc",
    )


def _validate_image_data(data: bytes, media_type: str, label: str) -> None:
    expected_format = {
        "image/png": "PNG",
        "image/jpeg": "JPEG",
    }.get(media_type)
    check(expected_format is not None, f"unsupported cover media type: {media_type}")
    signature_ok = (
        data.startswith(PNG_SIGNATURE)
        if expected_format == "PNG"
        else data.startswith(b"\xff\xd8\xff")
    )
    check(signature_ok, f"cover image signature does not match MIME: {label}")
    try:
        with Image.open(io.BytesIO(data)) as image:
            image_format = image.format
            image.verify()
    except Exception as error:
        raise ValidationError(f"invalid cover image: {label}: {error}") from error
    check(image_format == expected_format, f"cover image MIME does not match format: {label}")


def _validate_cover(
    archive: zipfile.ZipFile,
    parsed: dict[str, ET.Element],
    package_path: str,
    manifest: dict[str, str],
    manifest_items: list[ET.Element],
    package: ET.Element,
    publication: Publication,
    cover_items: list[ET.Element],
    *,
    archive_names: set[str] | None = None,
) -> str | None:
    names = archive_names if archive_names is not None else set(archive.namelist())
    package_dir = posixpath.dirname(package_path)
    cover_document_path = posixpath.join(package_dir, "cover.xhtml")
    cover_document_items = [
        item
        for item in manifest_items
        if manifest.get(item.attrib.get("id", "")) == cover_document_path
    ]
    if publication.cover is None:
        check(not cover_items, "cover-image is present without a configured cover")
        check(
            not cover_document_items and cover_document_path not in names,
            "cover.xhtml is present without a configured cover",
        )
        return None

    check(len(cover_items) == 1, "configured cover must have exactly one cover-image")
    cover_item = cover_items[0]
    cover_id = cover_item.attrib["id"]
    cover_path = manifest[cover_id]
    expected_path = posixpath.join(package_dir, "images", publication.cover.filename)
    check(cover_path == expected_path, "cover-image path does not match configured cover")
    check(
        cover_item.attrib.get("media-type") == publication.cover.media_type,
        "cover-image media type does not match configured cover",
    )
    cover_data = archive.read(cover_path)
    _validate_image_data(cover_data, publication.cover.media_type, cover_path)
    check(cover_data == publication.cover.data, "cover-image bytes do not match configured cover")

    if not publication.cover.visible:
        check(
            not cover_document_items and cover_document_path not in names,
            "non-visible cover must not include cover.xhtml",
        )
        return None

    check(len(cover_document_items) == 1, "visible cover must include cover.xhtml")
    cover_document_item = cover_document_items[0]
    check(
        cover_document_item.attrib.get("media-type") == "application/xhtml+xml",
        "cover.xhtml has an invalid media type",
    )
    check(cover_document_path in parsed, "cover.xhtml is not parseable")
    cover_document = parsed[cover_document_path]
    body = cover_document.find(f"{XHTML_NS}body")
    check(body is not None, "cover.xhtml has no body")
    images = body.findall(f".//{XHTML_NS}img")
    check(len(images) == 1, "cover.xhtml must contain exactly one image")
    image = images[0]
    reference = image.attrib.get("src", "")
    validate_reference(
        archive, parsed, cover_document_path, reference, archive_names=names
    )
    referenced_path, _ = target_path(cover_document_path, reference)
    check(referenced_path == cover_path, "cover.xhtml does not reference cover-image")
    check(image.attrib.get("alt") == publication.cover.alt, "cover alt text mismatch")
    return cover_document_path


def _validate_manifest_references(
    archive: zipfile.ZipFile,
    parsed: dict[str, ET.Element],
    manifest: dict[str, str],
    manifest_items: list[ET.Element],
    *,
    archive_names: set[str] | None = None,
) -> None:
    manifest_paths = set(manifest.values())
    for item in manifest_items:
        path = manifest[item.attrib["id"]]
        media_type = item.attrib.get("media-type", "")
        if media_type == "application/xhtml+xml":
            check(path in parsed, f"XHTML manifest resource is not parseable: {path}")
            validate_xhtml_references(
                archive, parsed, path, archive_names=archive_names
            )
        elif media_type == "text/css":
            _validate_css_references(
                archive, parsed, manifest_paths, path, archive_names=archive_names
            )
        elif media_type == "application/x-dtbncx+xml":
            check(path in parsed, f"NCX manifest resource is not parseable: {path}")
            for content in parsed[path].findall(f".//{NCX_NS}content"):
                validate_reference(
                    archive,
                    parsed,
                    path,
                    content.attrib.get("src", ""),
                    archive_names=archive_names,
                )


def validate_package(
    archive: zipfile.ZipFile,
    package_path: str,
    package: ET.Element,
    parsed: dict[str, ET.Element],
    publication: Publication,
    visual_count: int,
) -> tuple[list[str], dict[str, str], set[str]]:
    metadata_element = package.find(f"{OPF_NS}metadata")
    check(metadata_element is not None, "package has no metadata")
    check(
        element_text(metadata_element.find(f"{DC_NS}title")) == publication.title,
        "title metadata mismatch",
    )
    creators = metadata_element.findall(f"{DC_NS}creator")
    if publication.creator is None:
        check(not creators, "unexpected creator metadata")
    else:
        check(len(creators) == 1, "creator metadata count mismatch")
        check(element_text(creators[0]) == publication.creator, "creator metadata mismatch")
    languages = metadata_element.findall(f"{DC_NS}language")
    check(len(languages) == 1, "language metadata count mismatch")
    check(element_text(languages[0]) == publication.language, "language metadata mismatch")
    _validate_optional_metadata(metadata_element, "publisher", publication.publisher)
    _validate_optional_metadata(metadata_element, "date", publication.date)
    _validate_publication_metadata(metadata_element, package, publication)

    manifest_element = package.find(f"{OPF_NS}manifest")
    check(manifest_element is not None, "package has no manifest")
    manifest_items = manifest_element.findall(f"{OPF_NS}item")
    ids = [item.attrib.get("id", "") for item in manifest_items]
    check(all(ids), "manifest item id must not be empty")
    check(len(ids) == len(set(ids)), "duplicate manifest id")
    manifest: dict[str, str] = {}
    for item in manifest_items:
        item_id = item.attrib["id"]
        href = item.attrib.get("href", "")
        media_type = item.attrib.get("media-type", "")
        check(media_type != "", f"manifest item has no media type: {item_id}")
        check("\\" not in href, f"manifest item uses a non-POSIX href: {item_id}")
        target, fragment = target_path(package_path, href)
        check(":" not in href and not href.startswith("/"), f"invalid manifest href: {item_id}")
        check(not fragment, f"manifest href must not contain a fragment: {item_id}")
        check(
            target not in {MIMETYPE, CONTAINER_PATH, package_path},
            f"manifest item collides with container metadata: {item_id}",
        )
        check(target not in manifest.values(), f"duplicate manifest resource: {target}")
        manifest[item_id] = target
    archive_names = set(archive.namelist())
    package_dir = posixpath.dirname(package_path)
    paths = set(manifest.values())
    for path in paths:
        check(path in archive_names, f"manifest resource is missing: {path}")
    expected_names = {MIMETYPE, CONTAINER_PATH, package_path} | paths
    check(archive_names == expected_names, "undeclared or unpacked EPUB resource")
    nav_items = [item for item in manifest_items if "nav" in item.attrib.get("properties", "").split()]
    check(len(nav_items) == 1, "manifest must contain exactly one navigation document")
    nav_path = manifest[nav_items[0].attrib["id"]]
    check(nav_path in parsed, f"navigation document is not parseable: {nav_path}")
    images = [
        item
        for item in manifest_items
        if item.attrib.get("media-type", "").startswith("image/")
        and "cover-image" not in item.attrib.get("properties", "").split()
    ]
    check(len(images) == visual_count, "manifest image count does not match reviewed visuals")
    check(all(item.attrib.get("media-type") == "image/png" for item in images), "non-PNG visual")
    cover_items = [
        item
        for item in manifest_items
        if "cover-image" in item.attrib.get("properties", "").split()
    ]
    cover_document_path = _validate_cover(
        archive,
        parsed,
        package_path,
        manifest,
        manifest_items,
        package,
        publication,
        cover_items,
        archive_names=archive_names,
    )
    spine_ids = [
        item.attrib.get("idref", "")
        for item in package.findall(f"{OPF_NS}spine/{OPF_NS}itemref")
    ]
    check(all(item_id in manifest for item_id in spine_ids), "spine references missing manifest id")
    spine_element = package.find(f"{OPF_NS}spine")
    check(spine_element is not None, "package has no spine")
    spine_paths = [manifest[item_id] for item_id in spine_ids]
    validate_navigation(
        archive, parsed, nav_path, spine_paths, archive_names=archive_names
    )
    if publication.cover is not None and publication.cover.visible:
        linear_ids = [
            item.attrib.get("idref", "")
            for item in spine_element.findall(f"{OPF_NS}itemref")
            if item.attrib.get("linear", "yes") != "no"
        ]
        check(
            cover_document_path is not None
            and linear_ids
            and linear_ids[0] in manifest
            and manifest[linear_ids[0]] == cover_document_path,
            "visible cover.xhtml must be the first linear spine item",
        )
    return spine_paths, manifest, {manifest[item.attrib["id"]] for item in images}


def expected_visuals(
    config: dict[str, Any], manifest: dict[str, Any]
) -> list[NormalizedVisual]:
    pages = {int(page["page"]): page for page in manifest["pages"]}
    return normalize_visuals(config, pages)


def validate_documents(
    archive: zipfile.ZipFile,
    parsed: dict[str, ET.Element],
    spine_paths: list[str],
    config: dict[str, Any],
    manifest: dict[str, Any],
    visuals: list[NormalizedVisual],
    visual_asset_paths: set[str],
    output_txt_path: Path,
    cover_document_path: str | None,
) -> str:
    archive_names = set(archive.namelist())
    body_parts: list[str] = []
    figures: dict[str, tuple[str, ET.Element]] = {}
    for path in spine_paths:
        check(path in parsed, f"spine XHTML is not parseable: {path}")
        root = parsed[path]
        body = root.find(f"{XHTML_NS}body")
        check(body is not None, f"XHTML has no body: {path}")
        if path == cover_document_path:
            continue
        body_parts.append("".join(body.itertext()))
        for figure in root.findall(f".//{XHTML_NS}figure"):
            figure_id = figure.attrib.get("id", "")
            check(figure_id not in figures, f"duplicate figure id: {figure_id}")
            figures[figure_id] = (path, figure)

    check(set(figures) == {visual.id for visual in visuals}, "figure set mismatch")
    page_map = {int(page["page"]): page for page in manifest["pages"]}
    for visual in visuals:
        figure_path, figure = figures[visual.id]
        classes = figure.attrib.get("class", "").split()
        check("visual" in classes and visual.kind in classes, f"wrong kind: {visual.id}")
        caption = figure.find(f"{XHTML_NS}figcaption")
        check(compact(element_text(caption)) == compact(visual.caption), f"caption mismatch: {visual.id}")
        image = figure.find(f"{XHTML_NS}img")
        check(image is not None, f"missing image element: {visual.id}")
        check(image.attrib.get("alt") == visual.caption, f"alt text mismatch: {visual.id}")
        source_path, _ = target_path(figure_path, image.attrib.get("src", ""))
        check(source_path in archive_names, f"missing image data: {visual.id}")
        check(source_path in visual_asset_paths, f"visual image is not a declared visual asset: {visual.id}")
        data = archive.read(source_path)
        check(len(data) >= 1000, f"image is empty or implausibly small: {visual.id}")
        try:
            with Image.open(io.BytesIO(data)) as source:
                width, height = source.size
                image_format = source.format
                source.verify()
        except Exception as error:
            raise ValidationError(f"invalid image {visual.id}: {error}") from error
        check(image_format == "PNG" and width >= 200 and height >= 60, f"bad image dimensions: {visual.id}")
        with Image.open(page_map[visual.page]["image"]) as page_image:
            dpi_scale = 1.0
            raw_visual_dpi = config.get("visual_dpi")
            raw_manifest_dpi = manifest.get("dpi", 180)
            if (
                isinstance(raw_visual_dpi, int)
                and not isinstance(raw_visual_dpi, bool)
                and raw_visual_dpi > 0
                and isinstance(raw_manifest_dpi, (int, float))
                and raw_manifest_dpi > 0
                and raw_visual_dpi > raw_manifest_dpi
            ):
                dpi_scale = raw_visual_dpi / float(raw_manifest_dpi)
            check(
                width < page_image.width * dpi_scale * 0.95
                or height < page_image.height * dpi_scale * 0.95,
                f"page-sized image is forbidden: {visual.id}",
            )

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
    compact_body = compact(body_text)
    check(compact_body == compact(output_txt_path.read_text(encoding="utf-8")), "TXT and EPUB body differ")
    for item in config.get("text_checks", []):
        expected = item if isinstance(item, str) else item["contains"]
        check(compact(expected) in compact_body, f"required searchable text is missing: {expected}")
    for forbidden in config.get("forbidden_text", []):
        check(compact(forbidden) not in compact_body, f"forbidden OCR leakage found: {forbidden}")
    return body_text


def validate_candidate_coverage(config: dict[str, Any], config_dir: Path) -> None:
    inspection_path = config.get("inspection")
    if not inspection_path:
        return
    inspection = json.loads(_resolved_path(inspection_path, config_dir, "inspection").read_text(encoding="utf-8"))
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


def main() -> int:
    args = parse_args()
    if args.skip_external and args.require_epubcheck:
        print("FAIL: --skip-external cannot be combined with --require-epubcheck")
        return 1
    try:
        loaded, _pages = _load_inputs(args.config)
        if args.external_report is not None:
            _validate_external_report_path(args.external_report, loaded.protected_paths)
        config = loaded.config
        manifest = loaded.manifest
        epub_path = _resolved_path(config.get("output_epub"), loaded.config_path.parent, "output_epub")
        output_txt_path = _resolved_path(config.get("output_txt"), loaded.config_path.parent, "output_txt")
        visuals = expected_visuals(config, manifest)
        with zipfile.ZipFile(epub_path) as archive:
            archive_names = set(archive.namelist())
            package_path, package, parsed = parse_archive(archive)
            spine_paths, manifest_paths, visual_asset_paths = validate_package(
                archive,
                package_path,
                package,
                parsed,
                loaded.publication,
                len(visuals),
            )
            manifest_items = package.findall(f"{OPF_NS}manifest/{OPF_NS}item")
            _validate_manifest_references(
                archive,
                parsed,
                manifest_paths,
                manifest_items,
                archive_names=archive_names,
            )
            cover_document_path = (
                posixpath.join(posixpath.dirname(package_path), "cover.xhtml")
                if loaded.publication.cover is not None
                and loaded.publication.cover.visible
                else None
            )
            body_text = validate_documents(
                archive,
                parsed,
                spine_paths,
                config,
                manifest,
                visuals,
                visual_asset_paths,
                output_txt_path,
                cover_document_path,
            )
        validate_candidate_coverage(config, loaded.config_path.parent)
        sample_count = validate_text_samples(body_text, config, manifest)
        if args.skip_external:
            external_report = None
        else:
            external_report = run_external_validation(
                epub_path,
                java=args.java,
                epubcheck_jar=args.epubcheck_jar,
                report_path=args.external_report,
                require_epubcheck=args.require_epubcheck,
            )
    except (
        ValidationError,
        KeyError,
        OSError,
        RuntimeError,
        TypeError,
        UnicodeError,
        ValueError,
        ValidationInputError,
        zipfile.BadZipFile,
    ) as error:
        print(f"FAIL: {error}")
        return 1
    print(
        f"PASS: EPUB structure, searchable text, {len(visuals)} visuals, candidate coverage, "
        f"{sample_count} sampled pages; internal checks passed"
    )
    if external_report is None:
        print(
            "WARN: external validation skipped (--skip-external); "
            "not complete EPUB 3 validation"
        )
    elif external_report.status == "pass":
        print("PASS: external validation completed")
    elif external_report.blocking:
        print("FAIL: external validation reported a tool failure")
        return 1
    else:
        print(
            "WARN: external validation was skipped/degraded; "
            "this is not complete EPUB 3 validation"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
