#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""课程讲义/文档批量交付检查：读取探测结果，按验收规范判定，输出报告与结果 JSON。

用法：
    python check_doc_delivery.py <文件夹> [--spec spec.json] [--out 输出目录]

退出码恒为 0：检查跑完即视为成功，结论放在 verdict 字段里，
避免非零退出被上层的 Agent 误判成脚本崩溃。
"""

import argparse
import datetime
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_doc  # noqa: E402

DEFAULT_SPEC = {
    "name_regex": None,
    "extensions": [".docx", ".pdf"],
    "min_pages": 1,
    "max_pages": 300,
    "allowed_fonts": [],
    "max_size_mb": 100,
    "require_fonts_embedded": False,
    "min_words": None,
    "allowed_text_encodings": ["utf-8", "utf-8-sig"],
    "flag_protected": True,
}


def _norm_font(name):
    return re.sub(r"[\s\-_]+", "", (name or "").strip().lower())


def _issue(code, severity, title, evidence, action, command=None):
    return {
        "code": code,
        "severity": severity,
        "title": title,
        "evidence": evidence,
        "action": action,
        "command": command,
    }


def _fmt_size(num_bytes):
    if not num_bytes:
        return "-"
    mb = num_bytes / (1024.0 * 1024.0)
    if mb >= 1:
        return "%.1f MB" % mb
    return "%.0f KB" % (num_bytes / 1024.0)


def evaluate(meta, spec, file_name):
    """返回 (问题列表, 状态)。状态：pass / fix_needed / blocked。"""
    problems = []

    if meta.get("parse_error"):
        if meta.get("encrypted"):
            code, title = "encrypted", "文档已加密（需要密码才能打开）"
            action = "去掉密码保护后另存一份再交付（加密文档无法核对页数、字体等内容）"
        elif meta.get("kind") == "ole":
            code, title = "legacy_doc", "旧版二进制格式"
            action = "用 Word 打开后另存为 .docx（或导出 PDF）再交付"
        else:
            code, title = "unreadable", "文件无法解析"
            action = "确认文件是否损坏；损坏请重新导出"
        problems.append(_issue(code, "blocker", title, meta["parse_error"], action))
        return problems, "blocked"

    # 扩展名
    ext = os.path.splitext(file_name)[1].lower()
    allowed_exts = [e.lower() for e in (spec.get("extensions") or [".docx", ".pdf"])]
    if ext not in allowed_exts:
        problems.append(_issue(
            "extension_not_allowed", "blocker", "文件格式不在允许列表",
            "实际扩展名 %s，允许：%s" % (ext or "(无)", "、".join(allowed_exts)),
            "另存为允许的格式后重新提交",
        ))

    # 命名
    name_regex = spec.get("name_regex")
    if name_regex:
        try:
            matched = re.search(name_regex, file_name) is not None
        except re.error as exc:
            problems.append(_issue(
                "spec_invalid", "blocker", "验收规范里的 name_regex 写法有误",
                str(exc),
                "修正规范文件中的 name_regex 后重跑",
            ))
            matched = True
        if not matched:
            problems.append(_issue(
                "name_mismatch", "fixable", "文件名不符合交付命名规范",
                "实际：%s；规范：%s" % (file_name, name_regex),
                "按规范重命名文件（只改文件名，不重新编码）",
                "Rename-Item -LiteralPath '%s' -NewName '<符合规范的新文件名>'" % file_name,
            ))

    # 体积
    max_mb = spec.get("max_size_mb")
    size_bytes = meta.get("size_bytes") or 0
    if max_mb and size_bytes > max_mb * 1024 * 1024:
        problems.append(_issue(
            "size_over_limit", "fixable", "文件体积超过上限",
            "实际 %s，上限 %s MB" % (_fmt_size(size_bytes), max_mb),
            "压缩内嵌图片，或把大图改为链接/单独附件",
        ))

    # 页数
    pages = meta.get("page_count")
    min_pages = spec.get("min_pages")
    max_pages = spec.get("max_pages")
    if pages is None:
        if min_pages or max_pages:
            problems.append(_issue(
                "page_count_unknown", "warn", "无法确定页数",
                "文件里没有记录页数信息，本次跳过页数核对",
                "如需按页数验收，请用 Word/WPS 打开另存一次，或导出为 PDF 再检查",
            ))
    else:
        if min_pages and pages < min_pages:
            problems.append(_issue(
                "page_count_too_few", "blocker", "页数少于要求",
                "实际 %d 页，要求不少于 %d 页" % (pages, min_pages),
                "确认是否漏交了后半部分内容",
            ))
        if max_pages and pages > max_pages:
            problems.append(_issue(
                "page_count_too_many", "fixable", "页数超过上限",
                "实际 %d 页，上限 %d 页" % (pages, max_pages),
                "拆分或删减到上限之内",
            ))

    # 字体白名单
    allowed_fonts = spec.get("allowed_fonts") or []
    if allowed_fonts:
        allowed_norm = {_norm_font(f) for f in allowed_fonts}
        embedded_norm = {_norm_font(f) for f in (meta.get("fonts_embedded") or [])}
        not_allowed, embedded_only = [], []
        for font in meta.get("fonts_used") or []:
            if _norm_font(font) in allowed_norm:
                continue
            if _norm_font(font) in embedded_norm:
                embedded_only.append(font)
            else:
                not_allowed.append(font)
        if not_allowed:
            problems.append(_issue(
                "font_not_allowed", "blocker", "使用了白名单之外的字体（他人电脑上可能变形）",
                "共 %d 种：%s" % (len(not_allowed), "、".join(not_allowed[:8])),
                "替换为白名单字体；如必须保留，则需在文件里嵌入该字体后重新导出",
            ))
        if embedded_only:
            problems.append(_issue(
                "font_embedded_not_standard", "warn", "使用了非标准字体但已嵌入",
                "共 %d 种：%s" % (len(embedded_only), "、".join(embedded_only[:8])),
                "已嵌入字体，可跨机器显示；仍建议替换为白名单字体以避免渲染差异",
            ))

    # PDF 字体嵌入
    if meta.get("kind") == "pdf" and spec.get("require_fonts_embedded"):
        fonts = meta.get("fonts_used") or []
        if fonts and not (meta.get("embedded_font_files") or 0):
            problems.append(_issue(
                "font_not_embedded", "blocker", "PDF 未嵌入字体（在别人电脑上可能显示异常）",
                "共 %d 种字体，未检测到任何嵌入字体：%s" % (len(fonts), "、".join(fonts[:8])),
                "导出 PDF 时勾选「嵌入字体」，或改用 Word/WPS 重新导出",
            ))

    # 正文过少
    min_words = spec.get("min_words")
    words = meta.get("word_count")
    if words is None:
        words = meta.get("char_count")
    if min_words and words is not None and words < min_words:
        problems.append(_issue(
            "words_too_few", "warn", "正文内容偏少",
            "实际约 %d 字，建议不少于 %d 字" % (words, min_words),
            "确认是否漏交了内容；若本来就是短文档，可在验收要求里调低该阈值",
        ))

    # 编辑保护
    if spec.get("flag_protected") and meta.get("protected"):
        problems.append(_issue(
            "document_protected", "warn", "文档带有编辑保护",
            "检测到 documentProtection 设置，学员可能无法直接编辑",
            "如学员需要编辑，请去掉保护后另存一份",
        ))

    # 文本讲义编码
    if meta.get("kind") == "text":
        allowed_enc = [e.lower() for e in (spec.get("allowed_text_encodings") or ["utf-8", "utf-8-sig"])]
        enc = (meta.get("encoding") or "").lower()
        if enc and enc not in allowed_enc:
            problems.append(_issue(
                "text_encoding_not_allowed", "fixable", "文本讲义编码不符合要求（部分软件会乱码）",
                "实际：%s；要求：%s" % (enc, "／".join(allowed_enc)),
                "转存为 UTF-8 后交付，内容不变",
                "python -c \"p=r'%s';d=open(p,'rb').read();"
                "open(p+'.utf8.txt','w',encoding='utf-8').write(d.decode('gb18030',errors='replace'))\"" % file_name,
            ))

    status = "pass"
    if any(p["severity"] == "blocker" for p in problems):
        status = "blocked"
    elif any(p["severity"] == "fixable" for p in problems):
        status = "fix_needed"
    return problems, status


def collect_files(folder, spec):
    exts = {e.lower() for e in (spec.get("extensions") or [".docx", ".pdf"])}
    exts |= {".doc", ".dot"}   # 把旧版 Word 二进制一并纳入，用于挑出来报错
    out = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for f in sorted(files):
            if f.startswith("~$"):
                continue
            if os.path.splitext(f)[1].lower() in exts:
                out.append(os.path.join(root, f))
    return sorted(out)


def run(folder, spec):
    files = collect_files(folder, spec)
    items = []
    for path in files:
        meta = probe_doc.probe(path)
        problems, status = evaluate(meta, spec, os.path.basename(path))
        items.append({
            "file": os.path.relpath(path, folder),
            "path": path,
            "meta": meta,
            "problems": problems,
            "status": status,
        })
    if not items:
        verdict = "empty"
    elif any(i["status"] == "blocked" for i in items):
        verdict = "blocked"
    elif any(i["status"] == "fix_needed" for i in items):
        verdict = "fix_needed"
    else:
        verdict = "pass"
    return {
        "folder": os.path.abspath(folder),
        "spec": spec,
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "file_count": len(items),
        "verdict": verdict,
        "summary": {
            "pass": sum(1 for i in items if i["status"] == "pass"),
            "fix_needed": sum(1 for i in items if i["status"] == "fix_needed"),
            "blocked": sum(1 for i in items if i["status"] == "blocked"),
        },
        "items": items,
    }


STATUS_TEXT = {"pass": "可交付", "fix_needed": "修复后可交付", "blocked": "需补源文件"}
VERDICT_TEXT = {
    "pass": "通过 —— 全部可以直接交付",
    "fix_needed": "有条件通过 —— 有文件修复后即可交付",
    "blocked": "不通过 —— 有文件必须补源文件或人工返工",
    "empty": "没有找到符合条件的文件",
}


def _cell(value):
    return str(value if value not in (None, "") else "-").replace("|", "\\|")


def render_report(result):
    lines = []
    lines.append("# 课程讲义 / 文档交付检查报告")
    lines.append("")
    lines.append("- 检查目录：`%s`" % result["folder"])
    lines.append("- 检查时间：%s" % result["generated_at"])
    lines.append("- 文件数量：%d" % result["file_count"])
    lines.append("- 总体结论：**%s**" % VERDICT_TEXT.get(result["verdict"], result["verdict"]))
    lines.append("- 可直接交付 %d / 修复后可交付 %d / 需补源文件 %d" % (
        result["summary"]["pass"], result["summary"]["fix_needed"], result["summary"]["blocked"]))
    lines.append("")

    spec = result["spec"]
    lines.append("## 验收规范")
    lines.append("")
    lines.append("| 项 | 要求 |")
    lines.append("| --- | --- |")
    lines.append("| 命名 | %s |" % _cell(spec.get("name_regex") or "不校验"))
    lines.append("| 允许格式 | %s |" % _cell("、".join(spec.get("extensions") or [])))
    lines.append("| 页数 | %s ~ %s 页 |" % (_cell(spec.get("min_pages")), _cell(spec.get("max_pages"))))
    lines.append("| 字体白名单 | %s |" % _cell("、".join(spec.get("allowed_fonts") or []) or "不校验"))
    lines.append("| 单文件体积上限 | %s MB |" % _cell(spec.get("max_size_mb")))
    lines.append("| PDF 必须嵌入字体 | %s |" % ("是" if spec.get("require_fonts_embedded") else "否"))
    lines.append("| 正文最少字数 | %s |" % _cell(spec.get("min_words")))
    lines.append("| 文本讲义编码 | %s |" % _cell("／".join(spec.get("allowed_text_encodings") or []) or "不校验"))
    lines.append("")

    lines.append("## 逐文件核对表")
    lines.append("")
    lines.append("| # | 文件 | 类型 | 页数 | 字数 | 体积 | 字体 | 状态 |")
    lines.append("| ---: | --- | --- | --- | --- | --- | --- | --- |")
    for idx, item in enumerate(result["items"], start=1):
        meta = item["meta"]
        status = STATUS_TEXT[item["status"]]
        if meta.get("parse_error"):
            lines.append("| %d | %s | %s | - | - | %s | - | %s |" % (
                idx, _cell(item["file"]), _cell(meta.get("format")),
                _cell(_fmt_size(meta.get("size_bytes"))), status))
            continue
        fonts = meta.get("fonts_used") or []
        allowed_norm = {_norm_font(f) for f in (spec.get("allowed_fonts") or [])}
        bad = [f for f in fonts if allowed_norm and _norm_font(f) not in allowed_norm]
        if bad:
            font_cell = "%d 种白名单外：%s" % (len(bad), "、".join(bad[:3]))
        elif fonts:
            font_cell = "共 %d 种，均在白名单内" % len(fonts) if allowed_norm else "共 %d 种" % len(fonts)
        else:
            font_cell = "-"
        words = meta.get("word_count")
        if words is None:
            words = meta.get("char_count")
        lines.append("| %d | %s | %s | %s | %s | %s | %s | %s |" % (
            idx, _cell(item["file"]), _cell(meta.get("format")), _cell(meta.get("page_count")),
            _cell(words), _cell(_fmt_size(meta.get("size_bytes"))), _cell(font_cell), status))
    lines.append("")

    blocked = [i for i in result["items"] if i["status"] == "blocked"]
    fixable = [i for i in result["items"] if i["status"] == "fix_needed"]
    passed = [i for i in result["items"] if i["status"] == "pass"]
    warned = [i for i in result["items"] if i["status"] == "pass"
              and any(p["severity"] == "warn" for p in i["problems"])]

    if blocked:
        lines.append("## 需补源文件（必须先解决）")
        lines.append("")
        for item in blocked:
            lines.append("### %s" % item["file"])
            lines.append("")
            for p in item["problems"]:
                if p["severity"] != "blocker":
                    continue
                lines.append("- **[%s] %s**" % (p["code"], p["title"]))
                lines.append("  - 依据：%s" % p["evidence"])
                lines.append("  - 处理：%s" % p["action"])
                if p.get("command"):
                    lines.append("  - 命令：`%s`" % p["command"])
            lines.append("")

    if fixable:
        lines.append("## 修复后可交付（另存副本，不覆盖原文件）")
        lines.append("")
        for item in fixable:
            lines.append("### %s" % item["file"])
            lines.append("")
            for p in item["problems"]:
                if p["severity"] != "fixable":
                    continue
                lines.append("- **[%s] %s**" % (p["code"], p["title"]))
                lines.append("  - 依据：%s" % p["evidence"])
                lines.append("  - 处理：%s" % p["action"])
                if p.get("command"):
                    lines.append("  - 命令：`%s`" % p["command"])
            lines.append("")

    if warned:
        lines.append("## 提醒（不阻塞交付，建议确认）")
        lines.append("")
        for item in warned:
            lines.append("### %s" % item["file"])
            lines.append("")
            for p in item["problems"]:
                if p["severity"] != "warn":
                    continue
                lines.append("- **[%s] %s**" % (p["code"], p["title"]))
                lines.append("  - 依据：%s" % p["evidence"])
                lines.append("  - 处理：%s" % p["action"])
            lines.append("")

    if passed:
        lines.append("## 可直接交付（复用原文件，不重复处理）")
        lines.append("")
        for item in passed:
            extra = "（含提醒项，请见上文）" if any(p["severity"] == "warn" for p in item["problems"]) else ""
            lines.append("- %s%s" % (item["file"], extra))
        lines.append("")

    lines.append("## 本次检查的局限")
    lines.append("")
    lines.append("- 只做静态核对，不判断讲义内容是否正确、排版是否美观、有无错别字。")
    lines.append("- DOCX 的页数取自文件里记录的页数，可能与本机打开时的实际页数有细微出入；"
                 "从未被 Word/WPS 保存过的文档可能没有页数记录。")
    lines.append("- PDF 页数按页面对象计数，极少数结构特殊的 PDF 可能数不准；PDF 字体嵌入情况"
                 "按是否出现字体文件判断，无法逐一对应到具体字体。")
    lines.append("- DOCX 的字体取自正文与字体表，未展开母版/样式继承的所有字体。")
    lines.append("- 不联网、不修改原文件、不自动执行任何修复。")
    lines.append("")
    return "\n".join(lines)


def write_outputs(result, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    report_path = os.path.join(out_dir, "讲义检查报告.md")
    json_path = os.path.join(out_dir, "讲义检查结果.json")
    with open(report_path, "w", encoding="utf-8") as fh:
        fh.write(render_report(result))
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    return report_path, json_path


def load_spec(folder, spec_path):
    if spec_path:
        with open(spec_path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    default_path = os.path.join(folder, "spec.json")
    if os.path.isfile(default_path):
        with open(default_path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    return dict(DEFAULT_SPEC)


def main(argv=None):
    parser = argparse.ArgumentParser(description="课程讲义/文档批量交付检查")
    parser.add_argument("folder", help="待检查的文件夹")
    parser.add_argument("--spec", help="验收规范 JSON 路径；默认读取 <文件夹>/spec.json")
    parser.add_argument("--out", help="报告输出目录；默认 <文件夹>/_报告")
    args = parser.parse_args(argv)

    folder = args.folder
    if not os.path.isdir(folder):
        print("目录不存在：%s" % folder, file=sys.stderr)
        return 0

    spec = load_spec(folder, args.spec)
    result = run(folder, spec)
    out_dir = args.out or os.path.join(folder, "_报告")
    report_path, json_path = write_outputs(result, out_dir)

    print("检查完成：%s" % VERDICT_TEXT.get(result["verdict"], result["verdict"]))
    print("报告：%s" % os.path.abspath(report_path))
    print("结果：%s" % os.path.abspath(json_path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
