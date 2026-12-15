from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

from ebooklib import epub
from PIL import Image, ImageDraw
import pymupdf


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = (
    REPO_ROOT / "skills" / "document-processing" / "pdf-md-to-epub" / "scripts"
)


def _python() -> str:
    return os.environ.get("SCAN_PDF_EPUB_PYTHON", sys.executable)


def _run(
    command: list[str], cwd: Path = REPO_ROOT, expect_ok: bool = True
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        cwd=cwd,
        capture_output=True,
        check=False,
        encoding="utf-8",
        errors="replace",
        text=True,
    )
    if expect_ok:
        assert result.returncode == 0, result.stderr or result.stdout
    return result


def test_pdf_md_to_epub_cli_help() -> None:
    for script in ("extract_pdf_md.py", "audit_markdown.py", "md_to_epub.py"):
        res = _run([_python(), str(SCRIPTS_DIR / script), "--help"])
        assert "usage:" in res.stdout.lower()


def test_extract_from_zip_and_zip_slip_rejection(tmp_path: Path) -> None:
    src_img = tmp_path / "fig1.png"
    Image.new("RGB", (240, 120), (30, 120, 200)).save(src_img)

    zip_path = tmp_path / "mineru_export.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr(
            "demo_book/full.md",
            "# 第一章 导论\n\n正文第一页内容。\n\n![图1](images/fig1.png)\n\n正文第二页内容。\n",
        )
        zf.writestr(
            "demo_book/demo_book_content_list.json",
            json.dumps(
                [
                    {"type": "text", "text": "第一章 导论", "page_idx": 0},
                    {"type": "image", "img_path": "images/fig1.png", "page_idx": 1},
                    {"type": "text", "text": "正文第二页内容。", "page_idx": 1},
                ],
                ensure_ascii=False,
            ),
        )
        zf.write(src_img, "demo_book/images/fig1.png")

    work_dir = tmp_path / "work"
    _run(
        [
            _python(),
            str(SCRIPTS_DIR / "extract_pdf_md.py"),
            "--from-zip",
            str(zip_path),
            "--work-dir",
            str(work_dir),
        ]
    )
    book_md = (work_dir / "book.md").read_text(encoding="utf-8")
    assert "<!-- pdf-page: 1 -->" in book_md
    assert "<!-- pdf-page: 2 -->" in book_md
    assert (work_dir / "images" / "fig1.png").is_file()
    info = json.loads((work_dir / "extract-info.json").read_text(encoding="utf-8"))
    assert info["engine"] == "zip-import"
    assert info["image_count"] == 1
    assert info["page_marker_count"] == 2

    # Zip-slip rejection
    bad_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../../evil.md", "# bad")
    bad_res = _run(
        [
            _python(),
            str(SCRIPTS_DIR / "extract_pdf_md.py"),
            "--from-zip",
            str(bad_zip),
            "--work-dir",
            str(tmp_path / "bad_work"),
        ],
        expect_ok=False,
    )
    assert bad_res.returncode != 0


def test_extract_from_md_and_pymupdf_digital_vs_scan(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw_md"
    raw_assets = raw_dir / "assets"
    raw_assets.mkdir(parents=True)
    img_path = raw_assets / "chart.png"
    Image.new("RGB", (240, 120), (20, 80, 140)).save(img_path)
    md_file = raw_dir / "source.md"
    md_file.write_text(
        "# 标题\n\n<img src=\"assets/chart.png\" alt=\"图表\">\n",
        encoding="utf-8",
    )

    work_md = tmp_path / "work_md"
    _run(
        [
            _python(),
            str(SCRIPTS_DIR / "extract_pdf_md.py"),
            "--from-md",
            str(md_file),
            "--work-dir",
            str(work_md),
        ]
    )
    normalized_md = (work_md / "book.md").read_text(encoding="utf-8")
    assert "images/chart.png" in normalized_md
    assert (work_md / "images" / "chart.png").is_file()

    # Digital PDF with text
    digital_pdf = tmp_path / "digital.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text(
        (72, 100),
        "This is a digital PDF with plenty of embedded text for PyMuPDF extraction test.",
    )
    doc.save(digital_pdf)
    doc.close()

    work_digital = tmp_path / "work_digital"
    _run(
        [
            _python(),
            str(SCRIPTS_DIR / "extract_pdf_md.py"),
            str(digital_pdf),
            "--engine",
            "pymupdf",
            "--work-dir",
            str(work_digital),
        ]
    )
    digital_md = (work_digital / "book.md").read_text(encoding="utf-8")
    assert "embedded text" in digital_md
    assert "<!-- pdf-page: 1 -->" in digital_md

    # Image-only PDF should fail with exit code 2 and MinerU guidance
    scan_pdf = tmp_path / "scan.pdf"
    scan_img = Image.new("RGB", (400, 600), "white")
    ImageDraw.Draw(scan_img).rectangle((60, 60, 340, 200), fill="black")
    scan_img.save(scan_pdf)

    scan_res = _run(
        [
            _python(),
            str(SCRIPTS_DIR / "extract_pdf_md.py"),
            str(scan_pdf),
            "--engine",
            "pymupdf",
            "--work-dir",
            str(tmp_path / "work_scan"),
        ],
        expect_ok=False,
    )
    assert scan_res.returncode == 2
    assert "MinerU" in scan_res.stderr


def test_audit_markdown_and_apply_clean(tmp_path: Path) -> None:
    work = tmp_path / "audit_work"
    images = work / "images"
    images.mkdir(parents=True)
    Image.new("RGB", (240, 120), (50, 100, 150)).save(images / "used.png")
    Image.new("RGB", (240, 120), (150, 100, 50)).save(images / "unused.png")

    md_path = work / "book.md"
    original_content = "\n".join(
        [
            "# 第一章 概览",
            "",
            "测试页眉",
            "第一段正文。",
            "1",
            "![图一](images/used.png)",
            "测试页眉",
            "第二段正文。",
            "2",
            "![缺失图](images/missing.png)",
            "测试页眉",
            "包含乱码\ufffd的一行。",
            "3",
            "测试页眉",
            "4",
        ]
    ) + "\n"
    md_path.write_text(original_content, encoding="utf-8")

    _run([_python(), str(SCRIPTS_DIR / "audit_markdown.py"), str(md_path)])
    report = json.loads((work / "audit-report.json").read_text(encoding="utf-8"))
    assert report["images"]["missing_images"] == ["images/missing.png"]
    assert report["images"]["unreferenced_images"] == ["images/unused.png"]
    assert any(item["text"] == "测试页眉" for item in report["noise"]["repeated_short_lines"])
    assert report["noise"]["standalone_page_number_total"] == 4
    assert report["noise"]["garbled_line_total"] == 1

    meta_path = work / "epub-meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["remove_exact_lines"] = ["测试页眉"]
    meta["remove_regex_patterns"] = [r"^\s*\d+\s*$"]
    meta["replacements"] = {"\ufffd": ""}
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    _run(
        [
            _python(),
            str(SCRIPTS_DIR / "audit_markdown.py"),
            str(md_path),
            "--apply-clean",
        ]
    )
    cleaned = (work / "book.cleaned.md").read_text(encoding="utf-8")
    assert "测试页眉" not in cleaned
    assert "\ufffd" not in cleaned
    assert "\n1\n" not in cleaned
    # Original book.md must remain untouched
    assert md_path.read_text(encoding="utf-8") == original_content


def test_md_to_epub_end_to_end_and_reproducible(tmp_path: Path) -> None:
    work = tmp_path / "epub_work"
    images = work / "images"
    images.mkdir(parents=True)
    Image.new("RGB", (320, 200), (10, 90, 160)).save(images / "fig1.png")
    Image.new("RGB", (300, 180), (160, 90, 10)).save(images / "fig2.jpg")
    cover_path = work / "cover.png"
    Image.new("RGB", (400, 600), (30, 40, 60)).save(cover_path)

    md_path = work / "book.cleaned.md"
    md_path.write_text(
        "\n".join(
            [
                "这是前置导语，价格 $100 与 $50 应保持原样，公式 $E=mc^2$ 正常渲染。",
                "",
                "# 第一章 市场结构",
                "",
                "中文正文支持 **粗体**、*斜体* 和 `行内代码`。",
                "",
                "![图1 市场走势](images/fig1.png)",
                "",
                "> 引用段落：数据来自公开年报。",
                "",
                "| 指标 | 2024 | 2025 |",
                "| --- | --- | --- |",
                "| 营收 | 100 | 125 |",
                "",
                "# 第二章 财务对比",
                "",
                "<table><tr><th>项目</th><th>金额</th></tr><tr><td>研发<br>费用</td><td>50亿</td></tr></table>",
                "",
                "<img src=\"images/fig2.jpg\" alt=\"图2 利润结构\">",
                "",
                "- 要点一",
                "- 要点二",
                "",
                "```python",
                "print('hello epub')",
                "```",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    meta_path = work / "epub-meta.json"
    meta_path.write_text(
        json.dumps(
            {
                "title": "测试研报汇编",
                "author": "测试作者",
                "language": "zh-CN",
                "identifier": "urn:uuid:11111111-2222-3333-4444-555555555555",
                "modified_utc": "2026-01-01T00:00:00Z",
                "cover": "cover.png",
                "split_level": 1,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    output_epub = work / "测试研报汇编.epub"
    _run([_python(), str(SCRIPTS_DIR / "md_to_epub.py"), str(md_path)])
    assert output_epub.is_file()
    assert output_epub.with_suffix(".txt").is_file()
    first_sha = hashlib.sha256(output_epub.read_bytes()).hexdigest()

    # Second build must be byte-identical
    _run([_python(), str(SCRIPTS_DIR / "md_to_epub.py"), str(md_path)])
    second_sha = hashlib.sha256(output_epub.read_bytes()).hexdigest()
    assert first_sha == second_sha

    txt_content = output_epub.with_suffix(".txt").read_text(encoding="utf-8")
    assert "$100" in txt_content
    assert "第一章 市场结构" in txt_content
    assert "第二章 财务对比" in txt_content

    book = epub.read_epub(str(output_epub))
    docs = list(book.get_items_of_type(9))  # ITEM_DOCUMENT
    assert len(docs) >= 4


def test_toc_alignment_offset_inference_and_page_list_epub(tmp_path: Path) -> None:
    work = tmp_path / "toc_page_work"
    work.mkdir(parents=True)
    md_path = work / "book.md"
    md_path.write_text(
        "\n".join(
            [
                "<!-- pdf-page: 1 -->",
                "",
                "# 目录",
                "",
                "第一章 宏观周期 ........ 1",
                "第二章 产业趋势 ........ 2",
                "",
                "<!-- pdf-page: 2 -->",
                "",
                "# 第一章 宏观周期",
                "",
                "第一节 利率与信用",
                "",
                "## 1.1 信用脉冲",
                "",
                "正文第一页内容。",
                "",
                "1",
                "",
                "<!-- pdf-page: 3 -->",
                "",
                "# 第二章 产业趋势",
                "",
                "## 2.1 算力基础设施",
                "",
                "正文第二页内容。",
                "",
                "2",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    _run([_python(), str(SCRIPTS_DIR / "audit_markdown.py"), str(md_path)])
    report = json.loads((work / "audit-report.json").read_text(encoding="utf-8"))
    assert report["pagination"]["pdf_page_marker_count"] == 3
    assert report["pagination"]["inferred_page_offset"] == -1
    assert report["toc_alignment"]["matched_count"] == 2
    assert report["toc_alignment"]["unmatched_entries"] == []

    meta = json.loads((work / "epub-meta.json").read_text(encoding="utf-8"))
    assert meta["page_offset"] == -1

    # Also verify print-page preservation when no pdf-page markers exist
    print_md = work / "print_only.md"
    print_md.write_text(
        "# 第一章\n\n正文。\n\n12\n\n# 第二章\n\n正文。\n\n13\n",
        encoding="utf-8",
    )
    print_meta = work / "print-meta.json"
    print_meta.write_text(
        json.dumps(
            {
                "title": "印刷页码测试",
                "preserve_page_markers": True,
                "remove_regex_patterns": [r"^\s*\d+\s*$"],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    _run(
        [
            _python(),
            str(SCRIPTS_DIR / "audit_markdown.py"),
            str(print_md),
            "--meta",
            str(print_meta),
            "--apply-clean",
        ]
    )
    cleaned_print = (work / "print_only.cleaned.md").read_text(encoding="utf-8")
    assert "<!-- print-page: 12 -->" in cleaned_print
    assert "<!-- print-page: 13 -->" in cleaned_print

    # Build EPUB with visible page numbers + nested multi-level TOC + page-list
    out_epub = work / "aligned.epub"
    _run(
        [
            _python(),
            str(SCRIPTS_DIR / "md_to_epub.py"),
            str(md_path),
            "--output",
            str(out_epub),
            "--show-page-numbers",
        ]
    )
    with zipfile.ZipFile(out_epub) as zf:
        nav_xml = zf.read("EPUB/nav.xhtml").decode("utf-8")
        ncx_xml = zf.read("EPUB/toc.ncx").decode("utf-8")
        chap1_xml = zf.read("EPUB/chapter-001.xhtml").decode("utf-8")
        assert "epub:type='page-list'" in nav_xml
        assert "chapter-001.xhtml#page-1" in nav_xml
        assert "chapter-002.xhtml#page-2" in nav_xml
        assert "1.1 信用脉冲" in nav_xml
        assert "2.1 算力基础设施" in nav_xml
        assert "<navPoint" in ncx_xml and "1.1 信用脉冲" in ncx_xml
        assert "epub:type='pagebreak'" in chap1_xml
        assert "[1]" in chap1_xml


def test_md_to_epub_rejects_out_of_range_split_level_and_toc_depth(tmp_path: Path) -> None:
    md_path = tmp_path / "sample.md"
    md_path.write_text("# 第一章\n\n正文。\n", encoding="utf-8")

    for flag, value in (
        ("--split-level", "0"),
        ("--split-level", "7"),
        ("--toc-max-depth", "0"),
        ("--toc-max-depth", "7"),
    ):
        res = _run(
            [_python(), str(SCRIPTS_DIR / "md_to_epub.py"), str(md_path), flag, value],
            expect_ok=False,
        )
        assert res.returncode != 0
