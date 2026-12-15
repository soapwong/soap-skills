---
name: pdf-md-to-epub
description: 当用户说“把这本 PDF 转成 md 后再转 EPUB”“PDF 转 Markdown 再转 EPUB”“快速把 PDF 转 EPUB”或导入 MinerU（本地或 mineru.net 导出 zip）、Marker、Docling 提取的图文 Markdown 时触发。先用免费开源引擎将 PDF 提取为带本地图片目录和页码锚点的 Markdown，再由脚本生成紧凑文本审计报告供大模型低 Token 复查，最后 1:1 还原原书页码（page-list）和多级目录并打包为可重排 EPUB 3 与配套 TXT。若用户明确要求出版级像素坐标精修、工作台人工拖框或 EPUBCheck 发布门禁，请改用 scan-pdf-to-text-epub。
---

# PDF 转图文 Markdown 再转 EPUB

用成熟的开源文档解析引擎把“看图、版面识别、图表裁切、公式/表格提取”这些重计算交给本地/免费专项模型，大模型只负责**阅读紧凑的文本审计报告**、补充清洗规则和章节切分，最后由脚本一键编译成 EPUB 3。

与 `scan-pdf-to-text-epub` 的定位差异：

- **`pdf-md-to-epub`（本 Skill，快且省 Token）**：不要求 Agent 逐张看全书联系表或手填 PDF 坐标，适合日常阅读、技术书、研报、带公式/表格的扫描书快速转 EPUB。
- **`scan-pdf-to-text-epub`**：适合出版级精修、需要逐页人工拖框、双栏/侧栏精细几何控制及 EPUBCheck 发布门禁的场景。

## 运行环境

- 必需：`Python 3.10+`、`Pillow`；建议安装 `ebooklib` 用于独立解析校验。
- PDF → Markdown 引擎（按场景任选其一，全部免费开源）：
  - **中文扫描书 / 复杂公式表格首选**：`MinerU`（本地 CLI `mineru` / `magic-pdf`，或直接把 PDF 上传到免费官方网页版 `mineru.net` 解析后下载 `.zip` 导出包）。
  - **英文 / 批量高速 GPU**：`Marker`（`marker_single`）。
  - **企业 / MIT 协议 / 现代报告**：`Docling`（`docling`）。
  - **纯文字版 PDF（含内嵌文本与插图）**：`PyMuPDF`（`pymupdf`，无需额外下载模型）。

设置路径变量：

```text
SKILL_DIR=<包含本 SKILL.md 的目录>
PYTHON=<工作区 Python 可执行文件>
```

## 工作流程

### 1. 提取 PDF 为图文 Markdown

根据手头条件选择以下任一入口，都会在 `$WORK_DIR` 下生成标准化后的 `book.md`、`images/` 和 `extract-info.json`：

```powershell
# A. 自动探测本地可用引擎（MinerU -> Marker -> Docling -> PyMuPDF）
& $PYTHON "$SKILL_DIR\scripts\extract_pdf_md.py" $PDF --work-dir $WORK_DIR

# B. 导入从 mineru.net 等网页端免费导出的 .zip 压缩包
& $PYTHON "$SKILL_DIR\scripts\extract_pdf_md.py" --from-zip $MINERU_ZIP --work-dir $WORK_DIR

# C. 已有本地 Markdown + 图片目录，直接导入规范化
& $PYTHON "$SKILL_DIR\scripts\extract_pdf_md.py" --from-md $EXISTING_MD --work-dir $WORK_DIR
```

如果本地未安装 MinerU/Marker/Docling 且 PDF 属于扫描件，`pymupdf` 会在检测到每页平均有效字符低于 40 时立即停止并给出免费导入指引，避免浪费时间生成空文本。

### 2. 生成文本审计报告（零大模型耗时的本地预检）

```powershell
& $PYTHON "$SKILL_DIR\scripts\audit_markdown.py" "$WORK_DIR\book.md"
```

脚本会在 1 秒内产出：

- `audit-report.md` / `audit-report.json`：全书字数、多级标题树、缺失/损坏/未引用图片、高频重复短行（疑似页眉/页脚）、独立页码行、乱码行，以及**页码与原书目录对齐**（解析印刷目录、匹配正文标题并自动反推 `page_offset`）。
- `epub-meta.json`（仅在不存在时生成初始模板）：包含 `title`、`author`、`language`、`split_level`、`toc_max_depth`、`page_offset`、`preserve_page_markers`、`show_page_numbers`、`remove_exact_lines`、`remove_regex_patterns`、`replacements` 和 `cover`。

### 3. 大模型低 Token 复查与规则清洗

Agent **不需要阅读整本 `book.md` 或几十张扫描图**，只需：

1. 读取精简的 `audit-report.md`（通常仅几十行），核对**章节标题树**和**页码与原书目录对齐**结果（若有未匹配的原书目录条目，可补全对应标题层级）。
2. 结合 `book.md` 开头几十行确认书名、作者、`split_level`（按 `#` 还是 `##` 拆章）与 `page_offset`（印刷页码 - PDF 页码）。
3. 把需要清理的页眉页脚、页码正则或明显错字写入 `epub-meta.json` 的 `remove_exact_lines`、`remove_regex_patterns`、`replacements`。开启 `preserve_page_markers: true` 时，`--apply-clean` 会保留 `<!-- pdf-page: N -->` 锚点，或在无 PDF 锚点时自动把清理掉的独立页码行转为 `<!-- print-page: P -->`。
4. 运行规则清洗，生成不破坏原稿的 `book.cleaned.md`：

```powershell
& $PYTHON "$SKILL_DIR\scripts\audit_markdown.py" "$WORK_DIR\book.md" --apply-clean
```

### 4. 编译为 EPUB 3 与配套 TXT（含内置校验）

```powershell
& $PYTHON "$SKILL_DIR\scripts\md_to_epub.py" "$WORK_DIR\book.cleaned.md"
```

默认自动加载同目录 `epub-meta.json`：
- **1:1 还原多级目录**：根据标题层级（默认 `toc_max_depth: 3`）生成带精确锚点的嵌套 `nav.xhtml` 与 `toc.ncx`。
- **1:1 还原原书页码**：将 `<!-- pdf-page: N -->`（结合 `page_offset`）和 `<!-- print-page: P -->` 编译为标准 EPUB 3 `epub:type="pagebreak"` 锚点与 `<nav epub:type="page-list">` 页码导航；需要正文内显示 `[页码]` 时传 `--show-page-numbers`（或设置 `show_page_numbers: true`）。
- **内置校验**：检查 ZIP 完整性、XHTML 严格解析、资源与目录/页码片段锚点有效性与 `ebooklib` 解析（传入 `--no-validate` 可跳过）。相同输入连续构建生成的 EPUB SHA-256 一致，并同步输出配套 `.txt`。
