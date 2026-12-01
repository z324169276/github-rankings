#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""课件交付检查的自检：合成 PPTX 夹具，验证“探测 → 判定 → 出报告”整条链路。

用法：
    python self_test.py            # 在临时目录里跑，跑完自动清理
    python self_test.py --keep DIR # 保留夹具到 DIR，便于人工查看

本机没有真实的课程课件，也无法依赖 PowerPoint，所以夹具是按 OOXML 结构
手工拼出来的最小可用包，用于验证解析与判定逻辑，不代表真实课件的全部形态。
"""

import argparse
import json
import os
import shutil
import struct
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_pptx  # noqa: E402
import check_ppt_delivery  # noqa: E402

NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_REL = "http://schemas.openxmlformats.org/package/2006/relationships"

EMU_16_9 = (12192000, 6858000)
EMU_4_3 = (9144000, 6858000)

FIXTURE_SPEC = {
    "name_regex": r"^第\d{2}讲_.+\.pptx$",
    "extensions": [".pptx"],
    "min_slides": 5,
    "max_slides": 30,
    "allowed_aspects": ["16:9"],
    "allowed_fonts": ["微软雅黑", "等线", "Arial"],
    "require_notes": False,
    "min_image_width": 1280,
    "max_size_mb": 1,
    "flag_empty_slides": True,
}

XML_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


def make_png(width, height):
    """拼一个只够解析宽高的 PNG 头（本工具的解析器只读 IHDR 的宽高）。"""
    ihdr_data = struct.pack(">II", width, height) + b"\x08\x02\x00\x00\x00"
    return (b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR"
            + ihdr_data + b"\x00\x00\x00\x00")


def presentation_xml(slide_count, size, embedded_fonts=()):
    ids = "".join('<p:sldId id="%d" r:id="rId%d"/>' % (255 + i, i + 2) for i in range(1, slide_count + 1))
    fonts = ""
    if embedded_fonts:
        fonts = "<p:embeddedFontLst>" + "".join(
            '<p:embeddedFont><p:font typeface="%s"/></p:embeddedFont>' % f for f in embedded_fonts
        ) + "</p:embeddedFontLst>"
    return (
        XML_HEAD
        + '<p:presentation xmlns:p="%s" xmlns:a="%s" xmlns:r="%s">' % (NS_P, NS_A, NS_R)
        + "<p:sldIdLst>%s</p:sldIdLst>" % ids
        + '<p:sldSz cx="%d" cy="%d" type="screen16x9"/>' % size
        + fonts
        + "</p:presentation>"
    )


def theme_xml(major="等线 Light", minor="等线"):
    return (
        XML_HEAD
        + '<a:theme xmlns:a="%s" name="Office">' % NS_A
        + "<a:themeElements><a:fontScheme name=\"Office\">"
        + '<a:majorFont><a:latin typeface="%s"/></a:majorFont>' % major
        + '<a:minorFont><a:latin typeface="%s"/></a:minorFont>' % minor
        + "</a:fontScheme></a:themeElements></a:theme>"
    )


def slide_xml(texts, fonts, has_image, image_rid="rId1"):
    body = []
    for text, font in zip(texts, fonts):
        body.append(
            "<p:sp><p:txBody><a:p><a:r><a:rPr lang=\"zh-CN\">"
            '<a:latin typeface="%s"/><a:ea typeface="%s"/>' % (font, font)
            + "</a:rPr><a:t>%s</a:t></a:r></a:p></p:txBody></p:sp>" % text
        )
    if has_image:
        body.append('<p:pic><p:blipFill><a:blip r:embed="%s"/></p:blipFill></p:pic>' % image_rid)
    return (
        XML_HEAD
        + '<p:sld xmlns:p="%s" xmlns:a="%s" xmlns:r="%s">' % (NS_P, NS_A, NS_R)
        + "<p:cSld><p:spTree>" + "".join(body) + "</p:spTree></p:cSld>"
        + "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>"
    )


def slide_rels(image_target=None, notes_target=None):
    rels = []
    if image_target:
        rels.append('<Relationship Id="rId1" Type="%s/image" Target="%s"/>' % (NS_R, image_target))
    if notes_target:
        rels.append('<Relationship Id="rId2" Type="%s/notesSlide" Target="%s"/>' % (NS_R, notes_target))
    return XML_HEAD + '<Relationships xmlns="%s">%s</Relationships>' % (NS_REL, "".join(rels))


def notes_xml(text):
    return (
        XML_HEAD
        + '<p:notes xmlns:p="%s" xmlns:a="%s">' % (NS_P, NS_A)
        + "<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>%s</a:t></a:r></a:p>"
          "</p:txBody></p:sp></p:spTree></p:cSld></p:notes>" % text
    )


CONTENT_TYPES = (
    XML_HEAD
    + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    + '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    + '<Default Extension="xml" ContentType="application/xml"/>'
    + '<Default Extension="png" ContentType="image/png"/>'
    + '<Override PartName="/ppt/presentation.xml" '
      'ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
    + "</Types>"
)


def build_pptx(path, slide_count=8, size=EMU_16_9, font="微软雅黑",
               image_size_px=None, notes=True, blank_pages=0,
               embedded_fonts=(), pad_bytes=0):
    """按参数拼一个最小可解析的 PPTX。

    image_size_px: (w, h) 时插入一张该尺寸的图片；None 表示不插图片。
    blank_pages: 把最后 N 页做成没有文字也没有图片的空页。
    pad_bytes: 在 zip 末尾追加垃圾字节，用于构造“体积超限”的夹具。
    """
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", CONTENT_TYPES)
        zf.writestr("_rels/.rels",
                    XML_HEAD + '<Relationships xmlns="%s">'
                    '<Relationship Id="rId1" Type="%s/officeDocument" Target="ppt/presentation.xml"/>'
                    "</Relationships>" % (NS_REL, NS_R))
        zf.writestr("ppt/presentation.xml",
                    presentation_xml(slide_count, size, embedded_fonts))
        zf.writestr("ppt/_rels/presentation.xml.rels",
                    XML_HEAD + '<Relationships xmlns="%s"/>' % NS_REL)
        zf.writestr("ppt/theme/theme1.xml", theme_xml())

        for i in range(1, slide_count + 1):
            is_blank = i > slide_count - blank_pages
            has_image = (not is_blank) and image_size_px is not None
            if is_blank:
                body = slide_xml([], [], False)
                rels = slide_rels(notes_target="../notesSlides/notesSlide%d.xml" % i)
            else:
                texts = ["第 %d 页标题" % i, "第 %d 页正文内容" % i]
                body = slide_xml(texts, [font, font], has_image)
                rels = slide_rels(
                    image_target="../media/image1.png" if has_image else None,
                    notes_target="../notesSlides/notesSlide%d.xml" % i if notes else None,
                )
            zf.writestr("ppt/slides/slide%d.xml" % i, body)
            zf.writestr("ppt/slides/_rels/slide%d.xml.rels" % i, rels)
            if notes:
                zf.writestr("ppt/notesSlides/notesSlide%d.xml" % i,
                            notes_xml("第 %d 页讲解备注" % i))

        if image_size_px:
            zf.writestr("ppt/media/image1.png", make_png(*image_size_px))
        if pad_bytes:
            # 用一段不可压缩的随机数据模拟“内嵌大视频”，制造体积超限的夹具
            zf.writestr("ppt/media/media1.mp4", os.urandom(pad_bytes))


def _make_fixtures(root):
    os.makedirs(root, exist_ok=True)

    # 1 正常可交付
    build_pptx(os.path.join(root, "第01讲_课程介绍.pptx"),
               slide_count=12, font="微软雅黑",
               image_size_px=(1920, 1080), notes=True)

    # 2 体积超限（末尾追加 1.6MB），可修复
    build_pptx(os.path.join(root, "第02讲_环境搭建.pptx"),
               slide_count=10, font="微软雅黑",
               image_size_px=(1920, 1080), notes=True,
               pad_bytes=int(1.6 * 1024 * 1024))

    # 3 使用了白名单外的字体（且未嵌入），不可交付
    build_pptx(os.path.join(root, "第03讲_数据类型.pptx"),
               slide_count=9, font="华文行楷", notes=True)

    # 4 图片分辨率不足，不可交付
    build_pptx(os.path.join(root, "第04讲_循环结构.pptx"),
               slide_count=11, font="微软雅黑",
               image_size_px=(640, 360), notes=True)

    # 5 命名不符合规范，可修复
    build_pptx(os.path.join(root, "第5讲_函数.pptx"),
               slide_count=8, font="微软雅黑", notes=True)

    # 6 旧版二进制格式（OLE 复合文档头），不可交付
    legacy = os.path.join(root, "第06讲_异常处理.pptx")
    with open(legacy, "wb") as fh:
        fh.write(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 512)

    # 7 只有提醒项（空白页 + 无备注），仍应判为可交付
    build_pptx(os.path.join(root, "第07讲_文件操作.pptx"),
               slide_count=9, font="微软雅黑",
               notes=False, blank_pages=2)

    # 8 4:3 版面，不可交付
    build_pptx(os.path.join(root, "第08讲_面向对象.pptx"),
               slide_count=10, font="微软雅黑", size=EMU_4_3, notes=True)


EXPECTED_STATUS = {
    "第01讲_课程介绍.pptx": "pass",
    "第02讲_环境搭建.pptx": "fix_needed",
    "第03讲_数据类型.pptx": "blocked",
    "第04讲_循环结构.pptx": "blocked",
    "第5讲_函数.pptx": "fix_needed",
    "第06讲_异常处理.pptx": "blocked",
    "第07讲_文件操作.pptx": "pass",
    "第08讲_面向对象.pptx": "blocked",
}


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", help="保留夹具到指定目录")
    args = parser.parse_args(argv)

    root = args.keep or tempfile.mkdtemp(prefix="pptcheck_")
    failures = []

    try:
        _make_fixtures(root)

        # 单文件解析
        meta = probe_pptx.probe(os.path.join(root, "第01讲_课程介绍.pptx"))
        if meta.get("slide_count") != 12:
            failures.append("页数解析错误：期望 12，实际 %s" % meta.get("slide_count"))
        if meta.get("aspect_ratio") != "16:9":
            failures.append("比例解析错误：期望 16:9，实际 %s" % meta.get("aspect_ratio"))
        if "微软雅黑" not in (meta.get("fonts_used") or []):
            failures.append("字体解析错误：未识别到 微软雅黑")
        if not any(i.get("kind") == "image" and i.get("width") == 1920 for i in meta.get("images") or []):
            failures.append("图片尺寸解析错误：未识别到 1920 宽的图片")

        meta4 = probe_pptx.probe(os.path.join(root, "第08讲_面向对象.pptx"))
        if meta4.get("aspect_ratio") != "4:3":
            failures.append("4:3 比例解析错误：实际 %s" % meta4.get("aspect_ratio"))

        meta6 = probe_pptx.probe(os.path.join(root, "第06讲_异常处理.pptx"))
        if not meta6.get("is_legacy_ppt"):
            failures.append("旧版 .ppt 头未被识别")

        # 端到端判定
        result = check_ppt_delivery.run(root, FIXTURE_SPEC)
        if result["file_count"] != len(EXPECTED_STATUS):
            failures.append("文件数不符：期望 %d，实际 %d" % (len(EXPECTED_STATUS), result["file_count"]))
        for item in result["items"]:
            want = EXPECTED_STATUS.get(item["file"])
            if want and item["status"] != want:
                codes = [p["code"] for p in item["problems"]]
                failures.append("状态不符：%s 期望 %s，实际 %s（问题：%s）"
                                % (item["file"], want, item["status"], ",".join(codes) or "无"))

        # 报告落盘
        out_dir = os.path.join(root, "_报告")
        report_path, json_path = check_ppt_delivery.write_outputs(result, out_dir)
        if not (os.path.isfile(report_path) and os.path.isfile(json_path)):
            failures.append("报告或结果文件未生成")
        else:
            with open(report_path, "r", encoding="utf-8") as fh:
                report = fh.read()
            for key in ("课件交付检查报告", "逐文件核对表", "不可交付", "本次检查的局限"):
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
    print("[自检] 全部通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
