---
name: scan-pdf-to-text-epub
description: 将扫描版或图片型 PDF 书籍（尤其是中文书籍）转换为可重排的 EPUB 3，正文经过 OCR 后可搜索，并建立真实目录，同时把原书中的图、表、示意图和照片裁切后保留下来。适用于将扫描 PDF 转成文字 EPUB、修复插图丢失或图中文字混入正文的 OCR EPUB，以及反复检查 PDF 转 EPUB 的质量。不适用于以整页扫描图作为阅读内容的固定版式 EPUB。
---

# 扫描 PDF 转文字 EPUB

将扫描版 PDF 转为可重排的文字 EPUB 3，仅保留有意义的插图/表格为图片。若无需逐页像素坐标精修、交互拖框或 EPUBCheck 发布门禁，优先改用 `pdf-md-to-epub`。

配置字段与模板见 [references/config-schema.md](references/config-schema.md)。

## 模式选择

- **快速模式（日常自读）**：依赖 `inspect_scan.py --with-reports` 生成的风险摘要（`review/ocr-quality.json`、`review/structure-suggestions.json`）与 `visual-candidates-*.png` 处理异常；迭代调框时用 `validate_epub.py $CONFIG --skip-external` 跳过外部校验。
- **出版级模式（正式发布 / 复杂版式 / 零漏图）**：逐张目视检查 `review/all-pages/` 与 `review/generated-visuals/` 联系表，使用本地工作台复核边界，并执行可重现构建与完整外部校验。

## 工作流程

设置路径 `SKILL_DIR`（本 `SKILL.md` 所在目录）与工作区 `PYTHON` 后按序执行（参数详情见各脚本 `--help`）：

```powershell
& $PYTHON "$SKILL_DIR\scripts\prepare_scan.py" "$PDF" --work-dir "$WORK_DIR"
& $PYTHON "$SKILL_DIR\scripts\inspect_scan.py" "$MANIFEST" --with-reports
# 可选：启动本地复核工作台（只绑定 127.0.0.1，用后关闭）
& $PYTHON "$SKILL_DIR\scripts\review_server.py" "$CONFIG"
# 构建 EPUB + TXT 并验证字节可重现
& $PYTHON "$SKILL_DIR\scripts\build_epub.py" "$CONFIG" --verify-reproducible
# 正式发布校验（需 Java + EPUBCheck）
& $PYTHON "$SKILL_DIR\scripts\validate_epub.py" "$CONFIG" --require-epubcheck
```

## 关键判断与规范

- **禁止臆测信息**：`replacements`、`publication.modified_utc`、图表 `caption` 及出版元数据必须依据原书扫描页核实，不得凭空猜测或复用默认值。
- **隐私与仓库隔离**：私人 PDF、工作目录、配置、审计报告和生成的 EPUB/TXT 仅保留在本地，不得提交到代码仓库。
- **出版级目视检查**：正式发布前必须逐张检查 `review/all-pages/` 联系表（防止漏图或误删）及 `review/generated-visuals/`（确保裁切无多余字迹且图文一一对应）。
- **正则精准锚定**：`note_patterns`、`header_patterns`、`footer_patterns` 须使用行首/行尾或页眉页脚区域锚定；严禁用宽泛正则误删正文或有效旁注。
- **ISBN 区分**：当前 EPUB 自身的 ISBN 填 `publication.isbn`；原纸质书 ISBN 填 `publication.source_identifier`。
- **发布门禁**：正式交付必须通过 `build_epub.py --verify-reproducible` 与 `validate_epub.py --require-epubcheck`，降级跳过外部校验的结果不可作为发布结论。
