#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""零依赖图片探测：解析 PNG / JPEG / GIF / BMP / WebP 的像素尺寸、宽高比与透明度。

用法：
    python probe_image.py <文件>
输出：stdout 打印一行 JSON。

设计原则与系列内其他 probe 一致：
    * 只读，不改动原文件；
    * 解析失败不抛异常，把原因写进 JSON 的 parse_error 字段；
    * 退出码恒为 0，结论由调用方根据字段判断。

只读文件头与结构块，不做像素解码，因此不依赖 Pillow / OpenCV 等第三方库。
"""

import json
import os
import struct
import sys

PNG_SIG = b"\x89PNG\r\n\x1a\n"
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"}

# PNG 颜色类型：4/6 自带 alpha，3（索引色）靠 tRNS 块实现透明
PNG_ALPHA_TYPES = (4, 6)
PNG_COLOR_TYPES = {0: "灰度", 2: "真彩", 3: "索引色", 4: "灰度+透明", 6: "真彩+透明"}

# JPEG SOF 标记（C4/C8/CC 不是帧头）
JPEG_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
JPEG_PROGRESSIVE = {0xC2, 0xC6, 0xCA, 0xCE}
JPEG_COMPONENTS = {1: "灰度", 3: "真彩", 4: "CMYK"}

COMMON_RATIOS = [(1, 1), (5, 4), (4, 3), (3, 2), (16, 10), (16, 9), (21, 9),
                 (3, 4), (2, 3), (9, 16), (9, 21), (2, 1), (3, 1)]


def _ratio_label(ratio):
    """把宽高比映射成 16:9 这样的常用写法，匹配不上就写成小数比。"""
    for a, b in COMMON_RATIOS:
        target = a / float(b)
        if abs(ratio - target) / target <= 0.01:
            return "%d:%d" % (a, b)
    if ratio >= 1:
        return "%.2f:1" % ratio
    return "1:%.2f" % (1.0 / ratio)


def _finalize(out):
    w, h = out.get("width"), out.get("height")
    if w and h:
        ratio = w / float(h)
        out["aspect_ratio"] = round(ratio, 4)
        out["aspect_label"] = _ratio_label(ratio)
        out["megapixels"] = round(w * h / 1000000.0, 2)
    return out


def _base(path):
    return {
        "file": path,
        "kind": None,
        "format": None,
        "size_bytes": os.path.getsize(path) if os.path.exists(path) else 0,
        "width": None,
        "height": None,
        "aspect_ratio": None,
        "aspect_label": None,
        "megapixels": None,
        "bit_depth": None,
        "color_type": None,
        "has_alpha": False,
        "alpha_source": None,
        "is_animated": False,
        "frame_count": None,
        "is_progressive": False,
        "parse_error": None,
    }


def _probe_png(path, out, data):
    out["kind"] = "png"
    out["format"] = "png"
    if len(data) < 33:
        out["parse_error"] = "PNG 文件不完整（读不到 IHDR 数据块）"
        return out
    if data[12:16] != b"IHDR":
        out["parse_error"] = "PNG 文件损坏：第一个数据块不是 IHDR"
        return out
    width, height = struct.unpack(">II", data[16:24])
    bit_depth, color_type, interlace = data[24], data[25], data[28]
    if not width or not height:
        out["parse_error"] = "PNG 的宽或高为 0，文件可能已损坏"
        return out

    out["width"], out["height"] = width, height
    out["bit_depth"] = bit_depth
    out["color_type"] = PNG_COLOR_TYPES.get(color_type, "未知(%d)" % color_type)
    out["is_progressive"] = interlace == 1

    animated, frames, has_trns = False, 0, False
    pos, total = 8, len(data)
    while pos + 12 <= total:
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        ctype = data[pos + 4:pos + 8]
        if ctype == b"acTL" and pos + 16 <= total:
            animated = True
            frames = int.from_bytes(data[pos + 8:pos + 12], "big")
        elif ctype == b"tRNS":
            has_trns = True
        if ctype in (b"IDAT", b"IEND"):
            break
        if pos + 12 + length > total:
            break
        pos += 12 + length

    if color_type in PNG_ALPHA_TYPES:
        out["has_alpha"] = True
        out["alpha_source"] = "颜色类型为%s" % PNG_COLOR_TYPES.get(color_type, "")
    elif color_type == 3 and has_trns:
        out["has_alpha"] = True
        out["alpha_source"] = "索引色 + tRNS 透明块"
    out["is_animated"] = animated
    out["frame_count"] = frames if frames else 1
    return out


def _probe_jpeg(path, out, data):
    out["kind"] = "jpeg"
    out["format"] = "jpg"
    total, pos, found = len(data), 2, False
    while pos + 4 <= total:
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        if marker == 0xFF:
            pos += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        if marker == 0xD9:
            break
        (seglen,) = struct.unpack(">H", data[pos + 2:pos + 4])
        if marker in JPEG_SOF and pos + 10 <= total:
            height, width = struct.unpack(">HH", data[pos + 5:pos + 9])
            if not width or not height:
                out["parse_error"] = "JPEG 的宽或高为 0，文件可能已损坏"
                return out
            out["width"], out["height"] = width, height
            out["bit_depth"] = data[pos + 4]
            comps = data[pos + 9]
            out["color_type"] = JPEG_COMPONENTS.get(comps, "%d 通道" % comps)
            out["is_progressive"] = marker in JPEG_PROGRESSIVE
            found = True
            break
        pos += 2 + seglen
    if not found:
        out["parse_error"] = "JPEG 里没有找到帧头（SOF），文件可能已损坏"
    return out


def _probe_gif(path, out, data):
    out["kind"] = "gif"
    out["format"] = "gif"
    if len(data) < 13:
        out["parse_error"] = "GIF 文件不完整"
        return out
    width, height = struct.unpack("<HH", data[6:10])
    packed = data[10]
    if not width or not height:
        out["parse_error"] = "GIF 的宽或高为 0，文件可能已损坏"
        return out

    pos = 13
    if packed & 0x80:
        pos += 3 * (2 ** ((packed & 0x07) + 1))
    frames, has_alpha = 0, False
    total = len(data)
    while pos < total:
        block = data[pos]
        if block == 0x3B:                     # 结尾
            break
        if block == 0x21:                     # 扩展块
            if pos + 2 > total:
                break
            if data[pos + 1] == 0xF9 and pos + 4 <= total and data[pos + 2] == 4:
                if data[pos + 3] & 0x01:      # 透明色标志位
                    has_alpha = True
            pos += 2
            while pos < total:
                size = data[pos]
                pos += 1
                if size == 0:
                    break
                pos += size
        elif block == 0x2C:                   # 图像描述符
            if pos + 10 > total:
                break
            local = data[pos + 9]
            pos += 10
            if local & 0x80:
                pos += 3 * (2 ** ((local & 0x07) + 1))
            frames += 1
            pos += 1                          # LZW 最小码长
            while pos < total:
                size = data[pos]
                pos += 1
                if size == 0:
                    break
                pos += size
        else:
            break
        if frames > 20000:
            break

    out["width"], out["height"] = width, height
    out["color_type"] = "索引色"
    out["bit_depth"] = (packed & 0x07) + 1 if packed & 0x80 else None
    out["has_alpha"] = has_alpha
    out["alpha_source"] = "GIF 透明色索引" if has_alpha else None
    out["frame_count"] = max(frames, 1)
    out["is_animated"] = frames > 1
    return out


def _probe_bmp(path, out, data):
    out["kind"] = "bmp"
    out["format"] = "bmp"
    if len(data) < 26:
        out["parse_error"] = "BMP 文件不完整"
        return out
    (dib_size,) = struct.unpack("<I", data[14:18])
    if dib_size == 12:
        width, height = struct.unpack("<HH", data[18:22])
        bpp, compression = struct.unpack("<H", data[24:26])[0], 0
    elif dib_size >= 40:
        if len(data) < 34:
            out["parse_error"] = "BMP 头不完整"
            return out
        width, height = struct.unpack("<ii", data[18:26])
        bpp = struct.unpack("<H", data[28:30])[0]
        compression = struct.unpack("<I", data[30:34])[0]
    else:
        out["parse_error"] = "无法识别的 BMP 头（DIB 大小 %d）" % dib_size
        return out
    if width <= 0 or height == 0:
        out["parse_error"] = "BMP 的宽或高非法，文件可能已损坏"
        return out

    out["width"] = width
    out["height"] = abs(height)
    out["bit_depth"] = bpp
    out["color_type"] = {1: "单色", 4: "16 色", 8: "256 色",
                         24: "真彩", 32: "真彩"}.get(bpp, "%d 位" % bpp)
    if bpp == 32 and compression in (0, 3, 6):
        out["has_alpha"] = True
        out["alpha_source"] = "32 位像素含 alpha 通道"
    return out


def _probe_webp(path, out, data):
    out["kind"] = "webp"
    out["format"] = "webp"
    if len(data) < 16 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        out["parse_error"] = "不是有效的 WebP（缺少 RIFF/WEBP 标记）"
        return out

    width = height = None
    has_alpha = animated = False
    bit_depth = None
    pos, total = 12, len(data)
    while pos + 8 <= total:
        fourcc = data[pos:pos + 4]
        (size,) = struct.unpack("<I", data[pos + 4:pos + 8])
        if size > total:
            break
        payload = data[pos + 8:pos + 8 + size]
        if fourcc == b"VP8X" and len(payload) >= 10:
            flags = payload[0]
            has_alpha = bool(flags & 0x10)
            animated = bool(flags & 0x02)
            width = int.from_bytes(payload[4:7], "little") + 1
            height = int.from_bytes(payload[7:10], "little") + 1
            if has_alpha:
                out["alpha_source"] = "扩展头标记含 alpha 通道"
        elif fourcc == b"VP8L" and len(payload) >= 5:
            if payload[0] != 0x2F:
                out["parse_error"] = "WebP 无损块签名不正确，文件可能已损坏"
                return out
            bits = int.from_bytes(payload[1:5], "little")
            if width is None:
                width = (bits & 0x3FFF) + 1
                height = ((bits >> 14) & 0x3FFF) + 1
            if (bits >> 28) & 1:
                has_alpha = True
                out["alpha_source"] = "无损块标记含 alpha 通道"
            bit_depth = 8
        elif fourcc == b"VP8 " and len(payload) >= 10:
            if payload[3:6] != b"\x9d\x01\x2a":
                out["parse_error"] = "WebP 有损块同步码不正确，文件可能已损坏"
                return out
            if width is None:
                width = int.from_bytes(payload[6:8], "little") & 0x3FFF
                height = int.from_bytes(payload[8:10], "little") & 0x3FFF
            bit_depth = 8
        elif fourcc == b"ANIM":
            animated = True
        pos += 8 + size + (size & 1)

    if not width or not height:
        if not out["parse_error"]:
            out["parse_error"] = "WebP 里没有找到图像数据块（VP8 / VP8L / VP8X）"
        return out

    out["width"], out["height"] = width, height
    out["bit_depth"] = bit_depth
    out["color_type"] = "真彩"
    out["has_alpha"] = has_alpha
    out["is_animated"] = animated
    return out


def probe(path):
    out = _base(path)
    if not os.path.exists(path):
        out["parse_error"] = "文件不存在"
        return out
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        out["parse_error"] = "无法读取文件：%s" % exc
        return out

    if data[:8] == PNG_SIG:
        return _finalize(_probe_png(path, out, data))
    if data[:2] == b"\xff\xd8":
        return _finalize(_probe_jpeg(path, out, data))
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return _finalize(_probe_gif(path, out, data))
    if data[:2] == b"BM":
        return _finalize(_probe_bmp(path, out, data))
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return _finalize(_probe_webp(path, out, data))

    ext = os.path.splitext(path)[1].lower()
    out["format"] = ext.lstrip(".") or None
    if ext in IMAGE_EXTS:
        out["parse_error"] = "文件头不符合 %s 格式，文件可能已损坏" % ext.lstrip(".").upper()
    else:
        out["parse_error"] = ("无法识别的图片格式（本工具支持 PNG / JPEG / GIF / BMP / WebP）；"
                              "矢量图、图层文件等请先导出为 PNG/JPG 再交付")
    return out


def main(argv):
    if len(argv) < 2:
        print("用法：python probe_image.py <文件>", file=sys.stderr)
        return 0
    print(json.dumps(probe(argv[1]), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
