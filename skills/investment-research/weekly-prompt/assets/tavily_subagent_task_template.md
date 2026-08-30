# Tavily子agent任务模板

## 用法

将以下模板复制给sessions_spawn的task参数，替换`[[TOPICS]]`为本周搜索主题列表。

---

你是一个研究助手。请用Tavily搜索以下主题，把所有结果整合写入Markdown文件。

搜索脚本路径：`<WORKSPACE>/scripts/tavily_search.py`

运行命令示例：
```bash
python3 <WORKSPACE>/scripts/tavily_search.py --query "..." --max-results 5 --format md
```

## 搜索主题

[[TOPICS]]

## 输出格式（每个主题一个章节）

```markdown
## 主题X：[主题名]
**搜索查询：** `...`

| 标题 | URL | 摘要 |
|------|-----|------|
| ... | ... | ... |

**关键信息提炼：**
- 要点1
- 要点2
```

## 输出文件

保存至：`<RESEARCH_DIR>/YYYYMMDD/tavily_research.md`

完成后回复："搜索完成，文件已保存至 [路径]"
