---
name: github-trending
description: GitHub 趋势榜技能 - 查询热门仓库、搜索项目、读取仓库详情、横向对比技术选型
version: 1.0.0
author: 一商校
---

# GitHub 趋势榜 Skill

通过 `github-trending` MCP Server 查询 GitHub 仓库数据。所有工具返回 Markdown 文本（表格或分点），可直接展示给用户。

## 可用工具

### trending_repos - 查询热门仓库

按 Star 排序返回近期热门仓库。GitHub 官方没有公开 trending 接口，这里用 Search API 构造：`new` 走「最近创建 + 涨星快」，`active` 走「近期有推送 + Star 高」。

| 参数 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| mode | string | - | `new`（默认）近期新建的新星项目；`active` 近期有更新且 Star 较高的成熟项目 |
| language | string | - | 限定语言，如 `Python`、`TypeScript`、`C++`；不填为全部语言 |
| period | string | - | `day` / `week`（默认）/ `month`。`new` 下对应近 7/30/90 天，`active` 下对应近 1/7/30 天 |
| limit | integer | - | 返回条数，1–30，默认 10 |

### search_repos - 搜索仓库

| 参数 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| query | string | 是 | 搜索关键词，如 `vector database`、`mcp server` |
| language | string | - | 限定语言 |
| minStars | integer | - | 最低 Star 数，默认 0 |
| sort | string | - | `stars`（默认）/ `forks` / `updated` |
| limit | integer | - | 返回条数，1–30，默认 10 |

### repo_detail - 仓库详情

| 参数 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| repo | string | 是 | 仓库全名，格式 `owner/name`，如 `facebook/react` |
| readmeChars | integer | - | 返回 README 的字符数，0–8000，默认 2000；0 表示不返回 |

返回 Star / Fork / Issue、语言、许可证、创建与最近推送时间、话题标签、是否归档，以及 README 摘录。

### compare_repos - 横向对比

| 参数 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| repos | string[] | 是 | 仓库全名数组，2–8 个，如 `["facebook/react","vuejs/core"]` |

输出对比表：Star、Fork、Issue、语言、许可证、最近推送、是否归档。

## 使用建议

- **找新项目**用 `trending_repos` 且 `mode=new`；**找成熟的、还在维护的项目**用 `mode=active`。
- 结果为空时，放宽 `period`（day → month）或去掉 `language` 限定，不要反复用同一条件重试。
- 用户要「技术选型」时，先 `search_repos` 缩小范围，再用 `compare_repos` 对比候选。
- 用户想看某项目「怎么用」时，用 `repo_detail` 并适当调大 `readmeChars`。
- 直接引用工具输出的 Markdown 表格，不要自行编造 Star 数或时间。

## 注意事项

- **认证**：连接时可选填 GitHub Token。未填也能用，但 Search API 限 10 次/分钟；填写后为 30 次/分钟，核心 API 5000 次/小时。
- **限流**：服务端已做串行节流与自动重试，触发限流会按 `x-ratelimit-reset` 等待，不会直接报错；因此连续多次调用可能较慢，属正常现象。
- **指标口径**：榜单反映的是「累计 Star 高且近期有动静」，不等于「本周涨了多少星」——后者需要历史快照，本服务不提供。解释结果时不要把它说成「涨星榜」。
- 仓库不存在或名字格式不对时，`repo_detail` / `compare_repos` 会返回错误提示；请按 `owner/name` 格式修正后重试。
