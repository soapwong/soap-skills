#!/usr/bin/env python3
"""Deterministic Markdown audit and rule-based cleaning for EPUB conversion."""

from __future__ import annotations

import argparse
from collections import Counter
from difflib import SequenceMatcher
import hashlib
import json
import re
import sys
import unicodedata
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from PIL import Image


HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
HTML_IMG_RE = re.compile(
    r"<img\b[^>]*?\bsrc\s*=\s*(['\"])([^'\"]+)\1[^>]*>", re.IGNORECASE
)
HTML_ALT_RE = re.compile(r"\balt\s*=\s*(['\"])([^'\"]*)\1", re.IGNORECASE)
HTML_TABLE_RE = re.compile(r"<table\b", re.IGNORECASE)
MD_TABLE_SEP_RE = re.compile(r"^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*:?-{3,}:?\s*\|?\s*$")
PAGE_NUMBER_LINE_RE = re.compile(r"^\s*[-—–]?\s*(\d{1,4})\s*[-—–]?\s*$")
PDF_PAGE_MARKER_RE = re.compile(r"^\s*<!--\s*pdf-page:\s*(\d+)\s*-->\s*$")
PRINT_PAGE_MARKER_RE = re.compile(
    r"^\s*<!--\s*print-page:\s*([A-Za-z0-9ivxlcdmIVXLCDM-]+)\s*-->\s*$"
)
TOC_HEADINGS = frozenset({"目录", "目次", "contents"})
TOC_ENTRY_RE = re.compile(
    r"^\s*(?P<title>.+?)(?:\s*[.．。…·_\-]{2,}\s*|\s{2,})(?P<page>[0-9０-９]{1,4})\s*$"
)
GARBLED_RE = re.compile(r"\ufffd|\ufffc|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
URL_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
MD_SYNTAX_PREFIXES = ("#", ">", "- ", "* ", "+ ", "```", "~~~", "|", "---", "***", "___", "<!--", "<table", "<img", "$$")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Audit extracted Markdown + images/ and optionally apply cleaning rules."
    )
    parser.add_argument("markdown", type=Path, help="Input Markdown file (e.g. book.md).")
    parser.add_argument("--meta", type=Path, help="Path to epub-meta.json.")
    parser.add_argument("--report-json", type=Path, help="Output JSON audit report path.")
    parser.add_argument("--report-md", type=Path, help="Output Markdown audit report path.")
    parser.add_argument(
        "--apply-clean",
        action="store_true",
        help="Apply cleaning rules from epub-meta.json and write <stem>.cleaned.md.",
    )
    return parser.parse_args()


def _is_remote_or_data(target: str) -> bool:
    stripped = target.strip()
    if not stripped or stripped.startswith(("#", "data:")):
        return True
    if len(stripped) >= 2 and stripped[1] == ":" and stripped[0].isalpha():
        return False
    return bool(URL_SCHEME_RE.match(stripped))


def _strip_md_target(raw_target: str) -> str:
    text = raw_target.strip()
    if text.startswith("<"):
        end = text.find(">")
        if end > 0:
            return text[1:end]
    match = re.match(r'^(\S+)\s+["\'].*["\']$', text)
    if match:
        return match.group(1)
    return text


def _stable_identifier(text: str) -> str:
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_OID, digest)}"


def _identity_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return "".join(ch for ch in normalized if ch.isalnum())


def _parse_printed_toc_entries(
    lines: list[str], headings: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    toc_heading_lines = [
        item["line"]
        for item in headings
        if _identity_text(item["title"]) in TOC_HEADINGS
    ]
    entries: list[dict[str, Any]] = []
    if toc_heading_lines:
        start = toc_heading_lines[0]
        next_heading_line = next(
            (item["line"] for item in headings if item["line"] > start),
            len(lines) + 1,
        )
        for line_no in range(start + 1, next_heading_line):
            normalized = unicodedata.normalize("NFKC", lines[line_no - 1])
            m = TOC_ENTRY_RE.fullmatch(normalized)
            if not m:
                continue
            title = " ".join(m.group("title").split()).strip(".．。…·_- ")
            if _identity_text(title):
                entries.append(
                    {
                        "line": line_no,
                        "title": title,
                        "printed_page": int(m.group("page")),
                    }
                )
        if entries:
            return entries

    # Fallback: detect a cluster of >= 3 consecutive TOC-like lines in the first 40% of lines
    limit = max(30, int(len(lines) * 0.4))
    cluster: list[dict[str, Any]] = []
    for line_no, raw_line in enumerate(lines[:limit], start=1):
        normalized = unicodedata.normalize("NFKC", raw_line)
        m = TOC_ENTRY_RE.fullmatch(normalized)
        if m:
            title = " ".join(m.group("title").split()).strip(".．。…·_- ")
            if _identity_text(title):
                cluster.append(
                    {
                        "line": line_no,
                        "title": title,
                        "printed_page": int(m.group("page")),
                    }
                )
                continue
        if len(cluster) >= 3:
            return cluster
        if raw_line.strip():
            cluster = []
    return cluster if len(cluster) >= 3 else []


def _align_toc_and_infer_offset(
    lines: list[str],
    headings: list[dict[str, Any]],
    standalone_page_numbers: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    toc_entries = _parse_printed_toc_entries(lines, headings)
    body_headings = [
        item
        for item in headings
        if _identity_text(item["title"]) not in TOC_HEADINGS
    ]
    aligned_entries: list[dict[str, Any]] = []
    unmatched_entries: list[dict[str, Any]] = []
    offset_samples: list[int] = []

    cursor_line = 0
    for entry in toc_entries:
        target = _identity_text(entry["title"])
        best: tuple[float, dict[str, Any]] | None = None
        for heading in body_headings:
            if heading["line"] <= cursor_line:
                continue
            cand = _identity_text(heading["title"])
            if not cand:
                continue
            score = SequenceMatcher(None, target, cand, autojunk=False).ratio()
            if best is None or score > best[0]:
                best = (score, heading)
        if best is not None and best[0] >= 0.85:
            matched_h = best[1]
            cursor_line = matched_h["line"]
            matched_pdf_page = matched_h.get("pdf_page")
            if isinstance(matched_pdf_page, int):
                offset_samples.append(entry["printed_page"] - matched_pdf_page)
            aligned_entries.append(
                {
                    "title": entry["title"],
                    "printed_page": entry["printed_page"],
                    "matched_heading_line": matched_h["line"],
                    "matched_heading_title": matched_h["title"],
                    "matched_pdf_page": matched_pdf_page,
                }
            )
        else:
            unmatched_entries.append(
                {
                    "title": entry["title"],
                    "printed_page": entry["printed_page"],
                }
            )
            aligned_entries.append(
                {
                    "title": entry["title"],
                    "printed_page": entry["printed_page"],
                    "matched_heading_line": None,
                    "matched_heading_title": None,
                    "matched_pdf_page": None,
                }
            )

    # Also gather offset samples from standalone page numbers when pdf_page is known
    for item in standalone_page_numbers:
        pdf_page = item.get("pdf_page")
        m = PAGE_NUMBER_LINE_RE.match(item["text"])
        if isinstance(pdf_page, int) and m:
            offset_samples.append(int(m.group(1)) - pdf_page)

    inferred_offset: int | None = None
    offset_support = 0
    if offset_samples:
        counts = Counter(offset_samples)
        top_offset, top_count = sorted(
            counts.items(), key=lambda kv: (-kv[1], kv[0])
        )[0]
        if top_count >= 2 and (top_count / len(offset_samples)) >= 0.67:
            inferred_offset = top_offset
            offset_support = top_count

    toc_alignment = {
        "printed_toc_entries": aligned_entries,
        "matched_count": len(aligned_entries) - len(unmatched_entries),
        "unmatched_entries": unmatched_entries,
    }
    pagination_extra = {
        "inferred_page_offset": inferred_offset,
        "offset_support": offset_support,
        "offset_sample_count": len(offset_samples),
    }
    return toc_alignment, pagination_extra


def _audit_markdown_text(text: str, md_dir: Path) -> dict[str, Any]:
    lines = text.splitlines()
    headings: list[dict[str, Any]] = []
    in_fence = False
    md_table_count = 0
    repeated_counter: Counter[str] = Counter()
    standalone_page_numbers: list[dict[str, Any]] = []
    garbled_lines: list[dict[str, Any]] = []
    pdf_page_marker_count = 0
    print_page_marker_count = 0
    current_pdf_page: int | None = None

    for line_no, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()
        if FENCE_RE.match(raw_line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue

        pdf_marker = PDF_PAGE_MARKER_RE.match(raw_line)
        if pdf_marker:
            pdf_page_marker_count += 1
            current_pdf_page = int(pdf_marker.group(1))
            continue

        if PRINT_PAGE_MARKER_RE.match(raw_line):
            print_page_marker_count += 1
            continue

        heading_match = HEADING_RE.match(raw_line)
        if heading_match:
            headings.append(
                {
                    "line": line_no,
                    "level": len(heading_match.group(1)),
                    "title": heading_match.group(2).strip(),
                    "section_chars": 0,
                    "pdf_page": current_pdf_page,
                }
            )
            continue

        if MD_TABLE_SEP_RE.match(raw_line):
            md_table_count += 1

        if PAGE_NUMBER_LINE_RE.match(raw_line):
            standalone_page_numbers.append(
                {
                    "line": line_no,
                    "text": stripped,
                    "pdf_page": current_pdf_page,
                }
            )

        if GARBLED_RE.search(raw_line):
            garbled_lines.append({"line": line_no, "excerpt": stripped[:80]})

        if (
            2 <= len(stripped) <= 45
            and not stripped.startswith(MD_SYNTAX_PREFIXES)
            and not PAGE_NUMBER_LINE_RE.match(raw_line)
            and not MD_IMAGE_RE.fullmatch(stripped)
        ):
            repeated_counter[stripped] += 1

    # Compute section character counts between consecutive headings
    for index, heading in enumerate(headings):
        start_line = heading["line"]
        end_line = headings[index + 1]["line"] - 1 if index + 1 < len(headings) else len(lines)
        section_text = "\n".join(lines[start_line:end_line])
        heading["section_chars"] = sum(1 for ch in section_text if not ch.isspace())

    heading_warnings: list[str] = []
    h1_count = sum(1 for item in headings if item["level"] == 1)
    if not headings:
        heading_warnings.append("no Markdown headings detected; EPUB will have a single chapter")
    elif h1_count == 0:
        heading_warnings.append("no H1 (#) headings detected; consider split_level=2")
    for item in headings:
        if item["section_chars"] > 40000:
            heading_warnings.append(
                f"long section ({item['section_chars']} chars) at line {item['line']}: {item['title']}"
            )
        elif item["section_chars"] < 20 and item["level"] == 1:
            heading_warnings.append(
                f"very short H1 section ({item['section_chars']} chars) at line {item['line']}: {item['title']}"
            )

    # Image audit
    image_refs: list[tuple[str, str]] = []
    for match in MD_IMAGE_RE.finditer(text):
        alt = match.group(1).strip()
        src = _strip_md_target(match.group(2))
        image_refs.append((alt, src))
    for match in HTML_IMG_RE.finditer(text):
        src = match.group(3).strip()
        alt_match = HTML_ALT_RE.search(match.group(0))
        alt = alt_match.group(2).strip() if alt_match else ""
        image_refs.append((alt, src))

    missing_images: list[str] = []
    corrupt_images: list[str] = []
    referenced_resolved: set[Path] = set()
    missing_alt_count = 0

    for alt, src in image_refs:
        if not alt:
            missing_alt_count += 1
        if _is_remote_or_data(src):
            continue
        rel = unquote(src).replace("\\", "/")
        resolved = (md_dir / rel).resolve()
        if not resolved.is_file():
            if src not in missing_images:
                missing_images.append(src)
            continue
        referenced_resolved.add(resolved)
        try:
            with Image.open(resolved) as img:
                img.verify()
        except Exception:
            if src not in corrupt_images:
                corrupt_images.append(src)

    images_dir = md_dir / "images"
    unreferenced_images: list[str] = []
    if images_dir.is_dir():
        for file in sorted(images_dir.iterdir()):
            if file.is_file() and file.resolve() not in referenced_resolved:
                unreferenced_images.append(f"images/{file.name}")

    repeated_short_lines = [
        {"text": line_text, "count": count}
        for line_text, count in repeated_counter.most_common(30)
        if count >= 4
    ]

    toc_alignment, pagination_extra = _align_toc_and_infer_offset(
        lines, headings, standalone_page_numbers
    )
    pagination = {
        "pdf_page_marker_count": pdf_page_marker_count,
        "print_page_marker_count": print_page_marker_count,
        **pagination_extra,
    }

    return {
        "schema_version": 1,
        "summary": {
            "line_count": len(lines),
            "char_count": sum(1 for ch in text if not ch.isspace()),
            "heading_count": len(headings),
            "h1_count": h1_count,
            "image_ref_count": len(image_refs),
            "html_table_count": len(HTML_TABLE_RE.findall(text)),
            "md_table_count": md_table_count,
        },
        "pagination": pagination,
        "toc_alignment": toc_alignment,
        "headings": headings,
        "heading_warnings": heading_warnings,
        "images": {
            "missing_images": missing_images,
            "corrupt_images": corrupt_images,
            "unreferenced_images": unreferenced_images,
            "missing_alt_count": missing_alt_count,
        },
        "noise": {
            "repeated_short_lines": repeated_short_lines,
            "standalone_page_numbers": standalone_page_numbers[:50],
            "standalone_page_number_total": len(standalone_page_numbers),
            "garbled_lines": garbled_lines[:50],
            "garbled_line_total": len(garbled_lines),
        },
    }


def _render_audit_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    images = report["images"]
    noise = report["noise"]
    lines = [
        "# Markdown 转换质量审计报告",
        "",
        "## 1. 全书概览",
        "",
        f"- 总行数：{summary['line_count']}",
        f"- 有效字符数：{summary['char_count']}",
        f"- 标题数：{summary['heading_count']}（其中一级标题 H1：{summary['h1_count']}）",
        f"- 图片引用数：{summary['image_ref_count']}",
        f"- 表格数：HTML 表格 {summary['html_table_count']} 个，Markdown 表格 {summary['md_table_count']} 个",
        "",
        "## 2. 章节标题树",
        "",
    ]
    if report["headings"]:
        for item in report["headings"][:80]:
            indent = "  " * (item["level"] - 1)
            lines.append(
                f"{indent}- L{item['line']} `H{item['level']}` {item['title']}（约 {item['section_chars']} 字）"
            )
        if len(report["headings"]) > 80:
            lines.append(f"- ...（共 {len(report['headings'])} 个标题，其余见 JSON）")
    else:
        lines.append("- 未检测到 Markdown 标题")

    if report["heading_warnings"]:
        lines.extend(["", "### 章节结构提醒", ""])
        for warning in report["heading_warnings"]:
            lines.append(f"- {warning}")

    lines.extend(
        [
            "",
            "## 3. 图片完整性检查",
            "",
            f"- 缺失图片：{len(images['missing_images'])} 项",
            f"- 损坏图片：{len(images['corrupt_images'])} 项",
            f"- 未被正文引用的 images/ 文件：{len(images['unreferenced_images'])} 项",
            f"- 缺少 alt 描述的图片引用：{images['missing_alt_count']} 处",
        ]
    )
    for key, label in (
        ("missing_images", "缺失图片列表"),
        ("corrupt_images", "损坏图片列表"),
        ("unreferenced_images", "未引用图片列表"),
    ):
        items = images[key]
        if items:
            lines.append(f"- {label}：{', '.join(items[:20])}")

    lines.extend(["", "## 4. 残留噪声候选（页眉 / 页脚 / 页码 / 乱码）", ""])
    if noise["repeated_short_lines"]:
        lines.append("### 高频重复短行（疑似页眉/页脚，可写入 epub-meta.json 的 remove_exact_lines）")
        for item in noise["repeated_short_lines"]:
            lines.append(f"- 出现 {item['count']} 次：`{item['text']}`")
    else:
        lines.append("- 高频重复短行：无")

    lines.append("")
    lines.append(f"- 独立页码行：共 {noise['standalone_page_number_total']} 处")
    if noise["standalone_page_numbers"]:
        sample = ", ".join(
            f"L{item['line']}:{item['text']}" for item in noise["standalone_page_numbers"][:15]
        )
        lines.append(f"  - 示例：{sample}")

    lines.append(f"- 疑似乱码/控制字符行：共 {noise['garbled_line_total']} 处")
    for item in noise["garbled_lines"][:15]:
        lines.append(f"  - L{item['line']}：`{item['excerpt']}`")

    pagination = report.get("pagination", {})
    toc_alignment = report.get("toc_alignment", {})
    lines.extend(
        [
            "",
            "## 5. 页码与原书目录对齐",
            "",
            f"- PDF 页码锚点（`<!-- pdf-page: N -->`）：{pagination.get('pdf_page_marker_count', 0)} 个",
            f"- 印刷页码锚点（`<!-- print-page: P -->`）：{pagination.get('print_page_marker_count', 0)} 个",
            f"- 推断 `page_offset`（印刷页码 - PDF页码）：{pagination.get('inferred_page_offset') if pagination.get('inferred_page_offset') is not None else '未推断'}（一致样本 {pagination.get('offset_support', 0)}/{pagination.get('offset_sample_count', 0)}）",
        ]
    )
    printed_entries = toc_alignment.get("printed_toc_entries", [])
    if printed_entries:
        lines.append(
            f"- 原书目录条目：{len(printed_entries)} 条，成功匹配标题 {toc_alignment.get('matched_count', 0)} 条"
        )
        unmatched = toc_alignment.get("unmatched_entries", [])
        if unmatched:
            lines.append("- 未匹配的原书目录条目：")
            for item in unmatched[:15]:
                lines.append(f"  - p.{item['printed_page']} {item['title']}")

    return "\n".join(lines) + "\n"


def _default_meta(md_path: Path, text: str, report: dict[str, Any]) -> dict[str, Any]:
    headings = report["headings"]
    h1 = next((item["title"] for item in headings if item["level"] == 1), None)
    title = h1 or (headings[0]["title"] if headings else md_path.stem)
    if title == "book" and md_path.parent.name.endswith("_md_epub_work"):
        title = md_path.parent.name[: -len("_md_epub_work")]
    split_level = 1
    if report["summary"]["h1_count"] <= 1 and sum(
        1 for item in headings if item["level"] == 2
    ) >= 2:
        split_level = 2
    inferred_offset = report.get("pagination", {}).get("inferred_page_offset")
    return {
        "title": title,
        "author": "",
        "language": "zh-CN",
        "publisher": "",
        "date": "",
        "identifier": _stable_identifier(text),
        "modified_utc": "2026-01-01T00:00:00Z",
        "cover": "",
        "split_level": split_level,
        "toc_max_depth": 3,
        "page_offset": inferred_offset if isinstance(inferred_offset, int) else 0,
        "preserve_page_markers": True,
        "show_page_numbers": False,
        "remove_exact_lines": [],
        "remove_regex_patterns": [],
        "replacements": {},
    }


def _apply_cleaning(text: str, meta: dict[str, Any]) -> str:
    exact = {str(item).strip() for item in meta.get("remove_exact_lines", []) if str(item).strip()}
    patterns = [
        re.compile(str(pat))
        for pat in meta.get("remove_regex_patterns", [])
        if str(pat)
    ]
    replacements = {
        str(k): str(v)
        for k, v in (meta.get("replacements", {}) or {}).items()
        if str(k)
    }
    preserve_markers = bool(meta.get("preserve_page_markers", True))
    has_pdf_markers = bool(
        re.search(r"^\s*<!--\s*pdf-page:\s*\d+\s*-->\s*$", text, re.MULTILINE)
    )

    cleaned_lines: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if FENCE_RE.match(line):
            in_fence = not in_fence
            cleaned_lines.append(line)
            continue
        if not in_fence:
            if PDF_PAGE_MARKER_RE.match(line) or PRINT_PAGE_MARKER_RE.match(line):
                cleaned_lines.append(line.strip())
                continue
            stripped = line.strip()
            page_num_match = PAGE_NUMBER_LINE_RE.match(line)
            removed_by_rule = (
                stripped in exact
                or any(pattern.search(line) for pattern in patterns)
            )
            if removed_by_rule:
                if preserve_markers and not has_pdf_markers and page_num_match:
                    cleaned_lines.append(f"<!-- print-page: {int(page_num_match.group(1))} -->")
                continue
            for old, new in replacements.items():
                line = line.replace(old, new)
        cleaned_lines.append(line)

    result = "\n".join(cleaned_lines)
    result = re.sub(r"\n{3,}", "\n\n", result).strip() + "\n"
    return result


def main() -> int:
    args = parse_args()
    md_path = args.markdown.resolve()
    if not md_path.is_file():
        raise SystemExit(f"Markdown file not found: {md_path}")

    text = md_path.read_text(encoding="utf-8")
    report = _audit_markdown_text(text, md_path.parent)

    meta_path = (args.meta or md_path.parent / "epub-meta.json").resolve()
    if meta_path.is_file():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    else:
        meta = _default_meta(md_path, text, report)
        meta_path.parent.mkdir(parents=True, exist_ok=True)
        meta_path.write_text(
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"wrote {meta_path}")

    report_json = (args.report_json or md_path.parent / "audit-report.json").resolve()
    report_md = (args.report_md or md_path.parent / "audit-report.md").resolve()
    report_json.parent.mkdir(parents=True, exist_ok=True)
    report_md.parent.mkdir(parents=True, exist_ok=True)
    report_json.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    report_md.write_text(_render_audit_markdown(report), encoding="utf-8")
    print(f"wrote {report_json}")
    print(f"wrote {report_md}")

    if args.apply_clean:
        cleaned_text = _apply_cleaning(text, meta)
        cleaned_path = md_path.with_name(f"{md_path.stem}.cleaned.md")
        cleaned_path.write_text(cleaned_text, encoding="utf-8", newline="\n")
        print(f"wrote {cleaned_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
