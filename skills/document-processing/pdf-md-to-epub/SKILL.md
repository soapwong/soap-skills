---
name: pdf-md-to-epub
description: 当用户说“把这本 PDF 转成 md 后再转 EPUB”“PDF 转 Markdown 再转 EPUB”“快速把 PDF 转 EPUB”或导入 MinerU（本地或 mineru.net 导出 zip）、Marker、Docling 提取的图文 Markdown 时触发。先用免费开源引擎将 PDF 提取为带本地图片目录和页码锚点的 Markdown，再由脚本生成紧凑文本审计报告供大模型低 Token 复查，最后 1:1 还原原书页码（page-list）和多级目录并打包为可重排 EPUB 3 与配套 TXT。若用户明确要求出版级像素坐标精修、工作台人工拖框或 EPUBCheck 发布门禁，请改用 scan-pdf-to-text-epub。
---

# PDF 转图文 Markdown 再转 EPUB

由开源引擎完成 OCR/版面与插图提取，大模型仅依据紧凑文本审计报告做轻量清洗与目录确认，再由脚本打包为带 `page-list` 和多级目录的 EPUB 3。

## 引擎选型

| 场景 | 引擎 | 入口形式 |
| --- | --- | --- |
| 中文扫描书 / 公式表格 | MinerU | 本地 `mineru` 或 `mineru.net` `.zip` |
| 英文 / GPU 批量高速 | Marker | 本地 `marker_single` |
| 现代报告 / MIT 协议 | Docling | 本地 `docling` |
| 纯文字版 PDF | PyMuPDF | 内置 `pymupdf`（免模型） |

## 工作流程

设置 `SKILL_DIR`（本 `SKILL.md` 目录）与工作区 `PYTHON`（参数详情见 `--help`）：

```powershell
# 1. 提取或导入为标准化 book.md + images/ + extract-info.json
& $PYTHON "$SKILL_DIR\scripts\extract_pdf_md.py" "$INPUT_PDF_OR_ZIP_OR_MD" --work-dir "$WORK_DIR" --engine auto

# 2. 生成紧凑审计报告 audit-report.md / .json 与模板 epub-meta.json
& $PYTHON "$SKILL_DIR\scripts\audit_markdown.py" "$WORK_DIR\book.md"

# 3. 审阅 audit-report.md 后按需补全 epub-meta.json（metadata、page_offset、remove_regex_patterns、replacements），并执行自动清洗
& $PYTHON "$SKILL_DIR\scripts\audit_markdown.py" "$WORK_DIR\book.md" --meta "$WORK_DIR\epub-meta.json" --apply-clean

# 4. 生成并校验 EPUB 3 + 配套 TXT
& $PYTHON "$SKILL_DIR\scripts\md_to_epub.py" "$WORK_DIR\book.cleaned.md" --meta "$WORK_DIR\epub-meta.json"
```

## 关键判断与规范

- **低 Token 边界**：严禁通读整本 `book.md` 或把页面截图喂给大模型；仅读取 `audit-report.md` 及 `book.md` 开头约 40 行来判断书名、作者、目录与清洗规则。
- **清洗前确认结构**：先依据 `audit-report.md` 的目录对照和推断 `page_offset` 确认书名、作者、`split_level`、`toc_max_depth` 与页码偏移，再执行 `--apply-clean`。
- **升级切换边界**：遇到插图裁切粘连正文、需要逐页人工拖框或要求 EPUBCheck 正式发布门禁时，切换至 `scan-pdf-to-text-epub`。
