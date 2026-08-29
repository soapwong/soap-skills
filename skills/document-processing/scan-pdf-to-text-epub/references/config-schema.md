# 书籍配置

配置文件使用 UTF-8 JSON。程序读取的配置键必须保留英文；本文只将说明文字改为中文。坐标使用从页面左上角开始计算的 PDF 点数。先运行 `inspect_scan.py` 生成初始文件，再修改其中的值，不要凭记忆重新创建整个结构。

## 顶层字段

```json
{
  "schema_version": 1,
  "manifest": "C:/work/manifest.json",
  "inspection": "C:/work/inspection.json",
  "output_epub": "C:/books/书名_文字版.epub",
  "output_txt": "C:/books/书名_文字版.txt",
  "metadata": {
    "title": "书名",
    "creator": "作者",
    "language": "zh-CN",
    "publisher": "出版社",
    "date": "2009-04"
  },
  "page_offset": -9,
  "content_start_page": 3,
  "content_end_page": 311,
  "skip_pages": [6, 7, 8, 9],
  "running_headers": ["书名"],
  "header_patterns": [],
  "footer_patterns": [],
  "note_patterns": [],
  "replacements": {"OCR错字": "正确文字"},
  "front_matter": [],
  "articles": [],
  "chunk_size": 20,
  "visuals": [],
  "ignored_visual_candidates": [],
  "text_checks": [],
  "forbidden_text": []
}
```

- `page_offset`：印刷页码 = PDF 页序号 + 偏移量。它只影响分页标记显示的页码。
- `content_start_page` / `content_end_page`：允许生成内容的 PDF 起止页，包含首尾页。
- `skip_pages`：不写入可重排正文的 PDF 页面。
- `chunk_size`：`articles` 为空时使用的备用分段页数。
- `text_checks`：字符串，或类似 `{"page": 33, "contains": "附近正文"}` 的对象。页码只用于记录来源，校验时会在全书文字中查找指定内容。
- `forbidden_text`：不得出现在正文中的独特 OCR 泄漏文字。
- `note_patterns`：识别页底来源说明的正则表达式。匹配到的文字会移动到章节标题下方，例如 `"\\*?这是(?:作者|编者)"`。
- `header_patterns` / `footer_patterns`：识别页面顶部或底部重复内容的可靠正则表达式。应尽量使用首尾锚点，避免误删正文。

## 前置内容

```json
{
  "title": "出版说明",
  "start_page": 4,
  "end_page": 5,
  "strip_opening": true
}
```

`content_start_page` 不得晚于第一个前置内容的起始页。

## 正文章节

```json
{
  "title": "新时期我国信息技术产业的发展",
  "date": "2008年10月28日",
  "start_page": 20,
  "end_page": 79,
  "strip_opening": true
}
```

`end_page` 可以省略。省略时，构建器会使用下一章节起始页的前一页；最后一章则使用 `content_end_page`。章节必须按阅读顺序排列。

## 视觉内容

```json
{
  "candidate_id": "visual-003",
  "enabled": true,
  "id": "figure-01",
  "kind": "figure",
  "page": 21,
  "caption": "图1 三次工业革命进程",
  "region": [245, 483],
  "crop": [65, 245, 420, 460]
}
```

- `candidate_id`：保留检查器生成的编号。人工发现且没有图题的视觉内容可以省略此字段。
- `enabled`：只有启用的视觉内容才会进入构建结果。
- `id`：唯一标识，只能使用小写英文字母、数字和连字符。
- `kind`：使用 `figure` 或 `table`。
- `region`：纵向排除范围 `[top, bottom]`，应包含印刷视觉内容及其图题。
- `crop`：图片裁切框 `[left, top, right, bottom]`，通常不包含印刷图题。

同一页有两张表时，分别设置互不重叠的 `region` 和 `crop`，并按从上到下的顺序排列。

## 候选项覆盖

校验器要求 `inspection.json.visual_candidates` 中的每个编号，都必须出现在已启用视觉内容的 `candidate_id` 中，或记录在 `ignored_visual_candidates` 中。这样可以防止自动检测到的图片被无声遗漏。

误报经常来自“见表1”一类正文。忽略候选项前必须先检查源页面。
