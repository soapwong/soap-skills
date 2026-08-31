from __future__ import annotations

import os
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from support.end_to_end_book import EndToEndBook, create_end_to_end_book


REPO_ROOT = TESTS_DIR.parent
BUILD_SCRIPT = REPO_ROOT / "skills" / "document-processing" / "scan-pdf-to-text-epub" / "scripts" / "build_epub.py"
VALIDATE_SCRIPT = REPO_ROOT / "skills" / "document-processing" / "scan-pdf-to-text-epub" / "scripts" / "validate_epub.py"


def _runtime_python() -> str:
    for variable in ("SCAN_PDF_EPUB_PYTHON", "PYTHON"):
        value = os.environ.get(variable)
        if value:
            return value
    return sys.executable


def _run_cli(script: Path, book: EndToEndBook, python_executable: str) -> subprocess.CompletedProcess[str]:
    command = [python_executable, str(script), str(book.config)]
    try:
        result = subprocess.run(
            command,
            cwd=REPO_ROOT,
            capture_output=True,
            check=False,
            encoding="utf-8",
            errors="replace",
            text=True,
        )
    except OSError as error:
        pytest.fail(
            f"could not start subprocess: {subprocess.list2cmdline(command)}\n"
            "--- stdout ---\n\n"
            f"--- stderr ---\n{error}"
        )
    if result.returncode:
        pytest.fail(
            "subprocess failed with exit code "
            f"{result.returncode}: {subprocess.list2cmdline(command)}\n"
            f"--- stdout ---\n{result.stdout}\n"
            f"--- stderr ---\n{result.stderr}"
        )
    return result


def _png_size(data: bytes) -> tuple[int, int]:
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError("visual asset is not a PNG")
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def test_minimal_book_builds_and_validates_end_to_end(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    assert book.manifest.is_file()
    assert all(path.is_file() for path in book.page_images)
    assert all(path.is_file() for path in book.page_text)
    assert book.config.is_file()

    python_executable = _runtime_python()
    build_result = _run_cli(BUILD_SCRIPT, book, python_executable)
    validate_result = _run_cli(VALIDATE_SCRIPT, book, python_executable)

    assert "visuals 1" in build_result.stdout
    assert "PASS: EPUB structure" in validate_result.stdout
    assert book.output_epub.is_file()
    assert book.output_txt.is_file()

    txt = book.output_txt.read_text(encoding="utf-8")
    assert book.article_title in txt
    assert book.pre_visual_text in txt
    assert book.post_visual_text in txt
    assert "目录" in txt
    assert book.forbidden_text not in txt

    with zipfile.ZipFile(book.output_epub) as archive:
        assert archive.testzip() is None
        names = set(archive.namelist())
        assert "EPUB/contents.xhtml" in names
        assert "EPUB/article-001.xhtml" in names
        assert "EPUB/nav.xhtml" in names
        assert "EPUB/toc.ncx" in names

        contents = archive.read("EPUB/contents.xhtml").decode("utf-8")
        assert "目录" in contents
        assert book.article_title in contents
        assert "article-001.xhtml" in contents

        article = archive.read("EPUB/article-001.xhtml").decode("utf-8")
        assert book.pre_visual_text in article
        assert book.post_visual_text in article
        assert book.forbidden_text not in article
        assert "测试示意图" in article
        assert '<figure id="figure-001"' in article or "<figure id='figure-001'" in article

        visual_path = f"EPUB/images/{book.visual_filename}"
        assert visual_path in names
        visual_data = archive.read(visual_path)
        assert len(visual_data) >= 1000
        width, height = _png_size(visual_data)
        assert width >= 200
        assert height >= 60
        assert (width, height) != (600, 800)
