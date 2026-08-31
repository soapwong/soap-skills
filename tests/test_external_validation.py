from __future__ import annotations

import hashlib
import json
import os
import shlex
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (
    REPO_ROOT
    / "skills"
    / "document-processing"
    / "scan-pdf-to-text-epub"
    / "scripts"
    / "external_validation.py"
)


def _png() -> bytes:
    return bytes.fromhex(
        "89504e470d0a1a0a"
        "0000000d49484452000000010000000108060000001f15c489"
        "0000000d49444154789c6360f8cf00000004000101e5b4a9"
        "0000000049454e44ae426082"
    )


def _write_epub(path: Path) -> None:
    entries = {
        "mimetype": b"application/epub+zip",
        "META-INF/container.xml": (
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" '
            b'version="1.0"><rootfiles><rootfile '
            b'full-path="EPUB/package.opf" '
            b'media-type="application/oebps-package+xml"/></rootfiles></container>'
        ),
        "EPUB/package.opf": (
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
            b'unique-identifier="pub-id"><metadata '
            b'xmlns:dc="http://purl.org/dc/elements/1.1/" '
            b'xmlns:dcterms="http://purl.org/dc/terms/">'
            b'<dc:identifier id="pub-id">urn:uuid:11111111-2222-4333-8444-555555555555</dc:identifier>'
            b'<dc:title>CLI external validation fixture</dc:title>'
            b'<dc:language>en</dc:language>'
            b'<meta property="dcterms:modified">2026-08-30T00:00:00Z</meta>'
            b'</metadata><manifest>'
            b'<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
            b'<item id="content" href="content.xhtml" media-type="application/xhtml+xml"/>'
            b'<item id="image" href="image.png" media-type="image/png"/>'
            b'</manifest><spine><itemref idref="content"/></spine></package>'
        ),
        "EPUB/nav.xhtml": (
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<html xmlns="http://www.w3.org/1999/xhtml" '
            b'xmlns:epub="http://www.idpf.org/2007/ops"><head><title>Contents</title>'
            b'</head><body><nav epub:type="toc"><ol><li><a href="content.xhtml">Content</a>'
            b'</li></ol></nav></body></html>'
        ),
        "EPUB/content.xhtml": (
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Content</title>'
            b'</head><body><h1>Content</h1><img src="image.png" alt="Fixture"/></body></html>'
        ),
        "EPUB/image.png": _png(),
    }
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            zipfile.ZipInfo("mimetype"), entries["mimetype"], compress_type=zipfile.ZIP_STORED
        )
        for name, data in entries.items():
            if name == "mimetype":
                continue
            archive.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)


def _write_fake_java(
    root: Path,
    exit_code: int,
    *,
    report_mode: str = "valid",
    checker_version: str = "5.3.0",
    counts: dict[str, int] | None = None,
) -> Path:
    checker_counts = {
        "nFatal": 0,
        "nError": 0,
        "nWarning": 0,
        "nUsage": 0,
    }
    checker_counts.update(counts or {})
    payload = {
        "checker": {
            "checkerVersion": checker_version,
            **checker_counts,
        }
    }
    helper = root / "fake-java.py"
    helper.write_text(
        "import json\n"
        "import sys\n"
        "import time\n"
        "from pathlib import Path\n"
        "\n"
        "if '--failonwarnings' not in sys.argv:\n"
        "    raise SystemExit(91)\n"
        "report = Path(sys.argv[sys.argv.index('--json') + 1])\n"
        f"mode = {report_mode!r}\n"
        f"payload = {payload!r}\n"
        "if mode == 'timeout':\n"
        "    time.sleep(0.2)\n"
        "if mode == 'valid':\n"
        "    report.write_text(json.dumps(payload), encoding='utf-8')\n"
        "elif mode == 'invalid':\n"
        "    report.write_text('{not-json', encoding='utf-8')\n"
        f"raise SystemExit({exit_code})\n",
        encoding="ascii",
    )
    if os.name == "nt":
        path = root / "fake-java.cmd"
        path.write_text(
            "@echo off\n"
            f'"{sys.executable}" "{helper}" %*\n'
            "exit /b %errorlevel%\n",
            encoding="ascii",
        )
    else:
        path = root / "fake-java"
        path.write_text(
            "#!/bin/sh\n"
            f"exec {shlex.quote(sys.executable)} {shlex.quote(str(helper))} \"$@\"\n",
            encoding="ascii",
        )
        path.chmod(0o755)
    return path


def _write_fake_ebooklib(root: Path, *, mode: str = "pass") -> Path:
    package = root / "ebooklib"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(
        "ITEM_DOCUMENT = 1\n"
        "ITEM_IMAGE = 2\n"
        "__version__ = '0.20-fixture'\n",
        encoding="ascii",
    )
    spine = "[]" if mode == "empty_spine" else "[('content', 'yes')]"
    nav_properties = "['nav']" if mode != "no_nav" else "[]"
    nav_content = (
        "b'<html xmlns=\"http://www.w3.org/1999/xhtml\" "
        "xmlns:epub=\"http://www.idpf.org/2007/ops\"><body>"
        "<nav epub:type=\"toc\"><ol><li><a href=\"content.xhtml\">Content</a>"
        "</li></ol></nav></body></html>'"
    )
    if mode == "no_nav":
        nav_content = "b'<html xmlns=\"http://www.w3.org/1999/xhtml\"><body><p>nav</p></body></html>'"
    content = (
        "b''"
        if mode == "empty_document"
        else "b'<html xmlns=\"http://www.w3.org/1999/xhtml\"><body><p>PRIVATE_BOOK_BODY'"
        if mode == "document_parse_error"
        else "b'<html xmlns=\"http://www.w3.org/1999/xhtml\"><body>fixture</body></html>'"
    )
    image_content = "b''" if mode == "empty_image" else "b'fixture-image-bytes'"
    error_message = r"C:\private\PRIVATE_BOOK_TITLE.epub: PRIVATE_BOOK_BODY"
    content_error = "True" if mode == "content_error" else "False"
    extra_nav = (
        ", _Document('nav-002', 'nav-002.xhtml', "
        f"{nav_content}, ['nav'], {content_error})"
        if mode == "multiple_nav"
        else ""
    )
    read_result = (
        f"raise ValueError({error_message!r})"
        if mode == "fail"
        else "return _Book()"
    )
    (package / "epub.py").write_text(
        "import zipfile\n"
        "\n"
        "class _Document:\n"
        "    def __init__(self, item_id, name, content, properties, content_error=False):\n"
        "        self.id = item_id\n"
        "        self.file_name = name\n"
        "        self.properties = properties\n"
        "        self._content = content\n"
        "        self._content_error = content_error\n"
        "\n"
        "    def get_id(self):\n"
        "        return self.id\n"
        "\n"
        "    def get_name(self):\n"
        "        return self.file_name\n"
        "\n"
        "    def get_content(self):\n"
        f"        if self._content_error:\n"
        f"            raise LookupError({error_message!r})\n"
        "        return self._content\n"
        "\n"
        "class _Image:\n"
        "    def get_content(self):\n"
        f"        return {image_content}\n"
        "\n"
        "class _Book:\n"
        f"    spine = {spine}\n"
        f"    _documents = [_Document('nav-001', 'nav.xhtml', {nav_content}, {nav_properties}, {content_error}), _Document('content', 'content.xhtml', {content}, [], {content_error}){extra_nav}]\n"
        "\n"
        "    def get_items_of_type(self, item_type):\n"
        "        if item_type == 1:\n"
        "            return self._documents\n"
        "        if item_type == 2:\n"
        "            return [_Image()]\n"
        "        return []\n"
        "\n"
        "def read_epub(path):\n"
        "    with zipfile.ZipFile(path) as archive:\n"
        "        archive.read('EPUB/package.opf')\n"
        f"    {read_result}\n",
        encoding="ascii",
    )
    return root


def _run(
    epub: Path,
    report: Path,
    *,
    java: Path | None = None,
    jar: Path | None = None,
    require: bool = False,
    timeout: float | None = None,
    python_args: tuple[str, ...] = (),
    extra_python_path: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, *python_args, str(SCRIPT), str(epub), "--report", str(report)]
    if java is not None:
        command.extend(["--java", str(java)])
    if jar is not None:
        command.extend(["--epubcheck-jar", str(jar)])
    if require:
        command.append("--require-epubcheck")
    if timeout is not None:
        command.extend(["--timeout", str(timeout)])
    environment = os.environ.copy()
    if extra_python_path is not None:
        current = environment.get("PYTHONPATH")
        environment["PYTHONPATH"] = os.pathsep.join(
            value for value in (str(extra_python_path), current) if value
        )
    return subprocess.run(
        command,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=environment,
    )


def _report(path: Path) -> dict[str, object]:
    return json.loads(path.read_text(encoding="utf-8"))


def test_external_validation_passes_and_records_final_hash_and_versions(tmp_path: Path) -> None:
    epub = tmp_path / "private-source-name.epub"
    report = tmp_path / "reports" / "result.json"
    _write_epub(epub)
    java = _write_fake_java(tmp_path, 0)
    jar = tmp_path / "epubcheck-5.3.0.jar"
    jar.write_bytes(b"local test jar")
    fake_packages = _write_fake_ebooklib(tmp_path / "fake-packages")

    result = _run(
        epub,
        report,
        java=java,
        jar=jar,
        require=True,
        extra_python_path=fake_packages,
    )

    assert result.returncode == 0, result.stderr
    payload = _report(report)
    assert payload["epub"]["sha256"] == hashlib.sha256(epub.read_bytes()).hexdigest()
    assert payload["epubcheck"]["status"] == "pass"
    assert payload["epubcheck"]["version"] == "5.3.0"
    assert payload["epubcheck"]["exit_code"] == 0
    assert payload["epubcheck"]["details"] == {
        "nError": 0,
        "nFatal": 0,
        "nUsage": 0,
        "nWarning": 0,
    }
    assert payload["ebooklib"]["status"] == "pass"
    assert payload["ebooklib"]["version"] == "0.20-fixture"
    assert payload["ebooklib"]["details"]["spine_count"] == 1
    assert payload["ebooklib"]["details"]["nav_count"] == 1
    assert payload["ebooklib"]["details"]["readable_nav_count"] == 1
    assert payload["ebooklib"]["details"]["readable_document_count"] == 2
    assert payload["ebooklib"]["details"]["readable_image_count"] == 1
    assert payload["summary"]["status"] == "pass"


def test_nonzero_epubcheck_is_fail_and_require_flag_blocks(tmp_path: Path) -> None:
    epub = tmp_path / "private-source-name.epub"
    report = tmp_path / "result.json"
    _write_epub(epub)
    java = _write_fake_java(tmp_path, 7)
    jar = tmp_path / "epubcheck.jar"
    jar.write_bytes(b"local test jar")
    fake_packages = _write_fake_ebooklib(tmp_path / "fake-packages")

    result = _run(
        epub,
        report,
        java=java,
        jar=jar,
        require=True,
        extra_python_path=fake_packages,
    )

    assert result.returncode == 1
    payload = _report(report)
    assert payload["epubcheck"]["status"] == "fail"
    assert payload["epubcheck"]["reason"] == "nonzero_exit"
    assert payload["epubcheck"]["exit_code"] == 7
    assert payload["summary"]["status"] == "fail"
    assert "pass" not in json.dumps(payload["epubcheck"], ensure_ascii=False).lower()


def test_nonzero_epubcheck_blocks_without_require_flag(tmp_path: Path) -> None:
    epub = tmp_path / "private-source-name.epub"
    report = tmp_path / "result.json"
    _write_epub(epub)
    java = _write_fake_java(tmp_path, 7)
    jar = tmp_path / "epubcheck.jar"
    jar.write_bytes(b"local test jar")
    fake_packages = _write_fake_ebooklib(tmp_path / "fake-packages")

    result = _run(
        epub,
        report,
        java=java,
        jar=jar,
        extra_python_path=fake_packages,
    )

    assert result.returncode == 1
    payload = _report(report)
    assert payload["epubcheck"]["status"] == "fail"
    assert payload["summary"]["blocking"] is True


@pytest.mark.parametrize("count_name", ("nFatal", "nError", "nWarning"))
def test_reported_epubcheck_issue_fails_even_with_zero_exit(
    tmp_path: Path,
    count_name: str,
) -> None:
    epub = tmp_path / "private-source-name.epub"
    report = tmp_path / "result.json"
    _write_epub(epub)
    java = _write_fake_java(tmp_path, 0, counts={count_name: 1})
    jar = tmp_path / "epubcheck.jar"
    jar.write_bytes(b"local test jar")
    fake_packages = _write_fake_ebooklib(tmp_path / "fake-packages")

    result = _run(
        epub,
        report,
        java=java,
        jar=jar,
        extra_python_path=fake_packages,
    )

    assert result.returncode == 1
    payload = _report(report)
    assert payload["epubcheck"]["status"] == "fail"
    assert payload["epubcheck"]["reason"] == "issues_reported"
    assert payload["epubcheck"]["details"][count_name] == 1


def test_missing_epubcheck_json_report_is_error(tmp_path: Path) -> None:
    epub = tmp_path / "private-source-name.epub"
    report = tmp_path / "result.json"
    _write_epub(epub)
    java = _write_fake_java(tmp_path, 0, report_mode="missing")
    jar = tmp_path / "epubcheck.jar"
    jar.write_bytes(b"local test jar")
    fake_packages = _write_fake_ebooklib(tmp_path / "fake-packages")

    result = _run(
        epub,
        report,
        java=java,
        jar=jar,
        extra_python_path=fake_packages,
    )

    assert result.returncode == 1
    payload = _report(report)
    assert payload["epubcheck"]["status"] == "error"
    assert payload["epubcheck"]["reason"] == "report_missing"
    assert payload["summary"]["blocking"] is True


def test_epubcheck_json_version_mismatch_is_error(tmp_path: Path) -> None:
    epub = tmp_path / "private-source-name.epub"
    report = tmp_path / "result.json"
    _write_epub(epub)
    java = _write_fake_java(tmp_path, 0, checker_version="5.2.1")
    jar = tmp_path / "epubcheck.jar"
    jar.write_bytes(b"local test jar")
    fake_packages = _write_fake_ebooklib(tmp_path / "fake-packages")

    result = _run(
        epub,
        report,
        java=java,
        jar=jar,
        extra_python_path=fake_packages,
    )

    assert result.returncode == 1
    payload = _report(report)
    assert payload["epubcheck"]["status"] == "error"
    assert payload["epubcheck"]["reason"] == "version_mismatch"
    assert payload["summary"]["blocking"] is True


def test_missing_epubcheck_is_skipped_and_require_flag_blocks(tmp_path: Path) -> None:
    epub = tmp_path / "private-source-name.epub"
    report = tmp_path / "result.json"
    _write_epub(epub)
    fake_packages = _write_fake_ebooklib(tmp_path / "fake-packages")

    result = _run(
        epub,
        report,
        java=tmp_path / "missing-java",
        jar=tmp_path / "missing-epubcheck.jar",
        require=True,
        extra_python_path=fake_packages,
    )

    assert result.returncode == 1
    payload = _report(report)
    assert payload["epubcheck"]["status"] == "skipped"
    assert payload["epubcheck"]["exit_code"] is None
    assert payload["summary"]["status"] == "degraded"
    assert payload["summary"]["blocking"] is True


def test_require_flag_blocks_when_ebooklib_is_skipped_even_if_epubcheck_passes(
    tmp_path: Path,
) -> None:
    epub = tmp_path / "private-source-name.epub"
    report = tmp_path / "result.json"
    _write_epub(epub)
    java = _write_fake_java(tmp_path, 0)
    jar = tmp_path / "epubcheck.jar"
    jar.write_bytes(b"local test jar")

    result = _run(
        epub,
        report,
        java=java,
        jar=jar,
        require=True,
        python_args=("-S",),
    )

    assert result.returncode == 1
    payload = _report(report)
    assert payload["epubcheck"]["status"] == "pass"
    assert payload["ebooklib"]["status"] == "skipped"
    assert payload["summary"]["status"] == "degraded"
    assert payload["summary"]["blocking"] is True


@pytest.mark.parametrize(
    ("mode", "reason"),
    (("no_nav", "no_nav_document"), ("multiple_nav", "multiple_nav_documents")),
)
def test_ebooklib_requires_a_unique_nav_document(
    tmp_path: Path,
    mode: str,
    reason: str,
) -> None:
    epub = tmp_path / "private-source-name.epub"
    report = tmp_path / "result.json"
    _write_epub(epub)
    fake_packages = _write_fake_ebooklib(tmp_path / "fake-packages", mode=mode)

    result = _run(epub, report, extra_python_path=fake_packages)

    assert result.returncode == 1
    payload = _report(report)
    assert payload["ebooklib"]["status"] == "fail"
    assert payload["ebooklib"]["reason"] == reason
    assert str(tmp_path) not in json.dumps(payload, ensure_ascii=False)


def test_ebooklib_requires_a_readable_representative_image_when_present(
    tmp_path: Path,
) -> None:
    epub = tmp_path / "private-source-name.epub"
    report = tmp_path / "result.json"
    _write_epub(epub)
    fake_packages = _write_fake_ebooklib(tmp_path / "fake-packages", mode="empty_image")

    result = _run(epub, report, extra_python_path=fake_packages)

    assert result.returncode == 1
    payload = _report(report)
    assert payload["ebooklib"]["status"] == "fail"
    assert payload["ebooklib"]["reason"] == "no_readable_images"
    assert payload["ebooklib"]["details"]["image_count"] == 1
    assert payload["ebooklib"]["details"]["readable_image_count"] == 0


def test_epubcheck_timeout_is_a_fail_not_an_error(tmp_path: Path) -> None:
    epub = tmp_path / "private-source-name.epub"
    report = tmp_path / "result.json"
    _write_epub(epub)
    java = _write_fake_java(tmp_path, 0, report_mode="timeout")
    jar = tmp_path / "epubcheck.jar"
    jar.write_bytes(b"local test jar")
    fake_packages = _write_fake_ebooklib(tmp_path / "fake-packages")

    result = _run(
        epub,
        report,
        java=java,
        jar=jar,
        timeout=0.01,
        extra_python_path=fake_packages,
    )

    assert result.returncode == 1
    payload = _report(report)
    assert payload["epubcheck"]["status"] == "fail"
    assert payload["epubcheck"]["reason"] == "timeout"
    assert payload["epubcheck"]["exception_type"] == "TimeoutExpired"
    assert payload["summary"]["status"] == "fail"


def test_require_flag_help_describes_the_two_check_release_gate() -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--help"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0
    help_text = result.stdout.lower()
    assert "epubcheck and ebooklib" in help_text
    assert "both" in help_text


def test_missing_ebooklib_is_skipped_without_changing_epubcheck_pass(tmp_path: Path) -> None:
    epub = tmp_path / "private-source-name.epub"
    report = tmp_path / "result.json"
    _write_epub(epub)
    java = _write_fake_java(tmp_path, 0)
    jar = tmp_path / "epubcheck.jar"
    jar.write_bytes(b"local test jar")

    result = _run(
        epub,
        report,
        java=java,
        jar=jar,
        python_args=("-S",),
    )

    assert result.returncode == 0, result.stderr
    payload = _report(report)
    assert payload["epubcheck"]["status"] == "pass"
    assert payload["ebooklib"]["status"] == "skipped"
    assert payload["ebooklib"]["reason"] == "ebooklib_not_installed"
    assert payload["summary"]["status"] == "degraded"


def test_ebooklib_parse_failure_is_fail(tmp_path: Path) -> None:
    epub = tmp_path / "private-source-name.epub"
    report = tmp_path / "first-result.json"
    second_report = tmp_path / "second-result.json"
    _write_epub(epub)
    fake_packages = _write_fake_ebooklib(tmp_path / "fake-packages", mode="fail")

    result = _run(epub, report, extra_python_path=fake_packages)
    second_result = _run(epub, second_report, extra_python_path=fake_packages)

    assert result.returncode == 1
    assert second_result.returncode == 1
    payload = _report(report)
    assert payload["ebooklib"]["status"] == "fail"
    assert payload["ebooklib"]["reason"] == "parse_error"
    assert payload["ebooklib"]["exception_type"] == "ValueError"
    assert payload["ebooklib"]["exit_code"] is None
    report_text = report.read_text(encoding="utf-8")
    assert "PRIVATE_BOOK_TITLE" not in report_text
    assert "PRIVATE_BOOK_BODY" not in report_text
    assert str(tmp_path) not in report_text
    assert report.read_bytes() == second_report.read_bytes()


@pytest.mark.parametrize(
    ("mode", "reason", "exception_type"),
    (
        ("content_error", "content_read_error", "LookupError"),
        ("document_parse_error", "document_parse_error", "ParseError"),
    ),
)
def test_ebooklib_item_failures_record_only_path_free_exception_type(
    tmp_path: Path,
    mode: str,
    reason: str,
    exception_type: str,
) -> None:
    epub = tmp_path / "private-source-name.epub"
    report = tmp_path / "result.json"
    _write_epub(epub)
    fake_packages = _write_fake_ebooklib(tmp_path / "fake-packages", mode=mode)

    result = _run(epub, report, extra_python_path=fake_packages)

    assert result.returncode == 1
    payload = _report(report)
    assert payload["ebooklib"]["status"] == "fail"
    assert payload["ebooklib"]["reason"] == reason
    assert payload["ebooklib"]["exception_type"] == exception_type
    report_text = report.read_text(encoding="utf-8")
    assert "PRIVATE_BOOK_TITLE" not in report_text
    assert "PRIVATE_BOOK_BODY" not in report_text
    assert str(tmp_path) not in report_text


@pytest.mark.parametrize(
    ("mode", "reason"),
    (("empty_spine", "empty_spine"), ("empty_document", "no_readable_body_documents")),
)
def test_ebooklib_requires_spine_and_readable_document(
    tmp_path: Path,
    mode: str,
    reason: str,
) -> None:
    epub = tmp_path / "private-source-name.epub"
    report = tmp_path / "result.json"
    _write_epub(epub)
    fake_packages = _write_fake_ebooklib(tmp_path / "fake-packages", mode=mode)

    result = _run(epub, report, extra_python_path=fake_packages)

    assert result.returncode == 1
    payload = _report(report)
    assert payload["ebooklib"]["status"] == "fail"
    assert payload["ebooklib"]["reason"] == reason


def test_report_is_deterministic_and_command_summaries_do_not_leak_paths(tmp_path: Path) -> None:
    epub = tmp_path / "private-source-name.epub"
    first_report = tmp_path / "first" / "result.json"
    second_report = tmp_path / "second" / "result.json"
    _write_epub(epub)
    java = _write_fake_java(tmp_path, 0)
    jar = tmp_path / "epubcheck.jar"
    jar.write_bytes(b"local test jar")
    fake_packages = _write_fake_ebooklib(tmp_path / "fake-packages")

    first = _run(
        epub,
        first_report,
        java=java,
        jar=jar,
        require=True,
        extra_python_path=fake_packages,
    )
    second = _run(
        epub,
        second_report,
        java=java,
        jar=jar,
        require=True,
        extra_python_path=fake_packages,
    )

    assert first.returncode == second.returncode == 0
    assert first_report.read_bytes() == second_report.read_bytes()
    report_text = first_report.read_text(encoding="utf-8")
    assert str(tmp_path) not in report_text
    assert "private-source-name.epub" not in report_text
    assert str(java) not in report_text
    assert str(jar) not in report_text
    assert "<epub>" in report_text
    assert "<epubcheck-jar>" in report_text
    assert "--failonwarnings" in report_text
