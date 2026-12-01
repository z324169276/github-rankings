#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""课程封面 / 图片素材批量交付检查：读取探测结果，按验收规范判定，输出报告与结果 JSON。

用法：
    python check_image_delivery.py <文件夹> [--spec spec.json] [--out 输出目录]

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
import probe_image  # noqa: E402

DEFAULT_SPEC = {
    "name_regex": None,
    "extensions": [".png", ".jpg", ".jpeg"],
    "min_width": None,
    "min_height": None,
    "max_width": None,
    "max_height": None,
    "min_megapixels": None,
    "max_megapixels": None,
    "allowed_aspects": [],
    "aspect_tolerance": 0.02,
    "max_size_mb": 20,
    "require_alpha": False,
    "forbid_alpha": False,
    "flag_animated": True,
}

ASPECT_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*[:：/]\s*(\d+(?:\.\d+)?)\s*$")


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
    if num_bytes < 1024:
        return "%d B" % num_bytes
    mb = num_bytes / (1024.0 * 1024.0)
    if mb >= 1:
        return "%.1f MB" % mb
    return "%.0f KB" % (num_bytes / 1024.0)


def _dim_text(width, height):
    if width is None and height is None:
        return "不限制"
    return "%s × %s" % (width if width is not None else "-",
                        height if height is not None else "-")


def _parse_aspects(items):
    """把 ['16:9', '1:1'] 解析成 [(原写法, 比值)]，无法解析的项跳过。"""
    targets = []
    for item in items or []:
        m = ASPECT_RE.match(str(item))
        if not m:
            continue
        a, b = float(m.group(1)), float(m.group(2))
        if b:
            targets.append((str(item), a / b))
    return targets


def evaluate(meta, spec, file_name):
    """返回 (问题列表, 状态)。状态：pass / fix_needed / blocked。"""
    problems = []

    if meta.get("parse_error"):
        problems.append(_issue(
            "unreadable", "blocker", "图片无法解析",
            meta["parse_error"],
            "确认文件是否损坏；损坏或格式不支持时，请从源文件重新导出为 PNG/JPG",
        ))
        return problems, "blocked"

    width, height = meta.get("width"), meta.get("height")

    # 格式
    ext = os.path.splitext(file_name)[1].lower()
    allowed_exts = [e.lower() for e in (spec.get("extensions") or [".png", ".jpg", ".jpeg"])]
    if ext not in allowed_exts:
        problems.append(_issue(
            "extension_not_allowed", "fixable", "图片格式不在允许列表",
            "实际 %s，允许：%s" % (ext or "(无)", "、".join(allowed_exts)),
            "用同一张图另存为允许的格式后交付（带透明或含文字用 PNG，照片用 JPG）",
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
                "按规范重命名文件（只改文件名，不改图片本身）",
                "Rename-Item -LiteralPath '%s' -NewName '<符合规范的新文件名>'" % file_name,
            ))

    # 体积
    max_mb = spec.get("max_size_mb")
    size_bytes = meta.get("size_bytes") or 0
    if max_mb and size_bytes > max_mb * 1024 * 1024:
        problems.append(_issue(
            "size_over_limit", "fixable", "文件体积超过上限",
            "实际 %s，上限 %g MB" % (_fmt_size(size_bytes), max_mb),
            "导出时降低质量或缩小尺寸，或改用 JPG／压缩工具另存副本",
        ))

    # 像素尺寸
    min_w, min_h = spec.get("min_width"), spec.get("min_height")
    max_w, max_h = spec.get("max_width"), spec.get("max_height")
    if width and height:
        if (min_w and width < min_w) or (min_h and height < min_h):
            problems.append(_issue(
                "resolution_too_low", "blocker", "像素尺寸低于下限（放大会糊）",
                "实际 %d×%d，要求不小于 %s" % (width, height, _dim_text(min_w, min_h)),
                "请用原始大图重新导出，不要把小图放大——放大后仍然是糊的",
            ))
        if (max_w and width > max_w) or (max_h and height > max_h):
            problems.append(_issue(
                "resolution_too_high", "fixable", "像素尺寸超过上限（平台可能压缩或拒绝上传）",
                "实际 %d×%d，上限 %s" % (width, height, _dim_text(max_w, max_h)),
                "在上限内等比缩小后另存副本（不要改宽高比）",
            ))

    # 清晰度（总像素数）
    megapixels = meta.get("megapixels")
    if megapixels is not None:
        if spec.get("min_megapixels") and megapixels < spec["min_megapixels"]:
            problems.append(_issue(
                "megapixels_too_few", "blocker", "总像素数低于下限（清晰度不足）",
                "实际 %.2f MP，要求不少于 %g MP" % (megapixels, spec["min_megapixels"]),
                "请在原尺寸素材上重新导出；确认素材本身不是从低清图放大的",
            ))
        if spec.get("max_megapixels") and megapixels > spec["max_megapixels"]:
            problems.append(_issue(
                "megapixels_too_many", "fixable", "总像素数超过上限",
                "实际 %.2f MP，上限 %g MP" % (megapixels, spec["max_megapixels"]),
                "等比缩小后另存副本，多数场景 8 MP 以内足够",
            ))

    # 宽高比
    targets = _parse_aspects(spec.get("allowed_aspects"))
    if targets and meta.get("aspect_ratio"):
        tol = spec.get("aspect_tolerance") or 0.02
        ratio = meta["aspect_ratio"]
        if not any(abs(ratio - t) / t <= tol for _, t in targets):
            problems.append(_issue(
                "aspect_not_allowed", "blocker", "宽高比不符合要求（会被拉伸或裁切）",
                "实际 %s（%d×%d），要求：%s（容差 ±%g%%）" % (
                    meta.get("aspect_label") or "%.2f:1" % ratio, width, height,
                    "、".join(name for name, _ in targets), tol * 100),
                "按要求的比例重新裁剪或重排后导出，不要直接把图拉伸",
            ))

    # 透明通道
    if spec.get("require_alpha") and not meta.get("has_alpha"):
        problems.append(_issue(
            "alpha_required", "blocker", "缺少透明通道（要求透明底）",
            "该文件没有透明通道",
            "从源文件导出时保留透明通道，并存为 PNG（JPG 不支持透明）",
        ))
    elif spec.get("forbid_alpha") and meta.get("has_alpha"):
        problems.append(_issue(
            "alpha_not_allowed", "fixable", "不该带透明通道（平台可能铺成黑底）",
            "该文件带透明通道（%s）" % (meta.get("alpha_source") or "含 alpha 通道"),
            "垫一层白底后另存为 JPG 或不透明 PNG",
        ))
    elif meta.get("has_alpha"):
        problems.append(_issue(
            "alpha_present", "warn", "带透明通道",
            "该文件带透明通道（%s），部分平台会自动铺白底" % (meta.get("alpha_source") or "含 alpha 通道"),
            "如不需要透明，垫白底后另存可减小体积、避免平台显示不一致",
        ))

    # 动图
    if spec.get("flag_animated", True) and meta.get("is_animated"):
        frames = meta.get("frame_count")
        problems.append(_issue(
            "animated_image", "warn", "这是动图 / 多帧图片",
            "共 %s 帧，静态封面场景一般用不上" % (frames if frames else "多"),
            "确认平台是否支持动图；多数封面位只收静态图，请另存为静态首帧",
        ))

    # 渐进式 JPEG
    if meta.get("kind") == "jpeg" and meta.get("is_progressive"):
        problems.append(_issue(
            "progressive_jpeg", "warn", "渐进式 JPEG",
            "该 JPEG 为渐进式编码，个别老平台 / 老系统可能无法正常显示",
            "如遇到无法显示，导出时把编码改选「基线（标准）」",
        ))

    status = "pass"
    if any(p["severity"] == "blocker" for p in problems):
        status = "blocked"
    elif any(p["severity"] == "fixable" for p in problems):
        status = "fix_needed"
    return problems, status


def collect_files(folder, spec):
    exts = {e.lower() for e in (spec.get("extensions") or [".png", ".jpg", ".jpeg"])}
    exts |= {".tif", ".tiff", ".bmp", ".gif", ".webp", ".ico", ".svg", ".avif", ".heic"}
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
        meta = probe_image.probe(path)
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


STATUS_TEXT = {"pass": "可交付", "fix_needed": "修复后可交付", "blocked": "需重新出图"}
VERDICT_TEXT = {
    "pass": "通过 —— 全部可以直接交付",
    "fix_needed": "有条件通过 —— 有图片另存或改名后即可交付",
    "blocked": "不通过 —— 有图片必须重新出图或补源文件",
    "empty": "没有找到符合条件的图片",
}


def _cell(value):
    return str(value if value not in (None, "") else "-").replace("|", "\\|")


def _dim_cell(meta):
    if meta.get("width") and meta.get("height"):
        return "%d×%d" % (meta["width"], meta["height"])
    return "-"


def _format_cell(meta):
    fmt = meta.get("format") or "-"
    if meta.get("is_animated"):
        frames = meta.get("frame_count")
        return "%s（动图 %s 帧）" % (fmt, frames if frames else "多")
    return fmt


def _render_problems(lines, item, severities):
    """渲染一个文件下指定严重度的问题；提醒级在阻塞/可修复项里也会一并列出，避免漏报。"""
    for p in item["problems"]:
        if p["severity"] not in severities:
            continue
        if p["severity"] == "warn":
            lines.append("- *（提醒）* **[%s] %s**" % (p["code"], p["title"]))
        else:
            lines.append("- **[%s] %s**" % (p["code"], p["title"]))
        lines.append("  - 依据：%s" % p["evidence"])
        lines.append("  - 处理：%s" % p["action"])
        if p.get("command"):
            lines.append("  - 命令：`%s`" % p["command"])


def render_report(result):
    lines = []
    lines.append("# 课程封面 / 图片素材交付检查报告")
    lines.append("")
    lines.append("- 检查目录：`%s`" % result["folder"])
    lines.append("- 检查时间：%s" % result["generated_at"])
    lines.append("- 图片数量：%d" % result["file_count"])
    lines.append("- 总体结论：**%s**" % VERDICT_TEXT.get(result["verdict"], result["verdict"]))
    lines.append("- 可直接交付 %d / 修复后可交付 %d / 需重新出图 %d" % (
        result["summary"]["pass"], result["summary"]["fix_needed"], result["summary"]["blocked"]))
    lines.append("")

    spec = result["spec"]
    targets = _parse_aspects(spec.get("allowed_aspects"))
    if spec.get("require_alpha"):
        alpha_text = "必须带透明通道"
    elif spec.get("forbid_alpha"):
        alpha_text = "必须不带透明通道"
    else:
        alpha_text = "不校验"
    mp_min, mp_max = spec.get("min_megapixels"), spec.get("max_megapixels")
    if mp_min is None and mp_max is None:
        mp_text = "不校验"
    elif mp_max is None:
        mp_text = "不少于 %g MP" % mp_min
    elif mp_min is None:
        mp_text = "不超过 %g MP" % mp_max
    else:
        mp_text = "%g ~ %g MP" % (mp_min, mp_max)

    lines.append("## 验收规范")
    lines.append("")
    lines.append("| 项 | 要求 |")
    lines.append("| --- | --- |")
    lines.append("| 命名 | %s |" % _cell(spec.get("name_regex") or "不校验"))
    lines.append("| 允许格式 | %s |" % _cell("、".join(spec.get("extensions") or [])))
    lines.append("| 像素尺寸下限 | %s |" % _dim_text(spec.get("min_width"), spec.get("min_height")))
    lines.append("| 像素尺寸上限 | %s |" % _dim_text(spec.get("max_width"), spec.get("max_height")))
    lines.append("| 允许宽高比 | %s |" % (
        "%s（容差 ±%g%%）" % ("、".join(n for n, _ in targets), (spec.get("aspect_tolerance") or 0.02) * 100)
        if targets else "不校验"))
    lines.append("| 清晰度（总像素） | %s |" % mp_text)
    lines.append("| 单文件体积上限 | %s MB |" % _cell(spec.get("max_size_mb")))
    lines.append("| 透明通道 | %s |" % alpha_text)
    lines.append("")

    lines.append("## 逐图片核对表")
    lines.append("")
    lines.append("| # | 文件 | 格式 | 像素尺寸 | 宽高比 | 清晰度 | 透明 | 体积 | 状态 |")
    lines.append("| ---: | --- | --- | --- | --- | --- | --- | --- | --- |")
    for idx, item in enumerate(result["items"], start=1):
        meta = item["meta"]
        status = STATUS_TEXT[item["status"]]
        if meta.get("parse_error"):
            lines.append("| %d | %s | %s | - | - | - | - | %s | %s |" % (
                idx, _cell(item["file"]), _cell(meta.get("format")),
                _cell(_fmt_size(meta.get("size_bytes"))), status))
            continue
        mp = meta.get("megapixels")
        lines.append("| %d | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            idx, _cell(item["file"]), _cell(_format_cell(meta)), _dim_cell(meta),
            _cell(meta.get("aspect_label")),
            "%.2f MP" % mp if mp else "-",
            "有" if meta.get("has_alpha") else "无",
            _cell(_fmt_size(meta.get("size_bytes"))), status))
    lines.append("")

    blocked = [i for i in result["items"] if i["status"] == "blocked"]
    fixable = [i for i in result["items"] if i["status"] == "fix_needed"]
    passed = [i for i in result["items"] if i["status"] == "pass"]
    warned = [i for i in result["items"] if i["status"] == "pass"
              and any(p["severity"] == "warn" for p in i["problems"])]

    if blocked:
        lines.append("## 需重新出图（必须先解决）")
        lines.append("")
        for item in blocked:
            lines.append("### %s" % item["file"])
            lines.append("")
            _render_problems(lines, item, ("blocker", "warn"))
            lines.append("")

    if fixable:
        lines.append("## 修复后可交付（另存副本，不覆盖原文件）")
        lines.append("")
        for item in fixable:
            lines.append("### %s" % item["file"])
            lines.append("")
            _render_problems(lines, item, ("fixable", "warn"))
            lines.append("")

    if warned:
        lines.append("## 提醒（不阻塞交付，建议确认）")
        lines.append("")
        for item in warned:
            lines.append("### %s" % item["file"])
            lines.append("")
            _render_problems(lines, item, ("warn",))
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
    lines.append("- 只做静态核对，不判断画面好不好看、构图是否合理、颜色是否偏、有没有水印或用错素材。")
    lines.append("- 尺寸与透明通道取自文件头，适配常见导出（Photoshop / 美图秀秀 / WPS / 浏览器截图 / 相机原图）。")
    lines.append("- 透明通道只判断「有没有」，不判断透明区域是否合理、边缘有没有白边。")
    lines.append("- 清晰度按像素总数估算，不等于画质：糊的大图也会算作清晰。")
    lines.append("- 动图按帧数与扩展块判断，WebP 动图无法给出确切帧数。")
    lines.append("- 不联网、不修改原文件、不自动执行任何修复。")
    lines.append("")
    return "\n".join(lines)


def write_outputs(result, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    report_path = os.path.join(out_dir, "图片检查报告.md")
    json_path = os.path.join(out_dir, "图片检查结果.json")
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
    parser = argparse.ArgumentParser(description="课程封面/图片素材批量交付检查")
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
