#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""课程视频交付前检查。

扫描一个文件夹里的视频，按验收规范逐项核对（命名、容器、分辨率、编码、
音轨、声道、体积、时长、MP4 faststart），输出：

    交付检查报告.md    给制作人员 / 客户看的验收表与异常清单
    交付检查结果.json  机器可读结果，便于二次处理

设计约束
--------
* 只读：不修改、不移动、不覆盖任何被检查的文件；输出写到独立目录。
* 零依赖：没有 ffprobe 时用内置解析器检查 MP4/MOV；修复才需要 ffmpeg。
* 不联网：不下载任何东西。

用法
----
    python check_delivery.py <文件夹> [--spec spec.json] [--out 输出目录]
                             [--recursive] [--ffprobe PATH] [--builtin]
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import probe_video  # noqa: E402

VIDEO_EXTS = {
    ".mp4", ".mov", ".mkv", ".avi", ".wmv", ".flv", ".webm", ".m4v", ".mpg", ".mpeg", ".ts",
}

SEVERITY_LABEL = {
    "blocker": "需补源文件",
    "fixable": "可修复",
    "warn": "提醒",
}

STATUS_LABEL = {
    "pass": "可交付",
    "fix_needed": "修复后可交付",
    "blocked": "需补源文件",
    "unknown": "无法判定",
}

DEFAULT_SPEC = {
    "name_regex": None,
    "extensions": [".mp4"],
    "min_width": 1920,
    "min_height": 1080,
    "allowed_video_codecs": ["h264"],
    "require_audio": True,
    "min_audio_channels": 2,
    "max_size_mb": 800,
    "min_duration_sec": 30,
    "max_duration_sec": 5400,
    "require_faststart": True,
}

# 不同探测来源给出的编码名不一致，统一到规范里写的名字
CODEC_ALIASES = {
    "avc1": "h264", "avc3": "h264", "h264": "h264", "x264": "h264",
    "hvc1": "hevc", "hev1": "hevc", "hevc": "hevc", "h265": "hevc",
    "mp4v": "mpeg4", "mpeg4": "mpeg4",
    "mp4a": "aac", "aac": "aac",
    "vp09": "vp9", "vp9": "vp9", "vp08": "vp8", "vp8": "vp8",
    "av01": "av1", "av1": "av1",
    "opus": "opus", "flac": "flac", "alac": "alac", "ac-3": "ac3", "ec-3": "eac3",
}


def normalize_codec(codec):
    if not codec:
        return None
    return CODEC_ALIASES.get(str(codec).strip().lower(), str(codec).strip().lower())


def natural_key(text):
    return [int(part) if part.isdigit() else part.lower()
            for part in re.split(r"(\d+)", text)]


def fmt_duration(seconds):
    if seconds is None:
        return "-"
    total = int(round(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def fmt_size(num_bytes):
    if num_bytes is None:
        return "-"
    if num_bytes >= 1024 ** 3:
        return f"{num_bytes / 1024 ** 3:.2f} GB"
    if num_bytes >= 1024 ** 2:
        return f"{num_bytes / 1024 ** 2:.1f} MB"
    return f"{num_bytes / 1024:.0f} KB"


def _issue(code, severity, title, evidence, action, command=None):
    return {
        "code": code,
        "severity": severity,
        "title": title,
        "evidence": evidence,
        "action": action,
        "command": command,
        "needs_ffmpeg": bool(command),
    }


def evaluate(meta, spec, file_name):
    """按规范核对单个文件，返回 (问题列表, 状态)。"""
    issues = []
    ext = os.path.splitext(file_name)[1].lower()
    src = meta.get("probe_source")
    video = meta.get("video") or {}
    audio = meta.get("audio") or {}

    if meta.get("parse_error"):
        issues.append(_issue(
            "unreadable", "blocker", "无法解析媒体信息",
            meta["parse_error"],
            "确认文件是否能正常播放；若能播放，请让本机装好 ffprobe 后重跑检查。",
        ))
        return issues, "blocked"

    # 命名
    pattern = spec.get("name_regex")
    if pattern:
        try:
            matched = re.match(pattern, file_name) is not None
        except re.error as exc:
            issues.append(_issue("spec_invalid", "warn", "命名规则写错",
                                 f"name_regex 不是合法正则：{exc}",
                                 "修正 spec 里的 name_regex 后重跑。"))
            matched = True
        if not matched:
            issues.append(_issue(
                "name_mismatch", "fixable", "文件名不符合交付命名规范",
                f"实际：{file_name}；规范：{pattern}",
                "按规范重命名文件（只改文件名，不重新编码）。",
            ))

    # 容器
    allowed_exts = [e.lower() for e in (spec.get("extensions") or [])]
    if allowed_exts and ext not in allowed_exts:
        issues.append(_issue(
            "container_not_allowed", "fixable", "封装格式不符合要求",
            f"实际：{ext}；要求：{'/'.join(allowed_exts)}",
            "转封装为要求的容器，不需重新编码。",
            f'ffmpeg -i "{file_name}" -c copy "输出/{os.path.splitext(file_name)[0]}{allowed_exts[0]}"',
        ))

    # 视频流
    if not video:
        issues.append(_issue(
            "missing_video", "blocker", "没有视频流",
            "文件中未探测到视频轨道",
            "确认源文件是否损坏或选错文件。",
        ))
    else:
        width, height = video.get("width"), video.get("height")
        min_w, min_h = spec.get("min_width"), spec.get("min_height")
        if min_w and min_h and width and height and (width < min_w or height < min_h):
            cmd = (f'ffmpeg -i "{file_name}" -vf "scale={min_w}:{min_h}:'
                   f'force_original_aspect_ratio=decrease,pad={min_w}:{min_h}:'
                   f'(ow-iw)/2:(oh-ih)/2" -c:v libx264 -crf 18 -preset medium '
                   f'-c:a copy "输出/{file_name}"')
            issues.append(_issue(
                "resolution_too_low", "fixable", "分辨率低于要求",
                f"实际：{width}×{height}；要求：不低于 {min_w}×{min_h}"
                + (f"（已按旋转 {video.get('rotation')}° 折算为显示尺寸）"
                   if video.get("rotation") else ""),
                "重新编码到要求的清晰度，再复检一次。",
                cmd,
            ))
        allowed = [normalize_codec(c) for c in (spec.get("allowed_video_codecs") or [])]
        codec = normalize_codec(video.get("codec"))
        if allowed and codec and codec not in allowed:
            issues.append(_issue(
                "codec_not_allowed", "fixable", "视频编码不符合要求",
                f"实际：{video.get('codec')}（归一为 {codec}）；要求：{'/'.join(allowed)}",
                "转码为要求的编码格式。",
                f'ffmpeg -i "{file_name}" -c:v libx264 -crf 18 -preset medium '
                f'-c:a copy -movflags +faststart "输出/{file_name}"',
            ))

    # 音轨
    if spec.get("require_audio", True) and not meta.get("has_audio"):
        issues.append(_issue(
            "missing_audio", "blocker", "缺少音轨",
            "文件中未探测到音频轨道，转码无法补出声音",
            "回到录制源文件重新导出带声音的版本，不要用转码补救。",
        ))
    else:
        min_ch = spec.get("min_audio_channels")
        if meta.get("has_audio") and min_ch and audio.get("channels"):
            if audio["channels"] < min_ch:
                issues.append(_issue(
                    "audio_channels_low", "warn", "声道数低于要求",
                    f"实际：{audio['channels']} 声道；要求：至少 {min_ch} 声道",
                    "确认是否为单声道素材；若客户要求立体声，需从源文件重新导出。",
                ))

    # 体积
    max_mb = spec.get("max_size_mb")
    size_bytes = meta.get("size_bytes") or 0
    if max_mb and size_bytes > max_mb * 1024 * 1024:
        issues.append(_issue(
            "size_over_limit", "fixable", "文件体积超过上限",
            f"实际：{fmt_size(size_bytes)}；上限：{max_mb} MB",
            "提高压缩率后重导；若客户同时要求高码率，需与客户确认放宽体积上限。",
            f'ffmpeg -i "{file_name}" -c:v libx264 -crf 24 -preset medium '
            f'-c:a aac -b:a 128k "输出/{file_name}"',
        ))

    # 时长
    duration = meta.get("duration_sec")
    low, high = spec.get("min_duration_sec"), spec.get("max_duration_sec")
    if duration is not None:
        if low and duration < low:
            issues.append(_issue(
                "duration_too_short", "warn", "时长过短",
                f"实际：{fmt_duration(duration)}；下限：{fmt_duration(low)}",
                "确认该文件是否为片段或导出中断，必要时重新导出完整课程。",
            ))
        if high and duration > high:
            issues.append(_issue(
                "duration_too_long", "warn", "时长超过上限",
                f"实际：{fmt_duration(duration)}；上限：{fmt_duration(high)}",
                "确认是否需要按课次拆分后再交付。",
            ))

    # faststart
    if spec.get("require_faststart") and meta.get("faststart") is False:
        issues.append(_issue(
            "no_faststart", "fixable", "MP4 未做 faststart，网页播放体验差",
            "moov 位于 mdat 之后，边下边播需先下载完整文件",
            "无损转封装，把索引移到文件头部。",
            f'ffmpeg -i "{file_name}" -c copy -movflags +faststart "输出/{file_name}"',
        ))

    if any(i["severity"] == "blocker" for i in issues):
        return issues, "blocked"
    if any(i["severity"] == "fixable" for i in issues):
        return issues, "fix_needed"
    return issues, "pass"


def collect_files(folder, recursive, extensions):
    found = []
    if recursive:
        for root, _dirs, names in os.walk(folder):
            for name in names:
                found.append(os.path.join(root, name))
    else:
        for name in os.listdir(folder):
            full = os.path.join(folder, name)
            if os.path.isfile(full):
                found.append(full)
    wanted = {e.lower() for e in extensions} | VIDEO_EXTS
    found = [p for p in found if os.path.splitext(p)[1].lower() in wanted]
    found.sort(key=lambda p: natural_key(os.path.basename(p)))
    return found


def run(folder, spec, out_dir, recursive=False, ffprobe=None, force_builtin=False):
    folder = os.path.abspath(folder)
    if not os.path.isdir(folder):
        raise SystemExit(f"目录不存在：{folder}")
    spec = {**DEFAULT_SPEC, **(spec or {})}
    out_dir = os.path.abspath(out_dir)

    files = collect_files(folder, recursive, spec.get("extensions") or [])
    probe_source = "builtin-mp4"
    results = []
    for path in files:
        meta = probe_video.probe(path, ffprobe=ffprobe, force_builtin=force_builtin)
        if meta.get("probe_source") == "ffprobe":
            probe_source = "ffprobe"
        name = os.path.basename(path)
        issues, status = evaluate(meta, spec, name)
        rel = os.path.relpath(path, folder).replace("\\", "/")
        results.append({
            "file": path,
            "relative_path": rel,
            "name": name,
            "status": status,
            "status_label": STATUS_LABEL[status],
            "meta": meta,
            "issues": issues,
        })

    summary = {
        "total": len(results),
        "pass": sum(1 for r in results if r["status"] == "pass"),
        "fix_needed": sum(1 for r in results if r["status"] == "fix_needed"),
        "blocked": sum(1 for r in results if r["status"] == "blocked"),
        "warn_only": sum(1 for r in results
                         if r["status"] == "pass"
                         and any(i["severity"] == "warn" for i in r["issues"])),
    }
    verdict = "通过" if summary["blocked"] == 0 and summary["fix_needed"] == 0 else "不通过"
    if not results:
        verdict = "未发现视频文件"

    return {
        "checked_dir": folder,
        "checked_at": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "probe_source": probe_source,
        "spec": spec,
        "summary": summary,
        "verdict": verdict,
        "files": results,
        "out_dir": out_dir,
    }


def render_report(result):
    spec = result["spec"]
    summary = result["summary"]
    lines = []
    add = lines.append

    add("# 课程视频交付检查报告")
    add("")
    add(f"- 检查目录：`{result['checked_dir']}`")
    add(f"- 检查时间：{result['checked_at']}")
    add("- 探测方式：" + ("本机 ffprobe" if result["probe_source"] == "ffprobe"
                        else "内置 MP4/MOV 解析（零依赖）"))
    add(f"- 视频文件数：{summary['total']}")
    add("")

    add("## 一、结论")
    add("")
    add(f"**{result['verdict']}** —— 可直接交付 {summary['pass']} 个，"
        f"修复后可交付 {summary['fix_needed']} 个，需补源文件 {summary['blocked']} 个。")
    add("")
    add("> 检查过程只读，未改动任何原文件。可在下方表格逐条核对。")
    add("")

    add("## 二、验收表")
    add("")
    add("| # | 文件名 | 时长 | 体积 | 分辨率 | 视频编码 | 音轨 | faststart | 状态 |")
    add("|---:|---|---:|---:|---|---|---|---|---|")
    for idx, item in enumerate(result["files"], 1):
        meta = item["meta"]
        video = meta.get("video") or {}
        audio = meta.get("audio") or {}
        res = (f"{video.get('width')}×{video.get('height')}"
               if video.get("width") and video.get("height") else "-")
        track = ("无" if not meta.get("has_audio")
                 else f"{normalize_codec(audio.get('codec')) or '有'}"
                      + (f"/{audio['channels']}ch" if audio.get("channels") else ""))
        fast = {True: "是", False: "否", None: "-"}[meta.get("faststart")]
        add(f"| {idx} | {item['name']} | {fmt_duration(meta.get('duration_sec'))} "
            f"| {fmt_size(meta.get('size_bytes'))} | {res} "
            f"| {normalize_codec(video.get('codec')) or '-'} "
            f"| {track} | {fast} | {item['status_label']} |")
    add("")

    groups = [
        ("blocker", "三、需补源文件（必须先解决，转码无法补救）"),
        ("fixable", "四、修复后可交付（另存副本，不覆盖原片）"),
        ("warn", "五、提醒（不阻塞交付，建议确认）"),
    ]
    for severity, title in groups:
        items = [r for r in result["files"]
                 if any(i["severity"] == severity for i in r["issues"])]
        if not items:
            continue
        add(f"## {title}")
        add("")
        for item in items:
            add(f"### {item['name']}")
            add("")
            for issue in item["issues"]:
                if issue["severity"] != severity:
                    continue
                add(f"- **{issue['title']}**")
                add(f"  - 依据：{issue['evidence']}")
                add(f"  - 处理：{issue['action']}")
                if issue["command"]:
                    add(f"  - 参考命令（需本机安装 ffmpeg，输出到 `输出/`，不覆盖原片）：")
                    add("")
                    add("    ```")
                    add("    " + issue["command"])
                    add("    ```")
            add("")

    passed = [r for r in result["files"] if r["status"] == "pass"]
    if passed:
        add("## 六、可直接交付（复用原文件，不重复转码）")
        add("")
        for item in passed:
            note = "（含提醒项，请见上文）" if item["issues"] else ""
            add(f"- {item['name']}{note}")
        add("")

    add("## 七、本次检查范围与局限")
    add("")
    add(f"- 命名规范：{spec.get('name_regex') or '本次未设置'}")
    add(f"- 分辨率下限：{spec.get('min_width')}×{spec.get('min_height')}")
    add(f"- 允许编码：{'/'.join(spec.get('allowed_video_codecs') or []) or '不限'}")
    add(f"- 体积上限：{spec.get('max_size_mb')} MB；时长区间："
        f"{fmt_duration(spec.get('min_duration_sec'))} – {fmt_duration(spec.get('max_duration_sec'))}")
    add(f"- 必须带音轨：{'是' if spec.get('require_audio', True) else '否'}")
    add("")
    if result["probe_source"] != "ffprobe":
        add("- 本机未安装 ffprobe，仅对 MP4/MOV 做了容器级解析；"
            "mkv/avi 等格式需要先装 ffprobe 才能检查。")
    add("- 检查的是**技术规格**，不判断画面内容、字幕准确性、声音清晰度等主观项。")
    add("")
    return "\n".join(lines)


def write_outputs(result, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    report_path = os.path.join(out_dir, "交付检查报告.md")
    json_path = os.path.join(out_dir, "交付检查结果.json")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(render_report(result))
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    return report_path, json_path


def load_spec(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description="课程视频交付前检查（只读，零依赖优先）")
    parser.add_argument("folder", help="待检查的视频文件夹")
    parser.add_argument("--spec", help="验收规范 JSON 文件，不传则用默认规范")
    parser.add_argument("--out", help="输出目录，默认在待检查目录的同级创建")
    parser.add_argument("--recursive", action="store_true", help="递归检查子文件夹")
    parser.add_argument("--ffprobe", help="ffprobe 可执行文件路径")
    parser.add_argument("--builtin", action="store_true", help="强制使用内置解析器")
    args = parser.parse_args(argv)

    spec = load_spec(args.spec) if args.spec else {}
    folder = os.path.abspath(args.folder)
    out_dir = args.out or (folder.rstrip("\\/") + "_交付检查")

    result = run(folder, spec, out_dir, recursive=args.recursive,
                 ffprobe=args.ffprobe, force_builtin=args.builtin)
    report_path, json_path = write_outputs(result, out_dir)

    print(json.dumps({
        "verdict": result["verdict"],
        "summary": result["summary"],
        "probe_source": result["probe_source"],
        "report": report_path,
        "json": json_path,
    }, ensure_ascii=False, indent=2))
    # 检查跑完即视为成功；结论放在 verdict 里，避免非零退出被误判为脚本崩溃
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
