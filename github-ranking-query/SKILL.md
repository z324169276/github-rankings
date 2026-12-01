---
name: github-ranking-query
display_name: "GitHub 榜单速查"
display_name_en: "GitHub Ranking Lookup"
description: "查询 GitHub 总榜、新星榜、热门榜，按语言与周期筛选，关键词搜索仓库，查看单个项目的 Star 走势，多仓库横向对比。数据来自公开只读的 GitHub 榜单接口，无需 Token、不限流，结果直接输出 Markdown 表格。Use when the user asks 最近有什么热门开源项目、GitHub 上什么项目火、找某个方向的开源项目、这个仓库多少星、对比几个仓库、技术选型看 GitHub、最近涨星快的项目、GitHub 趋势。"
description_zh: "查 GitHub 总榜/新星榜/热门榜（可按语言、周期筛选），关键词搜仓库，看单个项目 Star 走势，多仓库横向对比，输出 Markdown 表格。公开接口、免 Token、不限流。"
description_en: "Query GitHub total / new / trending rankings by language and period, search repositories by keyword, inspect a repo's star history, and compare repos side by side. Backed by a public read-only API with no token or rate limit; outputs Markdown tables."
version: 1.0.0
author: "一商校"
examples_zh: ["看看最近一周有什么新的 Python 项目火起来了", "搜一下和 MCP 相关的开源项目，Star 超过 1000 的", "帮我对比 react 和 vue 这两个仓库"]
examples_en: ["What new Python projects are trending this week?", "Search open-source MCP projects with more than 1000 stars", "Compare the react and vue repositories for me"]
---

# GitHub 榜单速查

用一条命令回答「最近哪些开源项目火」「这个方向有什么好项目」「这几个仓库怎么选」。数据来自公开榜单接口，**不需要 GitHub Token，不消耗用户自己的 API 配额，也不限流**。

## 为什么要用它

GitHub 官方没有公开的 trending 接口，自己接 Search API 又要配 Token、受限流（未认证 10 次/分钟）。本技能的数据源是**每日快照**：它记录了每个仓库区间内的真实 Star 增量，所以能回答「这周涨了多少星」——这是 Search API 给不了的。

## 数据口径（解释结论时必须照此说明，不要美化）

| 榜单 | `--scope` | 排序依据 | 适用场景 |
| --- | --- | --- | --- |
| 总榜 | `total` | 累计 Star | 领域头部、成熟项目 |
| 新星榜 | `new` | 累计 Star（样本为近 90 天创建的新项目） | 找新东西 |
| 热门榜 | `trending` | **区间内真实 Star 增量** | 找当下正在爆发的东西 |

- **热门榜的 `delta` 才是「这周涨了多少星」**；总榜/新星榜没有增量字段，不要说成「涨星榜」。
- 条目里 `estimated: true` 表示该仓库历史样本不足、增量按日均估算，**引用时要说明是估算值**。
- 只收录 Star 排名靠前的仓库（当前约 1500 个），**新仓库和冷门仓库大概率查不到**。查不到时如实说「未收录」，不要编造。
- 数据每日更新一次，回答时带上数据更新时间。

## 工作流程

### 第一步：确认用户到底想看什么

- 「最近火」→ 热门榜，默认 `--period 7d`；「新项目」→ 新星榜；「最牛的库」→ 总榜。
- 有明确语言就说语言；没有就别硬加。
- 问「某某项目怎么样」→ 直接 `show`，不要先 `list`。

### 第二步：执行命令

所有命令都在技能目录下运行：

```
python scripts/rank.py index
python scripts/rank.py list    [--scope total|new|trending] [--language Python] [--period 1d|7d|30d] [--limit 10]
python scripts/rank.py search  "<关键词>" [--language Python] [--min-stars 1000] [--topic mcp] [--sort stars|forks|name] [--limit 20]
python scripts/rank.py show    <owner/name> [--history]
python scripts/rank.py compare <owner/name> <owner/name> [最多 8 个]
```

常用组合：

- 最近一周 Python 最火的项目：`list --scope trending --language Python --period 7d --limit 10`
- 最近 24 小时全站爆发榜：`list --scope trending --period 1d --limit 10`
- 找某方向的项目：`search "vector database" --min-stars 1000 --limit 20`
- 单一项目深挖（含 Star 观测曲线）：`show facebook/react --history`

### 第三步：把结果讲给用户

1. **先给结论**（一句话），再贴表格。表格直接引用脚本输出，**不要自己改数字**。
2. 挑 2–3 个最值得看的，说明「为什么值得看」——依据只能来自简介、语言、Topics、增量和最近推送时间。
3. 涉及热门榜时，明确区分「累计 Star」和「区间增量」。
4. 用户要做技术选型时：先 `search` 缩小到 3–5 个候选，再 `compare` 出对比表，最后给出取舍理由（活跃度看最近推送，成熟度看累计 Star，许可风险看许可证列）。

## 硬性约束

- **不编造**：Star 数、增量、更新时间一律以脚本输出为准。脚本查不到就说查不到。
- **不越界**：不做「这个项目代码质量好不好」的主观判断，那需要读代码，不在本技能范围。
- **不装依赖**：本技能只用 Python 标准库，不要尝试 `pip install` 任何东西。
- **不做危险操作**：不 clone、不下载仓库、不改动用户任何文件，只读接口 + 打印结果。
- 网络不可用时如实告知（脚本会报 `请求失败`），不要退化成用记忆里的旧数据回答。

## 自检

首次使用或怀疑环境异常时先跑自检（纯离线、不联网）：

```
python scripts/self_test.py
```

输出 `全部通过` 即表示解析与渲染逻辑正常。失败时把失败明细转给用户，不要继续用。

接口与字段细节见 [references/api-reference.md](references/api-reference.md)，输出样张见 [references/样例报告.md](references/样例报告.md)。
