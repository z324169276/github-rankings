#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""环境自检：合成 MP4 夹具，验证解析器与检查器是否可用。

本脚本不依赖 ffmpeg，不联网。它会在临时目录里构造几个结构合法、
参数已知的 MP4 文件，然后断言解析结果与预期一致，并跑一遍完整检查流程。

用法
----
    python self_test.py            # 跑测试，结束后清理临时目录
    python self_test.py --keep DIR # 把夹具保留到指定目录，便于人工查看
"""
from __future__ import annotations

import json
import os
import shutil
import struct
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import check_delivery  # noqa: E402
import probe_video  # noqa: E402

FIXED = 0x10000
IDENTITY = (FIXED, 0, 0, 0, FIXED, 0, 0, 0, 0x40000000)
ROT90 = (0, FIXED, -FIXED, 0, 0, 0, 0, 0, 0x40000000)


def _box(btype, payload):
    return struct.pack(">I", 8 + len(payload)) + btype.encode("latin-1") + payload


def _matrix_bytes(matrix):
    return struct.pack(">9i", *matrix)


def _mvhd(timescale, duration_units, next_track_id=3):
    payload = (
        b"\x00\x00\x00\x00"
        + struct.pack(">IIII", 0, 0, timescale, duration_units)
        + struct.pack(">IHHII", FIXED, 0x0100, 0, 0, 0)
        + _matrix_bytes(IDENTITY)
        + b"\x00" * 24
        + struct.pack(">I", next_track_id)
    )
    return _box("mvhd", payload)


def _tkhd(track_id, duration_units, width=0, height=0, matrix=IDENTITY, volume=0):
    payload = (
        b"\x00\x00\x00\x00"
        + struct.pack(">IIIII", 0, 0, track_id, 0, duration_units)
        + b"\x00" * 8
        + struct.pack(">HHHH", 0, 0, volume, 0)
        + _matrix_bytes(matrix)
        + struct.pack(">II", int(width * FIXED), int(height * FIXED))
    )
    return _box("tkhd", payload)


def _mdhd(timescale, duration_units):
    payload = (
        b"\x00\x00\x00\x00"
        + struct.pack(">IIII", 0, 0, timescale, duration_units)
        + struct.pack(">HH", 0x55C4, 0)
    )
    return _box("mdhd", payload)


def _hdlr(handler_type):
    payload = (
        b"\x00\x00\x00\x00"
        + b"\x00" * 4
        + handler_type.encode("latin-1")
        + b"\x00" * 12
        + b"\x00"
    )
    return _box("hdlr", payload)


def _stsd_video(codec, width, height):
    entry = _box(
        codec,
        b"\x00" * 6
        + struct.pack(">H", 1)
        + b"\x00" * 2
        + b"\x00" * 12
        + struct.pack(">HH", width, height)
        + b"\x00" * 44,
    )
    return _box("stsd", b"\x00\x00\x00\x00" + struct.pack(">I", 1) + entry)


def _stsd_audio(codec, channels, sample_rate):
    entry = _box(
        codec,
        b"\x00" * 6
        + struct.pack(">H", 1)
        + struct.pack(">HHI", 0, 0, 0)
        + struct.pack(">HHHHI", channels, 16, 0, 0, sample_rate << 16),
    )
    return _box("stsd", b"\x00\x00\x00\x00" + struct.pack(">I", 1) + entry)


def _stts(sample_count, delta):
    return _box(
        "stts",
        b"\x00\x00\x00\x00"
        + struct.pack(">I", 1)
        + struct.pack(">II", sample_count, delta),
    )


def _trak(kind, timescale, duration_units, codec, width=0, height=0, matrix=IDENTITY,
          channels=2, sample_rate=48000, fps=25.0):
    if kind == "vide":
        stsd = _stsd_video(codec, width, height)
        tkhd = _tkhd(1, duration_units, width, height, matrix)
    else:
        stsd = _stsd_audio(codec, channels, sample_rate)
        tkhd = _tkhd(2, duration_units, volume=0x0100)
    delta = int(round(timescale / fps)) if fps else 0
    samples = int(round(duration_units / delta)) if delta else 0
    stbl = _box("stbl", stsd + _stts(samples, delta))
    mdia = _box("mdia", _mdhd(timescale, duration_units) + _hdlr(kind) + _box("minf", stbl))
    return _box("trak", tkhd + mdia)


def build_mp4(path, width=1920, height=1080, vcodec="avc1", duration_sec=120,
              timescale=1000, fps=25.0, audio=True, audio_channels=2,
              audio_codec="mp4a", faststart=True, matrix=IDENTITY, pad_bytes=0):
    """生成一个结构合法、参数已知的 MP4，用于验证解析器。"""
    units = int(duration_sec * timescale)
    ftyp = _box("ftyp", b"isom" + struct.pack(">I", 0x200) + b"isomiso2mp41")
    moov = _box(
        "moov",
        _mvhd(timescale, units)
        + _trak("vide", timescale, units, vcodec, width, height, matrix, fps=fps)
        + (_trak("soun", timescale, units, audio_codec, channels=audio_channels,
                 sample_rate=48000, fps=fps) if audio else b""),
    )
    mdat = _box("mdat", b"\x00" * (64 + pad_bytes))
    body = ftyp + (moov + mdat if faststart else mdat + moov)
    with open(path, "wb") as f:
        f.write(body)
    return path


def _make_fixtures(root):
    os.makedirs(root, exist_ok=True)
    build_mp4(os.path.join(root, "第01课_环境搭建.mp4"))
    build_mp4(os.path.join(root, "第02课_变量与类型.mp4"), width=1280, height=720,
              faststart=False)
    build_mp4(os.path.join(root, "第03课_分支结构.mp4"), audio=False)
    build_mp4(os.path.join(root, "第04课_循环结构.mp4"), vcodec="hvc1")
    # 真实竖屏素材：像素按横向存储，靠旋转标记显示为 720×1280
    build_mp4(os.path.join(root, "第05课_竖屏微课.mp4"), width=1280, height=720,
              duration_sec=20, matrix=ROT90, audio_channels=1)
    build_mp4(os.path.join(root, "第07课_超大文件.mp4"), pad_bytes=3 * 1024 * 1024)
    with open(os.path.join(root, "第06课_说明.txt"), "w", encoding="utf-8") as f:
        f.write("这不是视频，用于确认检查器会忽略非视频文件。")
    return root


def main(argv):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    keep = None
    if "--keep" in argv:
        keep = argv[argv.index("--keep") + 1]
        root = os.path.abspath(keep)
        if os.path.isdir(root):
            shutil.rmtree(root)
    else:
        root = tempfile.mkdtemp(prefix="vdc-selftest-")

    print(f"[自检] 夹具目录：{root}")
    _make_fixtures(root)

    # --- 1. 单文件解析断言 ------------------------------------------------
    cases = [
        ("第01课_环境搭建.mp4", {"width": 1920, "height": 1080, "codec": "avc1",
                                "fps": 25.0, "has_audio": True, "channels": 2,
                                "faststart": True, "duration": 120.0}),
        ("第02课_变量与类型.mp4", {"width": 1280, "height": 720, "codec": "avc1",
                                  "faststart": False, "duration": 120.0}),
        ("第03课_分支结构.mp4", {"has_audio": False}),
        ("第04课_循环结构.mp4", {"codec": "hvc1"}),
        ("第05课_竖屏微课.mp4", {"width": 720, "height": 1280, "rotation": 90,
                                "channels": 1, "duration": 20.0}),
    ]
    failures = []
    for name, expect in cases:
        meta = probe_video.probe(os.path.join(root, name), force_builtin=True)
        video = meta.get("video") or {}
        audio = meta.get("audio") or {}
        actual = {
            "width": video.get("width"),
            "height": video.get("height"),
            "codec": video.get("codec"),
            "fps": video.get("fps"),
            "rotation": video.get("rotation"),
            "has_audio": meta.get("has_audio"),
            "channels": audio.get("channels"),
            "faststart": meta.get("faststart"),
            "duration": meta.get("duration_sec"),
        }
        for key, want in expect.items():
            got = actual.get(key)
            if isinstance(want, float):
                ok = got is not None and abs(got - want) < 0.01
            else:
                ok = got == want
            if not ok:
                failures.append(f"{name} 的 {key} 期望 {want!r}，实际 {got!r}")
        if meta.get("parse_error"):
            failures.append(f"{name} 解析报错：{meta['parse_error']}")

    # --- 2. 端到端检查流程 ------------------------------------------------
    spec = {
        "name_regex": r"^第\d{2}课_.+\.mp4$",
        "extensions": [".mp4"],
        "min_width": 1920,
        "min_height": 1080,
        "allowed_video_codecs": ["h264"],
        "require_audio": True,
        "min_audio_channels": 2,
        "max_size_mb": 1,
        "min_duration_sec": 30,
        "require_faststart": True,
    }
    out = os.path.join(root, "_报告")
    result = check_delivery.run(root, spec, out, recursive=False)
    check_delivery.write_outputs(result, out)
    files = {os.path.basename(item["file"]): item for item in result["files"]}

    expected_status = {
        "第01课_环境搭建.mp4": "pass",
        "第02课_变量与类型.mp4": "fix_needed",   # 720p 且未做 faststart
        "第03课_分支结构.mp4": "blocked",        # 缺音轨，必须补源文件
        "第04课_循环结构.mp4": "fix_needed",     # hevc 不在允许编码内
        "第05课_竖屏微课.mp4": "fix_needed",     # 竖屏显示宽 720 低于下限
        "第07课_超大文件.mp4": "fix_needed",     # 3MB 超过 1MB 上限
    }
    for name, want in expected_status.items():
        got = files.get(name, {}).get("status")
        if got != want:
            failures.append(f"{name} 整体状态期望 {want}，实际 {got}")
    if "第06课_说明.txt" in files:
        failures.append("非视频文件被纳入检查：第06课_说明.txt")

    codes = {c for item in result["files"] for c in
             [i["code"] for i in item["issues"]]}
    for required in ("missing_audio", "resolution_too_low", "codec_not_allowed",
                     "no_faststart", "size_over_limit", "duration_too_short",
                     "audio_channels_low"):
        if required not in codes:
            failures.append(f"未触发预期的问题代码：{required}")

    # --- 3. 报告落盘 -------------------------------------------------------
    report = os.path.join(out, "交付检查报告.md")
    data = os.path.join(out, "交付检查结果.json")
    for path in (report, data):
        if not os.path.isfile(path):
            failures.append(f"未生成输出文件：{path}")
        elif os.path.getsize(path) == 0:
            failures.append(f"输出文件为空：{path}")
    with open(data, "r", encoding="utf-8") as f:
        json.load(f)  # 必须能被解析

    print(f"[自检] 结论：{result['verdict']}  统计：{result['summary']}")
    if failures:
        print(f"[自检] 失败 {len(failures)} 项：")
        for item in failures:
            print("  - " + item)
        return 1
    print("[自检] 全部通过。")
    print(f"[自检] 报告样例：{report}")
    if keep is None:
        shutil.rmtree(root, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
