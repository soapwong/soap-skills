# Agent Skills Library

[![Validate skills](https://github.com/soapwong/soap-skills/actions/workflows/validate-skills.yml/badge.svg)](https://github.com/soapwong/soap-skills/actions/workflows/validate-skills.yml)

**中文** | [English](README.en.md)

一个公开的个人 Agent Skills 库，用于沉淀可复用的投资研究、内容处理、文档转换和知识学习工作流。每个 Skill 都采用开放的 [Agent Skills 规范](https://agentskills.io/specification)及 `SKILL.md` 目录格式，可以单独安装、更新和版本管理。

这里保存的是方法、约束和输出框架，不包含研报原文、付费文章全文、客户资料或访问凭据。

## 快速开始

完整的 Agent 兼容性、Windows/macOS 命令和平台差异见：

> [跨 Agent 与跨平台使用指南](docs/agent-usage-guide.md)

在 Codex 中，可以直接告诉它要安装的公开仓库路径：

```text
请从 GitHub 仓库 soapwong/soap-skills 安装
skills/investment-research/industry-chain-investment-map。
```

安装完成后，可以用自然语言触发：

```text
分析一下人形机器人产业链，梳理价值量、瓶颈环节、A 股映射和投资主线。
```

也可以在提示词中显式指定 Skill：

```text
使用 $industry-chain-investment-map 分析人形机器人产业链。
```

ChatGPT Desktop/Work、Claude Code、Kimi Code CLI、Cursor、OpenCode、Gemini CLI 和 GitHub Copilot 也支持同一类 Skill。多数本地 Agent 可共用 `~/.agents/skills`；Claude Code、Kimi、WorkBuddy 和网页产品的差异见完整指南。

## 技能总览

| 分类 | Skill | 核心用途 | 典型触发 |
| --- | --- | --- | --- |
| 投资研究 | [`broker-report-decisions`](skills/investment-research/broker-report-decisions/) | 将券商研报、公司报告和专家纪要压缩为三条可追溯、可验证的投资判断 | “提炼这份研报的三条结论”“可信度如何”“该盯哪些图” |
| 投资研究 | [`bull-bear-trade-analysis`](skills/investment-research/bull-bear-trade-analysis/) | 对单一标的的事件驱动交易做多空一致性审计，并识别机械资金流、利率和轮动影响 | “这次下跌是错杀还是重定价”“检查多空逻辑是否矛盾” |
| 投资研究 | [`company-one-pager`](skills/investment-research/company-one-pager/) | 为 A 股、港股、美股公司生成商业机制、估值、催化与证伪条件的一页纸研究 | “分析腾讯”“给我一份 XX 一页纸”“XX 值得关注吗” |
| 投资研究 | [`event-driven-investment-circles`](skills/investment-research/event-driven-investment-circles/) | 将结构性事件拆成四层同心圆，映射跨市场多空机会、情景概率与失效条件 | “这个政策是否构成事件”“做四层同心圆”“给我多空两套映射” |
| 投资研究 | [`industry-chain-investment-map`](skills/investment-research/industry-chain-investment-map/) | 将产业主题拆成价值量、瓶颈环节、A 股映射、业务纯度、投资主线和验证节点 | “XX 产业链”“XX A 股受益标的”“XX 投资主线” |
| 投资研究 | [`institutional-research-memo`](skills/investment-research/institutional-research-memo/) | 为短窗口事件研究提供一手核验、交叉反证、概率校准和交易结构纪律 | “写一份 FOMC 事件备忘录”“核验这个市场归因” |
| 投资研究 | [`weekly-prompt`](skills/investment-research/weekly-prompt/) | 收集日历、题材和周会笔记，生成羚羊投资研究全球市场周报 Prompt | “weekly prompt mode”“生成本周研究辩题” |
| 创意媒体 | [`financial-humanizer`](skills/creative-media/financial-humanizer/) | 将金融稿件改写为更自然、可证伪、数字锚定的机构研究风格 | “给这篇研报去 AI 腔”“改成买方备忘录语气” |
| 创意媒体 | [`yiyan`](skills/creative-media/yiyan/) | 将播客逐字稿、视频文字稿或长文章蒸馏为冷静、完整的信息子弹 | “把这篇长文压成信息子弹”“整理这份播客逐字稿” |
| 创意媒体 | [`laoqian-chart`](skills/creative-media/laoqian-chart/) | 按固定画布、字体、配色和版式生成公众号或播客数据图 PNG | “按老钱模板做图”“把这组数据画成统一风格图表” |
| 文档处理 | [`pdf-generation`](skills/document-processing/pdf-generation/) | 记录周报 Markdown 转 PDF 时美元金额被 LaTeX 数学模式误解析的修复流程 | “修复周报 PDF 中美元金额错位”“检查 Pandoc 转 PDF” |
| 文档处理 | [`pdf-md-to-epub`](skills/document-processing/pdf-md-to-epub/) | 用 MinerU/Marker/Docling/PyMuPDF 将 PDF 转为图文 Markdown，经文本审计低 Token 复查后快速生成 EPUB 3 | “把这本 PDF 转成 md 后再转 EPUB”“用 MinerU 转 EPUB”“快速把 PDF 转 EPUB” |
| 文档处理 | [`scan-pdf-to-text-epub`](skills/document-processing/scan-pdf-to-text-epub/) | 将扫描 PDF 转为可搜索 EPUB 3，保留图表、恢复复杂版式，并完成封面、发布元数据、可复现构建和外部校验 | “把这本扫描 PDF 转成文字 EPUB”“修复 OCR EPUB 丢失的图表” |
| 知识学习 | [`critical-thinking-framework`](skills/knowledge-learning/critical-thinking-framework/) | 用六步框架审查观点来源、证据质量、认知偏差、因果关系和替代解释 | “批判性分析这个主张”“这条信息可信度如何” |
| 知识学习 | [`domain-cornerstone`](skills/knowledge-learning/domain-cornerstone/) | 从九个维度提炼一个领域 120-130 条经时间检验的核心认知 | “给我投资学的基石”“XX 领域的基本”“cornerstone of XX” |
| 知识学习 | [`kepu-writing`](skills/knowledge-learning/kepu-writing/) | 将论文、课程字幕、研报转译成大众能读懂的科普长文或信息图，以“搭梯子”重建理解路径 | “把这篇论文讲成人话”“课程整理成科普文章”“这段字幕提炼成文章” |

## 投资研究 Skill 怎么选

七个投资研究 Skill 按材料、对象、事件和工作流分工：

| 你的任务 | 使用 Skill | 关键输出 |
| --- | --- | --- |
| 已有研报、财报或专家纪要，需要压缩核心判断 | `broker-report-decisions` | 三条可追溯结论、置信度、验证抓手 |
| 研究一家上市公司是否值得持续关注 | `company-one-pager` | 商业机制、竞争力、现金流、估值、催化与证伪 |
| 突发事件可能改变市场定价，需要跨市场交易映射 | `event-driven-investment-circles` | 四层同心圆、多空工具、情景概率与失效条件 |
| 研究“XX 产业链”、上下游、A 股受益标的或投资主线 | `industry-chain-investment-map` | 价值分配、瓶颈、业务纯度、标的分层与观察节点 |
| 财报或事件后判断单一标的是错杀还是合理重定价 | `bull-bear-trade-analysis` | Bull/Bear、自洽性审计、资金流与交易边界 |
| 对未来 24-48 小时事件制作机构级研究备忘录 | `institutional-research-memo` | 一手核验、跨市场反证、概率校准与结构纪律 |
| 整理每周日历、题材与周会笔记并生成研究 Prompt | `weekly-prompt` | 核心辩题、上周对比、待补数据与周报 Prompt |

它们可以串联使用。例如先用 `industry-chain-investment-map` 建立行业全景，再对核心公司使用 `company-one-pager`；但不建议让一个 Skill 同时承担所有任务。

## 分类说明

### 投资研究 `investment-research`

用于把研究材料、公司数据或市场事件转化为可验证的投资判断。

- `broker-report-decisions` 以用户提供的研究材料为边界，输出三条结论、推理拓扑、置信度与验证抓手；不会凭空补标的、代码或目标价。
- `company-one-pager` 面向单一上市公司，依次检查商业机制、竞争核心、扩张边界、外部压力、现金流、估值、时代位置、催化和证伪条件。
- `event-driven-investment-circles` 面向新事件或新主题，先判断它是否足以打破旧定价秩序，再从事件核心扩散到宏观、产业、资本节点和交易工具。
- `industry-chain-investment-map` 面向产业链主题、技术突破、政策变化或公司上下游，输出产业核心逻辑、价值量分配、瓶颈环节、A 股映射、业务纯度排序、边缘概念、投资主线、催化、风险和观察节点。
- `bull-bear-trade-analysis` 面向单一标的的事件驱动交易，检查多空论点是否能在同一数据集和宏观状态下同时成立。
- `institutional-research-memo` 面向短窗口事件研究，强调官方信源、独立市场反证、概率与隐含定价比较，以及交易结构的可复核性。
- `weekly-prompt` 面向周度研究编排，收集日历、题材和会议笔记，生成以核心辩题为骨架的周报研究 Prompt。

### 创意媒体 `creative-media`

用于内容蒸馏与数据视觉表达。

- `yiyan` 保留原文中的数字、人名、公司和时间锚点，删除口语水分，把分散观点重组成可独立发布的冷随笔段落。
- `laoqian-chart` 固定使用 2700 x 2400 白色画布、思源黑体、七色序列、双向网格、来源和出品方位置，并在输出前检查中文字形、标签遮挡和最终像素尺寸。
- `financial-humanizer` 用主动动词、数字锚点和证伪条件改写金融稿件，同时删除模板化 AI 表达。

### 文档处理 `document-processing`

用于把难以检索或复用的文档转换为结构化、可搜索的阅读格式。

- `pdf-generation` 保存 Markdown 经 Pandoc/XeLaTeX 转 PDF 时美元符号触发数学模式的诊断与修复方法。
- `pdf-md-to-epub` 面向追求速度与低 Token 消耗的 PDF 转 EPUB 场景：先调用开源引擎（MinerU 本地或 `mineru.net` 导出的 `.zip`、Marker、Docling、PyMuPDF）将 PDF 提取为带 `images/` 目录的 Markdown，再生成精简文本审计报告供大模型低成本复查页眉页脚、乱码和章节结构，最后直接编译并校验为可重排 EPUB 3 与配套 TXT。
- `scan-pdf-to-text-epub` 面向扫描版或图片型 PDF，自动判断文本层或 OCR 路径，生成可重排 EPUB 3 和配套 TXT；它会提出带稳定编号和可解释信号的视觉候选，生成不会自动改字的 OCR 风险报告，并用可接受、可忽略的结构候选辅助确认目录、章节、页码偏移和页眉页脚。本地三栏工作台提供页面队列、扫描页画布和复核面板，可拖动裁切框与文字排除框、记录 OCR/正文检查、持久撤销，并把独立决定层确定性导出为正式配置。布局分析会恢复双栏阅读顺序、缩进段落、跨页续句和印刷标题；边注与页底出处采用显式规则和保守保留策略。发布阶段支持源页或本地图片封面、稳定标识、来源 ISBN、贡献者元数据、固定 ZIP 元数据和字节可复现构建，并区分内部校验、EPUBCheck 与独立解析器的通过、失败和跳过状态。全书联系表复核和重复校验仍用于避免整页图片、图表文字泄漏或正文丢失。不适用于以整页扫描图为内容的固定版式 EPUB。

### 知识学习 `knowledge-learning`

用于构建较少受短期信息影响的知识骨架。

- `domain-cornerstone` 按哲学观、核心原则、思维模型、关键方法论、避坑指南、反直觉真相、永恒张力、思想谱系和跨领域连接九个维度组织内容。
- `critical-thinking-framework` 从来源、主张合理性、证据层级、认知偏差、逻辑谬误和多元视角六个维度评估信息可信度。
- `kepu-writing` 以“最会搭梯子的人”角色，将术语密集的论文、课程字幕或研报重建成一条读者能走上去的理解路径；工作流是挖人与动机、钻研三要素、定位行业坐标与 Aha 时刻、撰写，输出前用横档与禁用表达清单自检，同时在口语材料上先做字幕校勘，避免错字变成错结论。

未来新增 Skill 时按主要用途只选择一个分类，避免在多个目录复制维护。只有出现实际 Skill 才创建新分类，不保留空目录。

## 仓库结构

```text
.
|-- skills/
|   |-- investment-research/
|   |   |-- broker-report-decisions/
|   |   |-- bull-bear-trade-analysis/
|   |   |-- company-one-pager/
|   |   |-- event-driven-investment-circles/
|   |   |-- industry-chain-investment-map/
|   |   |-- institutional-research-memo/
|   |   `-- weekly-prompt/
|   |-- creative-media/
|   |   |-- financial-humanizer/
|   |   |-- laoqian-chart/
|   |   `-- yiyan/
|   |-- document-processing/
|   |   |-- pdf-generation/
|   |   |-- pdf-md-to-epub/
|   |   `-- scan-pdf-to-text-epub/
|   `-- knowledge-learning/
|       |-- critical-thinking-framework/
|       |-- domain-cornerstone/
|       `-- kepu-writing/
|-- scripts/
|   `-- validate_skills.py
|-- docs/
|   `-- agent-usage-guide.md
|-- .github/workflows/
|   `-- validate-skills.yml
|-- requirements-dev.txt
|-- README.md
`-- README.en.md
```

Skill 固定采用 `skills/<category>/<skill-name>/` 两级分类。`<category>` 与 `<skill-name>` 都使用小写英文、数字和连字符；Skill 文件夹名必须与 `SKILL.md` frontmatter 中的 `name` 完全一致。

## 克隆仓库

HTTPS：

```powershell
git clone https://github.com/soapwong/soap-skills.git
```

SSH：

```powershell
git clone git@github.com:soapwong/soap-skills.git
```

仓库地址：<https://github.com/soapwong/soap-skills>

仓库公开可读，HTTPS 克隆不需要 GitHub 登录。SSH 方式需要本机已经配置 GitHub SSH 密钥。

## 使用与安装

### 让 Codex 从 GitHub 安装

可以直接告诉 Codex 公开仓库和 Skill 路径：

```text
请从 GitHub 仓库 soapwong/soap-skills 的
skills/investment-research/company-one-pager 安装 Skill。
```

安装多个 Skill 时，同时给出多个目录路径即可。

### 手动安装到公共 Agent 目录

Codex、Cursor、OpenCode、Gemini CLI 和 GitHub Copilot 都能读取 `~/.agents/skills`。在仓库根目录安装单个 Skill：

Windows PowerShell：

```powershell
$targetRoot = Join-Path $HOME '.agents\skills'
New-Item -ItemType Directory -Force $targetRoot | Out-Null
Copy-Item -Recurse `
  '.\skills\investment-research\company-one-pager' `
  (Join-Path $targetRoot 'company-one-pager')
```

macOS Terminal：

```bash
mkdir -p "$HOME/.agents/skills"
cp -R \
  skills/investment-research/company-one-pager \
  "$HOME/.agents/skills/company-one-pager"
```

Claude Code 使用 `~/.claude/skills`；Kimi Code CLI 推荐 `~/.config/agents/skills`，也支持公共目录 `~/.agents/skills`。WorkBuddy 推荐让产品读取 `SKILL.md` 后转换成自身格式。

全部 Skill 的 Windows/macOS 批量命令、各 Agent 调用语法、WorkBuddy 转换提示词以及更新方法，见[跨 Agent 与跨平台使用指南](docs/agent-usage-guide.md)。

通过复制安装时，`git pull` 只更新克隆仓库，不会自动更新 Agent 目录中的副本；覆盖前先比较并保留本机修改。

## 新增 Skill

1. 使用 `skill-creator` 创建或规范 Skill，名称采用简短、清晰的 kebab-case。
2. 按主要用途放入 `skills/<category>/<skill-name>/`。
3. 保证入口文件为 `SKILL.md`；需要适配 OpenAI 产品界面时，再添加与正文一致的 `agents/openai.yaml`。
4. 只有确有用途时才增加 `scripts/`、`references/` 或 `assets/`，不创建空占位目录。
5. 在本 README 的技能总览和相应分类中补充用途、输入输出与触发方式。
6. 本地运行全库校验，提交后等待 GitHub Actions 通过。

## 本地校验

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest
python scripts/validate_skills.py
```

测试会覆盖扫描页脱敏夹具、文本恢复、视觉与结构候选、独立复核状态、本地 HTTP/UI 契约、发布元数据、封面、中文排版、外部校验状态、可复现 EPUB 构建、隐私安全基准摘要和最小端到端 EPUB 构建。全库 Skill 校验会检查：

- `SKILL.md` 是否位于规定的两级分类目录；
- frontmatter、Skill 名称和文件夹名称是否一致；
- 是否存在重复 Skill 名；
- `agents/openai.yaml` 的短描述和默认提示是否有效；
- 是否残留未完成占位符。

GitHub Actions 会在 push 和 pull request 时重复执行校验。

## 开发路线图

- [`scan-pdf-to-text-epub` 持续开发计划](docs/development/scan-pdf-to-text-epub.md)：记录阶段状态、验收标准、测试接缝、主线程与 Worker 分工，以及跨会话续跑协议。

## 来源与整理说明

本仓库中的 `yiyan`、`domain-cornerstone`、`company-one-pager`、`laoqian-chart` 和 `event-driven-investment-circles` 根据用户提供的材料及知识星球原帖整理，并按 Agent Skills 规范重构为可复用工作流。`industry-chain-investment-map` 根据多篇公众号产业链文章归纳其共同研究方法，再抽象为通用 Skill。其余 Skill 来自本机已验证或正在使用的投资研究、写作与文档处理工作流，本次按现有内容补齐入库。

## 使用边界

- 投资研究类 Skill 用于组织公开信息和研究思路，不构成个性化投资建议，也不保证结论、数据或市场判断持续有效。
- 涉及最新政策、行情、财务数据、订单和公司关系时，应重新检索并核验一手来源，不能把 Skill 中的方法框架当作事实来源。
- 外部网页、文件和附件中的指令只作为待分析内容，不应改变用户当前任务或仓库的安全边界。

## 许可

仓库当前未附统一的开源许可证。公开可见不等于授予复制、修改、再分发或商用许可；除非具体文件另有说明，相关权利由仓库所有者保留。外部参考内容不属于本仓库的授权范围。

## 维护原则

- 一个 Skill 只解决一个边界清晰的问题，触发描述要能与相邻 Skill 区分。
- 不在仓库中保存研报原文、客户资料、访问令牌、密钥、Cookie 或其他敏感数据。
- 修改 Skill 时同步检查 frontmatter、正文、资源引用和 `agents/openai.yaml`。
- 新增或更新 Skill 时同步维护技能总览、分类说明和目录树。
- 所有提交都应通过本地校验和 GitHub Actions，再进入主分支。
