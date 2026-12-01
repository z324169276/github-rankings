#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""课程音频与字幕交付前检查。

扫描一个文件夹里的音频（wav/flac/mp3/m4a…）与字幕（srt/vtt/ass），按验收规范
逐项核对：命名、格式、采样率、声道、编码、体积、时长、字幕编码、字幕时间轴
（重叠/越界/超长行/语速）、音频与字幕是否配对。输出：

    音字幕检查报告.md    给制作人员 / 客户看的验收表与异常清单
    音字幕检查结果.json  机器可读结果，便于二次处理

设计约束
--------
* 只读：不修改、不移动、不覆盖任何被检查的文件；输出写到独立目录。
* 零依赖：没有 ffprobe 时用内置解析器检查 WAV/FLAC/MP3/M4A 与全部字幕格式。
* 不联网：不下载任何东西。

用法
----
    python check_av_delivery.py <文件夹> [--spec spec.json] [--out 输出目录]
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

import probe_media  # noqa: E402

AUDIO_EXTS = {
    ".wav", ".flac", ".mp3", ".m4a", ".mp4", ".mov", ".aac",
    ".ogg", ".oga", ".opus", ".wma", ".aiff", ".aif", ".ape",
}
SUBTITLE_EXTS = {".srt", ".vtt", ".ass", ".ssa"}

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
    "audio_extensions": [".wav", ".mp3", ".m4a"],
    "subtitle_extensions": [".srt", ".vtt"],
    "allowed_audio_codecs": [],
    "min_sample_rate": 44100,
    "allowed_channels": [1, 2],
    "max_audio_size_mb": 500,
    "min_duration_sec": None,
    "max_duration_sec": None,
    "require_subtitle": True,
    "allowed_subtitle_encodings": ["utf-8", "utf-8-sig"],
    "max_line_chars": 40,
    "max_cps": 25,
    "subtitle_end_tolerance_sec": 2.0,
}

CODEC_ALIASES = {
    "pcm_s16le": "pcm", "pcm_s24le": "pcm", "pcm_s32le": "pcm", "pcm_u8": "pcm",
    "pcm_f32le": "pcm", "pcm_alaw": "pcm", "pcm_mulaw": "pcm", "pcm": "pcm",
    "mp3": "mp3", "aac": "aac", "flac": "flac", "alac": "alac",
    "ac3": "ac3", "eac3": "eac3", "opus": "opus", "vorbis": "vorbis",
    "wmav2": "wma", "wmav1": "wma",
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
        return "%d:%02d:%02d" % (hours, minutes, secs)
    return "%d:%02d" % (minutes, secs)


def fmt_size(num_bytes):
    if num_bytes is None:
        return "-"
    if num_bytes >= 1024 ** 3:
        return "%.2f GB" % (num_bytes / 1024 ** 3)
    if num_bytes >= 1024 ** 2:
        return "%.1f MB" % (num_bytes / 1024 ** 2)
    return "%.0f KB" % (num_bytes / 1024)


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


def _status(issues):
    if any(i["severity"] == "blocker" for i in issues):
        return "blocked"
    if any(i["severity"] == "fixable" for i in issues):
        return "fix_needed"
    return "pass"


def _check_name(name, spec, issues):
    pattern = spec.get("name_regex")
    if not pattern:
        return
    try:
        matched = re.match(pattern, name) is not None
    except re.error as exc:
        issues.append(_issue("spec_invalid", "warn", "命名规则写错",
                             "name_regex 不是合法正则：%s" % exc,
                             "修正 spec 里的 name_regex 后重跑。"))
        return
    if not matched:
        issues.append(_issue(
            "name_mismatch", "fixable", "文件名不符合交付命名规范",
            "实际：%s；规范：%s" % (name, pattern),
            "按规范重命名文件（只改文件名，不重新编码）。",
        ))


# ==========================================================================
# 音频核对
# ==========================================================================
def evaluate_audio(meta, spec, name):
    issues = []
    ext = os.path.splitext(name)[1].lower()

    if meta.get("parse_error"):
        issues.append(_issue(
            "unreadable", "blocker", "无法解析音频信息",
            meta["parse_error"],
            "确认文件是否能正常播放；若损坏请回到录制/导出源重新生成。",
        ))
        return issues

    _check_name(name, spec, issues)

    allowed_exts = [e.lower() for e in (spec.get("audio_extensions") or [])]
    if allowed_exts and ext not in allowed_exts:
        issues.append(_issue(
            "audio_ext_not_allowed", "fixable", "音频格式不符合要求",
            "实际：%s；要求：%s" % (ext, "/".join(allowed_exts)),
            "转封装/转码为要求的格式后再交付。",
            'ffmpeg -i "%s" "输出/%s%s"' % (name, os.path.splitext(name)[0], allowed_exts[0]),
        ))

    allowed_codecs = [normalize_codec(c) for c in (spec.get("allowed_audio_codecs") or [])]
    codec = normalize_codec(meta.get("codec"))
    if allowed_codecs and codec and codec not in allowed_codecs:
        issues.append(_issue(
            "codec_not_allowed", "fixable", "音频编码不符合要求",
            "实际：%s（归一为 %s）；要求：%s" % (meta.get("codec"), codec, "/".join(allowed_codecs)),
            "转码为要求的编码格式。",
            'ffmpeg -i "%s" -c:a aac -b:a 192k "输出/%s"' % (name, name),
        ))

    min_rate = spec.get("min_sample_rate")
    rate = meta.get("sample_rate")
    if min_rate and rate and rate < min_rate:
        issues.append(_issue(
            "sample_rate_too_low", "fixable", "采样率低于要求（听感会有细节损失）",
            "实际：%d Hz；要求：不低于 %d Hz" % (rate, min_rate),
            "重采样到要求的采样率再交付。",
            'ffmpeg -i "%s" -ar %d "输出/%s"' % (name, min_rate, name),
        ))

    allowed_ch = spec.get("allowed_channels")
    ch = meta.get("channels")
    if allowed_ch and ch and ch not in allowed_ch:
        issues.append(_issue(
            "channels_not_allowed", "fixable", "声道数不符合要求",
            "实际：%d 声道；要求：%s 声道" % (ch, "/".join(str(c) for c in allowed_ch)),
            "按客户要求调整声道数（如单声道转立体声，或反之）。",
            'ffmpeg -i "%s" -ac %d "输出/%s"' % (name, allowed_ch[0], name),
        ))

    max_mb = spec.get("max_audio_size_mb")
    size_bytes = meta.get("size_bytes") or 0
    if max_mb and size_bytes > max_mb * 1024 * 1024:
        issues.append(_issue(
            "size_over_limit", "fixable", "文件体积超过上限",
            "实际：%s；上限：%s MB" % (fmt_size(size_bytes), max_mb),
            "降低码率或改为有损格式重新导出。",
            'ffmpeg -i "%s" -c:a aac -b:a 128k "输出/%s"' % (name, name),
        ))

    duration = meta.get("duration_sec")
    low, high = spec.get("min_duration_sec"), spec.get("max_duration_sec")
    if duration is not None and not meta.get("duration_estimated"):
        if low and duration < low:
            issues.append(_issue(
                "duration_too_short", "warn", "时长过短",
                "实际：%s；下限：%s" % (fmt_duration(duration), fmt_duration(low)),
                "确认该文件是否为片段或导出中断，必要时重新导出完整课程。",
            ))
        if high and duration > high:
            issues.append(_issue(
                "duration_too_long", "warn", "时长超过上限",
                "实际：%s；上限：%s" % (fmt_duration(duration), fmt_duration(high)),
                "确认是否需要按课次拆分后再交付。",
            ))
    return issues


# ==========================================================================
# 字幕核对
# ==========================================================================
def evaluate_subtitle(meta, spec, name, audio_meta, has_audio):
    issues = []
    ext = os.path.splitext(name)[1].lower()

    _check_name(name, spec, issues)

    allowed_exts = [e.lower() for e in (spec.get("subtitle_extensions") or [])]
    if allowed_exts and ext not in allowed_exts:
        issues.append(_issue(
            "subtitle_ext_not_allowed", "fixable", "字幕格式不符合要求",
            "实际：%s；要求：%s" % (ext, "/".join(allowed_exts)),
            "转换为要求的字幕格式后交付（内容不变）。",
        ))

    if not has_audio:
        issues.append(_issue(
            "orphan_subtitle", "warn", "字幕没有找到同名的音频",
            "同目录下没有与 %s 同名的音频文件" % os.path.splitext(name)[0],
            "确认字幕对应的是哪一讲；若课程本身就是视频课，可忽略此项。",
        ))

    if meta.get("parse_error"):
        issues.append(_issue(
            "subtitle_unreadable", "blocker", "字幕文件无法解析",
            meta["parse_error"],
            "确认字幕是否为空文件或格式损坏，请重新导出。",
        ))
        return issues

    allowed_enc = [e.lower() for e in (spec.get("allowed_subtitle_encodings") or [])]
    encoding = (meta.get("encoding") or "").lower()
    if allowed_enc and encoding and encoding not in allowed_enc:
        sev = "warn" if encoding == "unknown" else "fixable"
        issues.append(_issue(
            "subtitle_encoding_not_utf8", sev, "字幕不是 UTF-8 编码（部分播放器会乱码）",
            "实际：%s；要求：%s" % (meta.get("encoding"), "/".join(allowed_enc)),
            "转存为 UTF-8（带 BOM 或不带均可）后交付，内容不变。",
            "python -c \"import io;p=r'%s';d=open(p,'rb').read();t=d.decode('gb18030',errors='replace');open(p+r'.utf8.srt','w',encoding='utf-8').write(t)\"" % name,
        ))

    if meta.get("bad_timecodes"):
        issues.append(_issue(
            "subtitle_bad_timecode", "fixable", "存在无法识别的时间码行",
            "共 %d 行格式异常（应为 00:00:01,000 --> 00:00:04,000）" % meta["bad_timecodes"],
            "核对异常行的时间码格式后修正，或重新导出字幕。",
        ))

    if meta.get("out_of_order"):
        issues.append(_issue(
            "subtitle_out_of_order", "fixable", "存在结束时间早于开始时间的条目",
            "共 %d 条" % meta["out_of_order"],
            "修正这些条目的时间点后重新导出。",
        ))

    if meta.get("overlaps"):
        issues.append(_issue(
            "subtitle_overlap", "fixable", "字幕条目时间重叠",
            "共 %d 处重叠（前一条还没结束，后一条已经开始）" % meta["overlaps"],
            "把重叠的时间点顺序调整开，避免同屏出现两句。",
        ))

    if meta.get("unordered"):
        issues.append(_issue(
            "subtitle_unordered", "warn", "字幕条目未按时间排序",
            "共 %d 处时间倒序" % meta["unordered"],
            "按开始时间重新排序后导出，部分播放器对乱序字幕表现异常。",
        ))

    max_line = spec.get("max_line_chars")
    if max_line and meta.get("max_line_chars", 0) > max_line:
        issues.append(_issue(
            "subtitle_line_too_long", "fixable", "单行字幕过长",
            "最长一行 %d 字；上限 %d 字" % (meta["max_line_chars"], max_line),
            "断成两行或缩短文案，避免遮挡画面。",
        ))

    max_cps = spec.get("max_cps")
    if max_cps and meta.get("max_cps", 0) > max_cps:
        issues.append(_issue(
            "subtitle_reading_speed", "warn", "字幕阅读速度偏快",
            "最快 %.1f 字/秒；上限 %s 字/秒" % (meta["max_cps"], max_cps),
            "延长停留时间或精简文案，观众才看得清。",
        ))

    if meta.get("empty_cues"):
        issues.append(_issue(
            "subtitle_empty_cue", "warn", "存在空白字幕条目",
            "共 %d 条没有文字" % meta["empty_cues"],
            "删除空白条目后导出。",
        ))

    tolerance = spec.get("subtitle_end_tolerance_sec")
    last = meta.get("last_cue_sec")
    if has_audio and audio_meta and tolerance is not None:
        duration = audio_meta.get("duration_sec")
        if duration and last and last > duration + tolerance:
            issues.append(_issue(
                "subtitle_out_of_range", "fixable", "字幕结尾超出音频时长",
                "字幕最晚到 %s，音频只有 %s（容差 %ss）"
                % (fmt_duration(last), fmt_duration(duration), tolerance),
                "核对是否音频被截断或字幕时间轴整体偏后，修正后重新导出。",
            ))
    return issues


# ==========================================================================
# 扫描与执行
# ==========================================================================
def collect_files(folder, recursive, spec):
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
    wanted = {e.lower() for e in (spec.get("audio_extensions") or [])} | AUDIO_EXTS | SUBTITLE_EXTS
    wanted |= {e.lower() for e in (spec.get("subtitle_extensions") or [])}
    found = [
        p for p in found
        if os.path.splitext(p)[1].lower() in wanted
        and not os.path.basename(p).startswith("~$")
    ]
    found.sort(key=lambda p: (natural_key(os.path.basename(p)), p))
    return found


def run(folder, spec, out_dir, recursive=False, ffprobe=None, force_builtin=False):
    folder = os.path.abspath(folder)
    if not os.path.isdir(folder):
        raise SystemExit("目录不存在：%s" % folder)
    spec = {**DEFAULT_SPEC, **(spec or {})}
    out_dir = os.path.abspath(out_dir)

    files = collect_files(folder, recursive, spec)
    audio_files = [p for p in files if os.path.splitext(p)[1].lower() in AUDIO_EXTS]
    sub_files = [p for p in files if os.path.splitext(p)[1].lower() in SUBTITLE_EXTS]

    audio_by_stem = {}
    for p in audio_files:
        stem = os.path.splitext(os.path.basename(p))[0].lower()
        audio_by_stem.setdefault(stem, p)
    sub_by_stem = {}
    for p in sub_files:
        stem = os.path.splitext(os.path.basename(p))[0].lower()
        sub_by_stem.setdefault(stem, p)

    probe_source = "builtin"
    results = []
    for path in files:
        name = os.path.basename(path)
        kind = probe_media.kind_of(path)
        stem = os.path.splitext(name)[0].lower()
        if kind == "audio":
            meta = probe_media.probe_audio(path, ffprobe=ffprobe, force_builtin=force_builtin)
            if meta.get("probe_source") == "ffprobe":
                probe_source = "ffprobe"
            issues = evaluate_audio(meta, spec, name)
            if spec.get("require_subtitle") and stem not in sub_by_stem and not meta.get("parse_error"):
                issues.append(_issue(
                    "missing_subtitle", "fixable", "这一讲没有对应的字幕文件",
                    "同目录下没有 %s.srt 之类的字幕" % os.path.splitext(name)[0],
                    "补上这一讲的字幕；若本讲确实不需要字幕，请在验收要求里关掉字幕检查。",
                ))
        else:
            meta = probe_media.probe_subtitle(path)
            audio_path = audio_by_stem.get(stem)
            audio_meta = None
            if audio_path:
                audio_meta = probe_media.probe_audio(audio_path, ffprobe=ffprobe, force_builtin=force_builtin)
            issues = evaluate_subtitle(meta, spec, name, audio_meta, bool(audio_path))
        status = _status(issues)
        rel = os.path.relpath(path, folder).replace("\\", "/")
        results.append({
            "file": path,
            "relative_path": rel,
            "name": name,
            "kind": kind,
            "status": status,
            "status_label": STATUS_LABEL[status],
            "meta": meta,
            "issues": issues,
        })

    # 配对情况：有音频没字幕 / 有字幕没音频
    missing_subs = sorted(
        [os.path.basename(p) for p in audio_files
         if os.path.splitext(os.path.basename(p))[0].lower() not in sub_by_stem],
        key=natural_key,
    )
    orphan_subs = sorted(
        [os.path.basename(p) for p in sub_files
         if os.path.splitext(os.path.basename(p))[0].lower() not in audio_by_stem],
        key=natural_key,
    )

    summary = {
        "total": len(results),
        "audio": sum(1 for r in results if r["kind"] == "audio"),
        "subtitle": sum(1 for r in results if r["kind"] == "subtitle"),
        "pass": sum(1 for r in results if r["status"] == "pass"),
        "fix_needed": sum(1 for r in results if r["status"] == "fix_needed"),
        "blocked": sum(1 for r in results if r["status"] == "blocked"),
        "missing_subtitle": len(missing_subs),
        "orphan_subtitle": len(orphan_subs),
    }
    verdict = "通过" if summary["blocked"] == 0 and summary["fix_needed"] == 0 else "不通过"
    if not results:
        verdict = "未发现音频或字幕文件"

    return {
        "checked_dir": folder,
        "checked_at": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "probe_source": probe_source,
        "spec": spec,
        "summary": summary,
        "verdict": verdict,
        "pairing": {"missing_subtitle": missing_subs, "orphan_subtitle": orphan_subs},
        "files": results,
        "out_dir": out_dir,
    }


# ==========================================================================
# 报告
# ==========================================================================
def render_report(result):
    spec = result["spec"]
    summary = result["summary"]
    lines = []
    add = lines.append

    add("# 课程音频 / 字幕交付检查报告")
    add("")
    add("- 检查目录：`%s`" % result["checked_dir"])
    add("- 检查时间：%s" % result["checked_at"])
    add("- 探测方式：" + ("本机 ffprobe" if result["probe_source"] == "ffprobe"
                       else "内置解析（零依赖）"))
    add("- 文件数量：%d（音频 %d，字幕 %d）" % (summary["total"], summary["audio"], summary["subtitle"]))
    add("")

    add("## 一、结论")
    add("")
    add("**%s** —— 可直接交付 %d 个，修复后可交付 %d 个，需补源文件 %d 个。"
        % (result["verdict"], summary["pass"], summary["fix_needed"], summary["blocked"]))
    add("")
    add("> 检查过程只读，未改动任何原文件。可在下方表格逐条核对。")
    add("")

    add("## 二、验收表")
    add("")
    add("| # | 文件 | 类型 | 时长 | 编码 / 格式 | 采样率 / 声道 | 体积 | 状态 |")
    add("|---:|---|---|---:|---|---|---:|---|")
    for idx, item in enumerate(result["files"], 1):
        meta = item["meta"]
        if item["kind"] == "audio":
            res = "-"
            if meta.get("sample_rate"):
                res = "%d Hz" % meta["sample_rate"]
            if meta.get("channels"):
                res += " / %dch" % meta["channels"]
            add("| %d | %s | 音频 | %s | %s | %s | %s | %s |"
                % (idx, item["name"], fmt_duration(meta.get("duration_sec")),
                   meta.get("codec") or "-", res, fmt_size(meta.get("size_bytes")),
                   item["status_label"]))
        else:
            span = "-"
            if meta.get("first_cue_sec") is not None:
                span = "%s–%s" % (fmt_duration(meta["first_cue_sec"]), fmt_duration(meta["last_cue_sec"]))
            add("| %d | %s | 字幕 | %s | %s | %d 条 | %s | %s |"
                % (idx, item["name"], span, meta.get("encoding") or meta.get("format") or "-",
                   meta.get("cue_count", 0), fmt_size(meta.get("size_bytes")),
                   item["status_label"]))
    add("")

    pairing = result["pairing"]
    if pairing["missing_subtitle"] or pairing["orphan_subtitle"]:
        add("## 三、配对情况")
        add("")
        if pairing["missing_subtitle"]:
            add("**没有字幕的音频**：")
            add("")
            for n in pairing["missing_subtitle"]:
                add("- %s" % n)
            add("")
        if pairing["orphan_subtitle"]:
            add("**没有对应音频的字幕**：")
            add("")
            for n in pairing["orphan_subtitle"]:
                add("- %s" % n)
            add("")

    groups = [
        ("blocker", "四、需补源文件（必须先解决，转码无法补救）"),
        ("fixable", "五、修复后可交付（另存副本，不覆盖原文件）"),
        ("warn", "六、提醒（不阻塞交付，建议确认）"),
    ]
    for severity, title in groups:
        items = [r for r in result["files"] if any(i["severity"] == severity for i in r["issues"])]
        if not items:
            continue
        add("## %s" % title)
        add("")
        for item in items:
            add("### %s" % item["name"])
            add("")
            for issue in item["issues"]:
                if issue["severity"] != severity:
                    continue
                add("- **%s**" % issue["title"])
                add("  - 依据：%s" % issue["evidence"])
                add("  - 处理：%s" % issue["action"])
                if issue["command"]:
                    add("  - 参考命令（输出到 `输出/`，不覆盖原文件）：")
                    add("")
                    add("    ```")
                    add("    %s" % issue["command"])
                    add("    ```")
            add("")

    passed = [r for r in result["files"] if r["status"] == "pass"]
    if passed:
        add("## 七、可直接交付（复用原文件，不重复转码）")
        add("")
        for item in passed:
            note = "（含提醒项，请见上文）" if item["issues"] else ""
            add("- %s%s" % (item["name"], note))
        add("")

    add("## 八、本次检查的局限")
    add("")
    add("- 只做静态核对，不判断音频是否有杂音/口误、字幕是否有错别字或翻译错误。")
    add("- 采样率、声道取自文件本身参数，不判断听感好坏。")
    add("- 字幕时间轴只核对重叠、越界、超长行与语速，不判断断句是否合理。")
    add("- 音频与字幕按“文件名去掉扩展名”配对；文件名不一致时会被判为未配对。")
    if result["probe_source"] != "ffprobe":
        add("- 本机未安装 ffprobe，内置解析覆盖 WAV/FLAC/MP3/M4A 与全部字幕格式；"
            "wma/ogg/aac 等格式需先装 ffprobe 才能检查。")
    add("- 不联网、不修改原文件、不自动执行任何修复。")
    add("")
    return "\n".join(lines)


def write_outputs(result, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    report_path = os.path.join(out_dir, "音字幕检查报告.md")
    json_path = os.path.join(out_dir, "音字幕检查结果.json")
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
    parser = argparse.ArgumentParser(description="课程音频与字幕交付前检查（只读，零依赖优先）")
    parser.add_argument("folder", help="待检查的文件夹")
    parser.add_argument("--spec", help="验收规范 JSON 文件，不传则用默认规范")
    parser.add_argument("--out", help="输出目录，默认为 <文件夹>/_报告")
    parser.add_argument("--recursive", action="store_true", help="递归检查子文件夹")
    parser.add_argument("--ffprobe", help="ffprobe 可执行文件路径")
    parser.add_argument("--builtin", action="store_true", help="强制使用内置解析器")
    args = parser.parse_args(argv)

    folder = os.path.abspath(args.folder)
    if args.spec:
        spec = load_spec(args.spec)
    else:
        local = os.path.join(folder, "spec.json")
        spec = load_spec(local) if os.path.isfile(local) else {}
    out_dir = args.out or os.path.join(folder, "_报告")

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
