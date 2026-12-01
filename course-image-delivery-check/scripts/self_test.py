#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""封面/图片交付检查的自检：合成 PNG/JPEG/GIF/BMP/WebP 夹具，验证“探测 → 判定 → 出报告”整条链路。

用法：
    python self_test.py            # 在临时目录里跑，跑完自动清理
    python self_test.py --keep DIR # 保留夹具到 DIR，便于人工查看

本机没有真实的课程封面素材，也无法依赖 Pillow，所以夹具是按各种格式的文件头与
结构块手工拼出来的最小可用文件，用于验证解析与判定逻辑，不含真实像素数据。
"""

import argparse
import json
import os
import shutil
import struct
import sys
import tempfile
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_image  # noqa: E402
import check_image_delivery  # noqa: E402

FIXTURE_SPEC = {
    "name_regex": r"^第\d{2}讲_.+$",
    "extensions": [".png", ".jpg", ".jpeg"],
    "min_width": 1280,
    "min_height": 720,
    "max_width": 4000,
    "max_height": 4000,
    "min_megapixels": 1.0,
    "max_megapixels": 8.0,
    "allowed_aspects": ["16:9", "1:1"],
    "aspect_tolerance": 0.02,
    "max_size_mb": 1,
    "require_alpha": False,
    "forbid_alpha": False,
    "flag_animated": True,
}


def _png_chunk(ctype, payload):
    return (struct.pack(">I", len(payload)) + ctype + payload
            + struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF))


def make_png(path, width, height, color_type=2, bit_depth=8, trns=False,
             animated=False, frames=1, pad_bytes=0):
    chunks = [_png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                              bit_depth, color_type, 0, 0, 0))]
    if animated:
        chunks.append(_png_chunk(b"acTL", struct.pack(">II", frames, 0)))
    if trns:
        chunks.append(_png_chunk(b"tRNS", b"\x00"))
    chunks.append(_png_chunk(b"IDAT", b"\x00" * 8))
    chunks.append(_png_chunk(b"IEND", b""))
    data = probe_image.PNG_SIG + b"".join(chunks)
    if pad_bytes:
        data += os.urandom(pad_bytes)
    with open(path, "wb") as fh:
        fh.write(data)


def make_jpeg(path, width, height, progressive=False, components=3, pad_bytes=0):
    sof_marker = b"\xc2" if progressive else b"\xc0"
    sof = (b"\xff" + sof_marker
           + struct.pack(">HBHHB", 8 + 3 * components, 8, height, width, components)
           + b"\x01\x11\x00" * components)
    app0 = (b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00" + b"\x01\x01\x00"
            + struct.pack(">HH", 72, 72) + b"\x00\x00")
    data = b"\xff\xd8" + app0 + sof + b"\xff\xd9"
    if pad_bytes:
        data += os.urandom(pad_bytes)
    with open(path, "wb") as fh:
        fh.write(data)


def make_gif(path, width, height, frames=1, transparent=False, pad_bytes=0):
    data = b"GIF89a" + struct.pack("<HH", width, height) + bytes([0x00, 0x00, 0x00])
    for _ in range(frames):
        if transparent:
            data += b"\x21\xf9\x04" + bytes([0x01]) + b"\x00\x00" + bytes([0x00]) + b"\x00"
        data += b"\x2c" + struct.pack("<HHHH", 0, 0, width, height) + bytes([0x00])
        data += bytes([0x02, 0x02, 0x44, 0x01, 0x00])
    data += b"\x3b"
    if pad_bytes:
        data += os.urandom(pad_bytes)
    with open(path, "wb") as fh:
        fh.write(data)


def make_bmp(path, width, height, bpp=24, pad_bytes=0):
    dib = struct.pack("<IiiHHIIiiII", 40, width, height, 1, bpp, 0, 0, 2835, 2835, 0, 0)
    header = b"BM" + struct.pack("<IHHI", 14 + len(dib), 0, 0, 54)
    data = header + dib + b"\x00" * 16
    if pad_bytes:
        data += os.urandom(pad_bytes)
    with open(path, "wb") as fh:
        fh.write(data)


def make_webp_lossless(path, width, height, alpha=True, pad_bytes=0):
    bits = ((width - 1) & 0x3FFF) | (((height - 1) & 0x3FFF) << 14) | ((1 if alpha else 0) << 28)
    payload = b"\x2f" + struct.pack("<I", bits) + b"\x00" * 8
    data = b"RIFF" + b"\x00\x00\x00\x00" + b"WEBP" + b"VP8L" + struct.pack("<I", len(payload)) + payload
    data = data[:4] + struct.pack("<I", len(data) - 8) + data[8:]
    if pad_bytes:
        data += os.urandom(pad_bytes)
    with open(path, "wb") as fh:
        fh.write(data)


def make_webp_extended(path, width, height, alpha=True, animated=False, pad_bytes=0):
    """VP8X 扩展头 + VP8L 图像数据（需要透明通道时的常见容器形态）。"""
    flags = (0x10 if alpha else 0) | (0x02 if animated else 0)
    vp8x = flags.to_bytes(1, "little") + b"\x00\x00\x00" \
        + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
    bits = ((width - 1) & 0x3FFF) | (((height - 1) & 0x3FFF) << 14) | ((1 if alpha else 0) << 28)
    vp8l = b"\x2f" + struct.pack("<I", bits) + b"\x00" * 8
    body = (b"VP8X" + struct.pack("<I", len(vp8x)) + vp8x
            + b"VP8L" + struct.pack("<I", len(vp8l)) + vp8l)
    if pad_bytes:
        body += os.urandom(pad_bytes)
    data = b"RIFF" + struct.pack("<I", len(body) + 4) + b"WEBP" + body
    with open(path, "wb") as fh:
        fh.write(data)


def make_webp_lossy(path, width, height, pad_bytes=0):
    payload = b"\x00\x00\x00" + b"\x9d\x01\x2a" + struct.pack("<HH", width, height) + b"\x00" * 8
    data = b"RIFF" + b"\x00\x00\x00\x00" + b"WEBP" + b"VP8 " + struct.pack("<I", len(payload)) + payload
    data = data[:4] + struct.pack("<I", len(data) - 8) + data[8:]
    if pad_bytes:
        data += os.urandom(pad_bytes)
    with open(path, "wb") as fh:
        fh.write(data)


def _make_fixtures(root):
    os.makedirs(root, exist_ok=True)

    # 1 正常可交付：1920×1080 真彩 PNG，16:9
    make_png(os.path.join(root, "第01讲_封面.png"), 1920, 1080)

    # 2 体积超限（末尾追加大块随机数据），可修复
    make_png(os.path.join(root, "第02讲_配图.png"), 1920, 1080,
             pad_bytes=int(1.5 * 1024 * 1024))

    # 3 分辨率与像素数都偏低，需重新出图
    make_png(os.path.join(root, "第03讲_封面_低清.png"), 640, 360)

    # 4 竖版 9:16，宽高比不在允许列表，需重新出图
    make_png(os.path.join(root, "第04讲_封面_竖版.png"), 1280, 2276)

    # 5 命名不符合规范（讲次没补零），可修复
    make_jpeg(os.path.join(root, "第5讲_封面.jpg"), 1920, 1080)

    # 6 GIF 动图带透明：格式不在允许列表（可修复）+ 动图 / 透明提醒
    make_gif(os.path.join(root, "第06讲_配图.gif"), 1600, 900,
             frames=2, transparent=True)

    # 7 BMP：格式不在允许列表，可修复
    make_bmp(os.path.join(root, "第07讲_配图.bmp"), 1600, 900, bpp=24)

    # 8 WebP（VP8X + VP8L，带透明）：格式不在允许列表 + 透明提醒
    make_webp_extended(os.path.join(root, "第08讲_封面.webp"), 1600, 900, alpha=True)

    # 9 损坏文件：文件头不是 PNG，需重新出图
    with open(os.path.join(root, "第09讲_封面_损坏.png"), "wb") as fh:
        fh.write(b"this is not a png at all" + os.urandom(64))

    # 10 尺寸与总像素都超过上限，可修复
    make_png(os.path.join(root, "第10讲_封面_超大.png"), 5000, 5000)

    # 11 WebP（VP8 有损）：格式不在允许列表，可修复
    make_webp_lossy(os.path.join(root, "第11讲_配图_网页.webp"), 1600, 900)


EXPECTED_STATUS = {
    "第01讲_封面.png": "pass",
    "第02讲_配图.png": "fix_needed",
    "第03讲_封面_低清.png": "blocked",
    "第04讲_封面_竖版.png": "blocked",
    "第5讲_封面.jpg": "fix_needed",
    "第06讲_配图.gif": "fix_needed",
    "第07讲_配图.bmp": "fix_needed",
    "第08讲_封面.webp": "fix_needed",
    "第09讲_封面_损坏.png": "blocked",
    "第10讲_封面_超大.png": "fix_needed",
    "第11讲_配图_网页.webp": "fix_needed",
}

EXPECTED_CODES = {
    "第02讲_配图.png": ["size_over_limit"],
    "第03讲_封面_低清.png": ["megapixels_too_few", "resolution_too_low"],
    "第04讲_封面_竖版.png": ["aspect_not_allowed"],
    "第5讲_封面.jpg": ["name_mismatch"],
    "第06讲_配图.gif": ["animated_image", "alpha_present", "extension_not_allowed"],
    "第07讲_配图.bmp": ["extension_not_allowed"],
    "第08讲_封面.webp": ["alpha_present", "extension_not_allowed"],
    "第09讲_封面_损坏.png": ["unreadable"],
    "第10讲_封面_超大.png": ["megapixels_too_many", "resolution_too_high"],
    "第11讲_配图_网页.webp": ["extension_not_allowed"],
}


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", help="保留夹具到指定目录")
    args = parser.parse_args(argv)

    root = args.keep or tempfile.mkdtemp(prefix="imgcheck_")
    failures = []
    result = None

    try:
        _make_fixtures(root)

        # 单文件解析
        png = probe_image.probe(os.path.join(root, "第01讲_封面.png"))
        if (png.get("width"), png.get("height")) != (1920, 1080):
            failures.append("PNG 尺寸解析错误：期望 1920×1080，实际 %s×%s"
                            % (png.get("width"), png.get("height")))
        if png.get("aspect_label") != "16:9":
            failures.append("PNG 宽高比识别错误：期望 16:9，实际 %s" % png.get("aspect_label"))
        if png.get("has_alpha"):
            failures.append("真彩 PNG 被误判为带透明通道")

        portrait = probe_image.probe(os.path.join(root, "第04讲_封面_竖版.png"))
        if portrait.get("aspect_label") != "9:16":
            failures.append("竖版 PNG 宽高比识别错误：期望 9:16，实际 %s" % portrait.get("aspect_label"))

        jpg = probe_image.probe(os.path.join(root, "第5讲_封面.jpg"))
        if (jpg.get("width"), jpg.get("height")) != (1920, 1080):
            failures.append("JPEG 尺寸解析错误：期望 1920×1080，实际 %s×%s"
                            % (jpg.get("width"), jpg.get("height")))
        if jpg.get("is_progressive"):
            failures.append("基线 JPEG 被误判为渐进式")

        gif = probe_image.probe(os.path.join(root, "第06讲_配图.gif"))
        if gif.get("frame_count") != 2 or not gif.get("is_animated"):
            failures.append("GIF 动图帧数解析错误：期望 2 帧且为动图，实际 %s / %s"
                            % (gif.get("frame_count"), gif.get("is_animated")))
        if not gif.get("has_alpha"):
            failures.append("GIF 透明色未被识别")

        bmp = probe_image.probe(os.path.join(root, "第07讲_配图.bmp"))
        if (bmp.get("width"), bmp.get("height"), bmp.get("bit_depth")) != (1600, 900, 24):
            failures.append("BMP 解析错误：期望 1600×900/24 位，实际 %s×%s/%s"
                            % (bmp.get("width"), bmp.get("height"), bmp.get("bit_depth")))

        webp = probe_image.probe(os.path.join(root, "第08讲_封面.webp"))
        if (webp.get("width"), webp.get("height")) != (1600, 900):
            failures.append("WebP(VP8X) 尺寸解析错误：期望 1600×900，实际 %s×%s"
                            % (webp.get("width"), webp.get("height")))
        if not webp.get("has_alpha"):
            failures.append("WebP(VP8X) 的 alpha 标记未被识别")

        lossy = probe_image.probe(os.path.join(root, "第11讲_配图_网页.webp"))
        if (lossy.get("width"), lossy.get("height")) != (1600, 900):
            failures.append("WebP(VP8) 尺寸解析错误：期望 1600×900，实际 %s×%s"
                            % (lossy.get("width"), lossy.get("height")))
        if lossy.get("has_alpha"):
            failures.append("有损 WebP 被误判为带透明通道")

        broken = probe_image.probe(os.path.join(root, "第09讲_封面_损坏.png"))
        if not broken.get("parse_error"):
            failures.append("损坏图片未被识别为无法解析")

        # 端到端判定
        result = check_image_delivery.run(root, FIXTURE_SPEC)
        if result["file_count"] != len(EXPECTED_STATUS):
            failures.append("图片数不符：期望 %d，实际 %d" % (len(EXPECTED_STATUS), result["file_count"]))
        for item in result["items"]:
            want = EXPECTED_STATUS.get(item["file"])
            if want and item["status"] != want:
                codes = [p["code"] for p in item["problems"]]
                failures.append("状态不符：%s 期望 %s，实际 %s（问题：%s）"
                                % (item["file"], want, item["status"], ",".join(codes) or "无"))
            want_codes = EXPECTED_CODES.get(item["file"])
            if want_codes:
                codes = sorted(p["code"] for p in item["problems"])
                if codes != sorted(want_codes):
                    failures.append("问题码不符：%s 期望 %s，实际 %s"
                                    % (item["file"], sorted(want_codes), codes))

        # 报告落盘
        out_dir = os.path.join(root, "_报告")
        report_path, json_path = check_image_delivery.write_outputs(result, out_dir)
        if not (os.path.isfile(report_path) and os.path.isfile(json_path)):
            failures.append("报告或结果文件未生成")
        else:
            with open(report_path, "r", encoding="utf-8") as fh:
                report = fh.read()
            for key in ("课程封面 / 图片素材交付检查报告", "逐图片核对表",
                        "需重新出图", "本次检查的局限"):
                if key not in report:
                    failures.append("报告缺少章节：%s" % key)
            with open(json_path, "r", encoding="utf-8") as fh:
                if json.load(fh)["verdict"] != "blocked":
                    failures.append("总体结论应为 blocked")
    finally:
        if not args.keep:
            shutil.rmtree(root, ignore_errors=True)

    if failures:
        print("[自检] 失败 %d 项：" % len(failures))
        for f in failures:
            print("  - " + f)
        return 1
    if result is None:
        result = check_image_delivery.run(root, FIXTURE_SPEC)
    print("[自检] 全部通过。")
    print("  图片 %d，可直接交付 %d / 修复后可交付 %d / 需重新出图 %d" % (
        result["file_count"], result["summary"]["pass"],
        result["summary"]["fix_needed"], result["summary"]["blocked"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
