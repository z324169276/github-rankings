#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自检：用内置夹具验证解析、筛选与渲染逻辑，全程不联网。

用法：python scripts/self_test.py
输出「全部通过」即表示本技能可用。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rank  # noqa: E402

FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"  [OK] {name}")
    else:
        FAILS.append(f"{name} {detail}".strip())
        print(f"  [FAIL] {name} {detail}")


FAKE_INDEX = {
    "site": "https://example.test/",
    "source": "https://github.com/example/repo",
    "generatedAt": 1795424947482,
    "repoCount": 1513,
    "scopes": ["total", "new", "trending"],
    "periods": ["1d", "7d", "30d"],
    "languages": [
        {"name": "all", "key": "all"},
        {"name": "Python", "key": "Python"},
        {"name": "C++", "key": "C_plusplus"},
        {"name": "Go", "key": "Go"},
    ],
}

FAKE_TRENDING = {
    "scope": "trending", "language": "all", "languageKey": "all", "period": "7d",
    "generatedAt": 1795424947482, "count": 100, "total": 1498, "estimated": False,
    "items": [
        {"rank": 1, "fullName": "BaaRai/ARTEX", "owner": "BaaRai", "name": "ARTEX",
         "description": "AI autonomous penetration testing system",
         "url": "https://github.com/BaaRai/ARTEX", "language": "Go",
         "stars": 16733, "forks": 6259, "issues": 39, "topics": ["ai", "mcp"],
         "license": "AGPL-3.0", "createdAt": 1791494079000, "pushedAt": 1795384908000,
         "delta": 12255, "deltaPct": 273.67, "estimated": False},
        {"rank": 2, "fullName": "mvanhorn/last30days-skill", "owner": "mvanhorn",
         "name": "last30days-skill", "description": "Skill | with a pipe",
         "url": "https://github.com/mvanhorn/last30days-skill", "language": "Python",
         "stars": 73031, "forks": 510, "issues": 1, "topics": [],
         "license": "MIT", "createdAt": 1791000000000, "pushedAt": 1795300000000,
         "delta": 5103, "estimated": True},
    ],
}

FAKE_SEARCH = [
    {"fullName": "modelcontextprotocol/servers", "owner": "modelcontextprotocol",
     "name": "servers", "language": "TypeScript", "stars": 42000, "forks": 4500,
     "topics": ["mcp", "server"], "desc": "Model Context Protocol Servers"},
    {"fullName": "example/tiny-mcp", "owner": "example", "name": "tiny-mcp",
     "language": "Python", "stars": 120, "forks": 8, "topics": ["mcp"],
     "desc": "A tiny MCP demo"},
    {"fullName": "vuejs/core", "owner": "vuejs", "name": "core",
     "language": "TypeScript", "stars": 50000, "forks": 8800,
     "topics": ["vue"], "desc": "Vue.js core"},
]

FAKE_REPO = {
    "owner": "BaaRai", "name": "ARTEX", "fullName": "BaaRai/ARTEX",
    "desc": "AI autonomous penetration testing system", "language": "Go",
    "stars": 16733, "forks": 6259, "issues": 39,
    "createdAt": 1791494079000, "pushedAt": 1795384908000,
    "topics": ["ai", "mcp"], "url": "https://github.com/BaaRai/ARTEX",
    "homepage": "", "license": "AGPL-3.0", "archived": False,
    "history": [{"t": 1794762437651, "s": 3577, "f": 1562},
                {"t": 1795424913838, "s": 16733, "f": 6259}],
}


def main() -> int:
    rank._index_cache = FAKE_INDEX
    print("1) 参数解析")
    check("scope 别名 trending", rank.resolve_scope("热门") == "trending")
    check("scope 别名 总榜", rank.resolve_scope("总榜") == "total")
    check("非热门榜周期归零", rank.resolve_period("30d", "total") == "all")
    check("热门榜默认 7d", rank.resolve_period(None, "trending") == "7d")
    check("week -> 7d", rank.resolve_period("week", "trending") == "7d")
    check("语言 C++ -> C_plusplus", rank.resolve_language("C++") == ("C_plusplus", "C++"))
    check("语言小写命中", rank.resolve_language("go") == ("Go", "Go"))
    check("语言缺省为全部", rank.resolve_language(None) == ("all", "全部语言"))
    bad = False
    try:
        rank.resolve_language("Klingon")
    except ValueError:
        bad = True
    check("非法语言报错", bad)

    print("2) 格式化")
    check("千分位", rank.num(16733) == "16,733")
    check("缺值", rank.num(None) == "-")
    check("增量带符号", rank.signed(12255) == "+12,255" and rank.signed(-3) == "-3")
    check("增量缺值", rank.signed(None) == "-")
    check("管道转义", rank.cell("a|b") == "a\\|b")
    check("截断", rank.cell("abcdefg", 5).endswith("…"))

    print("3) 榜单渲染")
    out = rank.render_listing(FAKE_TRENDING, "trending", "全部语言", 1)
    check("含标题", "GitHub 热门榜 · 全部语言 · 近 7 天" in out)
    check("含增量列", "近 7 天" in out and "+12,255" in out)
    check("截断生效", out.count("BaaRai/ARTEX") >= 1 and "last30days-skill" not in out)
    check("表格结构", out.count("|") >= 12)

    print("4) 搜索")
    out = rank.render_search(FAKE_SEARCH, "mcp", 10, None, 0, None, "stars")
    check("命中 2 个", "共命中 **2** 个仓库" in out)
    check("按 Star 降序", out.index("modelcontextprotocol/servers") < out.index("example/tiny-mcp"))
    out = rank.render_search(FAKE_SEARCH, "mcp", 10, None, 1000, None, "stars")
    check("min-stars 过滤", "共命中 **1** 个仓库" in out)
    out = rank.render_search(FAKE_SEARCH, "mcp", 10, "Python", 0, None, "stars")
    check("语言过滤", "共命中 **1** 个仓库" in out and "tiny-mcp" in out)
    out = rank.render_search(FAKE_SEARCH, "zzzz", 10, None, 0, None, "stars")
    check("无命中提示", "没有命中" in out)
    out = rank.render_search(FAKE_SEARCH, "mcp server", 10, None, 0, None, "stars")
    check("多关键词取交集", "共命中 **1** 个仓库" in out)

    print("5) 仓库详情")
    out = rank.render_repo(FAKE_REPO, False)
    check("含 Star", "16,733" in out)
    check("含走势", "净增" in out and "+13,156" in out)
    check("无历史表", "| 时间 |" not in out)
    out = rank.render_repo(FAKE_REPO, True)
    check("带历史表", "| 时间 | Star | Fork |" in out)

    print("6) 横向对比")
    out = rank.render_compare(["BaaRai/ARTEX", "ghost/missing"], [FAKE_REPO, None])
    check("含对比表", "仓库横向对比" in out)
    check("缺失仓库标注", "未收录" in out)
    check("Star 领先", "BaaRai/ARTEX" in out)

    print("7) 元信息")
    out = rank.render_index(FAKE_INDEX)
    check("含收录数", "1,513" in out)
    check("含语言列表", "Python" in out and "C++" in out)

    print()
    if FAILS:
        print(f"失败 {len(FAILS)} 项：")
        for f in FAILS:
            print("  -", f)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
