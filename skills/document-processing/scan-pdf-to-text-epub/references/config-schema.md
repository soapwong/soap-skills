# 书籍配置

配置文件使用 UTF-8 JSON。程序读取的配置键必须保留英文；本文只将说明文字改为中文。坐标使用从页面左上角开始计算的 PDF 点数。先运行 `inspect_scan.py` 生成初始文件，再修改其中的值，不要凭记忆重新创建整个结构。

## 顶层字段

```json
{
  "schema_version": 2,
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
  "publication": {
    "identifier": "urn:uuid:11111111-2222-4333-8444-555555555555",
    "modified_utc": "2026-08-30T00:00:00Z",
    "source_identifier": "urn:isbn:9780131103627",
    "contributors": [
      {"name": "译者姓名", "role": "trl", "file_as": "译者姓名"}
    ],
    "cover": {
      "source": {"kind": "page", "page": 1, "crop": [0, 0, 595, 842]},
      "alt": "书名封面",
      "visible": true
    }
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
  "ignored_structure_candidates": [],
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
- `note_patterns`：只在人工确认后使用的页底来源/出处说明正则表达式。匹配到的文字会从正文移到章节标题后的 `<aside epub:type='note'>`；有日期时它位于日期之后，例如 `"^资料来源：.*$"`。尽量使用首尾锚点，避免误匹配正文。
- `header_patterns` / `footer_patterns`：识别页面顶部或底部重复内容的可靠正则表达式。应尽量使用首尾锚点，避免误删正文。

## 发布信息与封面

`metadata` 描述原书的书名、作者、语言、出版社和出版日期；`publication` 描述当前生成的 EPUB 版本。`publication` 不改变根 `schema_version`，后者仍只表示正文视觉几何格式。

- `identifier`：必填，当前 EPUB 的长期稳定标识。必须是非文件型绝对 URI，例如持久保存的 `urn:uuid:...`；不得写本地路径、`file:` URI、随机临时值或包含空白的字符串。`inspect_scan.py` 会根据源内容生成不泄漏路径的稳定 UUID，也可以用 `--publication-id` 显式指定。
- `modified_utc`：必填，当前 EPUB 内容最后修改时间，严格使用 `YYYY-MM-DDThh:mm:ssZ`。检查器不会用当前时间、文件 mtime、原书出版日期或固定假日期自动填充；确认本次 EPUB 内容后必须显式填写，内容再次变化时再更新。
- `isbn`：可选，只在 ISBN 确实标识当前 EPUB 版本时填写。接受有效 ISBN-10、ISBN-13 或 `urn:isbn:` 形式，并校验检查位；原纸书 ISBN 不应冒充当前 EPUB ISBN。
- `source_identifier`：可选，原纸书、扫描源或其他来源出版物的绝对 URI。纸书 ISBN 通常写成 `urn:isbn:978...`，最终进入 `dc:source`。
- `contributors`：可选数组。`name` 必填；`role` 使用三个小写字母的 MARC relator code，例如译者 `trl`、编辑 `edt`；`file_as` 用于可选的规范排序名。

封面支持两种本地来源：

```json
{
  "cover": {
    "source": {"kind": "page", "page": 1, "crop": [0, 0, 595, 842]},
    "alt": "书名封面",
    "visible": true
  }
}
```

- `kind: "page"` 从 manifest 中指定的源页图片按 PDF 点数裁切，`crop` 必填。封面可以覆盖整页，不受正文视觉内容 75% 面积上限约束。
- `kind: "file"` 使用 `{"kind": "file", "path": "cover.jpg"}`。只接受可读取的本地 PNG 或 JPEG；相对路径以配置目录为基准，网络 URL 不允许。
- `alt` 必须是非空替代文字；省略时默认为“书名封面”。
- `visible` 默认为 `true`，此时封面页进入书脊；设为 `false` 时仍声明 `cover-image`，但不生成可见封面页。

封面独立于 `visuals`：它不计入视觉候选覆盖、正文排除、图片数量或插入锚点。相同源文件、配置和 `modified_utc` 应生成字节一致的 EPUB；不要在构建过程中动态更新时间或标识符。

## 边注、脚注和页底出处

未命中已确认的页眉、页脚或视觉排除规则时，边注、侧栏和脚注样文字按普通可搜索文本保留，不只根据横向位置、短文本或页底位置自动删除或分类；同一条 OCR 输入应只保留一次。不要为了清除偶发边注而把宽泛表达式加入 `header_patterns` 或 `footer_patterns`。

只有源扫描页明确显示某段是页底来源/出处，并且用户配置了尽量首尾锚定的 `note_patterns`，构建器才会把匹配项从正文段落移到章节标题后的 `<aside epub:type='note'>`。这只是文字匹配规则，不会自动验证页面位置；配置前要人工核对源页，并用 `text_checks` 保留邻接正文。构建结果中该 note 应在 EPUB 和 TXT 各出现一次，正文段落中不应再次出现。

边界行为的外部回归位于 `tests/test_review_boundaries.py`。表格或其他视觉内容附近的正文继续使用 `text_exclusion_boxes`：OCR 行中心点命中排除框才从正文删除，相邻正文放入 `text_checks`，图内 OCR 泄漏放入 `forbidden_text`。已有 `tests/test_epub_geometry.py::test_v2_exclusion_boxes_keep_side_text_and_remove_visual_ocr` 已覆盖此组合，不要在边界测试中复制它。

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

`inspect_scan.py` 生成的 `inspection.json` 使用 `schema_version: 2`，其中每个 `visual_candidates` 项至少包含：

```json
{
  "candidate_id": "visual-p0021-a1b2c3d4",
  "page": 21,
  "box": [340, 180, 550, 430],
  "kind": "figure",
  "confidence": 0.84,
  "reasons": ["non_text_ink", "dense_region", "caption_pattern"],
  "signals": {
    "page_area_ratio": 0.12,
    "ink_density": 0.43,
    "caption_pattern": true
  }
}
```

- `box` 是检测器建议的视觉范围，不是已经确认的裁切框。
- `confidence` 是用于安排人工复核顺序的启发式分数，不是统计校准后的正确概率。
- `reasons` 给出候选出现的可读原因；`signals` 保留密度、结构和图题等原始判定信号。
- `candidate_id` 根据页码、类别和量化位置生成。重新检测时，同页图题一致或区域高度重叠的候选会尽量沿用旧编号，便于保留人工决定。
- 没有视觉残差信号但匹配到可靠图题时，检查器仍会生成一个低置信度建议框；必须对照源页重新确定边界。

检查器只在首次生成配置或显式使用 `--overwrite-config` 时把候选写入 `book-config.json`。普通重跑会更新 `inspection.json` 和复核图，但保留已有配置的人工裁切框、图注、启用状态、忽略列表和未知字段。显式覆盖前，原文件会按内容摘要归档到同目录下的 `config-history/`，便于恢复人工决定。

```json
{
  "candidate_id": "visual-p0021-a1b2c3d4",
  "enabled": true,
  "id": "figure-01",
  "kind": "figure",
  "page": 21,
  "caption": "图1 三次工业革命进程",
  "crop": [340, 180, 550, 430],
  "text_exclusion_boxes": [
    [340, 180, 550, 430],
    [350, 438, 520, 478]
  ],
  "anchor_y": 438,
  "order": 10
}
```

- `candidate_id`：保留检查器生成的编号。人工发现且没有图题的视觉内容可以省略此字段。
- `enabled`：只有启用的视觉内容才会进入构建结果。
- `id`：唯一标识，只能使用小写英文字母、数字和连字符。
- `kind`：使用 `figure` 或 `table`。
- `caption`：新版启用项必须提供非空的语义化图注，也会作为图片替代文本。
- `crop`：图片裁切框 `[left, top, right, bottom]`，通常不包含印刷图题。
- `text_exclusion_boxes`：一个或多个文字排除框。第一个框通常覆盖视觉主体；印刷图题或离散标签不与主体相连时，分别增加独立框。
- `anchor_y`：视觉内容进入可重排正文流的纵向锚点。构建器会把图片插在页面中点位于此坐标之后的第一条保留 OCR 行之前。
- `order`：可选的正整数，用于确定同页同锚点视觉内容的稳定顺序；同一页、同一 `anchor_y` 下不能重复。

`crop`、`text_exclusion_boxes` 和 `anchor_y` 是三个独立概念：裁切框决定 EPUB 图片，排除框决定哪些 OCR 行不得进入正文，锚点决定图片插入位置。不能用其中一个字段代替另一个。

表格或视觉内容附近的正文沿用 OCR 行中心点命中规则。把相邻正文放入 `text_checks`，把不应泄漏到正文的图内标签、图例或坐标文字放入 `forbidden_text`；具体外部行为由 `tests/test_epub_geometry.py::test_v2_exclusion_boxes_keep_side_text_and_remove_visual_ocr` 覆盖。

所有二维框使用 PDF 点数和 `[left, top, right, bottom]` 顺序，原点在页面左上角。构建器计算每条 OCR 行的中心点；中心点满足 `left <= x < right` 且 `top <= y < bottom` 时删除整行。只与边界相切的 OCR 行会保留，所以排除框既要覆盖图内文字，也不能越过相邻正文的中心点。

启用视觉内容时：

- 至少设置一个非空 `text_exclusion_boxes` 和合法的 `anchor_y`。
- 坐标必须是有限数值，并且完全位于对应 PDF 页面内。
- 单个新版排除框不得超过页面面积的 75%；恰好 75% 允许，超过时通常意味着边界误用了整页或像素坐标。
- 同一页有多张图或表时，每项分别配置 `crop`、排除框和锚点；锚点相同时使用不同的 `order`。
- 同一个视觉项不得同时设置旧版 `region` 和新版 `text_exclusion_boxes`，否则构建器和校验器会报告歧义。

### 旧配置兼容

根 `schema_version` 只表示视觉几何格式。`schema_version: 1` 和旧版 `region: [top, bottom]` 的几何仍可内存兼容，不需要为了几何先改写或升级配置。程序只在内存中把它转换为全页宽排除框 `[0, top, page_width, bottom]`，并把 `top` 作为插入锚点，因此旧配置的正文过滤和视觉顺序保持不变。

这不代表旧配置可以直接构建。Phase 7 起所有构建都要求存在 `publication.identifier` 和 `publication.modified_utc`。旧配置缺少 `publication`，或缺少其中任一必填字段，都会在构建前失败，并提示同时迁移这两个发布字段；保留 `schema_version: 1` 不能跳过该要求。

迁移步骤如下，且只迁移发布信息，不自动升级几何：

1. 保留旧配置中的 `schema_version: 1`、`region` 和现有几何边界。
2. 优先使用同一 `manifest.json` 重新运行 `inspect_scan.py`，并用 `--config` 指向一个新的模板文件，从模板中取得根据源内容稳定生成、且不包含源路径的 `publication.identifier`。例如：

   ```powershell
   & $PYTHON "$SKILL_DIR\scripts\inspect_scan.py" "$WORK_DIR\manifest.json" `
     --config "$WORK_DIR\book-config.publication-template.json" `
     --title $TITLE --author $AUTHOR --publisher $PUBLISHER --publication-date $DATE
   ```

   从模板参考标识后人工补入旧配置；不要使用 `--overwrite-config` 覆盖旧配置。普通重跑不会自动改写已有人工配置；也可以跳过这一步，直接手工添加符合本节 schema 的 `publication` 对象。
3. 人工填写 `publication.modified_utc`，格式为 `YYYY-MM-DDThh:mm:ssZ`，并确保它是本次 EPUB 内容实际确认的 UTC 修改时间。不得使用当前时钟、文件 mtime、随机临时 ID 或假日期。
4. 保存后直接构建旧配置，并确认配置文件字节未被改写。只有在另有明确几何迁移需求时，才把 `region` 人工转换成 `schema_version: 2` 的 `text_exclusion_boxes` 和 `anchor_y`。

最小的手工补字段示例：

```json
"publication": {
  "identifier": "<复制检查器结果中的稳定非文件型绝对 URI>",
  "modified_utc": "<填写人工确认的真实 UTC 时间>"
}
```

上例中的占位符不可原样使用；补入旧配置后，两个值都必须符合本节 schema。

新建或人工迁移的配置应使用 `schema_version: 2`、`text_exclusion_boxes` 和 `anchor_y`。不要把旧 `region` 与新字段放在同一视觉项中，也不要把 `crop` 自动复制为排除框；印刷图题往往位于裁切框之外，需要单独排除。

## 候选项覆盖

校验器要求 `inspection.json.visual_candidates` 中的每个编号，都必须出现在已启用视觉内容的 `candidate_id` 中，或记录在 `ignored_visual_candidates` 中。这样可以防止自动检测到的图片被无声遗漏。

误报可能来自正文框、装饰边框、目录线或其他非文字墨迹。忽略候选项前必须先检查源页面；自动检测仍可能漏掉低对比度、面积很小或与 OCR 文字高度重叠的视觉内容，因此还必须检查 `review/all-pages/`。

## 结构建议

结构建议读取本配置、manifest、OCR 页面和页图：

```powershell
& $PYTHON "$SKILL_DIR\scripts\suggest_structure.py" "$WORK_DIR\book-config.json"
```

默认生成 `review/structure-suggestions.json` 和 `review/structure-suggestions.md`。JSON 中每个候选包含稳定 `candidate_id`、候选类型、置信度、源页、发现原因、证据和统一的 `proposed_change`。候选类型包括目录页、页码偏移、章节、页眉、页脚模式、空白页和非正文页。

候选状态有三种：

- `pending`：尚未处理。
- `configured`：建议值已经存在于正式配置中。
- `ignored`：编号已经记录在 `ignored_structure_candidates` 中，且正式配置尚未接受该值。

接受建议时，人工核对源扫描页后按 `proposed_change.field`、`operation` 和 `value` 修改配置。拒绝建议时，把完整编号加入顶层 `ignored_structure_candidates`，例如：

```json
{
  "ignored_structure_candidates": [
    "structure-footer-pattern-0123456789ab"
  ]
}
```

生成器始终只写报告，不会自动修改配置。正式配置优先于忽略记录；同一候选后来被接受时，即使旧编号仍在忽略列表中，也会显示为 `configured`。完整报告可能包含书内标题和 OCR 页边文字，只能保存在本机。

## 本地复核覆盖层与导出

生成 `inspection.json`、OCR 质量报告和结构建议后，可以启动本地复核工作台：

```powershell
& $PYTHON "$SKILL_DIR\scripts\review_server.py" "$WORK_DIR\book-config.json" `
  --state "$WORK_DIR\review\review-decisions.json"
```

服务只绑定 `127.0.0.1`，静态界面和 API 都不依赖外部网络。未指定 `--state` 时，默认状态文件是配置同目录下的 `review-decisions.json`；相对状态路径也以配置目录为基准。

`review-decisions.json` 是独立覆盖层，不是 `book-config.json` 的替代格式。它保存原配置字节摘要、单调修订号、视觉/结构/页面决定和持久撤销历史。工作台接受视觉候选、编辑已有或人工视觉、处理结构候选，以及记录章节、OCR、正文边界和禁止泄漏检查时，只写该覆盖层。原配置摘要不再匹配时会拒绝载入，避免把旧决定静默套到已经变化的书籍配置上。

只有点击工作台“导出”才会把原配置与当前决定合并为正式配置。导出规则如下：

- 目标路径不能覆盖源 PDF、manifest、OCR、页图、检查报告、EPUB/TXT、当前配置或复核状态等书籍输入与审计文件。
- 默认拒绝覆盖已有目标；需要覆盖时必须显式选择。
- 未被复核流程管理的顶层字段、视觉字段和章节字段保持不变。
- 视觉和结构候选以当前决定优先，带理由的忽略项写入对应稳定编号列表；页级正文检查和禁止泄漏快照合并到正式字段。
- `schema_version: 1` 默认保持旧格式。只有明确选择升级时，才输出 `schema_version: 2`、二维 `text_exclusion_boxes` 和独立 `anchor_y`。
- 同一配置、报告和决定连续导出到不同新文件时，输出字节必须一致。

工作台仍不能代替 `review/all-pages/` 的全书联系表检查。自动报告可能漏掉没有可靠图题或低对比度的视觉内容，必须先看总览，再逐页处理候选。

## OCR 质量报告

质量报告读取本配置中的 `manifest` 和 `replacements`，不增加新的必填配置字段：

```powershell
& $PYTHON "$SKILL_DIR\scripts\report_ocr_quality.py" "$WORK_DIR\book-config.json"
```

默认生成 `review/ocr-quality.json` 和 `review/ocr-quality.md`。可以使用 `--json-output`、`--markdown-output` 改变输出位置，或用 `--low-confidence-threshold 0.75` 调整默认 `0.80` 阈值；参数必须位于 `0` 到 `1` 之间。

JSON 顶层使用 `schema_version: 1`，包含：

- `summary`：页面数、OCR 行数、风险数、实际阈值、各 OCR 来源行数，以及按规则和风险级别汇总的数量。
- `findings`：稳定编号、规则、风险、PDF 页码、从 `0` 开始的 OCR 行序、四点行框、OCR 来源、可选置信度和局部文字。
- `review_order`：同一组 finding 的按风险和按页两种稳定顺序。
- `replacements`：替换前后文字、实际字符串出现总次数、命中页，以及逐行框和该行出现次数；零命中规则也保留。

`duplicate_line` 只检查同一页内折叠空白后相同的行。跨页重复往往是页眉页脚，由结构推断流程处理。`mixed_cjk_latin` 只标记中文与拉丁字母直接相邻的低风险启发式信号，不能用来自动纠错。

报告不包含生成时间或绝对源路径，同一输入和参数应产生字节一致的文件。自定义 JSON 和 Markdown 路径必须不同，且不能覆盖配置、manifest、OCR、源 PDF、页图、inspection 或 EPUB/TXT。报告可能包含 OCR 原文；用户书籍的完整报告只能保存在本机，不得提交仓库。
