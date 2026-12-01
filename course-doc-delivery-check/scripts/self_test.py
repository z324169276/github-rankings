#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""讲义/文档交付检查的自检：合成 DOCX 与 PDF 夹具，验证“探测 → 判定 → 出报告”整条链路。

用法：
    python self_test.py            # 在临时目录里跑，跑完自动清理
    python self_test.py --keep DIR # 保留夹具到 DIR，便于人工查看

本机没有真实的课程讲义，也无法依赖 Word / Acrobat，所以夹具是按 OOXML 与 PDF
的最小结构手工拼出来的，只用于验证解析与判定逻辑，不代表真实文件的全部形态。
"""

import argparse
import json
import os
import shutil
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe_doc  # noqa: E402
import check_doc_delivery  # noqa: E402

NS_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS_EP = "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"
XML_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'

FIXTURE_SPEC = {
    "name_regex": r"^第\d{2}讲_.+\.(docx|pdf)$",
    "extensions": [".docx", ".pdf"],
    "min_pages": 2,
    "max_pages": 30,
    "allowed_fonts": ["微软雅黑", "宋体", "SimSun", "Arial"],
    "max_size_mb": 1,
    "require_fonts_embedded": True,
    "min_words": 50,
    "allowed_text_encodings": ["utf-8", "utf-8-sig"],
    "flag_protected": True,
}

CONTENT_TYPES = (
    XML_HEAD
    + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    + '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    + '<Default Extension="xml" ContentType="application/xml"/>'
    + '<Default Extension="png" ContentType="image/png"/>'
    + '<Override PartName="/word/document.xml" '
      'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    + "</Types>"
)

RELS = (
    XML_HEAD
    + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    + '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
      'Target="word/document.xml"/>'
    + "</Relationships>"
)


def document_xml(font, repeat):
    para = (
        '<w:p><w:r><w:rPr>'
        '<w:rFonts w:ascii="%s" w:eastAsia="%s" w:hAnsi="%s"/>'
        "</w:rPr><w:t>这是讲义正文，用于验证字数统计是否正确。</w:t></w:r></w:p>"
        % (font, font, font)
    )
    return XML_HEAD + '<w:document xmlns:w="%s"><w:body>%s</w:body></w:document>' % (NS_W, para * repeat)


def font_table_xml(fonts):
    items = "".join('<w:font w:name="%s"/>' % f for f in fonts)
    return XML_HEAD + '<w:fonts xmlns:w="%s">%s</w:fonts>' % (NS_W, items)


def app_xml(pages, words):
    p = "<Pages>%d</Pages>" % pages if pages is not None else ""
    w = "<Words>%d</Words>" % words if words is not None else ""
    return XML_HEAD + '<Properties xmlns="%s">%s%s</Properties>' % (NS_EP, p, w)


def settings_xml():
    return (XML_HEAD + '<w:settings xmlns:w="%s">'
            '<w:documentProtection w:edit="readOnly" w:enforcement="1"/>'
            "</w:settings>" % NS_W)


def make_docx(path, pages=12, words=800, font="微软雅黑", protected=False,
              with_app=True, text_repeat=20, images=0, pad_bytes=0):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", CONTENT_TYPES)
        zf.writestr("_rels/.rels", RELS)
        zf.writestr("word/document.xml", document_xml(font, text_repeat))
        zf.writestr("word/fontTable.xml", font_table_xml([font, "宋体"]))
        if with_app:
            zf.writestr("docProps/app.xml", app_xml(pages, words))
        if protected:
            zf.writestr("word/settings.xml", settings_xml())
        for i in range(images):
            zf.writestr("word/media/image%d.png" % (i + 1),
                        b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
        if pad_bytes:
            zf.writestr("word/media/blob.bin", os.urandom(pad_bytes))


def make_pdf(path, page_count=2, fonts=("SimSun",), font_embedded=True,
             encrypted=False, pad_bytes=0):
    """拼一个最小可解析的 PDF：Catalog / Pages / 若干 Page / Font 对象。"""
    objs = []
    kids = " ".join("%d 0 R" % (3 + i) for i in range(page_count))
    objs.append("<< /Type /Catalog /Pages 2 0 R >>")
    objs.append("<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, page_count))
    for _ in range(page_count):
        objs.append("<< /Type /Page /Parent 2 0 R >>")

    next_id = 3 + page_count
    for name in fonts:
        if font_embedded:
            desc_id, stream_id = next_id, next_id + 1
            next_id += 2
            objs.append("<< /Type /Font /Subtype /TrueType /BaseFont /%s /FontDescriptor %d 0 R >>"
                        % (name, desc_id))
            objs.append("<< /Type /FontDescriptor /FontName /%s /FontFile2 %d 0 R >>"
                        % (name, stream_id))
            objs.append("<< /Length 4 >>\nstream\nxxxx\nendstream")
        else:
            objs.append("<< /Type /Font /Subtype /TrueType /BaseFont /%s >>" % name)

    body = "%PDF-1.4\n"
    offsets = []
    for i, obj in enumerate(objs, start=1):
        offsets.append(len(body))
        body += "%d 0 obj\n%s\nendobj\n" % (i, obj)

    xref_pos = len(body)
    body += "xref\n0 %d\n" % (len(objs) + 1)
    body += "0000000000 65535 f \n"
    for off in offsets:
        body += "%010d 00000 n \n" % off

    trailer = "<< /Size %d /Root 1 0 R" % (len(objs) + 1)
    if encrypted:
        trailer += " /Encrypt %d 0 R" % (next_id + 1)
    trailer += " >>"
    body += "trailer\n%s\nstartxref\n%d\n%%%%EOF\n" % (trailer, xref_pos)

    data = body.encode("latin-1")
    if pad_bytes:
        data += os.urandom(pad_bytes)
    with open(path, "wb") as fh:
        fh.write(data)


def _make_fixtures(root):
    os.makedirs(root, exist_ok=True)

    # 1 正常可交付
    make_docx(os.path.join(root, "第01讲_课程介绍.docx"),
              pages=12, words=800, font="微软雅黑", images=1)

    # 2 体积超限（末尾追加 1.6MB），可修复
    make_docx(os.path.join(root, "第02讲_环境搭建.docx"),
              pages=10, words=900, font="微软雅黑",
              pad_bytes=int(1.6 * 1024 * 1024))

    # 3 使用了白名单外的字体（未嵌入），需补源文件
    make_docx(os.path.join(root, "第03讲_数据类型.docx"),
              pages=9, words=700, font="华文行楷")

    # 4 命名不符合规范，可修复
    make_docx(os.path.join(root, "第5讲_函数.docx"),
              pages=8, words=600, font="微软雅黑")

    # 5 旧版二进制格式（OLE 复合文档头），需补源文件
    legacy = os.path.join(root, "第06讲_异常处理.doc")
    with open(legacy, "wb") as fh:
        fh.write(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + "WordDocument".encode("utf-16-le") + b"\x00" * 512)

    # 6 无页数记录 + 编辑保护 + 字数偏少：只有提醒项，仍应判为可交付
    make_docx(os.path.join(root, "第07讲_文件操作.docx"),
              with_app=False, protected=True, text_repeat=2)

    # 7 正常 PDF（2 页，字体已嵌入）
    make_pdf(os.path.join(root, "第08讲_面向对象.pdf"), page_count=2,
             fonts=("SimSun",), font_embedded=True)

    # 8 加密 PDF，需补源文件
    make_pdf(os.path.join(root, "第09讲_网络编程.pdf"), page_count=3,
             fonts=("SimSun",), font_embedded=True, encrypted=True)

    # 9 PDF 未嵌入字体，需补源文件
    make_pdf(os.path.join(root, "第10讲_数据库.pdf"), page_count=4,
             fonts=("SimSun",), font_embedded=False)

    # 10 PDF 页数超过上限，可修复
    make_pdf(os.path.join(root, "第11讲_项目实战.pdf"), page_count=40,
             fonts=("SimSun",), font_embedded=True)


EXPECTED_STATUS = {
    "第01讲_课程介绍.docx": "pass",
    "第02讲_环境搭建.docx": "fix_needed",
    "第03讲_数据类型.docx": "blocked",
    "第5讲_函数.docx": "fix_needed",
    "第06讲_异常处理.doc": "blocked",
    "第07讲_文件操作.docx": "pass",
    "第08讲_面向对象.pdf": "pass",
    "第09讲_网络编程.pdf": "blocked",
    "第10讲_数据库.pdf": "blocked",
    "第11讲_项目实战.pdf": "fix_needed",
}

EXPECTED_CODES = {
    "第03讲_数据类型.docx": ["font_not_allowed"],
    "第06讲_异常处理.doc": ["legacy_doc"],
    "第07讲_文件操作.docx": ["page_count_unknown", "words_too_few", "document_protected"],
    "第10讲_数据库.pdf": ["font_not_embedded"],
    "第11讲_项目实战.pdf": ["page_count_too_many"],
}


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", help="保留夹具到指定目录")
    args = parser.parse_args(argv)

    root = args.keep or tempfile.mkdtemp(prefix="doccheck_")
    failures = []

    try:
        _make_fixtures(root)

        # 单文件解析
        meta = probe_doc.probe(os.path.join(root, "第01讲_课程介绍.docx"))
        if meta.get("page_count") != 12:
            failures.append("DOCX 页数解析错误：期望 12，实际 %s" % meta.get("page_count"))
        if "微软雅黑" not in (meta.get("fonts_used") or []):
            failures.append("DOCX 字体解析错误：未识别到 微软雅黑")
        if meta.get("image_count") != 1:
            failures.append("DOCX 图片数解析错误：期望 1，实际 %s" % meta.get("image_count"))

        pdf = probe_doc.probe(os.path.join(root, "第08讲_面向对象.pdf"))
        if pdf.get("page_count") != 2:
            failures.append("PDF 页数解析错误：期望 2，实际 %s" % pdf.get("page_count"))
        if "SimSun" not in (pdf.get("fonts_used") or []):
            failures.append("PDF 字体解析错误：未识别到 SimSun")
        if (pdf.get("embedded_font_files") or 0) < 1:
            failures.append("PDF 字体嵌入解析错误：未检测到 FontFile")

        enc = probe_doc.probe(os.path.join(root, "第09讲_网络编程.pdf"))
        if not enc.get("encrypted"):
            failures.append("加密 PDF 未被识别")

        legacy = probe_doc.probe(os.path.join(root, "第06讲_异常处理.doc"))
        if legacy.get("kind") != "ole" or legacy.get("format") != "doc":
            failures.append("旧版 .doc 未被识别为 OLE 二进制格式")

        # 端到端判定
        result = check_doc_delivery.run(root, FIXTURE_SPEC)
        if result["file_count"] != len(EXPECTED_STATUS):
            failures.append("文件数不符：期望 %d，实际 %d" % (len(EXPECTED_STATUS), result["file_count"]))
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
        report_path, json_path = check_doc_delivery.write_outputs(result, out_dir)
        if not (os.path.isfile(report_path) and os.path.isfile(json_path)):
            failures.append("报告或结果文件未生成")
        else:
            with open(report_path, "r", encoding="utf-8") as fh:
                report = fh.read()
            for key in ("课程讲义 / 文档交付检查报告", "逐文件核对表", "需补源文件", "本次检查的局限"):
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
    summary = check_doc_delivery.run(root, FIXTURE_SPEC) if args.keep else result
    print("[自检] 全部通过。")
    print("  文件 %d，可直接交付 %d / 修复后可交付 %d / 需补源文件 %d" % (
        summary["file_count"], summary["summary"]["pass"],
        summary["summary"]["fix_needed"], summary["summary"]["blocked"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
