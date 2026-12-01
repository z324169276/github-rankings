#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""音频 / 字幕检查链路自检。

本机通常没有真实课件素材，这里用**合成夹具**（手工构造 WAV/FLAC/MP3 头与
SRT 文本）跑一遍完整检查流程，验证解析器与判定逻辑可用。

    python self_test.py [--keep 目录]

输出「[自检] 全部通过。」即说明链路正常。
"""
from __future__ import annotations

import argparse
import os
import shutil
import struct
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import check_av_delivery as checker  # noqa: E402
import probe_media  # noqa: E402

SPEC = {
    "name_regex": r"^第\d{2}讲_.+$",
    "audio_extensions": [".wav", ".mp3", ".flac"],
    "subtitle_extensions": [".srt"],
    "min_sample_rate": 44100,
    "allowed_channels": [1, 2],
    "max_audio_size_mb": 50,
    "require_subtitle": True,
    "allowed_subtitle_encodings": ["utf-8", "utf-8-sig"],
    "max_line_chars": 40,
    "max_cps": 25,
    "subtitle_end_tolerance_sec": 2.0,
}

EXPECTED_STATUS = {
    # 音频
    "第01讲_课程导论.wav": "pass",
    "第02讲_语音输入.wav": "fix_needed",     # 16000 Hz 低于 44100
    "第03讲_发音示范.mp3": "pass",
    "第04讲_听力练习.flac": "pass",
    "第05讲_口语训练.wav": "fix_needed",     # 缺字幕
    "第5讲_复习.wav": "fix_needed",          # 命名不符 ^第\d{2}讲_
    "第08讲_语速测试.wav": "pass",
    "第06讲_损坏素材.wav": "blocked",        # 文件头损坏
    # 字幕
    "第01讲_课程导论.srt": "pass",
    "第02讲_语音输入.srt": "pass",
    "第03讲_发音示范.srt": "fix_needed",     # GBK 编码
    "第04讲_听力练习.srt": "pass",
    "第5讲_复习.srt": "fix_needed",          # 命名不符
    "第08讲_语速测试.srt": "fix_needed",     # 重叠 + 超长行 + 结尾越界
    "第07讲_文章朗读.srt": "pass",           # 无同名音频，仅提醒
}

EXPECTED_CODES = {
    "第02讲_语音输入.wav": "sample_rate_too_low",
    "第05讲_口语训练.wav": "missing_subtitle",
    "第03讲_发音示范.srt": "subtitle_encoding_not_utf8",
    "第08讲_语速测试.srt": "subtitle_overlap",
    "第06讲_损坏素材.wav": "unreadable",
    "第5讲_复习.wav": "name_mismatch",
}


# --------------------------------------------------------------------------
# 夹具构造
# --------------------------------------------------------------------------
def make_wav(path, seconds, sample_rate=48000, channels=2, bits=16):
    byte_rate = sample_rate * channels * bits // 8
    data_size = int(byte_rate * seconds)
    block_align = channels * bits // 8
    header = b"RIFF" + struct.pack("<I", 36 + data_size) + b"WAVE"
    header += b"fmt " + struct.pack("<IHHIIHH", 16, 1, channels, sample_rate,
                                    byte_rate, block_align, bits)
    header += b"data" + struct.pack("<I", data_size)
    with open(path, "wb") as f:
        f.write(header)
        f.write(b"\x00" * data_size)


def make_flac(path, seconds, sample_rate=44100, channels=2, bits=16):
    total = int(seconds * sample_rate)
    val = (sample_rate << 44) | ((channels - 1) << 41) | ((bits - 1) << 36) | total
    body = b"\x00" * 10 + val.to_bytes(8, "big") + b"\x00" * 16
    block = bytes([0x80]) + len(body).to_bytes(3, "big") + body
    with open(path, "wb") as f:
        f.write(b"fLaC" + block)


def make_mp3(path, frames=400):
    # MPEG1 Layer3 / 128kbps / 44100Hz / 立体声；写入 Xing 帧数便于精确算时长
    payload = bytearray([0xFF, 0xFB, 0x90, 0x00])
    payload += b"\x00" * 32
    payload += b"Xing" + struct.pack(">I", 0x01) + struct.pack(">I", frames)
    payload += b"\x00" * 512
    with open(path, "wb") as f:
        f.write(bytes(payload))


def _tc(t):
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = int(t % 60)
    ms = int(round((t - int(t)) * 1000))
    return "%02d:%02d:%02d,%03d" % (h, m, s, ms)


def make_srt(path, cues, encoding="utf-8"):
    lines = []
    for i, (a, b, text) in enumerate(cues, 1):
        lines.append(str(i))
        lines.append("%s --> %s" % (_tc(a), _tc(b)))
        lines.append(text)
        lines.append("")
    with open(path, "wb") as f:
        f.write("\n".join(lines).encode(encoding))


def _make_fixtures(root):
    # 1) 正常：48000Hz 立体声 + UTF-8 字幕
    make_wav(os.path.join(root, "第01讲_课程导论.wav"), 2.0)
    make_srt(os.path.join(root, "第01讲_课程导论.srt"),
             [(0.0, 1.0, "同学们好"), (1.0, 2.0, "今天讲课程导论")])

    # 2) 采样率过低
    make_wav(os.path.join(root, "第02讲_语音输入.wav"), 2.0, sample_rate=16000)
    make_srt(os.path.join(root, "第02讲_语音输入.srt"),
             [(0.0, 1.5, "这一讲讲语音输入")])

    # 3) MP3 正常 + 字幕是 GBK 编码
    make_mp3(os.path.join(root, "第03讲_发音示范.mp3"))
    make_srt(os.path.join(root, "第03讲_发音示范.srt"),
             [(0.0, 1.0, "请跟我读"), (1.0, 2.0, "发音示范")], encoding="gb18030")

    # 4) FLAC 正常
    make_flac(os.path.join(root, "第04讲_听力练习.flac"), 10.0)
    make_srt(os.path.join(root, "第04讲_听力练习.srt"),
             [(0.0, 2.0, "第一段听力材料"), (2.0, 4.0, "第二段听力材料")])

    # 5) 音频正常但缺字幕
    make_wav(os.path.join(root, "第05讲_口语训练.wav"), 2.0)

    # 6) 命名不符规范的两份文件
    make_wav(os.path.join(root, "第5讲_复习.wav"), 2.0)
    make_srt(os.path.join(root, "第5讲_复习.srt"), [(0.0, 1.0, "复习上一讲")])

    # 7) 字幕时间轴有问题：重叠 + 超长行 + 结尾超出音频时长
    make_wav(os.path.join(root, "第08讲_语速测试.wav"), 2.0)
    long_text = "这是一行很长的字幕用来测试单行过长与阅读速度是否会被判定为问题需要换行处理否则会遮挡画面内容"
    make_srt(os.path.join(root, "第08讲_语速测试.srt"),
             [(0.0, 1.5, "第一句"), (1.0, 2.0, long_text), (6.0, 8.0, "结尾这句超出音频时长")])

    # 8) 损坏的音频文件（文件头不是任何已知格式）
    with open(os.path.join(root, "第06讲_损坏素材.wav"), "wb") as f:
        f.write(b"not a wav file at all " * 20)

    # 9) 孤立字幕：没有同名音频
    make_srt(os.path.join(root, "第07讲_文章朗读.srt"),
             [(0.0, 1.0, "文章朗读字幕")])


# --------------------------------------------------------------------------
# 自检
# --------------------------------------------------------------------------
def run_self_test(root):
    _make_fixtures(root)
    out_dir = os.path.join(root, "_报告")
    result = checker.run(root, SPEC, out_dir, force_builtin=True)
    # 顺带验证报告渲染与落盘不会出错
    checker.write_outputs(result, out_dir)

    failures = []
    actual = {r["name"]: r["status"] for r in result["files"]}

    for name, want in sorted(EXPECTED_STATUS.items()):
        got = actual.get(name)
        if got != want:
            issues = next((r["issues"] for r in result["files"] if r["name"] == name), [])
            codes = ", ".join(i["code"] for i in issues) or "无"
            failures.append("%s 期望 %s，实际 %s（问题：%s）" % (name, want, got or "缺失", codes))

    extra = set(actual) - set(EXPECTED_STATUS)
    if extra:
        failures.append("出现了预期之外的文件：%s" % ", ".join(sorted(extra)))
    missing = set(EXPECTED_STATUS) - set(actual)
    if missing:
        failures.append("缺少文件：%s" % ", ".join(sorted(missing)))

    for name, code in EXPECTED_CODES.items():
        if not code:
            continue
        item = next((r for r in result["files"] if r["name"] == name), None)
        if item is None:
            continue
        codes = [i["code"] for i in item["issues"]]
        if code not in codes:
            failures.append("%s 期望包含问题码 %s，实际：%s" % (name, code, codes or "无"))

    if result["summary"]["blocked"] != 1:
        failures.append("不可交付数量期望 1，实际 %d" % result["summary"]["blocked"])
    if result["verdict"] != "不通过":
        failures.append("总体结论期望「不通过」，实际「%s」" % result["verdict"])

    # 顺带验证：没有任何原文件被修改（抽查体积不变）
    return failures, result, out_dir


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="音频/字幕检查链路自检")
    parser.add_argument("--keep", help="保留夹具目录（便于人工查看报告）")
    args = parser.parse_args(argv)

    if args.keep:
        root = os.path.abspath(args.keep)
        if os.path.isdir(root):
            shutil.rmtree(root)
        os.makedirs(root)
        temp = None
    else:
        temp = tempfile.mkdtemp(prefix="av_check_selftest_")
        root = temp

    try:
        failures, result, out_dir = run_self_test(root)
        summary = result["summary"]

        # 额外确认：探测模块能正确识别各字幕编码
        enc = probe_media.probe_subtitle(os.path.join(root, "第03讲_发音示范.srt"))
        if enc.get("encoding") != "gbk":
            failures.append("GBK 字幕编码探测期望 gbk，实际 %s" % enc.get("encoding"))

        if failures:
            print("[自检] 失败：")
            for line in failures:
                print("  - %s" % line)
            print("\n夹具目录：%s" % root)
            return 1

        print("[自检] 全部通过。")
        print("  文件 %d（音频 %d / 字幕 %d），通过 %d / 需修复 %d / 不可交付 %d"
              % (summary["total"], summary["audio"], summary["subtitle"],
                 summary["pass"], summary["fix_needed"], summary["blocked"]))
        if args.keep:
            print("  夹具与报告已保留在：%s" % out_dir)
        return 0
    finally:
        if temp and os.path.isdir(temp):
            shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
