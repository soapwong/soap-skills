#!/usr/bin/env python3
"""Extract PDF to Markdown with local images using mature open-source engines."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote


MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
HTML_IMG_RE = re.compile(
    r"(<img\b[^>]*?\bsrc\s*=\s*)(['\"])([^'\"]+)\2", re.IGNORECASE
)
URL_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
PAGE_MARKER_RE = re.compile(r"<!--\s*(?:pdf|print)-page:\s*[^>]+-->")
MARKER_PAGINATE_RE = re.compile(r"(?m)^\s*\{(\d+)\}-{8,}\s*$")
SPARSE_CHARS_PER_PAGE_THRESHOLD = 40


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Convert a PDF into normalized Markdown + images/ using MinerU, Marker, "
            "Docling, or PyMuPDF, or import an existing MinerU/Marker .zip or .md."
        )
    )
    parser.add_argument(
        "source",
        nargs="?",
        type=Path,
        help="Input PDF file (or .zip / .md auto-detected).",
    )
    parser.add_argument(
        "--from-zip",
        type=Path,
        help="Import an existing MinerU/Marker .zip export containing Markdown and images/.",
    )
    parser.add_argument(
        "--from-md",
        type=Path,
        help="Import an existing local .md file and its referenced local images.",
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        help="Output work directory (defaults to <source.stem>_md_epub_work).",
    )
    parser.add_argument(
        "--engine",
        choices=("auto", "mineru", "marker", "docling", "pymupdf"),
        default="auto",
        help="PDF-to-Markdown extraction engine (default: auto).",
    )
    parser.add_argument(
        "--allow-sparse-text",
        action="store_true",
        help="Allow pymupdf engine to proceed even on low-text/scanned PDFs.",
    )
    return parser.parse_args()


def _is_remote_or_data_uri(target: str) -> bool:
    stripped = target.strip()
    if not stripped or stripped.startswith(("#", "data:")):
        return True
    if len(stripped) >= 2 and stripped[1] == ":" and stripped[0].isalpha():
        return False
    return bool(URL_SCHEME_RE.match(stripped))


def _split_md_target(raw_target: str) -> tuple[str, str]:
    text = raw_target.strip()
    if text.startswith("<"):
        end = text.find(">")
        if end > 0:
            return text[1:end], text[end + 1 :]
    match = re.match(r'^(\S+)(\s+["\'].*["\'])$', text)
    if match:
        return match.group(1), match.group(2)
    return text, ""


def _unique_image_name(source_path: Path, used_names: dict[str, Path]) -> str:
    candidate = source_path.name
    if candidate not in used_names:
        used_names[candidate] = source_path.resolve()
        return candidate
    if used_names[candidate] == source_path.resolve():
        return candidate
    digest = hashlib.sha1(str(source_path.resolve()).encode("utf-8")).hexdigest()[:6]
    stem = source_path.stem
    suffix = source_path.suffix
    deduped = f"{stem}-{digest}{suffix}"
    counter = 1
    while deduped in used_names and used_names[deduped] != source_path.resolve():
        deduped = f"{stem}-{digest}-{counter}{suffix}"
        counter += 1
    used_names[deduped] = source_path.resolve()
    return deduped


def _resolve_local_image(raw_ref: str, md_dir: Path, staging_root: Path | None) -> Path | None:
    cleaned = unquote(raw_ref.strip()).replace("\\", "/")
    if not cleaned:
        return None
    candidate = (md_dir / cleaned).resolve()
    if candidate.is_file():
        return candidate
    if staging_root is not None:
        alt = (staging_root / cleaned).resolve()
        if alt.is_file():
            return alt
        matches = list(staging_root.rglob(Path(cleaned).name))
        if matches:
            return matches[0].resolve()
    return None


def _compact(text: str) -> str:
    return "".join(text.split())


def _inject_mineru_page_markers(
    md_text: str, content_list_path: Path
) -> tuple[str, int]:
    try:
        items = json.loads(content_list_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return md_text, 0
    if not isinstance(items, list):
        return md_text, 0

    probes_by_page: dict[int, list[str]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        raw_page_idx = item.get("page_idx")
        if isinstance(raw_page_idx, bool) or not isinstance(raw_page_idx, int):
            continue
        pdf_page = raw_page_idx + 1
        bucket = probes_by_page.setdefault(pdf_page, [])
        raw_text = item.get("text")
        if isinstance(raw_text, str):
            compacted = _compact(raw_text)
            if len(compacted) >= 4:
                bucket.append(compacted[:24])
        img_path = item.get("img_path")
        if isinstance(img_path, str) and img_path.strip():
            bucket.append(Path(img_path.replace("\\", "/")).name)

    if not probes_by_page:
        return md_text, 0

    lines = md_text.splitlines()
    compacted_lines = [_compact(line) for line in lines]
    insert_before: dict[int, list[int]] = {}
    cursor = 0
    inserted = 0

    for pdf_page in sorted(probes_by_page):
        probes = probes_by_page[pdf_page]
        if not probes:
            continue
        matched_line: int | None = None
        for idx in range(cursor, len(lines)):
            line_compact = compacted_lines[idx]
            raw_line = lines[idx]
            if not line_compact:
                continue
            if any(probe in line_compact or probe in raw_line for probe in probes):
                matched_line = idx
                break
        if matched_line is not None:
            insert_before.setdefault(matched_line, []).append(pdf_page)
            cursor = matched_line + 1
            inserted += 1

    if not insert_before:
        return md_text, 0

    out_lines: list[str] = []
    for idx, line in enumerate(lines):
        if idx in insert_before:
            for pdf_page in insert_before[idx]:
                out_lines.append(f"<!-- pdf-page: {pdf_page} -->")
                out_lines.append("")
        out_lines.append(line)
    return "\n".join(out_lines) + ("\n" if md_text.endswith("\n") else ""), inserted


def _normalize_marker_pagination(md_text: str) -> str:
    return MARKER_PAGINATE_RE.sub(
        lambda m: f"<!-- pdf-page: {int(m.group(1)) + 1} -->",
        md_text,
    )


def _normalize_markdown_and_images(
    md_path: Path,
    work_dir: Path,
    *,
    staging_root: Path | None = None,
    content_list_path: Path | None = None,
    from_marker: bool = False,
) -> tuple[Path, int, int, int, list[str]]:
    raw_text = md_path.read_text(encoding="utf-8", errors="replace")
    if from_marker:
        raw_text = _normalize_marker_pagination(raw_text)
    md_dir = md_path.parent.resolve()
    images_dir = work_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    used_names: dict[str, Path] = {}
    warnings: list[str] = []
    copied_files: set[str] = set()

    def rewrite_ref(raw_ref: str) -> str:
        if _is_remote_or_data_uri(raw_ref):
            return raw_ref
        resolved = _resolve_local_image(raw_ref, md_dir, staging_root)
        if resolved is None:
            warnings.append(f"missing local image reference: {raw_ref}")
            return raw_ref
        dest_name = _unique_image_name(resolved, used_names)
        dest_path = images_dir / dest_name
        if dest_name not in copied_files:
            if resolved != dest_path.resolve():
                shutil.copy2(resolved, dest_path)
            copied_files.add(dest_name)
        return f"images/{dest_name}"

    def md_replacer(match: re.Match[str]) -> str:
        alt = match.group(1)
        target, title_suffix = _split_md_target(match.group(2))
        new_target = rewrite_ref(target)
        return f"![{alt}]({new_target}{title_suffix})"

    def html_replacer(match: re.Match[str]) -> str:
        prefix, quote, src = match.groups()
        new_src = rewrite_ref(src)
        return f"{prefix}{quote}{new_src}{quote}"

    normalized = MD_IMAGE_RE.sub(md_replacer, raw_text)
    normalized = HTML_IMG_RE.sub(html_replacer, normalized)
    if content_list_path is not None and not PAGE_MARKER_RE.search(normalized):
        normalized, _injected = _inject_mineru_page_markers(
            normalized, content_list_path
        )

    book_md = work_dir / "book.md"
    book_md.write_text(normalized, encoding="utf-8", newline="\n")
    char_count = sum(1 for ch in normalized if not ch.isspace())
    marker_count = len(PAGE_MARKER_RE.findall(normalized))
    return book_md, len(copied_files), char_count, marker_count, warnings


def _safe_extract_zip(zip_path: Path, destination: Path) -> None:
    dest_resolved = destination.resolve()
    with zipfile.ZipFile(zip_path) as archive:
        for info in archive.infolist():
            member = info.filename
            if not member or member.endswith("/"):
                continue
            posix = PurePosixPath(member.replace("\\", "/"))
            if posix.is_absolute() or ".." in posix.parts or ":" in posix.parts[0]:
                raise ValueError(f"unsafe zip member path: {member}")
            target = (dest_resolved / Path(*posix.parts)).resolve()
            if os.path.commonpath((str(dest_resolved), str(target))) != str(dest_resolved):
                raise ValueError(f"zip member escapes target directory: {member}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info, "r") as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)


def _find_main_markdown(root: Path) -> Path:
    md_files = [p for p in root.rglob("*.md") if p.is_file()]
    if not md_files:
        raise SystemExit(f"No Markdown (.md) file found under: {root}")
    return max(md_files, key=lambda p: (p.stat().st_size, p.name))


def _find_content_list_json(root: Path) -> Path | None:
    matches = [p for p in root.rglob("*_content_list.json") if p.is_file()]
    if not matches:
        return None
    return max(matches, key=lambda p: (p.stat().st_size, p.name))


def _detect_auto_engine() -> str:
    if shutil.which("mineru") or shutil.which("magic-pdf"):
        return "mineru"
    if shutil.which("marker_single"):
        return "marker"
    if shutil.which("docling"):
        return "docling"
    try:
        import pymupdf  # noqa: F401

        return "pymupdf"
    except ImportError as error:
        raise SystemExit(
            "No PDF-to-Markdown engine found. Install MinerU, Marker, Docling, or PyMuPDF, "
            "or import an existing MinerU web .zip via --from-zip."
        ) from error


def _run_cli_engine(command: list[str], engine: str) -> None:
    completed = subprocess.run(
        command,
        capture_output=True,
        check=False,
        encoding="utf-8",
        errors="replace",
        text=True,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise SystemExit(f"{engine} failed (exit {completed.returncode}): {detail[-500:]}")


def _extract_with_pymupdf(
    pdf_path: Path, work_dir: Path, *, allow_sparse_text: bool
) -> tuple[int, int, int, list[str]]:
    try:
        import pymupdf
    except ImportError as error:
        raise SystemExit("pymupdf is required for --engine pymupdf") from error

    images_dir = work_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(pdf_path)
    total_chars = 0
    image_count = 0
    warnings: list[str] = []
    md_parts: list[str] = []

    try:
        page_count = len(doc)
        for page_index, page in enumerate(doc, start=1):
            md_parts.append(f"<!-- pdf-page: {page_index} -->")
            text = (page.get_text("text") or "").strip()
            total_chars += sum(1 for ch in text if not ch.isspace())
            if text:
                md_parts.append(text)

            seen_xrefs: set[int] = set()
            for img_index, info in enumerate(page.get_images(full=True), start=1):
                xref = int(info[0])
                if xref in seen_xrefs:
                    continue
                seen_xrefs.add(xref)
                extracted = doc.extract_image(xref)
                if not extracted or not extracted.get("image"):
                    continue
                width = int(extracted.get("width", 0))
                height = int(extracted.get("height", 0))
                if width < 80 or height < 80:
                    continue
                ext = str(extracted.get("ext", "png")).lower()
                if ext == "jpeg":
                    ext = "jpg"
                filename = f"p{page_index:04d}-img{img_index:02d}.{ext}"
                (images_dir / filename).write_bytes(extracted["image"])
                image_count += 1
                md_parts.append(f"![](images/{filename})")
    finally:
        doc.close()

    avg_chars = (total_chars / page_count) if page_count else 0.0
    if page_count >= 1 and avg_chars < SPARSE_CHARS_PER_PAGE_THRESHOLD and not allow_sparse_text:
        print(
            "ERROR: 检测到该 PDF 每页有效文字极少"
            f"（平均 {avg_chars:.1f} 字/页），属于扫描版或纯图片 PDF。\n"
            "pymupdf 无法对扫描页做 OCR 与版面还原，请使用成熟开源 PDF→Markdown 引擎：\n"
            "  1. 本地安装 MinerU（中文扫描书首选）: mineru -p <PDF> -o <out>\n"
            "  2. 或使用免费网页版 MinerU (mineru.net) 导出 .zip 后导入:\n"
            f"     python {Path(__file__).name} --from-zip <mineru_export.zip> --work-dir {work_dir}\n"
            "  3. 或使用 Marker / Docling，或确需强制继续时加 --allow-sparse-text。",
            file=sys.stderr,
        )
        raise SystemExit(2)

    if avg_chars < SPARSE_CHARS_PER_PAGE_THRESHOLD:
        warnings.append(
            f"sparse embedded text ({avg_chars:.1f} chars/page); OCR engine recommended"
        )

    book_md = work_dir / "book.md"
    content = "\n\n".join(part for part in md_parts if part) + "\n"
    book_md.write_text(content, encoding="utf-8", newline="\n")
    char_count = sum(1 for ch in content if not ch.isspace())
    return page_count, image_count, char_count, warnings


def _write_extract_info(
    work_dir: Path,
    *,
    engine: str,
    source_name: str,
    page_count: int | None,
    image_count: int,
    char_count: int,
    page_marker_count: int,
    warnings: list[str],
) -> Path:
    info_path = work_dir / "extract-info.json"
    payload: dict[str, Any] = {
        "schema_version": 1,
        "engine": engine,
        "source_name": source_name,
        "page_count": page_count,
        "image_count": image_count,
        "char_count": char_count,
        "page_marker_count": page_marker_count,
        "warnings": warnings,
    }
    info_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return info_path


def main() -> int:
    args = parse_args()
    modes = sum(
        bool(x) for x in (args.source, args.from_zip, args.from_md)
    )
    if modes != 1:
        raise SystemExit("Provide exactly one of: <source>, --from-zip, or --from-md.")

    if args.from_zip:
        zip_path = args.from_zip.resolve()
        if not zip_path.is_file():
            raise SystemExit(f"Zip file not found: {zip_path}")
        work_dir = (args.work_dir or zip_path.with_name(f"{zip_path.stem}_md_epub_work")).resolve()
        work_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="pdf-md-zip-") as tmp:
            staging = Path(tmp)
            try:
                _safe_extract_zip(zip_path, staging)
            except (ValueError, zipfile.BadZipFile) as error:
                raise SystemExit(f"Invalid zip archive: {error}") from error
            main_md = _find_main_markdown(staging)
            content_list = _find_content_list_json(staging)
            book_md, image_count, char_count, marker_count, warnings = (
                _normalize_markdown_and_images(
                    main_md,
                    work_dir,
                    staging_root=staging,
                    content_list_path=content_list,
                )
            )
        info_path = _write_extract_info(
            work_dir,
            engine="zip-import",
            source_name=zip_path.name,
            page_count=None,
            image_count=image_count,
            char_count=char_count,
            page_marker_count=marker_count,
            warnings=warnings,
        )
        print(f"wrote {book_md}")
        print(f"wrote {info_path}")
        return 0

    if args.from_md:
        md_path = args.from_md.resolve()
        if not md_path.is_file():
            raise SystemExit(f"Markdown file not found: {md_path}")
        work_dir = (args.work_dir or md_path.with_name(f"{md_path.stem}_md_epub_work")).resolve()
        work_dir.mkdir(parents=True, exist_ok=True)
        book_md, image_count, char_count, marker_count, warnings = (
            _normalize_markdown_and_images(md_path, work_dir)
        )
        info_path = _write_extract_info(
            work_dir,
            engine="md-import",
            source_name=md_path.name,
            page_count=None,
            image_count=image_count,
            char_count=char_count,
            page_marker_count=marker_count,
            warnings=warnings,
        )
        print(f"wrote {book_md}")
        print(f"wrote {info_path}")
        return 0

    assert args.source is not None
    source_path = args.source.resolve()
    if not source_path.is_file():
        raise SystemExit(f"Input file not found: {source_path}")
    suffix = source_path.suffix.casefold()
    if suffix == ".zip":
        sys.argv = [sys.argv[0], "--from-zip", str(source_path)] + (
            ["--work-dir", str(args.work_dir)] if args.work_dir else []
        )
        return main()
    if suffix in {".md", ".markdown"}:
        sys.argv = [sys.argv[0], "--from-md", str(source_path)] + (
            ["--work-dir", str(args.work_dir)] if args.work_dir else []
        )
        return main()

    work_dir = (args.work_dir or source_path.with_name(f"{source_path.stem}_md_epub_work")).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    engine = _detect_auto_engine() if args.engine == "auto" else args.engine

    if engine == "pymupdf":
        page_count, image_count, char_count, warnings = _extract_with_pymupdf(
            source_path, work_dir, allow_sparse_text=args.allow_sparse_text
        )
        info_path = _write_extract_info(
            work_dir,
            engine="pymupdf",
            source_name=source_path.name,
            page_count=page_count,
            image_count=image_count,
            char_count=char_count,
            page_marker_count=page_count,
            warnings=warnings,
        )
        print(f"wrote {work_dir / 'book.md'}")
        print(f"wrote {info_path}")
        return 0

    with tempfile.TemporaryDirectory(prefix=f"pdf-md-{engine}-") as tmp:
        staging = Path(tmp)
        if engine == "mineru":
            exe = shutil.which("mineru") or shutil.which("magic-pdf")
            if not exe:
                raise SystemExit("mineru / magic-pdf executable not found in PATH")
            _run_cli_engine([exe, "-p", str(source_path), "-o", str(staging)], "mineru")
        elif engine == "marker":
            exe = shutil.which("marker_single")
            if not exe:
                raise SystemExit("marker_single executable not found in PATH")
            _run_cli_engine(
                [exe, str(source_path), "--output_dir", str(staging), "--paginate_output"],
                "marker",
            )
        elif engine == "docling":
            exe = shutil.which("docling")
            if not exe:
                raise SystemExit("docling executable not found in PATH")
            _run_cli_engine(
                [
                    exe,
                    str(source_path),
                    "--to",
                    "md",
                    "--image-export-mode",
                    "referenced",
                    "--output",
                    str(staging),
                ],
                "docling",
            )
        main_md = _find_main_markdown(staging)
        content_list = _find_content_list_json(staging) if engine == "mineru" else None
        book_md, image_count, char_count, marker_count, warnings = (
            _normalize_markdown_and_images(
                main_md,
                work_dir,
                staging_root=staging,
                content_list_path=content_list,
                from_marker=(engine == "marker"),
            )
        )

    info_path = _write_extract_info(
        work_dir,
        engine=engine,
        source_name=source_path.name,
        page_count=None,
        image_count=image_count,
        char_count=char_count,
        page_marker_count=marker_count,
        warnings=warnings,
    )
    print(f"wrote {book_md}")
    print(f"wrote {info_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
