# Book Configuration

Use UTF-8 JSON. Coordinates are PDF points measured from the top-left corner. Generate the initial file with `inspect_scan.py`; edit values, do not recreate the structure from memory.

## Top-Level Fields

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

- `page_offset`: printed page = PDF page + offset. It affects page-break labels only.
- `content_start_page` / `content_end_page`: inclusive PDF-page range available to generated sections.
- `skip_pages`: omit these PDF pages from reflowable content.
- `chunk_size`: fallback reading-order chunk size when `articles` is empty.
- `text_checks`: strings or objects such as `{"page": 33, "contains": "附近正文"}`. The page is documentary; validation checks the text globally.
- `forbidden_text`: distinctive OCR leakage that must not occur in body text.
- `note_patterns`: regex patterns that identify page-bottom source notes to move below the article heading, for example `"\\*?这是(?:作者|编者)"`.
- `header_patterns` / `footer_patterns`: reliable regexes for repeated running matter near the top or bottom edge. Keep them anchored so body text is not removed accidentally.

## Front Matter

```json
{
  "title": "出版说明",
  "start_page": 4,
  "end_page": 5,
  "strip_opening": true
}
```

Ensure `content_start_page` is no later than the first configured front-matter page.

## Articles

```json
{
  "title": "新时期我国信息技术产业的发展",
  "date": "2008年10月28日",
  "start_page": 20,
  "end_page": 79,
  "strip_opening": true
}
```

`end_page` may be omitted. The builder then uses the page before the next article, or `content_end_page` for the last article. Keep articles in reading order.

## Visuals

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

- `candidate_id`: retain the inspector's ID. For a manually found uncaptioned visual, omit it.
- `enabled`: only enabled visuals are built.
- `id`: unique lowercase letters, digits, and hyphens.
- `kind`: `figure` or `table`.
- `region`: vertical exclusion range `[top, bottom]`, including the printed visual and caption.
- `crop`: image box `[left, top, right, bottom]`, normally excluding the printed caption.

When two tables share a page, give each a separate non-overlapping region and crop. Keep regions ordered from top to bottom.

## Candidate Coverage

The validator requires every ID in `inspection.json.visual_candidates` to appear either as an enabled visual's `candidate_id` or in `ignored_visual_candidates`. This prevents a detected figure from disappearing silently.

False positives often come from prose such as “见表1”。Inspect the source page before ignoring one.
