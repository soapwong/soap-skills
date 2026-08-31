from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest
from PIL import Image

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
BUILD_SCRIPT = (
    REPO_ROOT
    / "skills"
    / "document-processing"
    / "scan-pdf-to-text-epub"
    / "scripts"
    / "build_epub.py"
)
OPF = "{http://www.idpf.org/2007/opf}"
DC = "{http://purl.org/dc/elements/1.1/}"
def _jpeg_fixture() -> bytes:
    stream = io.BytesIO()
    Image.new("RGB", (2, 2), (12, 34, 56)).save(
        stream, format="JPEG", quality=95, subsampling=0, optimize=False
    )
    return stream.getvalue()


JPEG_FIXTURE = _jpeg_fixture()

if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

if str(BUILD_SCRIPT.parent) not in sys.path:
    sys.path.insert(0, str(BUILD_SCRIPT.parent))

from epub_publication import isbn_onix_identifier_type
from support.end_to_end_book import EndToEndBook, create_end_to_end_book


def _runtime_python() -> str:
    for variable in ("SCAN_PDF_EPUB_PYTHON", "PYTHON"):
        value = os.environ.get(variable)
        if value:
            return value
    return sys.executable


def _run_build(book: EndToEndBook) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_runtime_python(), str(BUILD_SCRIPT), str(book.config)],
        cwd=REPO_ROOT,
        capture_output=True,
        check=False,
        encoding="utf-8",
        errors="replace",
        text=True,
    )


def _write_config(book: EndToEndBook, config: dict[str, object]) -> None:
    book.config.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


@pytest.mark.parametrize(
    "isbn",
    ["9780306406157", "0306406152", "978-0306406157", "urn:isbn:030640615"],
)
def test_isbn_onix_identifier_type_requires_normalized_urn_isbn(isbn: str) -> None:
    with pytest.raises(ValueError, match="normalized urn:isbn"):
        isbn_onix_identifier_type(isbn)


def test_explicit_publication_metadata_is_reproducible_in_final_epub(
    tmp_path: Path,
) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    config = json.loads(book.config.read_text(encoding="utf-8"))
    config["publication"] = {
        "identifier": "urn:uuid:aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
        "modified_utc": "2026-08-30T00:00:00Z",
        "isbn": "9780306406157",
        "source_identifier": "urn:isbn:9780131103627",
        "contributors": [
            {"name": "测试译者", "role": "trl", "file_as": "测试译者"}
        ],
    }
    _write_config(book, config)

    first = _run_build(book)
    assert first.returncode == 0, first.stdout + first.stderr
    first_bytes = book.output_epub.read_bytes()
    second = _run_build(book)
    assert second.returncode == 0, second.stdout + second.stderr
    assert book.output_epub.read_bytes() == first_bytes

    with zipfile.ZipFile(book.output_epub) as archive:
        infos = archive.infolist()
        assert infos[0].filename == "mimetype"
        assert infos[0].compress_type == zipfile.ZIP_STORED
        assert all(info.date_time == (1980, 1, 1, 0, 0, 0) for info in infos)
        assert all(info.extra == b"" and info.comment == b"" for info in infos)
        package = ET.fromstring(archive.read("EPUB/package.opf"))

    assert package.attrib["unique-identifier"] == "bookid"
    metadata = package.find(f"{OPF}metadata")
    assert metadata is not None
    identifier = metadata.find(f"{DC}identifier[@id='bookid']")
    assert identifier is not None
    assert identifier.text == "urn:uuid:aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    assert metadata.findall(f"{OPF}meta[@property='dcterms:modified']") == [
        metadata.find(f"{OPF}meta[@property='dcterms:modified']")
    ]
    modified = metadata.find(f"{OPF}meta[@property='dcterms:modified']")
    assert modified is not None
    assert modified.text == "2026-08-30T00:00:00Z"

    isbn = metadata.find(f"{DC}identifier[@id='isbn']")
    assert isbn is not None
    assert isbn.text == "urn:isbn:9780306406157"
    isbn_type = metadata.find(
        f"{OPF}meta[@refines='#isbn'][@property='identifier-type']"
    )
    assert isbn_type is not None
    assert isbn_type.attrib["scheme"] == "onix:codelist5"
    assert isbn_type.text == "15"
    source = metadata.find(f"{DC}source")
    assert source is not None
    assert source.text == "urn:isbn:9780131103627"
    contributor = metadata.find(f"{DC}contributor[@id='contributor-001']")
    assert contributor is not None
    assert contributor.text == "测试译者"
    role = metadata.find(
        f"{OPF}meta[@refines='#contributor-001'][@property='role']"
    )
    assert role is not None
    assert role.attrib["scheme"] == "marc:relators"
    assert role.text == "trl"
    file_as = metadata.find(
        f"{OPF}meta[@refines='#contributor-001'][@property='file-as']"
    )
    assert file_as is not None
    assert file_as.text == "测试译者"


@pytest.mark.parametrize("missing", ["identifier", "modified_utc"])
def test_publication_required_fields_fail_before_build(
    tmp_path: Path, missing: str
) -> None:
    book = create_end_to_end_book(tmp_path / missing)
    config = json.loads(book.config.read_text(encoding="utf-8"))
    config["publication"].pop(missing)
    _write_config(book, config)

    result = _run_build(book)

    assert result.returncode != 0
    output = result.stdout + result.stderr
    assert f"publication.{missing}" in output
    assert "Traceback" not in output


def test_legacy_geometry_requires_publication_migration_without_rewriting_config(
    tmp_path: Path,
) -> None:
    book = create_end_to_end_book(tmp_path / "legacy-geometry")
    config = json.loads(book.config.read_text(encoding="utf-8"))
    config.pop("publication")
    _write_config(book, config)

    missing_publication = _run_build(book)

    assert missing_publication.returncode != 0
    output = missing_publication.stdout + missing_publication.stderr
    assert "publication.identifier" in output
    assert "publication.modified_utc" in output
    assert "Traceback" not in output

    config["publication"] = {
        "identifier": "urn:uuid:bbbbbbbb-cccc-4ddd-8eee-ffffffffffff",
        "modified_utc": "2026-08-30T00:00:00Z",
    }
    _write_config(book, config)
    config_before_build = book.config.read_bytes()

    compatible_build = _run_build(book)

    assert compatible_build.returncode == 0, compatible_build.stdout + compatible_build.stderr
    assert book.config.read_bytes() == config_before_build
    persisted = json.loads(book.config.read_text(encoding="utf-8"))
    assert persisted["schema_version"] == 1
    assert persisted["visuals"][0]["region"] == [300, 520]
    assert "text_exclusion_boxes" not in persisted["visuals"][0]


def test_page_cover_allows_full_page_and_is_first_linear_spine_item(
    tmp_path: Path,
) -> None:
    book = create_end_to_end_book(tmp_path / "page-cover")
    manifest = json.loads(book.manifest.read_text(encoding="utf-8"))
    for page in manifest["pages"]:
        page.pop("pdf_width", None)
        page.pop("pdf_height", None)
    book.manifest.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    config = json.loads(book.config.read_text(encoding="utf-8"))
    config["publication"]["cover"] = {
        "source": {"kind": "page", "page": 1, "crop": [0, 0, 600, 800]}
    }
    _write_config(book, config)

    result = _run_build(book)

    assert result.returncode == 0, result.stdout + result.stderr
    with zipfile.ZipFile(book.output_epub) as archive:
        names = set(archive.namelist())
        package = ET.fromstring(archive.read("EPUB/package.opf"))
        cover_xhtml = ET.fromstring(archive.read("EPUB/cover.xhtml"))
        cover_data = archive.read("EPUB/images/cover.png")
        archive_bytes = b"".join(archive.read(name) for name in names)

    cover_items = package.findall(
        f"{OPF}manifest/{OPF}item[@properties='cover-image']"
    )
    assert len(cover_items) == 1
    cover_item = cover_items[0]
    assert cover_item.attrib["id"] == "cover-image"
    assert cover_item.attrib["href"] == "images/cover.png"
    assert cover_item.attrib["media-type"] == "image/png"
    assert "EPUB/cover.xhtml" in names
    cover_image = cover_xhtml.find("{http://www.w3.org/1999/xhtml}body/{http://www.w3.org/1999/xhtml}img")
    assert cover_image is not None
    assert cover_image.attrib["src"] == "images/cover.png"
    assert cover_image.attrib["alt"] == "最小端到端测试封面"

    first_spine = package.find(f"{OPF}spine/{OPF}itemref")
    assert first_spine is not None
    assert first_spine.attrib["idref"] == "cover"
    assert cover_data[:8] == b"\x89PNG\r\n\x1a\n"
    assert int.from_bytes(cover_data[16:20], "big") == 600
    assert int.from_bytes(cover_data[20:24], "big") == 800
    assert str(book.root).encode() not in archive_bytes


@pytest.mark.parametrize(
    ("image_format", "source_name", "expected_filename", "expected_media_type"),
    [
        ("PNG", "cover.jpg", "cover.png", "image/png"),
        ("JPEG", "cover.png", "cover.jpg", "image/jpeg"),
    ],
)
def test_file_cover_uses_actual_png_or_jpeg_bytes(
    tmp_path: Path,
    image_format: str,
    source_name: str,
    expected_filename: str,
    expected_media_type: str,
) -> None:
    book = create_end_to_end_book(tmp_path / image_format.lower())
    source_path = book.root / source_name
    source_path.write_bytes(
        book.page_images[0].read_bytes() if image_format == "PNG" else JPEG_FIXTURE
    )

    config = json.loads(book.config.read_text(encoding="utf-8"))
    config["publication"]["cover"] = {
        "source": {"kind": "file", "path": source_name}
    }
    _write_config(book, config)

    result = _run_build(book)

    assert result.returncode == 0, result.stdout + result.stderr
    with zipfile.ZipFile(book.output_epub) as archive:
        package = ET.fromstring(archive.read("EPUB/package.opf"))
        names = set(archive.namelist())
        cover_item = package.find(
            f"{OPF}manifest/{OPF}item[@properties='cover-image']"
        )
        assert cover_item is not None
        assert cover_item.attrib["href"] == f"images/{expected_filename}"
        assert cover_item.attrib["media-type"] == expected_media_type
        assert f"EPUB/images/{expected_filename}" in names
        assert source_name.encode() not in archive.read("EPUB/package.opf")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("identifier", "bare-publication-id"),
        ("identifier", r"C:\\outside\\publication-id"),
        ("identifier", "C:publication-id"),
        ("source_identifier", "bare-source-id"),
        ("source_identifier", "file:///outside/source"),
    ],
)
def test_publication_identifiers_must_be_absolute_non_file_uris(
    tmp_path: Path, field: str, value: str
) -> None:
    book = create_end_to_end_book(tmp_path / field.replace("_", "-"))
    config = json.loads(book.config.read_text(encoding="utf-8"))
    config["publication"][field] = value
    _write_config(book, config)

    result = _run_build(book)

    assert result.returncode != 0
    assert f"publication.{field}" in result.stdout + result.stderr
    assert "Traceback" not in result.stdout + result.stderr


def test_valid_isbn10_is_normalized_into_current_publication_identifier(
    tmp_path: Path,
) -> None:
    book = create_end_to_end_book(tmp_path / "isbn10-valid")
    config = json.loads(book.config.read_text(encoding="utf-8"))
    config["publication"]["isbn"] = "0-306-40615-2"
    _write_config(book, config)

    result = _run_build(book)

    assert result.returncode == 0, result.stdout + result.stderr
    with zipfile.ZipFile(book.output_epub) as archive:
        package = ET.fromstring(archive.read("EPUB/package.opf"))
    metadata = package.find(f"{OPF}metadata")
    assert metadata is not None
    isbn = metadata.find(f"{DC}identifier[@id='isbn']")
    assert isbn is not None
    assert isbn.text == "urn:isbn:0306406152"
    isbn_type = metadata.find(
        f"{OPF}meta[@refines='#isbn'][@property='identifier-type']"
    )
    assert isbn_type is not None
    assert isbn_type.attrib["scheme"] == "onix:codelist5"
    assert isbn_type.text == "02"


def test_invalid_isbn10_and_marc_role_are_rejected_without_traceback(
    tmp_path: Path,
) -> None:
    book = create_end_to_end_book(tmp_path / "invalid-isbn10")
    config = json.loads(book.config.read_text(encoding="utf-8"))
    config["publication"]["isbn"] = "0-306-40615-3"
    config["publication"]["contributors"] = [{"name": "测试译者", "role": "TRL"}]
    _write_config(book, config)

    invalid_isbn = _run_build(book)

    assert invalid_isbn.returncode != 0
    assert "publication.isbn" in invalid_isbn.stdout + invalid_isbn.stderr
    assert "Traceback" not in invalid_isbn.stdout + invalid_isbn.stderr

    config["publication"]["isbn"] = "9780306406157"
    config["publication"]["contributors"][0]["role"] = "TRL"
    _write_config(book, config)
    invalid_role = _run_build(book)

    assert invalid_role.returncode != 0
    assert "publication.contributors[0].role" in invalid_role.stdout + invalid_role.stderr
    assert "Traceback" not in invalid_role.stdout + invalid_role.stderr


def test_empty_optional_metadata_is_accepted_as_missing_metadata(
    tmp_path: Path,
) -> None:
    book = create_end_to_end_book(tmp_path / "empty-metadata")
    config = json.loads(book.config.read_text(encoding="utf-8"))
    config["metadata"].update(creator="", publisher="", date="")
    _write_config(book, config)

    result = _run_build(book)

    assert result.returncode == 0, result.stdout + result.stderr
    with zipfile.ZipFile(book.output_epub) as archive:
        package = ET.fromstring(archive.read("EPUB/package.opf"))
    metadata = package.find(f"{OPF}metadata")
    assert metadata is not None
    assert metadata.find(f"{DC}creator") is None
    assert metadata.find(f"{DC}publisher") is None
    assert metadata.find(f"{DC}date") is None
