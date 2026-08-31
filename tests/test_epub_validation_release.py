from __future__ import annotations

import hashlib
import json
import os
import shlex
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
SCRIPTS_DIR = (
    REPO_ROOT
    / "skills"
    / "document-processing"
    / "scan-pdf-to-text-epub"
    / "scripts"
)
BUILD_SCRIPT = SCRIPTS_DIR / "build_epub.py"
VALIDATE_SCRIPT = SCRIPTS_DIR / "validate_epub.py"
OPF_NS = "{http://www.idpf.org/2007/opf}"

if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from support.end_to_end_book import EndToEndBook, create_end_to_end_book


def _runtime_python() -> str:
    for variable in ("SCAN_PDF_EPUB_PYTHON", "PYTHON"):
        value = os.environ.get(variable)
        if value:
            return value
    return sys.executable


def _run(script: Path, book: EndToEndBook, *arguments: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_runtime_python(), str(script), str(book.config), *arguments],
        cwd=REPO_ROOT,
        capture_output=True,
        check=False,
        encoding="utf-8",
        errors="replace",
        env=env,
        text=True,
    )


def _run_build(book: EndToEndBook) -> subprocess.CompletedProcess[str]:
    return _run(BUILD_SCRIPT, book)


def _run_validate(
    book: EndToEndBook,
    *arguments: str,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return _run(VALIDATE_SCRIPT, book, *arguments, env=env)


def _read_config(book: EndToEndBook) -> dict[str, object]:
    return json.loads(book.config.read_text(encoding="utf-8"))


def _write_config(book: EndToEndBook, config: dict[str, object]) -> None:
    book.config.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _write_fake_java(
    root: Path,
    *,
    exit_code: int = 0,
    counts: dict[str, int] | None = None,
) -> Path:
    payload = {
        "checker": {
            "checkerVersion": "5.3.0",
            "nFatal": 0,
            "nError": 0,
            "nWarning": 0,
            "nUsage": 0,
            **(counts or {}),
        }
    }
    root.mkdir(parents=True, exist_ok=True)
    helper = root / "fake-java.py"
    helper.write_text(
        "import json\n"
        "import sys\n"
        "from pathlib import Path\n"
        "report = Path(sys.argv[sys.argv.index('--json') + 1])\n"
        "if '--failonwarnings' not in sys.argv:\n"
        "    raise SystemExit(91)\n"
        f"report.write_text({json.dumps(json.dumps(payload))}, encoding='utf-8')\n"
        f"raise SystemExit({exit_code})\n",
        encoding="ascii",
    )
    if os.name == "nt":
        executable = root / "fake-java.cmd"
        executable.write_text(
            "@echo off\n"
            f'"{sys.executable}" "{helper}" %*\n'
            "exit /b %errorlevel%\n",
            encoding="ascii",
        )
    else:
        executable = root / "fake-java"
        executable.write_text(
            "#!/bin/sh\n"
            f"exec {shlex.quote(sys.executable)} {shlex.quote(str(helper))} \"$@\"\n",
            encoding="ascii",
        )
        executable.chmod(0o755)
    return executable


def _write_fake_ebooklib(root: Path) -> Path:
    package = root / "ebooklib"
    package.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text(
        "ITEM_DOCUMENT = 1\n"
        "ITEM_IMAGE = 2\n"
        "__version__ = '0.20-fixture'\n",
        encoding="ascii",
    )
    (package / "epub.py").write_text(
        "import zipfile\n"
        "\n"
        "class _Document:\n"
        "    def __init__(self, item_id, content, properties=()):\n"
        "        self.id = item_id\n"
        "        self._content = content\n"
        "        self.properties = list(properties)\n"
        "\n"
        "    def get_id(self):\n"
        "        return self.id\n"
        "\n"
        "    def get_content(self):\n"
        "        return self._content\n"
        "\n"
        "class _Image:\n"
        "    def get_content(self):\n"
        "        return b'fixture-image-bytes'\n"
        "\n"
        "class _Book:\n"
        "    spine = [('doc-001', 'yes')]\n"
        "\n"
        "    def get_items_of_type(self, item_type):\n"
        "        if item_type == 1:\n"
        "            return [\n"
        "                _Document(\n"
        "                    'nav-001',\n"
        "                    b'<html xmlns=\"http://www.w3.org/1999/xhtml\" '\n"
        "                    b'xmlns:epub=\"http://www.idpf.org/2007/ops\"><body>'\n"
        "                    b'<nav epub:type=\"toc\"><ol><li><a href=\"content.xhtml\">'\n"
        "                    b'Content</a></li></ol></nav></body></html>',\n"
        "                    ['nav'],\n"
        "                ),\n"
        "                _Document(\n"
        "                    'doc-001',\n"
        "                    b'<html xmlns=\"http://www.w3.org/1999/xhtml\"><body>'\n"
        "                    b'<p>fixture</p></body></html>',\n"
        "                ),\n"
        "            ]\n"
        "        if item_type == 2:\n"
        "            return [_Image()]\n"
        "        return []\n"
        "\n"
        "def read_epub(path):\n"
        "    with zipfile.ZipFile(path) as archive:\n"
        "        archive.read('EPUB/package.opf')\n"
        "    return _Book()\n",
        encoding="ascii",
    )
    return root


def _external_env(fake_packages: Path) -> dict[str, str]:
    environment = os.environ.copy()
    existing = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = (
        str(fake_packages)
        if not existing
        else str(fake_packages) + os.pathsep + existing
    )
    return environment


def _rewrite_archive(
    path: Path,
    transform,
    *,
    extra_names: tuple[str, ...] = (),
) -> None:
    temporary = path.with_name(path.name + ".rewrite")
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(
        temporary, "w", compression=zipfile.ZIP_STORED
    ) as target:
        records = []
        for info in source.infolist():
            data = source.read(info.filename)
            new_info = zipfile.ZipInfo(info.filename, date_time=info.date_time)
            new_info.compress_type = info.compress_type
            new_info.extra = info.extra
            new_info.comment = info.comment
            new_info.external_attr = info.external_attr
            new_info.flag_bits = info.flag_bits
            data, new_info = transform(info.filename, data, new_info)
            records.append((new_info.filename, new_info, data))
        for name in extra_names:
            extra_data = (
                b"<?xml version='1.0' encoding='utf-8'?><html xmlns='http://www.w3.org/1999/xhtml'>"
                b"<head><title>cover</title></head><body><p>cover</p></body></html>"
                if name.endswith(".xhtml")
                else b"undeclared"
            )
            records.append(
                (
                    name,
                    zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0)),
                    extra_data,
                )
            )
        records[1:] = sorted(records[1:], key=lambda record: record[0])
        for _, info, data in records:
            target.writestr(info, data)
    temporary.replace(path)


def _package_transform(replacement):
    def transform(name: str, data: bytes, info: zipfile.ZipInfo):
        if name == "EPUB/package.opf":
            data = replacement(data)
        return data, info

    return transform


def test_validator_matches_build_relative_paths_and_merged_page_payload(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "relative")
    config = _read_config(book)
    manifest = json.loads(book.manifest.read_text(encoding="utf-8"))
    for page in manifest["pages"]:
        page["image"] = Path(page["image"]).relative_to(book.root).as_posix()
        page["text"] = Path(page["text"]).relative_to(book.root).as_posix()
        page["pdf_width"] = 600
        page["pdf_height"] = 800
    manifest["work_dir"] = "."
    book.manifest.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    config.update(
        manifest="manifest.json",
        inspection="inspection.json",
        output_epub="output/golden-smoke.epub",
        output_txt="output/golden-smoke.txt",
    )
    _write_config(book, config)

    built = _run_build(book)
    validated = _run_validate(book)

    assert built.returncode == 0, built.stdout + built.stderr
    assert validated.returncode == 0, validated.stdout + validated.stderr
    assert "PASS: EPUB structure" in validated.stdout


@pytest.mark.parametrize(
    ("isbn", "expected_onix_type"),
    [
        ("0-306-40615-2", "02"),
        ("978-0-306-40615-7", "15"),
    ],
    ids=["isbn-10", "isbn-13"],
)
def test_build_and_validate_accepts_isbn_onix_types(
    tmp_path: Path, isbn: str, expected_onix_type: str
) -> None:
    book = create_end_to_end_book(tmp_path / expected_onix_type)
    config = _read_config(book)
    publication = config["publication"]
    assert isinstance(publication, dict)
    publication["isbn"] = isbn
    _write_config(book, config)

    built = _run_build(book)
    assert built.returncode == 0, built.stdout + built.stderr

    with zipfile.ZipFile(book.output_epub) as archive:
        package = ET.fromstring(archive.read("EPUB/package.opf"))
    metadata = package.find(f"{OPF_NS}metadata")
    assert metadata is not None
    isbn_type = metadata.find(
        f"{OPF_NS}meta[@refines='#isbn'][@property='identifier-type']"
    )
    assert isbn_type is not None
    assert isbn_type.text == expected_onix_type

    validated = _run_validate(book)
    assert validated.returncode == 0, validated.stdout + validated.stderr


def test_release_metadata_and_visible_cover_are_checked_without_polluting_txt(
    tmp_path: Path,
) -> None:
    book = create_end_to_end_book(tmp_path / "cover")
    config = _read_config(book)
    publication = config["publication"]
    assert isinstance(publication, dict)
    publication.update(
        isbn="9780306406157",
        source_identifier="urn:isbn:9780131103627",
        contributors=[
            {"name": "测试译者", "role": "trl", "file_as": "测试译者"}
        ],
        cover={
            "source": {"kind": "page", "page": 1, "crop": [0, 0, 600, 800]},
            "alt": "测试封面替代文本",
            "visible": True,
        },
    )
    _write_config(book, config)
    built = _run_build(book)
    fake_root = tmp_path / "tools"
    java = _write_fake_java(fake_root)
    jar = tmp_path / "epubcheck.jar"
    jar.write_bytes(b"test jar")
    report = tmp_path / "review" / "external.json"
    fake_packages = _write_fake_ebooklib(tmp_path / "packages")

    validated = _run_validate(
        book,
        "--java",
        str(java),
        "--epubcheck-jar",
        str(jar),
        "--external-report",
        str(report),
        "--require-epubcheck",
        env=_external_env(fake_packages),
    )

    assert built.returncode == 0, built.stdout + built.stderr
    assert validated.returncode == 0, validated.stdout + validated.stderr
    assert "external validation completed" in validated.stdout
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["status"] == "pass"
    assert payload["epubcheck"]["status"] == "pass"
    assert payload["ebooklib"]["status"] == "pass"
    assert payload["epub"]["sha256"] == hashlib.sha256(
        book.output_epub.read_bytes()
    ).hexdigest()
    assert "测试封面替代文本" not in book.output_txt.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "mutation",
    [
        lambda data: data.replace(
            b"unique-identifier='bookid'", b"unique-identifier='missing'"
        ),
        lambda data: data.replace(
            b"<meta property='dcterms:modified'>2026-08-30T00:00:00Z</meta>",
            b"<meta property='dcterms:modified'>2026-08-30T00:00:01Z</meta>",
        ),
        lambda data: data.replace(
            b">trl</meta>", b">ill</meta>"
        ),
    ],
)
def test_release_metadata_mismatch_is_a_validation_failure(
    tmp_path: Path, mutation
) -> None:
    book = create_end_to_end_book(tmp_path / "metadata")
    config = _read_config(book)
    publication = config["publication"]
    assert isinstance(publication, dict)
    publication["contributors"] = [{"name": "测试译者", "role": "trl"}]
    _write_config(book, config)
    built = _run_build(book)
    assert built.returncode == 0, built.stdout + built.stderr
    _rewrite_archive(book.output_epub, _package_transform(mutation))

    result = _run_validate(book)

    assert result.returncode != 0
    assert "FAIL:" in result.stdout
    assert "Traceback" not in result.stdout + result.stderr


def test_no_cover_configuration_rejects_cover_resource(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "no-cover")
    built = _run_build(book)
    assert built.returncode == 0, built.stdout + built.stderr
    _rewrite_archive(book.output_epub, lambda name, data, info: (data, info), extra_names=("EPUB/cover.xhtml",))

    result = _run_validate(book)

    assert result.returncode != 0
    assert "resource" in result.stdout.lower()


@pytest.mark.parametrize(
    ("css", "expected_error"),
    [
        (
            "/* url('missing-in-comment.png'); @import 'ignored.css'; */\n"
            "@im/**/\\70 ort /* whitespace and comments */ \"style.css\";\n"
            "body {\n"
            "  background-image: u/**/rl( \"images/visual\\2d figure-001.png\" );\n"
            "  mask-image: url(images/visual/**/\\2d figure-001.png);\n"
            "  content: \"quoted \\\" url('missing-in-string.png')\";\n"
            "}\n",
            None,
        ),
        ("@import 'missing.css';\n", "missing reference"),
        ("body { background-image: url(\"package.opf\"); }\n", "not declared"),
        ("body { background-image: url(\"../../outside.png\"); }\n", "escapes EPUB container"),
        ("@import url(\"https://example.com/theme.css\");\n", "external reference"),
    ],
)
def test_css_references_are_checked_against_epub_container_and_manifest(
    tmp_path: Path, css: str, expected_error: str | None
) -> None:
    book = create_end_to_end_book(tmp_path / "css-references")
    built = _run_build(book)
    assert built.returncode == 0, built.stdout + built.stderr

    def transform(name: str, data: bytes, info: zipfile.ZipInfo):
        if name == "EPUB/style.css":
            data = css.encode("utf-8")
        return data, info

    _rewrite_archive(book.output_epub, transform)
    result = _run_validate(book)

    if expected_error is None:
        assert result.returncode == 0, result.stdout + result.stderr
    else:
        assert result.returncode != 0
        assert expected_error.lower() in result.stdout.lower()


@pytest.mark.parametrize("attribute", ["timestamp", "extra", "comment", "compression"])
def test_zip_reproducibility_attributes_are_enforced(
    tmp_path: Path, attribute: str
) -> None:
    book = create_end_to_end_book(tmp_path / attribute)
    built = _run_build(book)
    assert built.returncode == 0, built.stdout + built.stderr

    def transform(name: str, data: bytes, info: zipfile.ZipInfo):
        if name != "mimetype":
            if attribute == "timestamp":
                info.date_time = (2020, 1, 1, 0, 0, 0)
            elif attribute == "extra":
                info.extra = b"\x01\x00\x00\x00"
            elif attribute == "comment":
                info.comment = b"unstable"
            elif attribute == "compression":
                info.compress_type = zipfile.ZIP_DEFLATED
        return data, info

    _rewrite_archive(book.output_epub, transform)
    result = _run_validate(book)

    assert result.returncode != 0
    assert "ZIP" in result.stdout or "zip" in result.stdout


def test_zip_members_must_be_sorted_and_declared(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "members")
    built = _run_build(book)
    assert built.returncode == 0, built.stdout + built.stderr
    original = book.output_epub.read_bytes()
    temporary = book.output_epub.with_name("reordered.epub")
    with zipfile.ZipFile(book.output_epub) as source, zipfile.ZipFile(
        temporary, "w", compression=zipfile.ZIP_STORED
    ) as target:
        infos = source.infolist()
        for info in [infos[0], *reversed(infos[1:])]:
            target.writestr(info, source.read(info.filename))
        target.writestr("EPUB/unlisted.bin", b"undeclared")
    temporary.replace(book.output_epub)
    assert original != book.output_epub.read_bytes()

    result = _run_validate(book)

    assert result.returncode != 0
    assert "mimetype" in result.stdout or "resource" in result.stdout.lower()


@pytest.mark.parametrize("protected", ["config", "manifest", "output_epub", "output_txt", "source_pdf"])
def test_external_report_cannot_overwrite_book_inputs_or_outputs(
    tmp_path: Path, protected: str
) -> None:
    book = create_end_to_end_book(tmp_path / protected)
    source_pdf = book.root / "source.pdf"
    source_pdf.write_bytes(b"synthetic source")
    manifest = json.loads(book.manifest.read_text(encoding="utf-8"))
    manifest["source_pdf"] = "source.pdf"
    book.manifest.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    built = _run_build(book)
    assert built.returncode == 0, built.stdout + built.stderr
    protected_paths = {
        "config": book.config,
        "manifest": book.manifest,
        "output_epub": book.output_epub,
        "output_txt": book.output_txt,
        "source_pdf": source_pdf,
    }
    report_path = protected_paths[protected]
    before = report_path.read_bytes()

    result = _run_validate(book, "--external-report", str(report_path))

    assert result.returncode != 0
    assert "must not overwrite" in result.stdout.lower()
    assert report_path.read_bytes() == before


def test_external_tool_failure_is_nonzero_and_missing_tools_are_degraded(
    tmp_path: Path,
) -> None:
    book = create_end_to_end_book(tmp_path / "external")
    built = _run_build(book)
    assert built.returncode == 0, built.stdout + built.stderr
    fake_packages = _write_fake_ebooklib(tmp_path / "packages")
    environment = _external_env(fake_packages)
    skipped_report = tmp_path / "skipped.json"

    skipped = _run_validate(
        book,
        "--java",
        str(tmp_path / "missing-java"),
        "--epubcheck-jar",
        str(tmp_path / "missing.jar"),
        "--external-report",
        str(skipped_report),
        env=environment,
    )

    assert skipped.returncode == 0, skipped.stdout + skipped.stderr
    assert "degraded" in skipped.stdout.lower() or "skipped" in skipped.stdout.lower()
    assert json.loads(skipped_report.read_text(encoding="utf-8"))["status"] == "degraded"

    java = _write_fake_java(tmp_path / "failing-tool", counts={"nError": 1}, exit_code=1)
    jar = tmp_path / "epubcheck.jar"
    jar.write_bytes(b"test jar")
    failed_report = tmp_path / "failed.json"
    failed = _run_validate(
        book,
        "--java",
        str(java),
        "--epubcheck-jar",
        str(jar),
        "--external-report",
        str(failed_report),
        env=environment,
    )

    assert failed.returncode != 0
    assert "external validation" in failed.stdout.lower()
    assert json.loads(failed_report.read_text(encoding="utf-8"))["status"] == "fail"
