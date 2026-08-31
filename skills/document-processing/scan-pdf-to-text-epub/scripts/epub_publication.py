from __future__ import annotations

import io
import math
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

from PIL import Image


UTC_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:")


@dataclass(frozen=True)
class Contributor:
    name: str
    role: str | None = None
    file_as: str | None = None


@dataclass(frozen=True)
class CoverAsset:
    filename: str
    media_type: str
    data: bytes
    alt: str
    visible: bool


@dataclass(frozen=True)
class Publication:
    title: str
    language: str
    creator: str | None
    publisher: str | None
    date: str | None
    identifier: str
    modified_utc: str
    isbn: str | None
    source_identifier: str | None
    contributors: tuple[Contributor, ...]
    cover: CoverAsset | None = None


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value.strip()


def _optional_text(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    return _text(value, field)


def _validate_identifier(value: Any, field: str) -> str:
    identifier = _text(value, field)
    if any(ord(character) < 32 or ord(character) == 127 for character in identifier):
        raise ValueError(f"{field} contains a control character")
    parsed = urlsplit(identifier)
    if not parsed.scheme:
        raise ValueError(f"{field} must be an absolute URI")
    if parsed.scheme.lower() == "file":
        raise ValueError(f"{field} must not be a file URI")
    if WINDOWS_DRIVE.match(identifier) or "\\" in identifier:
        raise ValueError(f"{field} must be an absolute URI, not a Windows path")
    if any(character.isspace() for character in identifier):
        raise ValueError(f"{field} must not contain whitespace")
    if parsed.scheme.lower() in {"http", "https"} and not parsed.netloc:
        raise ValueError(f"{field} has no HTTP authority")
    if parsed.scheme.lower() == "urn" and not parsed.path:
        raise ValueError(f"{field} has no URN namespace or value")
    return identifier


def _normalize_isbn(value: Any, field: str) -> str:
    raw = _text(value, field)
    if raw.lower().startswith("urn:isbn:"):
        raw = raw[9:]
    compact = re.sub(r"[ -]", "", raw).upper()
    if len(compact) == 13 and compact.isdigit():
        expected = sum(
            int(digit) * (1 if index % 2 == 0 else 3)
            for index, digit in enumerate(compact[:12])
        )
        if (10 - expected % 10) % 10 != int(compact[-1]):
            raise ValueError(f"{field} has an invalid ISBN-13 check digit")
    elif len(compact) == 10 and compact[:9].isdigit() and re.fullmatch(r"[0-9X]", compact[-1]):
        expected = sum((10 - index) * int(digit) for index, digit in enumerate(compact[:9]))
        expected += 10 if compact[-1] == "X" else int(compact[-1])
        if expected % 11:
            raise ValueError(f"{field} has an invalid ISBN-10 check digit")
    else:
        raise ValueError(f"{field} must be a valid ISBN-10 or ISBN-13")
    return f"urn:isbn:{compact}"


def isbn_onix_identifier_type(isbn: str) -> str:
    """Return the ONIX codelist 5 type for a normalized ISBN identifier."""
    prefix = "urn:isbn:"
    if not isinstance(isbn, str) or not isbn.startswith(prefix):
        raise ValueError(
            "isbn_onix_identifier_type requires a normalized urn:isbn value"
        )
    compact = isbn[len(prefix) :]
    if len(compact) == 10 and compact[:9].isdigit() and re.fullmatch(
        r"[0-9X]", compact[-1]
    ):
        return "02"
    if len(compact) == 13 and compact.isdigit():
        return "15"
    raise ValueError(
        "isbn_onix_identifier_type requires a normalized urn:isbn value "
        "with an ISBN-10 or ISBN-13 payload"
    )


def _validate_modified(value: Any) -> str:
    modified = _text(value, "publication.modified_utc")
    if not UTC_TIMESTAMP.fullmatch(modified):
        raise ValueError(
            "publication.modified_utc must use YYYY-MM-DDThh:mm:ssZ in UTC"
        )
    try:
        datetime.strptime(modified, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as error:
        raise ValueError(f"publication.modified_utc is not a valid UTC timestamp: {modified}") from error
    return modified


def _resolve_local_path(value: Any, base_dir: Path, field: str) -> Path:
    raw = _text(value, field)
    parsed = urlsplit(raw)
    if parsed.scheme and not WINDOWS_DRIVE.match(raw):
        raise ValueError(f"{field} must be a local path, not a URL")
    path = Path(raw)
    if not path.is_absolute():
        path = base_dir / path
    return path.resolve()


def _page_path(page: Mapping[str, Any], manifest_dir: Path, field: str) -> Path:
    if "image" not in page:
        raise ValueError(f"manifest page is missing image for {field}")
    return _resolve_local_path(page["image"], manifest_dir, field)


def _cover_crop(source: Mapping[str, Any], page: Mapping[str, Any], image_path: Path) -> bytes:
    raw_crop = source.get("crop")
    if not isinstance(raw_crop, list) or len(raw_crop) != 4:
        raise ValueError("publication.cover.source.crop must contain four numbers")
    try:
        crop = [float(value) for value in raw_crop]
        pdf_width = float(page["pdf_width"])
        pdf_height = float(page["pdf_height"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("publication cover page dimensions must be numeric") from error
    if not all(math.isfinite(value) for value in (*crop, pdf_width, pdf_height)):
        raise ValueError("publication cover crop must contain finite numbers")
    left, top, right, bottom = crop
    if pdf_width <= 0 or pdf_height <= 0 or not (0 <= left < right <= pdf_width):
        raise ValueError("publication.cover.source.crop is outside the PDF page")
    if not (0 <= top < bottom <= pdf_height):
        raise ValueError("publication.cover.source.crop is outside the PDF page")
    try:
        with Image.open(image_path) as source_image:
            source_image.load()
            scale_x = source_image.width / pdf_width
            scale_y = source_image.height / pdf_height
            pixel_crop = (
                round(left * scale_x),
                round(top * scale_y),
                round(right * scale_x),
                round(bottom * scale_y),
            )
            if pixel_crop[2] <= pixel_crop[0] or pixel_crop[3] <= pixel_crop[1]:
                raise ValueError("publication cover crop is too small after raster conversion")
            cropped = source_image.convert("RGB").crop(pixel_crop)
            output = io.BytesIO()
            cropped.save(output, format="PNG", optimize=False, compress_level=9)
            return output.getvalue()
    except ValueError:
        raise
    except (OSError, AttributeError) as error:
        raise ValueError(f"could not read publication cover page image: {image_path}") from error


def _file_cover(path: Path) -> tuple[str, str, bytes]:
    try:
        data = path.read_bytes()
        with Image.open(io.BytesIO(data)) as image:
            image_format = image.format
            image.verify()
    except (OSError, ValueError) as error:
        raise ValueError(f"publication.cover.source.path is not a readable image: {path}") from error
    if image_format == "PNG":
        return "cover.png", "image/png", data
    if image_format == "JPEG":
        return "cover.jpg", "image/jpeg", data
    raise ValueError("publication.cover.source.path must contain a PNG or JPEG image")


def _normalize_cover(
    value: Any,
    *,
    title: str,
    config_dir: Path,
    manifest_dir: Path,
    manifest: Mapping[str, Any],
) -> CoverAsset:
    if not isinstance(value, Mapping):
        raise ValueError("publication.cover must be an object")
    source = value.get("source")
    if not isinstance(source, Mapping):
        raise ValueError("publication.cover.source must be an object")
    kind = source.get("kind")
    if kind == "page":
        page_number = source.get("page")
        if not isinstance(page_number, int) or isinstance(page_number, bool):
            raise ValueError("publication.cover.source.page must be an integer")
        pages = manifest.get("pages")
        if not isinstance(pages, list):
            raise ValueError("manifest.pages is required for a page cover")
        page = next((item for item in pages if item.get("page") == page_number), None)
        if not isinstance(page, Mapping):
            raise ValueError(f"publication.cover.source.page does not exist: {page_number}")
        image_path = _page_path(page, manifest_dir, "publication.cover.source.page image")
        data = _cover_crop(source, page, image_path)
        filename = "cover.png"
        media_type = "image/png"
    elif kind == "file":
        image_path = _resolve_local_path(
            source.get("path"), config_dir, "publication.cover.source.path"
        )
        filename, media_type, data = _file_cover(image_path)
    else:
        raise ValueError("publication.cover.source.kind must be 'page' or 'file'")

    visible = value.get("visible", True)
    if not isinstance(visible, bool):
        raise ValueError("publication.cover.visible must be a boolean")
    alt = value.get("alt", f"{title}封面")
    alt = _text(alt, "publication.cover.alt")
    return CoverAsset(filename, media_type, data, alt, visible)


def normalize_publication(
    config: Mapping[str, Any],
    manifest: Mapping[str, Any],
    *,
    config_dir: Path,
    manifest_dir: Path | None = None,
) -> Publication:
    metadata = config.get("metadata")
    if not isinstance(metadata, Mapping):
        raise ValueError("metadata must be an object")
    title = _text(metadata.get("title"), "metadata.title")
    language = _text(metadata.get("language", "zh-CN"), "metadata.language")
    creator = _optional_text(metadata.get("creator"), "metadata.creator")
    publisher = _optional_text(metadata.get("publisher"), "metadata.publisher")
    date = _optional_text(metadata.get("date"), "metadata.date")

    raw_publication = config.get("publication")
    if not isinstance(raw_publication, Mapping):
        raise ValueError(
            "publication is required; add publication.identifier and publication.modified_utc"
        )
    identifier = _validate_identifier(
        raw_publication.get("identifier"), "publication.identifier"
    )
    modified_utc = _validate_modified(raw_publication.get("modified_utc"))
    isbn = (
        _normalize_isbn(raw_publication["isbn"], "publication.isbn")
        if "isbn" in raw_publication
        else None
    )
    source_identifier = (
        _validate_identifier(
            raw_publication["source_identifier"], "publication.source_identifier"
        )
        if "source_identifier" in raw_publication
        else None
    )

    raw_contributors = raw_publication.get("contributors", [])
    if not isinstance(raw_contributors, list):
        raise ValueError("publication.contributors must be a list")
    contributors: list[Contributor] = []
    for index, raw_contributor in enumerate(raw_contributors, start=1):
        field = f"publication.contributors[{index - 1}]"
        if not isinstance(raw_contributor, Mapping):
            raise ValueError(f"{field} must be an object")
        role = _optional_text(raw_contributor.get("role"), f"{field}.role")
        if role is not None and not re.fullmatch(r"[a-z]{3}", role):
            raise ValueError(f"{field}.role must be a three-letter lowercase MARC relator code")
        file_as = _optional_text(raw_contributor.get("file_as"), f"{field}.file_as")
        contributors.append(
            Contributor(
                _text(raw_contributor.get("name"), f"{field}.name"),
                role,
                file_as,
            )
        )

    cover = None
    if "cover" in raw_publication and raw_publication["cover"] is not None:
        cover = _normalize_cover(
            raw_publication["cover"],
            title=title,
            config_dir=config_dir,
            manifest_dir=manifest_dir or config_dir,
            manifest=manifest,
        )
    return Publication(
        title,
        language,
        creator,
        publisher,
        date,
        identifier,
        modified_utc,
        isbn,
        source_identifier,
        tuple(contributors),
        cover,
    )
