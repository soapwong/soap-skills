---
name: scan-pdf-to-text-epub
description: 将扫描版或图片型 PDF 书籍（尤其是中文书籍）转换为可重排的 EPUB 3，正文经过 OCR 后可搜索，并建立真实目录，同时把原书中的图、表、示意图和照片裁切后保留下来。适用于将扫描 PDF 转成文字 EPUB、修复插图丢失或图中文字混入正文的 OCR EPUB，以及反复检查 PDF 转 EPUB 的质量。不适用于以整页扫描图作为阅读内容的固定版式 EPUB。
---

# 扫描 PDF 转文字 EPUB

生成可重排的文字 EPUB，只把真正有意义的视觉内容保留为图片。视觉复核和重复校验是必做步骤，不是可选的润色工作。

## 运行环境

优先使用工作区自带的 Python。环境必须提供 `pypdfium2`、`pdfplumber`、`Pillow`、`rapidocr_onnxruntime`，最好也提供 `ebooklib`。不知道 Python 路径时，调用 `codex_app__load_workspace_dependencies` 获取。

运行命令前设置以下路径：

```text
SKILL_DIR=<包含本 SKILL.md 的目录>
PYTHON=<工作区 Python 可执行文件>
```

编辑书籍配置前，先阅读 [references/config-schema.md](references/config-schema.md)。

## 工作流程

### 1. 准备扫描文件

保持源 PDF 不变，并为本书建立独立的工作目录。

```powershell
& $PYTHON "$SKILL_DIR\scripts\prepare_scan.py" $PDF --work-dir $WORK_DIR --ocr-mode auto
```

只有脚本判断内嵌文本层可用时才使用它。纯扫描文件交给脚本选择 RapidOCR。检查脚本报告的识别模式，不要因为页面看起来像扫描图就假定它没有隐藏文本层。

### 2. 生成检查材料

```powershell
& $PYTHON "$SKILL_DIR\scripts\inspect_scan.py" "$WORK_DIR\manifest.json" `
  --title $TITLE --author $AUTHOR --publisher $PUBLISHER --publication-date $DATE
```

脚本会生成：

- `inspection.json`：可能的图表标题和文章日期。
- `book-config.json`：本书专用配置。
- `review/all-pages/`：用于发现无图题视觉内容的全书联系表。
- `review/candidate-pages/`：带图题框和 PDF 坐标网格的候选页。

### 3. 复核全书

检查每一张全书联系表，不能只看自动检测到图题的页面。把 OCR 图题匹配漏掉的示意图、照片、地图、书法或其他有意义的视觉内容补进配置。

每个自动检测到的视觉候选项必须采用以下一种处理方式：

- 在 `visuals` 中启用并完成配置。
- 把它的 `candidate_id` 记录到 `ignored_visual_candidates`，并在工作笔记中写明合理的忽略原因。

根据印刷目录和各章起始页建立真实的 `articles` 列表，确认标题、日期、起始页，以及推断或明确指定的结束页。

每个启用的视觉内容都要满足：

- `region` 覆盖印刷图像及其印刷图题。此纵向范围内的文字会从可重排正文中排除。
- `crop` 只包含视觉内容本身，通常不包含印刷图题；EPUB 会生成干净的语义化图注。
- 相邻正文句子必须位于 `region` 之外。
- 图题应显示在图片上方时使用 `kind: table`，应显示在图片下方时使用 `kind: figure`。
- 把视觉内容附近的正文句子加入 `text_checks`，避免错误边界悄悄删掉正文。
- 如果图中的独特标签、图例或坐标数字绝不能混入正文，把它们加入 `forbidden_text`。

坐标使用候选页上标注的 PDF 点数。禁止裁切整页；构建器会拒绝覆盖页面面积超过 75% 的裁切框。

### 4. 配置文本清理

按需设置：

- `running_headers`：重复出现的书名或文章页眉。
- `header_patterns`：只匹配可靠页眉的正则表达式。
- `footer_patterns`：只匹配可靠页脚的正则表达式。
- `note_patterns`：识别页底来源或出处说明，并将其移动到章节标题下方。
- `replacements`：已经对照扫描页确认无误的固定 OCR 错字替换。
- `skip_pages`：空白页，或已由生成目录替代的扫描目录页。
- `front_matter`：需要按阅读顺序保留的出版说明、序言等前置内容。
- `page_offset`：印刷页码与 PDF 页序号之间的偏移量。

不要猜测性修改 OCR 文字。每一项替换都必须与源扫描页核对。

### 5. 构建

```powershell
& $PYTHON "$SKILL_DIR\scripts\build_epub.py" "$WORK_DIR\book-config.json"
& $PYTHON "$SKILL_DIR\scripts\review_visuals.py" "$WORK_DIR\book-config.json"
```

构建结果必须同时包含 EPUB 和配套 TXT。检查每一张生成视觉联系表；如果标签、边框、图例或相邻正文靠近裁切边缘，还要单独打开该图片检查。

反复调整配置并重新构建，直到所有图片完整，且没有夹带无关正文。

### 6. 反复校验

```powershell
& $PYTHON "$SKILL_DIR\scripts\validate_epub.py" "$WORK_DIR\book-config.json"
```

每次修改图片边界或文本清理规则后都要运行校验，最终重建后再运行一次。校验不通过时不得报告完成。

校验器会检查：

- EPUB ZIP 文件顺序和完整性。
- XML/XHTML 解析、清单、书脊、链接、导航和元数据。
- 视觉内容数量、图注、替代文本、PNG 有效性，以及是否存在整页图片。
- 每个检测候选项是否已嵌入或明确忽略。
- 章节标题和日期。
- EPUB 正文与配套 TXT 是否一致。
- 必须保留的文字、禁止泄漏的图内文字、源页面抽样文字；环境可用时还会通过独立的 `ebooklib` 解析。

## 质量门槛

只有同时满足以下条件才算完成：

1. 正文可选择、可搜索、可重排。
2. 阅读内容不使用整页扫描图。
3. 原书中真正的图、表、示意图和照片都以本地裁切图片保留。
4. 坐标轴、图例和表格单元格文字不会散落成正文段落。
5. 视觉内容相邻的正文句子仍可搜索。
6. 导航使用真实的章节或文章标题。
7. 生成图片至少经过两轮视觉检查：先看总览，再单独检查高风险裁切。
8. 最终重建后的校验通过。

除非用户要求删除，否则保留中间页面、OCR 数据、配置、联系表和校验材料。它们是以后修正问题所需的审计记录。
