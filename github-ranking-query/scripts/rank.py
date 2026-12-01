#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GitHub 榜单速查 —— 命令行入口。

数据来自 GitHub 榜单公开 API（无需 Token、无需鉴权、不限流）。
站点：https://z324169276.github.io/github-rankings/

子命令：
  index    查看可用榜单 / 语言 / 周期与数据更新时间
  list     查询总榜 / 新星榜 / 热门榜（可按语言、周期筛选）
  search   关键词搜索仓库（名称、简介、topics）
  show     查看单个仓库详情（含 Star 增长）
  compare  多个仓库横向对比
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.request

try:  # Windows 控制台默认 gbk，强制 utf-8 输出
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

SITE = os.environ.get("GITHUB_RANKINGS_BASE", "https://z324169276.github.io/github-rankings").rstrip("/")
TIMEOUT = int(os.environ.get("GITHUB_RANKINGS_TIMEOUT", "25"))
UA = "github-ranking-query/1.0 (+https://z324169276.github.io/github-rankings/)"
TZ = datetime.timezone(datetime.timedelta(hours=8))

SCOPE_ALIAS = {
    "total": "total", "top": "total", "总榜": "total", "累计": "total",
    "new": "new", "新星": "new", "新星榜": "new", "星": "new",
    "trending": "trending", "热门": "trending", "热门榜": "trending", "趋势": "trending",
}
SCOPE_LABEL = {"total": "总榜", "new": "新星榜", "trending": "热门榜"}
PERIOD_ALIAS = {
    "all": "all", "": "all",
    "1d": "1d", "day": "1d", "1天": "1d", "24h": "1d", "日": "1d",
    "7d": "7d", "week": "7d", "7天": "7d", "周": "7d",
    "30d": "30d", "month": "30d", "30天": "30d", "月": "30d",
}
PERIOD_LABEL = {"all": "全周期", "1d": "近 24 小时", "7d": "近 7 天", "30d": "近 30 天"}

_index_cache: dict | None = None


# ---------------------------------------------------------------- 基础工具

def _fetch(path: str) -> object:
    """拉取站点 JSON，失败重试一次。"""
    url = f"{SITE}{path}"
    last = None
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise LookupError(f"接口不存在（404）：{url}") from None
            last = e
        except Exception as e:  # 网络异常
            last = e
        if attempt == 0:
            time.sleep(1.5)
    raise RuntimeError(f"请求失败：{url}（{last}）")


def load_index() -> dict:
    global _index_cache
    if _index_cache is None:
        _index_cache = _fetch("/api/v1/index.json")
    return _index_cache


def resolve_language(name: str | None) -> tuple[str, str]:
    """把用户输入的语言名转成 (languageKey, 展示名)。"""
    raw = (name or "").strip()
    if not raw or raw.lower() == "all":
        return "all", "全部语言"
    idx = load_index()
    langs = idx.get("languages", [])
    low = raw.lower().replace("+", "plus").replace("#", "sharp")
    for item in langs:
        if item["key"].lower() == raw.lower() or item["name"].lower() == raw.lower():
            return item["key"], item["name"]
    for item in langs:
        k = item["key"].lower().replace("_", "").replace("plus", "+")
        if low.replace("_", "").replace("plus", "+") in (k, item["name"].lower().replace("+", "plus")):
            return item["key"], item["name"]
    known = "、".join(i["name"] for i in langs if i["key"] != "all")
    raise ValueError(f"不支持的语言「{raw}」。可选：{known}（不填=全部语言）")


def resolve_scope(name: str | None) -> str:
    raw = (name or "trending").strip().lower()
    if raw in SCOPE_ALIAS:
        return SCOPE_ALIAS[raw]
    raise ValueError("榜单只能是 total（总榜）/ new（新星榜）/ trending（热门榜）")


def resolve_period(name: str | None, scope: str) -> str:
    raw = (name or "").strip().lower()
    period = PERIOD_ALIAS.get(raw)
    if period is None:
        raise ValueError("周期只能是 1d / 7d / 30d（也可写 day / week / month）")
    if scope != "trending":
        return "all"  # 只有热门榜区分周期
    return "7d" if (name is None or not raw) else period


def num(n) -> str:
    try:
        return f"{int(n):,}"
    except (TypeError, ValueError):
        return "-"


def signed(n) -> str:
    if n is None:
        return "-"
    try:
        v = int(n)
    except (TypeError, ValueError):
        return "-"
    return f"{'+' if v >= 0 else '-'}{abs(v):,}"


def ts_fmt(ms) -> str:
    if not ms:
        return "-"
    try:
        dt = datetime.datetime.fromtimestamp(int(ms) / 1000, TZ)
    except (TypeError, ValueError, OSError):
        return "-"
    return dt.strftime("%Y-%m-%d %H:%M")


def days_ago(ms) -> str:
    if not ms:
        return "-"
    try:
        dt = datetime.datetime.fromtimestamp(int(ms) / 1000, TZ)
    except (TypeError, ValueError, OSError):
        return "-"
    d = (datetime.datetime.now(TZ) - dt).days
    if d <= 0:
        return "今天"
    if d < 30:
        return f"{d} 天前"
    if d < 365:
        return f"{d // 30} 个月前"
    return f"{d // 365} 年前"


def cell(text, width: int = 0) -> str:
    s = "" if text is None else str(text)
    s = s.replace("|", "\\|").replace("\n", " ").replace("\r", " ").strip()
    if width and len(s) > width:
        s = s[: width - 1].rstrip() + "…"
    return s


def table(headers: list[str], rows: list[list[str]]) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join([" --- "] * len(headers)) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(c) for c in r) + " |")
    return "\n".join(out)


# ---------------------------------------------------------------- 数据获取

def fetch_ranking(scope: str, language_key: str, period: str) -> dict:
    if scope == "total" and language_key == "all":
        path = "/api/v1/top.json"
    elif scope == "new" and language_key == "all":
        path = "/api/v1/new.json"
    elif scope == "trending" and language_key == "all" and period == "7d":
        path = "/api/v1/trending.json"
    else:
        path = f"/api/v1/ranking/{scope}-{language_key}-{period}.json"
    return _fetch(path)


def fetch_search_index() -> list:
    data = _fetch("/data/search.json")
    if not isinstance(data, list):
        raise RuntimeError("搜索索引格式异常")
    return data


def fetch_repo(full_name: str) -> dict:
    slug = full_name.strip().strip("/").replace("/", "__")
    if "__" not in slug:
        raise ValueError(f"仓库名格式应为 owner/name，收到「{full_name}」")
    return _fetch(f"/data/repo/{slug}.json")


# ---------------------------------------------------------------- 渲染

def render_listing(data: dict, scope: str, language_name: str, limit: int) -> str:
    items = data.get("items") or []
    total = data.get("total")
    period = data.get("period") or "all"
    title = f"GitHub {SCOPE_LABEL.get(scope, scope)} · {language_name}"
    if scope == "trending":
        title += f" · {PERIOD_LABEL.get(period, period)}"
    shown = items[:limit]
    lines = [
        f"## {title}",
        f"数据更新：{ts_fmt(data.get('generatedAt'))}｜本站共收录 **{num(total)}** 个仓库，展示前 {len(shown)} 个"
        + ("（口径为估算值）" if data.get("estimated") else ""),
        "",
    ]
    headers = ["#", "仓库", "语言", "Star", "Fork"]
    if scope == "trending":
        headers.append(PERIOD_LABEL.get(period, "增量"))
    headers.append("简介")
    rows = []
    for it in shown:
        row = [
            str(it.get("rank", "")),
            f"[{cell(it.get('fullName'))}]({it.get('url') or 'https://github.com/' + str(it.get('fullName'))})",
            cell(it.get("language") or "-"),
            num(it.get("stars")),
            num(it.get("forks")),
        ]
        if scope == "trending":
            row.append(signed(it.get("delta")))
        row.append(cell(it.get("description") or "-", 60))
        rows.append(row)
    lines.append(table(headers, rows) if rows else "_该条件下暂无数据，可放宽语言或周期限制后重试。_")
    if scope == "new":
        lines += ["", "> 新星榜按累计 Star 排序，样本为近 90 天创建且涨势明显的新项目。"]
    elif scope == "total":
        lines += ["", "> 总榜按累计 Star 排序，反映长期沉淀的头部项目。"]
    elif scope == "trending":
        lines += ["", "> 热门榜按区间内真实 Star 增量排序；标有 estimated 的条目为样本不足时的估算值。"]
    return "\n".join(lines)


def render_search(items: list, query: str, limit: int, language: str | None,
                  min_stars: int, topic: str | None, sort_key: str) -> str:
    tokens = [t for t in query.lower().split() if t]
    hits = []
    for it in items:
        hay = " ".join([
            str(it.get("fullName") or ""),
            str(it.get("desc") or ""),
            " ".join(it.get("topics") or []),
        ]).lower()
        if tokens and not all(t in hay for t in tokens):
            continue
        if language and (it.get("language") or "").lower() != language.lower():
            continue
        if min_stars and (it.get("stars") or 0) < min_stars:
            continue
        if topic and topic.lower() not in [t.lower() for t in (it.get("topics") or [])]:
            continue
        hits.append(it)

    if sort_key == "forks":
        hits.sort(key=lambda x: x.get("forks") or 0, reverse=True)
    elif sort_key == "name":
        hits.sort(key=lambda x: str(x.get("fullName") or "").lower())
    else:
        hits.sort(key=lambda x: x.get("stars") or 0, reverse=True)

    cond = [f"关键词「{query}」"]
    if language:
        cond.append(f"语言={language}")
    if min_stars:
        cond.append(f"Star≥{num(min_stars)}")
    if topic:
        cond.append(f"topic={topic}")
    lines = [
        f"## 搜索结果（{'，'.join(cond)}）",
        f"共命中 **{len(hits)}** 个仓库，展示前 {min(limit, len(hits))} 个｜排序：{'Star' if sort_key == 'stars' else ('Fork' if sort_key == 'forks' else '名称')}",
        "",
    ]
    rows = []
    for it in hits[:limit]:
        rows.append([
            f"[{cell(it.get('fullName'))}](https://github.com/{it.get('fullName')})",
            cell(it.get("language") or "-"),
            num(it.get("stars")),
            num(it.get("forks")),
            cell(", ".join((it.get("topics") or [])[:3]) or "-", 34),
            cell(it.get("desc") or "-", 56),
        ])
    lines.append(table(["仓库", "语言", "Star", "Fork", "Topics", "简介"], rows) if rows
                 else "_没有命中。可减少关键词、降低 Star 门槛或去掉语言限制后重试。_")
    return "\n".join(lines)


def render_repo(d: dict, with_history: bool) -> str:
    lines = [
        f"## {d.get('fullName')}",
        "",
        f"- **简介**：{d.get('desc') or '（无）'}",
        f"- **语言**：{d.get('language') or '-'}｜**许可证**：{d.get('license') or '未标注'}"
        + ("｜**已归档**" if d.get("archived") else ""),
        f"- **Star**：{num(d.get('stars'))}｜**Fork**：{num(d.get('forks'))}｜**Issue**：{num(d.get('issues'))}",
        f"- **创建于**：{ts_fmt(d.get('createdAt'))}（{days_ago(d.get('createdAt'))}）｜**最近推送**：{ts_fmt(d.get('pushedAt'))}（{days_ago(d.get('pushedAt'))}）",
    ]
    if d.get("topics"):
        lines.append(f"- **Topics**：{', '.join(d['topics'])}")
    if d.get("homepage"):
        lines.append(f"- **主页**：{d['homepage']}")
    lines.append(f"- **仓库**：{d.get('url')}")
    hist = d.get("history") or []
    if hist:
        first, last = hist[0], hist[-1]
        span_days = max(1, round((last["t"] - first["t"]) / 86400000))
        gained = (last.get("s") or 0) - (first.get("s") or 0)
        lines += [
            "",
            f"**Star 走势（本站观测 {span_days} 天）**：{num(first.get('s'))} → {num(last.get('s'))}"
            f"，区间净增 {signed(gained)}（约 {gained / span_days:,.0f}/天）",
        ]
        if with_history:
            lines += ["", table(["时间", "Star", "Fork"],
                                [[ts_fmt(p.get("t")), num(p.get("s")), num(p.get("f"))] for p in hist])]
    return "\n".join(lines)


def render_compare(repos: list, details: list) -> str:
    rows = []
    for name, d in zip(repos, details):
        if d is None:
            rows.append([cell(name), "—", "未收录", "—", "—", "—", "—"])
            continue
        rows.append([
            f"[{cell(d.get('fullName'))}]({d.get('url')})",
            cell(d.get("language") or "-"),
            num(d.get("stars")),
            num(d.get("forks")),
            num(d.get("issues")),
            cell(d.get("license") or "-"),
            days_ago(d.get("pushedAt")),
        ])
    ok = [d for d in details if d]
    best = max((d.get("stars") or 0) for d in ok) if ok else 0
    lines = [
        "## 仓库横向对比",
        "",
        table(["仓库", "语言", "Star", "Fork", "Issue", "许可证", "最近推送"], rows),
    ]
    if ok:
        star_leader = [d for d in ok if (d.get("stars") or 0) == best]
        lines += ["", f"**Star 领先**：{', '.join(d['fullName'] for d in star_leader)}（{num(best)}）"]
        active = sorted(ok, key=lambda d: d.get("pushedAt") or 0, reverse=True)[:1]
        if active:
            lines.append(f"**最近还在更新**：{active[0]['fullName']}（{days_ago(active[0].get('pushedAt'))}）")
    return "\n".join(lines)


def render_index(idx: dict) -> str:
    langs = "、".join(i["name"] for i in idx.get("languages", []) if i["key"] != "all")
    return "\n".join([
        "## GitHub 榜单数据源",
        "",
        f"- **站点**：{idx.get('site')}",
        f"- **数据源仓库**：{idx.get('source')}",
        f"- **数据更新时间**：{ts_fmt(idx.get('generatedAt'))}（{days_ago(idx.get('generatedAt'))}）",
        f"- **收录仓库数**：{num(idx.get('repoCount'))}",
        f"- **榜单**：总榜 total、新星榜 new、热门榜 trending",
        f"- **周期**：1d / 7d / 30d（仅热门榜区分）",
        f"- **支持语言**：{langs}",
        "",
        "> 数据每日自动更新，公开只读、无需鉴权、不消耗 GitHub API 配额。",
    ])


# ---------------------------------------------------------------- 命令

def cmd_index(args) -> str:
    return render_index(load_index())


def cmd_list(args) -> str:
    scope = resolve_scope(args.scope)
    key, name = resolve_language(args.language)
    period = resolve_period(args.period, scope)
    data = fetch_ranking(scope, key, period)
    return render_listing(data, scope, name, args.limit)


def cmd_search(args) -> str:
    key, _ = resolve_language(args.language) if args.language else ("all", "")
    lang_filter = None if key == "all" else args.language
    items = fetch_search_index()
    return render_search(items, args.query, args.limit, lang_filter, args.min_stars, args.topic, args.sort)


def cmd_show(args) -> str:
    try:
        d = fetch_repo(args.repo)
    except LookupError:
        raise SystemExit(
            f"未收录「{args.repo}」。本站只收录 Star 排名靠前的仓库，"
            "新仓库或冷门仓库可能不在其中；可先用 search 子命令确认是否收录。"
        )
    return render_repo(d, args.history)


def cmd_compare(args) -> str:
    if not (2 <= len(args.repos) <= 8):
        raise SystemExit("对比需要 2–8 个仓库")
    details = []
    for r in args.repos:
        try:
            details.append(fetch_repo(r))
        except (LookupError, ValueError):
            details.append(None)
    return render_compare(args.repos, details)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="GitHub 榜单速查")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("index", help="查看可用榜单 / 语言 / 数据更新时间")
    s.set_defaults(func=cmd_index)

    s = sub.add_parser("list", help="查询总榜 / 新星榜 / 热门榜")
    s.add_argument("--scope", default="trending", help="total|new|trending，默认 trending")
    s.add_argument("--language", default=None, help="语言，如 Python、Go、C++；不填为全部")
    s.add_argument("--period", default=None, help="1d|7d|30d，仅热门榜生效，默认 7d")
    s.add_argument("--limit", type=int, default=10, help="展示条数，默认 10")
    s.set_defaults(func=cmd_list)

    s = sub.add_parser("search", help="关键词搜索仓库")
    s.add_argument("query", help="关键词，空格分隔表示必须全部命中")
    s.add_argument("--language", default=None)
    s.add_argument("--min-stars", type=int, default=0, dest="min_stars")
    s.add_argument("--topic", default=None)
    s.add_argument("--sort", default="stars", choices=["stars", "forks", "name"])
    s.add_argument("--limit", type=int, default=20)
    s.set_defaults(func=cmd_search)

    s = sub.add_parser("show", help="查看单个仓库详情")
    s.add_argument("repo", help="owner/name，如 facebook/react")
    s.add_argument("--history", action="store_true", help="输出完整 Star 观测曲线")
    s.set_defaults(func=cmd_show)

    s = sub.add_parser("compare", help="多个仓库横向对比")
    s.add_argument("repos", nargs="+", help="2–8 个 owner/name")
    s.set_defaults(func=cmd_compare)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        print(args.func(args))
    except (ValueError, LookupError) as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2
    except RuntimeError as e:
        print(f"错误：{e}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
