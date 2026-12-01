#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""零依赖 PPTX 探测：直接解析 OOXML 包（zip + XML），不依赖 python-pptx / LibreOffice。

用法：
    python probe_pptx.py <文件.pptx>
输出：stdout 打印一行 JSON。

设计原则与 video-delivery-check 的 probe_video.py 一致：
    * 只读，不改动原文件；
    * 解析失败不抛异常，把原因写进 JSON 的 parse_error 字段；
    * 退出码恒为 0，结论由调用方根据字段判断。
"""

import json
import os
import re
import sys
import zipfile
import xml.etree.ElementTree as ET

A = "http://schemas.openxmlformats.org/drawingml/2006/main"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff"}
VECTOR_EXTS = {".emf", ".wmf", ".svg"}
AV_EXTS = {".mp4", ".m4v", ".m4a", ".mp3", ".wav", ".wmv", ".avi", ".mov", ".webm", ".aac", ".wma"}
FONT_EXTS = {".fntdata", ".ttf", ".otf", ".eot"}

# 常见交付比例，容差 2%
ASPECT_PRESETS = [("16:9", 16.0 / 9.0), ("4:3", 4.0 / 3.0), ("3:2", 3.0 / 2.0), ("16:10", 16.0 / 10.0)]


def _t(ns, tag):
    return "{%s}%s" % (ns, tag)


def _parse(zf, name):
    """读取并解析包内某个 XML 部件，失败返回 None。"""
    try:
        data = zf.read(name)
    except (KeyError, zipfile.BadZipFile, OSError):
        return None
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        return None


def _norm(base, target):
    """把 rels 里的相对 Target（可能含 ../）归一化成包内绝对路径。"""
    target = (target or "").replace("\\", "/")
    if target.startswith("/"):
        return target.lstrip("/")
    parts = base.split("/") + target.split("/")
    out = []
    for p in parts:
        if p == "..":
            if out:
                out.pop()
        elif p in ("", "."):
            continue
        else:
            out.append(p)
    return "/".join(out)


def _png_size(b):
    if len(b) < 24 or b[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return (int.from_bytes(b[16:20], "big"), int.from_bytes(b[20:24], "big"))


def _jpeg_size(b):
    if len(b) < 4 or b[0] != 0xFF or b[1] != 0xD8:
        return None
    sof = set(range(0xC0, 0xC4)) | set(range(0xC5, 0xC8)) | set(range(0xC9, 0xCC)) | set(range(0xCD, 0xD0))
    i, n = 2, len(b)
    while i + 3 < n:
        if b[i] != 0xFF:
            i += 1
            continue
        marker = b[i + 1]
        if marker in (0x01, 0xD8) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        if marker == 0xD9:
            return None
        seg_len = int.from_bytes(b[i + 2:i + 4], "big")
        if seg_len < 2:
            return None
        if marker in sof:
            if i + 9 > n:
                return None
            return (int.from_bytes(b[i + 7:i + 9], "big"), int.from_bytes(b[i + 5:i + 7], "big"))
        i += 2 + seg_len
    return None


def _gif_size(b):
    if len(b) < 10 or b[:6] not in (b"GIF87a", b"GIF89a"):
        return None
    return (int.from_bytes(b[6:8], "little"), int.from_bytes(b[8:10], "little"))


def _bmp_size(b):
    if len(b) < 26 or b[:2] != b"BM":
        return None
    w = int.from_bytes(b[18:22], "little", signed=True)
    h = int.from_bytes(b[22:26], "little", signed=True)
    return (abs(w), abs(h))


def image_size(data, ext):
    ext = (ext or "").lower()
    if ext == ".png":
        return _png_size(data)
    if ext in (".jpg", ".jpeg"):
        return _jpeg_size(data)
    if ext == ".gif":
        return _gif_size(data)
    if ext == ".bmp":
        return _bmp_size(data)
    return None


def _aspect_name(cx, cy):
    if not cx or not cy:
        return None
    ratio = float(cx) / float(cy)
    for name, target in ASPECT_PRESETS:
        if abs(ratio - target) <= 0.02:
            return name
    return "自定义(%.3f:1)" % ratio


def _child_typeface(el, local):
    for c in list(el):
        if c.tag == _t(A, local):
            tf = c.get("typeface")
            if tf:
                return tf
    return None


def _theme_fonts(zf):
    out = {"major_latin": None, "major_ea": None, "minor_latin": None, "minor_ea": None}
    theme = _parse(zf, "ppt/theme/theme1.xml")
    if theme is None:
        return out
    for el in theme.iter():
        if el.tag == _t(A, "majorFont"):
            out["major_latin"] = _child_typeface(el, "latin") or out["major_latin"]
            out["major_ea"] = _child_typeface(el, "ea") or out["major_ea"]
        elif el.tag == _t(A, "minorFont"):
            out["minor_latin"] = _child_typeface(el, "latin") or out["minor_latin"]
            out["minor_ea"] = _child_typeface(el, "ea") or out["minor_ea"]
    return out


def probe(path):
    out = {
        "file": path,
        "probe_source": "builtin-ooxml",
        "size_bytes": os.path.getsize(path) if os.path.exists(path) else 0,
        "is_ooxml": False,
        "is_legacy_ppt": False,
        "slide_count": 0,
        "slide_count_declared": 0,
        "aspect_ratio": None,
        "slide_size_emu": None,
        "theme_fonts": {},
        "fonts_used": [],
        "embedded_fonts": [],
        "image_count": 0,
        "images": [],
        "media_files": [],
        "audio_video_files": [],
        "notes_count": 0,
        "slides_without_notes": [],
        "empty_slides": [],
        "parse_error": None,
    }

    if not os.path.exists(path):
        out["parse_error"] = "文件不存在"
        return out

    try:
        with open(path, "rb") as fh:
            head = fh.read(8)
    except OSError as exc:
        out["parse_error"] = "无法读取文件：%s" % exc
        return out

    if head[:4] == b"\xd0\xcf\x11\xe0":
        out["is_legacy_ppt"] = True
        out["parse_error"] = "这是旧版二进制格式（OLE 复合文档），不是 PPTX；请先在 PowerPoint 中另存为 .pptx"
        return out

    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        out["parse_error"] = "不是有效的 zip 包，文件可能已损坏或根本不是 PPTX"
        return out
    except OSError as exc:
        out["parse_error"] = "无法打开包：%s" % exc
        return out

    with zf:
        names = set(zf.namelist())
        if "ppt/presentation.xml" not in names:
            out["parse_error"] = "包内没有 ppt/presentation.xml，不像是 PPTX 演示文稿"
            return out
        out["is_ooxml"] = True

        pres = _parse(zf, "ppt/presentation.xml")
        if pres is not None:
            sld_sz = pres.find(_t(P, "sldSz"))
            if sld_sz is not None:
                cx = int(sld_sz.get("cx") or 0)
                cy = int(sld_sz.get("cy") or 0)
                out["slide_size_emu"] = {"cx": cx, "cy": cy}
                out["aspect_ratio"] = _aspect_name(cx, cy)
            lst = pres.find(_t(P, "sldIdLst"))
            if lst is not None:
                out["slide_count_declared"] = len(lst.findall(_t(P, "sldId")))
            efl = pres.find(_t(P, "embeddedFontLst"))
            if efl is not None:
                for ef in efl.findall(_t(P, "embeddedFont")):
                    fo = ef.find(_t(P, "font"))
                    if fo is not None and fo.get("typeface"):
                        out["embedded_fonts"].append(fo.get("typeface"))

        theme = _theme_fonts(zf)
        out["theme_fonts"] = theme
        theme_map = {
            "+mj-lt": theme.get("major_latin"),
            "+mj-ea": theme.get("major_ea"),
            "+mn-lt": theme.get("minor_latin"),
            "+mn-ea": theme.get("minor_ea"),
        }

        slide_names = sorted(
            [n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)],
            key=lambda n: int(re.search(r"slide(\d+)\.xml$", n).group(1)),
        )
        out["slide_count"] = out["slide_count_declared"] or len(slide_names)

        media_used = {}
        raw_typefaces = set()
        empty_slides = []
        without_notes = []
        notes_count = 0

        for name in slide_names:
            no = int(re.search(r"slide(\d+)\.xml$", name).group(1))
            root = _parse(zf, name)
            if root is None:
                continue

            has_pic = False
            has_text = False
            for el in root.iter():
                if el.tag in (_t(A, "latin"), _t(A, "ea"), _t(A, "cs")):
                    tf = el.get("typeface")
                    if tf:
                        raw_typefaces.add(tf)
                elif el.tag == _t(A, "t"):
                    if (el.text or "").strip():
                        has_text = True
                elif el.tag in (_t(P, "pic"), _t(A, "blip")):
                    has_pic = True
            if not has_text and not has_pic:
                empty_slides.append(no)

            notes_target = None
            rels = _parse(zf, "ppt/slides/_rels/slide%d.xml.rels" % no)
            if rels is not None:
                for rel in rels:
                    if rel.tag != _t(REL, "Relationship"):
                        continue
                    rtype = rel.get("Type") or ""
                    target = rel.get("Target") or ""
                    if rtype.endswith("/image"):
                        media_used.setdefault(_norm("ppt/slides", target), set()).add(no)
                    elif rtype.endswith("/notesSlide"):
                        notes_target = _norm("ppt/slides", target)
            if notes_target:
                notes_root = _parse(zf, notes_target)
                text = ""
                if notes_root is not None:
                    text = "".join((e.text or "") for e in notes_root.iter(_t(A, "t")))
                if text.strip():
                    notes_count += 1
                else:
                    without_notes.append(no)
            else:
                without_notes.append(no)

        resolved = set()
        for tf in raw_typefaces:
            if tf.startswith("+"):
                val = theme_map.get(tf)
                if val:
                    resolved.add(val)
            elif tf.strip():
                resolved.add(tf)

        out["fonts_used"] = sorted(resolved)
        out["notes_count"] = notes_count
        out["slides_without_notes"] = without_notes
        out["empty_slides"] = empty_slides

        image_bytes = 0
        av_bytes = 0
        for name in sorted(names):
            if not name.startswith("ppt/media/"):
                continue
            ext = os.path.splitext(name)[1].lower()
            info = zf.getinfo(name)
            item = {
                "path": name,
                "ext": ext,
                "size_bytes": info.file_size,
                "used_in_slides": sorted(media_used.get(name, [])),
            }
            if ext in IMAGE_EXTS:
                dim = image_size(zf.read(name), ext)
                if dim:
                    item["width"], item["height"] = dim
                item["kind"] = "image"
                out["images"].append(item)
                image_bytes += info.file_size
            elif ext in VECTOR_EXTS:
                item["kind"] = "vector"
                out["images"].append(item)
                image_bytes += info.file_size
            elif ext in AV_EXTS:
                item["kind"] = "av"
                out["audio_video_files"].append(item)
                av_bytes += info.file_size
            elif ext in FONT_EXTS:
                item["kind"] = "font"
            else:
                item["kind"] = "other"
            out["media_files"].append(item)

        out["image_count"] = len(out["images"])
        out["image_bytes"] = image_bytes
        out["audio_video_bytes"] = av_bytes

    return out


def main(argv):
    if len(argv) < 2:
        print("用法：python probe_pptx.py <文件.pptx>", file=sys.stderr)
        return 0
    result = probe(argv[1])
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
