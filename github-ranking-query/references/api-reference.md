# 数据接口与字段说明

数据源站点：<https://z324169276.github.io/github-rankings/>（每日由 GitHub Actions 自动更新，公开只读）

`scripts/rank.py` 已经封装了全部接口调用，**正常情况下不需要手写请求**。此文档用于排查问题或解释字段含义。

## 接口清单

| 接口 | 说明 |
| --- | --- |
| `/api/v1/index.json` | 元信息：可用榜单、语言键、周期、更新时间、收录仓库数 |
| `/api/v1/top.json` | 总榜（全部语言） |
| `/api/v1/new.json` | 新星榜（全部语言） |
| `/api/v1/trending.json` | 热门榜（全部语言 / 近 7 天） |
| `/api/v1/ranking/{scope}-{languageKey}-{period}.json` | 任意组合 |
| `/data/search.json` | 全部收录仓库的检索索引（约 1500 条，含名称/简介/语言/Star/Fork/Topics） |
| `/data/repo/{owner}__{name}.json` | 单个仓库详情（含 Star 观测历史） |

- `scope`：`total` / `new` / `trending`
- `period`：`1d` / `7d` / `30d`，**只有 `trending` 区分周期**，其余固定 `all`
- `languageKey`：取自 `index.json` 的 `languages`，如 `Python`、`C_plusplus`（注意 C++ 的键是 `C_plusplus`）
- 接口**不支持分页与 `limit` 参数**，每次固定返回前 100 条，需要多少条由客户端截断

## 榜单条目字段

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `rank` | int | 榜单内排名 |
| `fullName` | string | `owner/name` |
| `owner` / `name` | string | 拆分后的所有者与仓库名 |
| `description` | string | 仓库简介 |
| `url` | string | 仓库地址 |
| `avatar` | string | 所有者头像 |
| `language` | string/null | 主语言，可能为 `null` |
| `stars` / `forks` / `issues` | int | 累计 Star / Fork / 未关闭 Issue |
| `topics` | string[] | 话题标签 |
| `license` | string/null | 许可证，可能为 `null`（未标注） |
| `createdAt` / `pushedAt` | string(ISO) | 创建时间 / 最近推送时间 |
| `delta` | int | **仅 trending**：区间内 Star 增量 |
| `deltaPct` | number | **仅 trending 且非估算**：区间涨幅百分比 |
| `estimated` | bool | 该条目增量是否为估算值 |

## 仓库详情字段

在榜单条目基础上额外有：`desc`、`homepage`、`archived`、`firstSeenAt`、`history`。

`history` 为本站观测到的快照序列：

```json
"history": [
  { "t": 1794762437651, "s": 3577, "f": 1562 },
  { "t": 1795424913838, "s": 16733, "f": 6259 }
]
```

- `t`：快照时间戳（毫秒）
- `s`：当时的累计 Star
- `f`：当时的累计 Fork

观测区间长度 = 首次收录到最新快照，**不等于** GitHub 上的建仓至今。用 `--history` 可以打印完整序列。

## 常见问题

- **返回「未收录」**：该仓库不在榜单收录范围内（榜单只收 Star 靠前的项目），或名字拼写有误。先用 `search` 确认。
- **增量看起来太夸张**：`estimated: true` 的条目是按日均增速折算的，样本越多越准；观测天数少于一周时误差较大。
- **数据像是旧的**：数据每天更新一次，`index` 命令会显示具体更新时间。
- **取不到 `delta`**：只有热门榜有增量字段，总榜/新星榜没有，这是设计如此，不是数据缺失。
