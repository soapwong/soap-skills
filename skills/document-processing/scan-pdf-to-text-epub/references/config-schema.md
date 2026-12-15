# 书籍配置规范 (`book-config.json`)

Schema v2 最小模板：

```json
{
  "schema_version": 2,
  "manifest": "work/manifest.json",
  "output_epub": "output/book.epub",
  "output_txt": "output/book.txt",
  "publication": {
    "identifier": "urn:uuid:00000000-0000-4000-8000-000000000000",
    "modified_utc": "2026-01-01T00:00:00Z",
    "isbn": "978-7-100-00000-0",
    "source_identifier": "978-7-100-00000-1",
    "contributors": [
      { "name": "张某", "role": "aut", "file_as": "Zhang, Mou" }
    ],
    "cover": { "page": 1 }
  },
  "metadata": {
    "title": "书名",
    "creator": "作者",
    "language": "zh-CN",
    "publisher": "出版社"
  },
  "content_start_page": 2,
  "content_end_page": 120,
  "page_offset": 0,
  "skip_pages": [],
  "running_headers": [],
  "header_patterns": [],
  "footer_patterns": [],
  "note_patterns": [],
  "replacements": {},
  "front_matter": [
    { "title": "序言", "start_page": 2, "end_page": 4, "strip_opening": true }
  ],
  "articles": [
    { "title": "第一章", "start_page": 5, "end_page": 30, "date": "", "strip_opening": true }
  ],
  "visuals": [
    {
      "id": "fig-001",
      "page": 10,
      "kind": "figure",
      "enabled": true,
      "order": 1,
      "caption": "图 1-1 示例",
      "crop": [100, 150, 500, 420],
      "text_exclusion_boxes": [[100, 150, 500, 420]],
      "anchor_y": 285
    }
  ],
  "ignored_visual_candidates": [],
  "text_checks": [],
  "forbidden_text": []
}
```

## 非显性语义说明

- **`page_offset`**：`印刷页码 - PDF 页码`，用于生成 EPUB `page-list` 与 `pagebreak` 标签。
- **`crop` / `text_exclusion_boxes` / `anchor_y`**：均使用 PDF 坐标系（`0..pdf_width`、`0..pdf_height`）。`crop` 为裁剪框，`text_exclusion_boxes` 为从正文流中剔除图内文字的遮罩区，`anchor_y` 决定视觉元素插入文本流的纵坐标位置。
- **`isbn` 与 `source_identifier`**：`isbn` 仅用于当前电子书自身；扫描源纸质书的 ISBN 应填 `source_identifier`。
- **`strip_opening`**：设为 `true` 时，自动剥离该章节/前置页首屏中与 `title` / `date` 重复的开篇行。
- **`skip_pages`**：填写需完全跳过不进入正文的 PDF 页码（如空白插页、广告页）。
- **Cover**：`publication.cover` 支持 `{ "page": <PDF页码> }` 或 `{ "file": "<本地 PNG/JPEG 路径>" }`。

## v1 配置迁移到 v2

1. 在原 v1 配置顶层补全 `publication` 对象（含 `identifier` 与 `modified_utc`）。
2. 若需将旧版 `visuals[].region` 升级为 `crop` / `text_exclusion_boxes` / `anchor_y` 并写入 `"schema_version": 2`，运行：
   ```powershell
   & $PYTHON "$SKILL_DIR\scripts\review_server.py" "$CONFIG" --upgrade-visuals-to-v2
   ```
