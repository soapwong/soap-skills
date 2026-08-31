# Phase 7 EPUB 3 发布要求研究结论

研究日期：2026-08-30

本文只记录 Phase 7 的发布要求研究，不改变构建器、测试、README 或开发计划。结论以 EPUB 3.3 为规范基线，并把规范要求、兼容性建议和本仓库的实施策略分开。示例中的书名、作者、ISBN 和 UUID 均为占位值，不对应任何用户材料。

规范中的 `MUST`、`SHOULD`、`MAY` 分别按必须、建议、可选理解。EPUB 3.3 的 package `version` 仍应写 `3.0`；该值表示 EPUB 3，而不是把每个 3.x 规范版本写进 package。[EPUB 3.3 Core §5.4 The `package` element](https://www.w3.org/TR/epub-33/#sec-package-elem)

## 结论摘要

- 有封面图片时，在 manifest 的图片 `item` 上设置 `properties="cover-image"`。该属性在 EPUB 3.3 中是推荐而非必须，且最多一个。单独的 cover XHTML 不是 EPUB 3.3 Core 的必需资源。
- package 的 `unique-identifier` 必须指向一个带 `id` 的 `dc:identifier`。它是 EPUB publication 的稳定身份；原书 ISBN 只有在它确实标识当前 EPUB 版本时才应作为 publication identifier，否则应放入 `dc:source`。
- package metadata 必须恰好有一个 `dcterms:modified`，格式固定为 UTC 的 `YYYY-MM-DDThh:mm:ssZ`。可复现构建应把它作为显式、可审计的输入，而不是读取当前时钟。
- EPUBCheck 是规范一致性闸门；Calibre 只能作为可选的外部解析/兼容性检查，不能替代 EPUBCheck。Python 内置 `zipfile`、`ElementTree`、Pillow 或本仓库自己的 validator 不算第二个独立 EPUB 解析器。
- 最小发布验收应记录：EPUBCheck 版本和退出码、第二个独立实现的版本和结果、内部结构检查结果、最终 ZIP SHA-256，以及重复构建是否字节一致。

## 1. 封面、导航与 spine

### 1.1 封面图片的 manifest 声明

EPUB 3.3 的 manifest `item` 通过 `href` 标识 publication resource，`media-type` 必须与资源实际遵循的 MIME 类型一致。封面图片的最小声明形状是：

```xml
<item
    id="cover-image"
    href="images/cover.jpg"
    media-type="image/jpeg"
    properties="cover-image"/>
```

`cover-image` 属性的定义是“把所描述的 publication resource 标识为 EPUB publication 的封面图片”；它适用于栅格和矢量图片，基数为 zero or one。若出版物含有封面图片，EPUB 3.3 推荐设置该属性，但明确规定设置它是可选的。[EPUB 3.3 Core §5.6.2.1 Resource properties](https://www.w3.org/TR/epub-33/#sec-item-resource-properties)、[§D.6.1 cover-image](https://www.w3.org/TR/epub-33/#sec-cover-image)

EPUB 3.3 Core 的必要 metadata 只有 `dc:title`、`dc:identifier`、`dc:language` 和 `dcterms:modified`；manifest 的 `cover-image` 也不是必需属性。因此，在 Core 范围内没有“必须存在 cover.xhtml”的要求。[EPUB 3.3 Core §5.5.1 The metadata element](https://www.w3.org/TR/epub-33/#sec-metadata-elem)、[§5.6.2.1 Resource properties](https://www.w3.org/TR/epub-33/#sec-item-resource-properties)

### 1.2 cover XHTML 的定位

cover XHTML 是兼容性和阅读体验选择，不是 cover-image 属性的替代品：

- 如果要让用户在正文阅读顺序中看到一页封面，建议建立一个 `application/xhtml+xml` 的 `cover.xhtml`，在其中用本地 `<img>` 引用同一个封面图片，并把该 XHTML item 放在第一个线性 spine item。图片 item 本身通常不直接放入 spine；若把非 XHTML/SVG 图片直接作为顶层 spine 内容，就会进入 foreign content document/fallback 规则。
- 如果只需要书架封面，图片可以只在 manifest 中声明 `cover-image`，不建立 cover.xhtml，也不把图片放进 spine。
- 若建立 cover.xhtml，XHTML 和图片都是 publication resources：XHTML 要进入 manifest，图片引用要能解析到 manifest 中的本地图片。manifest 必须穷举所有 publication resources；不能因为图片被 `<img>` 嵌入就省略图片 item。

以上分工来自 manifest 的穷举要求、`item` 的 MIME/fallback 规则和 spine 的内容文档限制。[EPUB 3.3 Core §5.6.1 The manifest element](https://www.w3.org/TR/epub-33/#sec-manifest-elem)、[§5.6.2 The item element](https://www.w3.org/TR/epub-33/#sec-item-elem)、[§5.7.1 The spine element](https://www.w3.org/TR/epub-33/#sec-spine-elem)

### 1.3 nav 与 spine 的兼容处理

EPUB 3.3 要求出版物有一个 EPUB navigation document。它必须是符合 XHTML 要求的文档，manifest 中必须恰好有一个 `item` 设置 `properties="nav"`，文档中必须恰好有一个 `toc nav`。[EPUB 3.3 Core §7.2 Navigation document requirements](https://www.w3.org/TR/epub-33/#sec-nav-content-req)、[§5.6.2.1 Resource properties](https://www.w3.org/TR/epub-33/#sec-item-resource-properties)

导航文档不强制进入 spine。阅读系统无论它是否在 spine，都必须处理 navigation document，并为用户提供 `toc nav` 的链接和标题。[EPUB 3.3 Core §7.3 The `nav` element: restrictions](https://www.w3.org/TR/epub-33/#sec-nav-def-model)、[§7.5 Using in the spine](https://www.w3.org/TR/epub-33/#sec-nav-doc-use-spine)、[EPUB Reading Systems 3.3 §7 Navigation document processing](https://www.w3.org/TR/epub-rs-33/#sec-nav)

阅读系统把第一个 primary/linear `itemref` 作为默认阅读顺序的起点，并按 spine 顺序呈现后续 primary 项；非线性项可以在默认顺序中跳过，但被链接激活时仍必须能呈现。因此，若 cover.xhtml 是预期的打开页，应保持为第一个线性 spine 项，而不是仅放进 `linear="no"` 的辅助内容。[EPUB Reading Systems 3.3 §5.5 Spine](https://www.w3.org/TR/epub-rs-33/#sec-pkg-doc-spine)

因此建议采用以下两档策略：

1. EPUB 3 最小档：manifest 中声明一个 `nav.xhtml`，设置 `properties="nav"`，内容包含一个 `epub:type="toc"` 的 `nav` 和一个 `ol`；nav 不进入 spine 也合规。
2. 旧阅读器兼容档：在 EPUB 3 nav 之外保留一个 legacy NCX item，并在 spine 上设置 legacy `toc` 属性指向它。NCX 是 EPUB 2 阅读系统的兼容资源，不是 EPUB 3 阅读系统导航的替代品；不要把 NCX 当作满足 EPUB 3 nav 要求的证据。[EPUB 3.3 Core §5.7.1 The `spine` element](https://www.w3.org/TR/epub-33/#sec-spine-elem)、[§5.9.5 NCX](https://www.w3.org/TR/epub-33/#sec-opf2-ncx)

`toc nav` 的链接顺序应尽量同时反映 spine 中的内容顺序和目标元素在各文档内的顺序。若把 nav 放入 spine，才需要决定它在阅读流中的呈现方式；需要在正文中显示时可加入，但不能因为“兼容”而把同一份导航重复塞进正文和 nav widget。[EPUB 3.3 Core §7.4.2 The `toc nav` element](https://www.w3.org/TR/epub-33/#sec-nav-toc)、[§7.5 Using in the spine](https://www.w3.org/TR/epub-33/#sec-nav-doc-use-spine)

EPUB 2 的 `meta name="cover"` 只属于 legacy metadata。EPUB 3 封面必须使用 manifest 的 `cover-image` 属性来识别；如果保留 legacy 元数据，也不能省略 EPUB 3 声明。[EPUB 3.3 Core §5.9.3 The meta element](https://www.w3.org/TR/epub-33/#sec-opf2-meta)

## 2. publication identifier、ISBN、原书标识和创作者

### 2.1 package unique-identifier

package 的 `unique-identifier` 属性是必需的 IDREF，它必须指向 metadata 中提供首选/主要标识的 `dc:identifier` 元素。被指向的 `dc:identifier` 必须有相应的 `id`。[EPUB 3.3 Core §5.4 The package element](https://www.w3.org/TR/epub-33/#sec-package-elem)、[§5.5.3.1.1 The `dc:identifier` element](https://www.w3.org/TR/epub-33/#sec-opf-dcidentifier)

`dc:identifier` 可以表达 UUID、DOI、ISBN 或其他标识。publication 的 unique identifier 应唯一对应一个 EPUB publication，并尽量长期稳定；修订 metadata、修正勘误等 minor revision 不应随意换 ID。规范建议优先使用 absolute-URL string，或者使用带命名空间的 URN。[EPUB 3.3 Core §5.5.3.1.1 The `dc:identifier` element](https://www.w3.org/TR/epub-33/#sec-opf-dcidentifier)

最小形状：

```xml
<package xmlns="http://www.idpf.org/2007/opf"
         version="3.0"
         unique-identifier="pub-id">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="pub-id">urn:uuid:11111111-2222-4333-8444-555555555555</dc:identifier>
    <dc:title>Example publication</dc:title>
    <dc:language>zh-CN</dc:language>
    <meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>
  </metadata>
  <!-- manifest and spine -->
</package>
```

### 2.2 ISBN 和原书标识要分开

不能因为输入来自一本有 ISBN 的原书，就自动把原书 ISBN 当成当前 EPUB publication 的 unique identifier。判断标准是这个 ISBN 是否被正式赋予并且确实标识当前 EPUB edition：

- 如果 ISBN 标识当前 EPUB，可以把它作为一个 `dc:identifier`；应使用 `identifier-type` refinement 说明其类型。
- 如果 ISBN 只标识纸书、扫描源或其他输入来源，应将它作为 `dc:source` 的值，而不是冒充当前 EPUB 的 publication identifier。
- 如果当前 EPUB 没有正式 ISBN，使用一次生成并持久保存的 URL/URN/UUID 作为 publication identifier；不要每次构建都 `uuid4()`。

`identifier-type` 的值可以来自正式 code list；来自 code list 时应附 `scheme`。EPUB 3.3 用 ONIX codelist 5 的 `15` 示例表示 ISBN-13。[EPUB 3.3 Core §D.3.8 identifier-type](https://www.w3.org/TR/epub-33/#sec-identifier-type)、[§5.5.3.1.1 The `dc:identifier` element](https://www.w3.org/TR/epub-33/#sec-opf-dcidentifier)

原书/源出版物的示例：

```xml
<dc:source id="source-id">urn:isbn:9781234567897</dc:source>
<meta refines="#source-id"
      property="identifier-type"
      scheme="onix:codelist5">15</meta>
```

如果 EPUB 保留的是源出版物的印刷分页，还可以在该 `dc:source` 上使用 `source-of` refinement，值为 `pagination`。只有确实保留了该源的分页语义时才使用它，不要把“输入 PDF 有页码”自动等同于“EPUB 已表达印刷源分页”。[EPUB 3.3 Core §D.3.8 identifier-type](https://www.w3.org/TR/epub-33/#sec-identifier-type)、[§D.3.11 source-of](https://www.w3.org/TR/epub-33/#sec-source-of)

### 2.3 creator、contributor、role 和 refines

`dc:creator` 表示对内容创作负责的人或组织；`dc:contributor` 表示在创作中承担 secondary role 的人或组织。两者可重复。多个 creator 应分别写入，document order 决定显示优先级，第一个是 primary creator。creator 名称应写成希望阅读系统展示给用户的形式；可用 `file-as` 表达排序形式。[EPUB 3.3 Core §5.5.3.2.2 The `dc:contributor` element](https://www.w3.org/TR/epub-33/#sec-opf-dccontributor)、[§5.5.3.2.3 The `dc:creator` element](https://www.w3.org/TR/epub-33/#sec-opf-dccreator)

角色是对 creator/contributor/publisher 的 refinement，不是把角色字符串塞进姓名。`role` 允许 zero or more；若值来自 code list，应设置 `scheme`。`refines` 必须引用目标表达式或资源的 path-relative-scheme-less URL，可带 `#fragment`；refinement chain 不能自引用或循环引用。[EPUB 3.3 Core §D.3.10 role](https://www.w3.org/TR/epub-33/#sec-role)、[§5.3.6 The `refines` attribute](https://www.w3.org/TR/epub-33/#attrdef-refines)、[§5.5.4 The `meta` element](https://www.w3.org/TR/epub-33/#sec-meta-elem)

规范示例的合法表达：

```xml
<dc:creator id="creator-id">Primary creator</dc:creator>
<meta refines="#creator-id"
      property="role"
      scheme="marc:relators">aut</meta>

<dc:contributor id="contributor-id">Secondary contributor</dc:contributor>
<meta refines="#contributor-id"
      property="role"
      scheme="marc:relators">ill</meta>
```

实现上，所有将被 `unique-identifier`、`refines` 或其他 IDREF 指向的 metadata 元素都应使用稳定且唯一的 XML `id`；不要生成空的可选 `dc:creator` 或 `dc:contributor`，因为 Dublin Core 和 meta 的值在去掉首尾 ASCII whitespace 后必须非空。[EPUB 3.3 Core §5.5.2 Metadata values](https://www.w3.org/TR/epub-33/#sec-metadata-values)、[§5.3.3 The `id` attribute](https://www.w3.org/TR/epub-33/#attrdef-id)

## 3. dcterms:modified 与可复现构建

### 3.1 规范要求

metadata 必须恰好包含一个 `dcterms:modified`。值必须是 ISO 8601-1 的完整日期和日内时间扩展表示，并严格匹配：

```text
YYYY-MM-DDThh:mm:ssZ
```

它必须使用 UTC，并以 `Z` 结束。因此不能写带 `+08:00` 的 offset、不能省略秒、不能添加小数秒，也不能用本地时间假装 UTC。EPUB creator 应在 EPUB publication 发生变化时更新该值；它与表示原始出版日期的 `dc:date` 不是同一个语义。[EPUB 3.3 Core §5.5.5 Last modified date](https://www.w3.org/TR/epub-33/#sec-metadata-last-modified)、[§5.5.3.2.4 The `dc:date` element](https://www.w3.org/TR/epub-33/#sec-opf-dcdate)

如果需要记录其他对象的修改时间，可以增加带 `refines` 的 modified property；它必须指向不同 subject。不能用第二个无 `refines` 的 `dcterms:modified` 绕过“恰好一个”的要求。[EPUB 3.3 Core §5.5.5 Last modified date](https://www.w3.org/TR/epub-33/#sec-metadata-last-modified)、[§5.3.6 The `refines` attribute](https://www.w3.org/TR/epub-33/#attrdef-refines)

### 3.2 语义合理与可复现同时成立

`dcterms:modified` 既不能固定成永远不变的假日期，也不能在每次构建时取当前时钟。推荐把它变成构建的显式输入：

1. 规范化配置中保存 `modified_utc`，格式在进入构建器前校验为上述 UTC 秒级格式。
2. 相同的内容、配置和 `modified_utc` 生成相同的 publication metadata；重复构建不得自动更新它。
3. 内容、结构、元数据或封面发生真实变化时，由发布流程显式提升 `modified_utc`，并把提升原因记录在外部构建证据中。
4. 不使用 `datetime.now()`、文件系统当前 mtime 或没有审计记录的随机值作为 publication metadata。

这是一条实现策略，不是把“可复现”误写成 EPUB 规范的额外 MUST；规范只规定其语义、格式和更新责任。当前手写构建器中随机 UUID 和 wall-clock `dcterms:modified` 是 Phase 7 首先需要移除的两个不稳定来源。

### 3.3 ZIP 层的可复现控制

EPUB 是 OCF ZIP container。OCF 要求只使用 stored 或 Deflate 条目，禁止加密；`mimetype` 必须是第一个文件，内容必须是无首尾空白的 ASCII `application/epub+zip`，不得压缩、加密或带 ZIP extra field。[EPUB 3.3 Core §4.3.2 ZIP file requirements](https://www.w3.org/TR/epub-33/#sec-zip-container-zipreqs)、[§4.3.3 OCF ZIP container media type identification](https://www.w3.org/TR/epub-33/#sec-zip-container-mime)

Python 官方 `zipfile` 文档说明：`ZipFile.infolist()` 返回实际 ZIP 中的条目顺序；`ZipInfo` 暴露 `date_time`、压缩属性和外部属性；`writestr()` 可以接收完整 `ZipInfo`，而不是让库为每个条目隐式创建当前时间戳。[Python `zipfile` §ZipFile objects](https://docs.python.org/3/library/zipfile.html#zipfile-objects)、[`ZipFile.writestr`](https://docs.python.org/3/library/zipfile.html#zipfile.ZipFile.writestr)、[`ZipInfo.date_time`](https://docs.python.org/3/library/zipfile.html#zipfile.ZipInfo.date_time)、[`ZipFile.infolist`](https://docs.python.org/3/library/zipfile.html#zipfile.ZipFile.infolist)

对纯 Python 构建器，最小且可解释的字节稳定策略是：

- 预先列出完整 archive member 清单，固定 `mimetype` 第一顺序，其余条目按稳定的 POSIX 路径排序。
- 每个条目使用显式 `ZipInfo`，固定 ZIP `date_time`、`extra`、`comment` 和外部属性；ZIP 时间戳只是容器元数据，不能拿来替代 `dcterms:modified`。
- 对 `mimetype` 明确使用 `ZIP_STORED`。为跨 Python/压缩库环境追求最强字节复现，文本和已压缩图片也可全部使用 `ZIP_STORED`；若使用 Deflate，必须固定 `compresslevel` 和运行环境并用 SHA-256 实测。[Python `ZIP_STORED`](https://docs.python.org/3/library/zipfile.html#zipfile.ZIP_STORED)、[`ZIP_DEFLATED` and compression options](https://docs.python.org/3/library/zipfile.html#zipfile.ZipFile)
- 不使用 BZIP2 或 LZMA：Python 文档列出它们是可用压缩方式，但 OCF 的允许集合只有 stored/Deflate。[EPUB 3.3 Core §4.3.2 ZIP file requirements](https://www.w3.org/TR/epub-33/#sec-zip-container-zipreqs)、[Python `ZipFile` compression](https://docs.python.org/3/library/zipfile.html#zipfile.ZipFile)

## 4. cover MIME、格式和本地引用校验

### 4.1 MIME/格式

EPUB 3.3 Core media types 表中，图片核心类型包括 `image/gif`、`image/jpeg`、`image/png`、`image/svg+xml` 和 `image/webp`。对于核心图片资源，manifest 的 `media-type` 应使用表中类型，实际字节也必须符合该类型对应的规范；`cover-image` 只应标到一个真实的栅格或矢量图片资源上。[EPUB 3.3 Core §3.2 Core media types](https://www.w3.org/TR/epub-33/#sec-core-media-types)、[§5.6.2 The item element](https://www.w3.org/TR/epub-33/#sec-item-elem)、[§D.6.1 cover-image](https://www.w3.org/TR/epub-33/#sec-cover-image)

发布前至少检查：

- manifest `media-type` 非空、拼写正确，并与文件签名/实际解析结果一致；不能把 PNG 内容声明成 JPEG，也不能因为文件扩展名是 `.jpg` 就跳过字节检查。
- JPEG、PNG、GIF、WebP 用真实图片解析器检查头部和数据可读性；SVG 用 XML 解析并确认其根文档符合 SVG 资源要求。仅检查扩展名或文件大小不够。
- cover item 的 `properties` 最多一个 `cover-image`；如果同时存在 cover XHTML，XHTML 的 `<img>` 指向同一个已声明的本地图片，且 `alt`/可访问性策略另行满足项目要求。
- 不能把整页扫描图误当作“封面图片以外的正文图片”来绕过资源检查；是否作为封面是 metadata/manifest 语义，图片字节和引用仍要独立验证。

### 4.2 本地引用和 manifest 完整性

package 中的 URL 必须用 URL parser、以 package document 的 content URL 为 base 解析；manifest item 的 `href` 必须是 absolute 或 path-relative-scheme-less URL，解析后在 manifest scope 内唯一，且其资源要符合 `media-type`。[EPUB 3.3 Core §5.2 Parsing URLs in the package document](https://www.w3.org/TR/epub-33/#sec-parse-package-urls)、[§5.6.2 The item element](https://www.w3.org/TR/epub-33/#sec-item-elem)

纯 Python 内部检查应对每一条 cover/nav/spine/XHTML/CSS 引用做以下闭环：

1. 按引用文件所在目录解析相对路径，使用 POSIX `/`，规范化 `.` 和 `..`，拒绝解析到 ZIP 容器外。
2. 目标必须确实存在于最终 ZIP 中；对于 publication resource，目标还必须在 manifest 中有对应 item。
3. 有 fragment 时，目标文档必须可解析，并且 fragment ID 确实存在。
4. 检查 `spine itemref@idref` 都指向 manifest item；检查 nav 的 toc 链接指向顶层内容文档或其中的 fragment。
5. cover.xhtml、正文 XHTML、CSS 中的本地图片/字体/其他渲染资源都要纳入 manifest 完整性检查；不要只检查 OPF 自己的 href。

EPUB 3.3 要求 manifest 穷举 publication resources，并要求除少数允许外置的音频、视频、脚本 API 资源和字体外，其他资源存放在 EPUB container 内。静态封面图片不属于应默认外置的资源；网络 URL 即使能访问，也不能作为本地封面引用的通过证据。[EPUB 3.3 Core §5.6.1 The manifest element](https://www.w3.org/TR/epub-33/#sec-manifest-elem)、[§3.6 Resource locations](https://www.w3.org/TR/epub-33/#sec-resource-locations)

## 5. EPUBCheck 的执行、依赖和降级报告

### 5.1 工具和版本基线

EPUBCheck 官方仓库把 EPUBCheck 定义为 EPUB publication 的 official conformance checker；其 v5.3.0 README 将 v5.3.0 标为 production-ready release，并说明 EPUB 3 publication 按 EPUB 3.3 检查。[EPUBCheck v5.3.0 README Downloads](https://github.com/w3c/epubcheck/blob/v5.3.0/README.md#downloads)

对已下载并固定版本的发行包，官方命令行文档给出的 packaged EPUB 调用形状是：

```text
java -version
java -jar epubcheck.jar output.epub --json epubcheck.json
```

`--json` 用于输出 JSON assessment；`--failonwarnings` 可将 warning 也纳入非零退出策略。官方 Running 页面记录默认行为为：发现 error 时退出 1、无 error 时退出 0；使用 `--failonwarnings` 时 warning 或 error 都退出 1。[EPUBCheck wiki Running: System prerequisites](https://github.com/w3c/epubcheck/wiki/Running#system-prerequisites)、[Running from the command line](https://github.com/w3c/epubcheck/wiki/Running#running-from-the-command-line)、[Validating a packaged EPUB](https://github.com/w3c/epubcheck/wiki/Running#validating-a-packaged-epub)

该 wiki 页面仍含 EPUBCheck 4.0.2 的示例，并在 2019 年编辑过；因此不能把其中 Java 1.6/1.7 的历史说明直接当作 v5.3.0 的当前运行基线。v5.3.0 的官方 tag `pom.xml` 将 `<java.version>` 设为 `1.8`，并把它用于 compiler source/target。对 v5.3.0 发行包，实施上应把 Java 8+ 作为最低基线并记录实际 `java -version`；从源码构建还需要 Maven 3，README 的构建说明应视作源码构建信息而非运行时版本证明。[EPUBCheck v5.3.0 `pom.xml` line 61](https://github.com/w3c/epubcheck/blob/v5.3.0/pom.xml#L61)、[line 252](https://github.com/w3c/epubcheck/blob/v5.3.0/pom.xml#L252)、[v5.3.0 README Building EPUBCheck](https://github.com/w3c/epubcheck/blob/v5.3.0/README.md#building-epubcheck)

### 5.2 结果状态必须可区分

发布记录建议至少使用以下状态：

| 状态 | 含义 | 发布门禁语义 |
| --- | --- | --- |
| `pass` | 已执行指定版本，读取最终 EPUB，退出码符合策略，报告已保存 | 该工具的检查通过 |
| `fail` | 工具已执行但报告 error、退出非零、超时或崩溃 | 发布失败，需修复或明确豁免 |
| `skipped` | 运行前发现 jar、Java 或命令不可用，未执行 EPUBCheck | 只能报告“EPUBCheck 跳过/降级”，不能报告完全通过 |
| `error` | 工具存在但环境/调用错误使结果不可判定 | 按发布策略阻断；不得改写成 pass |

`skipped` 记录至少应包含 `tool`、期望版本、原因（例如 `jar_not_found`、`java_not_found`、`unsupported_java`）、命令（若已组装）、`exit_code: null` 和内部检查结果。推荐面向用户的摘要是：

> EPUBCheck 未执行（原因：运行依赖不可用）；内部 Python 结构检查通过；本产物处于降级验收状态，不等同于 EPUB 3.3 完整验证通过。

如果 Java 存在但命令执行后返回非零，应记录 `fail` 或 `error`，不能称为 skipped。若使用 Docker 作为可选执行路径，也必须记录镜像/EPUBCheck 版本和容器退出码；官方 README 提供 Docker 运行方式，但 Docker 不是不报告结果的隐式 fallback。[EPUBCheck v5.3.0 README Building using docker](https://github.com/w3c/epubcheck/blob/v5.3.0/README.md#build-using-docker)

## 6. 两个独立解析器的验收口径

### 6.1 什么算独立

“至少两个独立 EPUB 解析器”应定义为：两个不同实现读取同一个已经写入磁盘的最终 `.epub`，各自解析 ZIP、package、manifest、spine/nav，并成功访问代表性正文和图片。每个结果都要记录工具名称、版本、命令、退出码/异常和最终文件哈希。

推荐组合：

- 解析器 A：固定版本的官方 EPUBCheck，作为 EPUB 3.3 conformance checker。
- 解析器 B：Calibre 的独立命令行实现。自动验收优先使用 `ebook-convert output.epub roundtrip.epub` 触发 EPUB 输入解析并检查命令结果和输出内容；`ebook-viewer output.epub` 适合人工打开确认，不应在没有可记录退出结果的情况下被伪装成自动化 pass。Calibre 官方文档确认 `ebook-viewer` 接收 ebook file，`ebook-convert` 的前两个参数是输入和输出文件。[Calibre `ebook-viewer`](https://manual.calibre-ebook.com/generated/en/ebook-viewer.html#ebook-viewer)、[Calibre `ebook-convert`](https://manual.calibre-ebook.com/generated/en/ebook-convert.html#ebook-convert)

Calibre 这一项只能称为解析/兼容性检查，不能称为规范一致性证明。Calibre 官方 FAQ 明确说它不保证生成的 EPUB 一定 valid，并要求需要 validity checker 的场景自行验证；因此 `Calibre 命令成功` 不等于 `EPUBCheck pass`。[Calibre FAQ: The EPUB I produced with calibre is not valid?](https://manual.calibre-ebook.com/faq.html#the-epub-i-produced-with-calibre-is-not-valid)

如果环境不使用 Calibre，解析器 B 可以替换为另一个单独安装、版本固定且实现不同的 EPUB library/reader，但验收记录必须说明它解析的是最终 ZIP，而不是复用本仓库已经解析过的 XML 树。`ebook-convert` 和 `ebook-viewer` 都属于 Calibre，同一份 Calibre 引擎的两个命令不能互相凑成两个解析器。

### 6.2 明确不算独立解析器的检查

以下检查仍然有价值，但只能标为 internal gate：

- Python `zipfile.ZipFile` 打开 ZIP；
- Python `xml.etree.ElementTree` 检查 OPF/XHTML well-formed；
- Pillow 验证图片；
- `validate_epub.py` 的 manifest/spine/reference 规则；
- 在同一 validator 内对同一个 XML 文档换一个 XPath 或重新遍历。

这些步骤共享本仓库的进程、输入和判定逻辑，不能替代第二个独立实现。即使引入独立 Python library，也应在独立 harness 中读取最终文件并记录其包版本；不能把“调用了不同的类名”误算成独立解析器。

### 6.3 “通过”定义

一次完整的两个解析器验收至少满足：

1. EPUBCheck 执行结果为 `pass`，且按项目策略处理 warnings。
2. 第二个实现没有解析异常，能打开目录、至少一个正文 XHTML 和封面/代表性图片；若它会自动修复，修复行为必须单独报告，不能静默视为原 EPUB 通过。
3. 两个工具都读取同一个最终 EPUB 哈希；内部 Python gate 另列，不计入数量。
4. 任何一个工具不可用时，报告为 `skipped`/降级；不能用内部检查把“两解析器通过”补齐。

## 7. 当前纯 Python 构建器的最小正确实施建议

### 7.1 建议的最小输入

在现有构建器外增加一层小而明确的发布 metadata 输入，不要让 `write_epub` 自己猜测身份或时间：

```text
publication_id       required, stable URL/URN/UUID
modified_utc         required, YYYY-MM-DDThh:mm:ssZ
title                required, non-empty
language             required, non-empty language value
creator              optional, non-empty when present
contributors         optional list of value + role + scheme
publication_ids      optional list, such as an EPUB ISBN
source_identifier    optional original/source identifier
cover                optional path + verified media type
include_cover_xhtml  optional policy flag
```

其中 `publication_id` 和 `modified_utc` 都应先校验再传入 XML；publication identifier 与 source identifier 分字段保存；没有 EPUB ISBN 时不生成伪 ISBN。对 metadata 只输出有值的可选元素，保证每个值去空白后非空。

`language` 对应 `dc:language`，其值和资源语言处理应遵循 EPUB 3.3 的语言要求。[EPUB 3.3 Core §5.5.3.1.3 The `dc:language` element](https://www.w3.org/TR/epub-33/#sec-opf-dclanguage)

### 7.2 构建顺序

按下面的固定顺序即可覆盖 Phase 7 的最小要求：

1. 规范化并验证 metadata；把 `package@unique-identifier` 指向稳定的 `dc:identifier`。
2. 构建 `nav.xhtml`，manifest 中恰好一个 `properties="nav"`，nav 内恰好一个 toc nav。
3. 若有封面，验证图片实际格式，写入一个 `cover-image` item；若要有可见封面页，再写一个 cover.xhtml，并把图片作为本地 `<img>` 引用。
4. 生成 manifest 全集，按稳定顺序写入所有 publication resources；spine 只引用合法内容文档，NCX 仅作为明确的旧阅读器兼容层。
5. 用显式 `ZipInfo` 写 OCF ZIP：`mimetype` 第一、stored、精确 ASCII 内容、无 extra field；其他条目固定顺序和时间戳。
6. 运行内部引用/MIME/结构检查，再运行 EPUBCheck 和第二个独立解析器；每个工具单独落盘结果。
7. 对相同输入构建两次，比较最终 EPUB 的 SHA-256；不一致时优先定位随机 ID、当前时钟、ZIP entry metadata、entry order、XML 序列化或压缩参数。

### 7.3 先做什么，暂时不做什么

优先实现稳定 publication ID、显式 `modified_utc`、cover-image/cover.xhtml 输入、完整 metadata refinement、固定 ZIP entry metadata 和可区分的外部工具状态。这些直接对应规范要求或发布闸门。

暂时不需要为了“看起来完整”添加新的自定义 metadata vocabulary、强制 cover.xhtml、强制把 nav 放进 spine，或把 Calibre 的转换成功当作 EPUBCheck 替代。先把 EPUB 3.3 Core 合规、可复现构建和真实的双解析器证据做成闭环。

## 官方来源索引

1. [W3C EPUB 3.3 Core](https://www.w3.org/TR/epub-33/)，重点章节：§4.3 OCF ZIP、§5 Package document、§5.5 Metadata、§5.6 Manifest、§5.7 Spine、§7 Navigation document、§D.3 Metadata vocabulary、§D.6 Manifest properties vocabulary。
2. [W3C EPUB Reading Systems 3.3](https://www.w3.org/TR/epub-rs-33/)，重点章节：§2 Conformance、§5.2-§5.5 package processing、§7 Navigation document processing。
3. [EPUBCheck v5.3.0 README](https://github.com/w3c/epubcheck/blob/v5.3.0/README.md#downloads) 与 [v5.3.0 release page](https://github.com/w3c/epubcheck/releases/tag/v5.3.0)，用于官方工具身份、版本和发行包入口。
4. [EPUBCheck wiki Running](https://github.com/w3c/epubcheck/wiki/Running#running-from-the-command-line)，用于官方 CLI 调用形状、JSON 输出和退出码说明；页面中的旧版本示例不作为 v5.3.0 Java 基线。
5. [EPUBCheck v5.3.0 `pom.xml`](https://github.com/w3c/epubcheck/blob/v5.3.0/pom.xml#L61)，用于版本化 tag 的 Java 编译基线。
6. [Calibre `ebook-convert`](https://manual.calibre-ebook.com/generated/en/ebook-convert.html#ebook-convert)、[Calibre `ebook-viewer`](https://manual.calibre-ebook.com/generated/en/ebook-viewer.html#ebook-viewer) 和 [Calibre FAQ](https://manual.calibre-ebook.com/faq.html#the-epub-i-produced-with-calibre-is-not-valid)，仅用于可选解析/兼容性检查，不作为 EPUB conformance checker。
7. [Python `zipfile`](https://docs.python.org/3/library/zipfile.html#zipfile-objects)，用于 `ZipFile`、`ZipInfo`、条目顺序、压缩方式和可复现 ZIP 写入策略。
