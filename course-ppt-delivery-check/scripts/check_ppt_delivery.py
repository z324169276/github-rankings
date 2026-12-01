#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""课件（PPTX）批量交付检查：读取探测结果，按验收规范判定，输出报告与结果 JSON。

用法：
    python check_ppt_delivery.py <文件夹> [--spec spec.json] [--out 输出目录] [--ffprobe 无]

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
import probe_pptx  # noqa: E402

DEFAULT_SPEC = {
    "name_regex": None,
    "extensions": [".pptx"],
    "min_slides": 5,
    "max_slides": 300,
    "allowed_aspects": ["16:9"],
    "allowed_fonts": [
        "微软雅黑", "Microsoft YaHei", "等线", "DengXian",
        "宋体", "SimSun", "黑体", "SimHei", "楷体", "KaiTi", "仿宋", "FangSong",
        "思源黑体", "Source Han Sans SC", "Source Han Sans", "Noto Sans CJK SC",
        "苹方", "PingFang SC", "方正兰亭黑",
        "Arial", "Calibri", "Times New Roman", "Tahoma", "Verdana", "Consolas", "Segoe UI",
    ],
    "require_notes": False,
    "min_image_width": 1280,
    "max_size_mb": 200,
    "flag_empty_slides": True,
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
        code = "legacy_ppt" if meta.get("is_legacy_ppt") else "unreadable"
        problems.append(_issue(
            code, "blocker", "文件无法解析",
            meta["parse_error"],
            "确认文件是否为 PowerPoint 另存的 .pptx；损坏文件请重新导出",
        ))
        return problems, "blocked"

    # 扩展名
    ext = os.path.splitext(file_name)[1].lower()
    allowed_exts = [e.lower() for e in (spec.get("extensions") or [".pptx"])]
    if ext not in allowed_exts:
        problems.append(_issue(
            "extension_not_allowed", "blocker", "封装格式不在允许列表",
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
                "name_mismatch", "fixable", "文件命名不符合规范",
                "文件名 %s 不匹配正则 %s" % (file_name, name_regex),
                "按规范重命名文件后重新提交",
                "Rename-Item -LiteralPath '%s' -NewName '<符合规范的新文件名>'" % file_name,
            ))

    # 体积
    max_mb = spec.get("max_size_mb")
    size_bytes = meta.get("size_bytes") or 0
    if max_mb and size_bytes > max_mb * 1024 * 1024:
        problems.append(_issue(
            "size_over_limit", "fixable", "文件体积超过上限",
            "实际 %s，上限 %s MB" % (_fmt_size(size_bytes), max_mb),
            "用 PowerPoint「图片格式 → 压缩图片」降采样，或把内嵌音视频改为外链",
        ))

    if not meta.get("is_ooxml"):
        return problems, "blocked"

    # 页数
    slides = meta.get("slide_count") or 0
    min_slides = spec.get("min_slides")
    max_slides = spec.get("max_slides")
    if min_slides and slides < min_slides:
        problems.append(_issue(
            "slide_count_too_few", "blocker", "页数少于要求",
            "实际 %d 页，要求不少于 %d 页" % (slides, min_slides),
            "确认是否漏交了后半部分内容",
        ))
    if max_slides and slides > max_slides:
        problems.append(_issue(
            "slide_count_too_many", "fixable", "页数超过上限",
            "实际 %d 页，上限 %d 页" % (slides, max_slides),
            "拆分或删减到上限之内",
        ))

    # 版面比例
    allowed_aspects = spec.get("allowed_aspects") or []
    aspect = meta.get("aspect_ratio")
    if allowed_aspects and aspect and aspect not in allowed_aspects:
        problems.append(_issue(
            "aspect_ratio_not_allowed", "blocker", "版面比例不符合要求",
            "实际 %s，要求：%s" % (aspect, "、".join(allowed_aspects)),
            "在「设计 → 幻灯片大小」调整为要求比例，调整后需逐页复核排版",
        ))

    # 字体
    allowed_fonts = spec.get("allowed_fonts") or []
    allowed_norm = {_norm_font(f) for f in allowed_fonts}
    embedded = {f.strip() for f in (meta.get("embedded_fonts") or [])}
    not_allowed = []
    embedded_only = []
    for font in meta.get("fonts_used") or []:
        if not allowed_fonts:
            break
        if _norm_font(font) in allowed_norm:
            continue
        if font.strip() in embedded:
            embedded_only.append(font)
        else:
            not_allowed.append(font)
    if not_allowed:
        problems.append(_issue(
            "font_not_allowed", "blocker", "使用了白名单之外的字体（客户机器上会变形）",
            "共 %d 种：%s" % (len(not_allowed), "、".join(not_allowed[:8])),
            "替换为白名单字体；如必须保留，则需在 PowerPoint 中嵌入字体后重新导出",
        ))
    if embedded_only:
        problems.append(_issue(
            "font_embedded_not_standard", "warn", "使用了非标准字体但已嵌入",
            "共 %d 种：%s" % (len(embedded_only), "、".join(embedded_only[:8])),
            "已嵌入字体，跨机器可用；仍建议替换为白名单字体以避免不同版本渲染差异",
        ))

    # 低分辨率图片
    min_w = spec.get("min_image_width") or 0
    low_res = []
    for img in meta.get("images") or []:
        if img.get("kind") != "image":
            continue
        width = img.get("width")
        if min_w and width and width < min_w:
            slides_used = img.get("used_in_slides") or []
            where = "第 %s 页" % "、".join(str(s) for s in slides_used[:6]) if slides_used else "未在正文引用"
            low_res.append("%s（%d×%d，%s）" % (
                os.path.basename(img["path"]), width, img.get("height") or 0, where))
    if low_res:
        problems.append(_issue(
            "low_res_image", "blocker", "存在低分辨率图片（投屏会发虚）",
            "共 %d 张，宽度低于 %d px：%s" % (len(low_res), min_w, "；".join(low_res[:6])),
            "替换为宽度不低于 %d px 的原图后重新导出" % min_w,
        ))

    # 备注 / 旁白
    if spec.get("require_notes"):
        missing = meta.get("slides_without_notes") or []
        if missing:
            problems.append(_issue(
                "missing_notes", "blocker", "有幻灯片缺少备注/旁白",
                "共 %d 页无备注：第 %s 页" % (len(missing), "、".join(str(s) for s in missing[:20])),
                "补齐备注后重新提交",
            ))

    # 疑似空白页
    if spec.get("flag_empty_slides"):
        empties = meta.get("empty_slides") or []
        if empties:
            problems.append(_issue(
                "empty_slide", "warn", "存在疑似空白页",
                "第 %s 页既没有文字也没有图片" % "、".join(str(s) for s in empties[:20]),
                "确认是否为有意留白；若不是，删除空白页",
            ))

    status = "pass"
    if any(p["severity"] == "blocker" for p in problems):
        status = "blocked"
    elif any(p["severity"] == "fixable" for p in problems):
        status = "fix_needed"
    return problems, status


def collect_files(folder, spec):
    exts = {e.lower() for e in (spec.get("extensions") or [".pptx"])}
    exts |= {".ppt"}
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
        meta = probe_pptx.probe(path)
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


STATUS_TEXT = {"pass": "可交付", "fix_needed": "需修复", "blocked": "不可交付"}
VERDICT_TEXT = {
    "pass": "全部通过，可以交付",
    "fix_needed": "有需要修复的文件，修完即可交付",
    "blocked": "有文件不能交付，需补源文件或人工返工",
    "empty": "没有找到符合条件的文件",
}
SEVERITY_TEXT = {"blocker": "阻塞", "fixable": "可修复", "warn": "提醒"}


def _cell(value):
    return str(value if value not in (None, "") else "-").replace("|", "\\|")


def render_report(result):
    lines = []
    lines.append("# 课件交付检查报告")
    lines.append("")
    lines.append("- 检查目录：`%s`" % result["folder"])
    lines.append("- 检查时间：%s" % result["generated_at"])
    lines.append("- 文件数量：%d" % result["file_count"])
    lines.append("- 总体结论：**%s**" % VERDICT_TEXT.get(result["verdict"], result["verdict"]))
    lines.append("- 通过 %d / 需修复 %d / 不可交付 %d" % (
        result["summary"]["pass"], result["summary"]["fix_needed"], result["summary"]["blocked"]))
    lines.append("")

    lines.append("## 验收规范")
    lines.append("")
    spec = result["spec"]
    lines.append("| 项 | 要求 |")
    lines.append("| --- | --- |")
    lines.append("| 命名 | %s |" % _cell(spec.get("name_regex") or "不校验"))
    lines.append("| 格式 | %s |" % _cell("、".join(spec.get("extensions") or [])))
    lines.append("| 页数 | %s ~ %s 页 |" % (_cell(spec.get("min_slides")), _cell(spec.get("max_slides"))))
    lines.append("| 版面比例 | %s |" % _cell("、".join(spec.get("allowed_aspects") or []) or "不校验"))
    lines.append("| 字体白名单 | %s |" % _cell("、".join(spec.get("allowed_fonts") or []) or "不校验"))
    lines.append("| 图片最小宽度 | %s px |" % _cell(spec.get("min_image_width")))
    lines.append("| 单文件体积上限 | %s MB |" % _cell(spec.get("max_size_mb")))
    lines.append("| 备注要求 | %s |" % ("每页必须有备注" if spec.get("require_notes") else "不要求"))
    lines.append("")

    lines.append("## 逐文件核对表")
    lines.append("")
    lines.append("| 文件 | 页数 | 比例 | 体积 | 非常用字体 | 图片 | 状态 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for item in result["items"]:
        meta = item["meta"]
        if meta.get("parse_error"):
            lines.append("| %s | - | - | %s | - | - | %s |" % (
                _cell(item["file"]), _cell(_fmt_size(meta.get("size_bytes"))), STATUS_TEXT[item["status"]]))
            continue
        fonts = meta.get("fonts_used") or []
        allowed_norm = {_norm_font(f) for f in (spec.get("allowed_fonts") or [])}
        bad_fonts = [f for f in fonts if allowed_norm and _norm_font(f) not in allowed_norm]
        font_cell = "%d 种非常用：%s" % (len(bad_fonts), "、".join(bad_fonts[:3])) if bad_fonts else "均在白名单内"
        min_w = spec.get("min_image_width") or 0
        low = [i for i in (meta.get("images") or [])
               if i.get("kind") == "image" and min_w and (i.get("width") or 0) and i["width"] < min_w]
        img_cell = "%d 张（其中 %d 张低分辨率）" % (meta.get("image_count") or 0, len(low)) if meta.get("image_count") else "无"
        lines.append("| %s | %s | %s | %s | %s | %s | %s |" % (
            _cell(item["file"]), _cell(meta.get("slide_count")), _cell(meta.get("aspect_ratio")),
            _cell(_fmt_size(meta.get("size_bytes"))), _cell(font_cell), _cell(img_cell),
            STATUS_TEXT[item["status"]]))
    lines.append("")

    blocked = [i for i in result["items"] if i["status"] == "blocked"]
    fixable = [i for i in result["items"] if i["status"] == "fix_needed"]
    passed = [i for i in result["items"] if i["status"] == "pass"]

    if blocked:
        lines.append("## 不能交付（需补源文件或人工返工）")
        lines.append("")
        for item in blocked:
            lines.append("### %s" % item["file"])
            lines.append("")
            for p in item["problems"]:
                if p["severity"] != "blocker":
                    continue
                lines.append("- **[%s] %s**：%s" % (p["code"], p["title"], p["evidence"]))
                lines.append("  - 处理：%s" % p["action"])
                if p.get("command"):
                    lines.append("  - 命令：`%s`" % p["command"])
            lines.append("")

    if fixable:
        lines.append("## 需修复后交付")
        lines.append("")
        for item in fixable:
            lines.append("### %s" % item["file"])
            lines.append("")
            for p in item["problems"]:
                if p["severity"] == "blocker":
                    continue
                lines.append("- **[%s] %s**：%s" % (p["code"], p["title"], p["evidence"]))
                lines.append("  - 处理：%s" % p["action"])
                if p.get("command"):
                    lines.append("  - 命令：`%s`" % p["command"])
            lines.append("")

    if passed:
        lines.append("## 可直接交付")
        lines.append("")
        for item in passed:
            lines.append("- %s" % item["file"])
        lines.append("")

    lines.append("## 本次检查的局限")
    lines.append("")
    lines.append("- 只做静态核对，不判断内容是否有错、是否讲得对；不检查字体版权与图片版权。")
    lines.append("- 图片分辨率取自文件本身像素，未还原幻灯片上的实际显示尺寸，"
                 "因此“缩小后使用的大图”不会被判为低分辨率，反之亦然。")
    lines.append("- 空白页检测只看有无文字与图片，母版或版式里带内容的页可能被漏判。")
    lines.append("- 不联网、不修改原文件、不自动执行任何修复。")
    lines.append("")
    return "\n".join(lines)


def write_outputs(result, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    report_path = os.path.join(out_dir, "课件检查报告.md")
    json_path = os.path.join(out_dir, "课件检查结果.json")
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
    parser = argparse.ArgumentParser(description="课件 PPTX 批量交付检查")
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
