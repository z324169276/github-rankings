#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""零依赖讲义/文档探测：解析 DOCX（OOXML zip）与 PDF，不依赖 python-docx / PyPDF2。

用法：
    python probe_doc.py <文件>
输出：stdout 打印一行 JSON。

设计原则与系列内其他 probe 一致：
    * 只读，不改动原文件；
    * 解析失败不抛异常，把原因写进 JSON 的 parse_error 字段；
    * 退出码恒为 0，结论由调用方根据字段判断。
"""

import json
import os
import re
import sys
import zipfile
import zlib
import xml.etree.ElementTree as ET

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
EP = "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"

OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
TEXT_EXTS = {".txt", ".md"}

PAGE_RE = re.compile(rb"/Type\s*/Page(?![sA-Za-z])")
ENCRYPT_RE = re.compile(rb"/Encrypt\s*(\d+\s+\d+\s+R|<<)")
BASEFONT_RE = re.compile(rb"/BaseFont\s*/([^\s/<>\[\](){}]+)")
FONTFILE_RE = re.compile(rb"/FontFile[23]?\b")
IMAGE_RE = re.compile(rb"/Subtype\s*/Image\b")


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


def detect_encoding(data):
    """按 BOM → UTF-8 → GB18030 的顺序猜文本编码。"""
    if data.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if data.startswith(b"\xff\xfe"):
        return "utf-16-le"
    if data.startswith(b"\xfe\xff"):
        return "utf-16-be"
    try:
        data.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        data.decode("gb18030")
        return "gb18030"
    except UnicodeDecodeError:
        return "unknown"


def _base(path):
    return {
        "file": path,
        "kind": None,
        "format": None,
        "size_bytes": os.path.getsize(path) if os.path.exists(path) else 0,
        "page_count": None,
        "page_count_source": None,
        "word_count": None,
        "char_count": None,
        "fonts_used": [],
        "fonts_embedded": [],
        "embedded_font_files": 0,
        "encrypted": False,
        "protected": False,
        "pdf_version": None,
        "pdf_linearized": False,
        "image_count": 0,
        "encoding": None,
        "parse_error": None,
    }


def _probe_ole(path, out):
    """OLE 复合文档：可能是加密的 Office 文档，也可能是旧版 .doc。"""
    with open(path, "rb") as fh:
        data = fh.read()
    out["kind"] = "ole"
    if "EncryptedPackage".encode("utf-16-le") in data or "EncryptionInfo".encode("utf-16-le") in data:
        out["encrypted"] = True
        out["format"] = "encrypted"
        out["parse_error"] = "这是加密的 Office 文档，需要密码才能打开"
    elif "WordDocument".encode("utf-16-le") in data:
        out["format"] = "doc"
        out["parse_error"] = "这是旧版 Word 二进制格式（.doc），不是 .docx；请先另存为 .docx"
    else:
        out["format"] = "ole"
        out["parse_error"] = "这是旧版 Office 二进制格式，不是 .docx；请先另存为 .docx"
    return out


def _probe_docx(path, out):
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        out["parse_error"] = "不是有效的 zip 包，文件可能已损坏"
        return out
    except OSError as exc:
        out["parse_error"] = "无法打开包：%s" % exc
        return out

    with zf:
        names = set(zf.namelist())
        if "word/document.xml" not in names:
            out["parse_error"] = "包内没有 word/document.xml，不像是 Word 文档（讲义应为 .docx）"
            return out
        out["kind"] = "docx"
        out["format"] = "docx"

        app = _parse(zf, "docProps/app.xml")
        if app is not None:
            pages = app.find(_t(EP, "Pages"))
            words = app.find(_t(EP, "Words"))
            if pages is not None and (pages.text or "").strip().isdigit():
                out["page_count"] = int(pages.text.strip())
                out["page_count_source"] = "docProps/app.xml"
            if words is not None and (words.text or "").strip().isdigit():
                out["word_count"] = int(words.text.strip())

        raw_fonts = set()
        doc = _parse(zf, "word/document.xml")
        if doc is not None:
            texts = []
            for el in doc.iter():
                if el.tag == _t(W, "t") and (el.text or "").strip():
                    texts.append(el.text)
                elif el.tag == _t(W, "rFonts"):
                    for attr in ("ascii", "eastAsia", "hAnsi"):
                        val = el.get(_t(W, attr))
                        if val:
                            raw_fonts.add(val)
            out["char_count"] = len(re.sub(r"\s+", "", "".join(texts)))
        out["fonts_used"] = sorted(raw_fonts)

        ft = _parse(zf, "word/fontTable.xml")
        if ft is not None:
            declared = []
            embedded = []
            for f in ft.iter(_t(W, "font")):
                nm = f.get(_t(W, "name"))
                if not nm:
                    continue
                declared.append(nm)
                for c in list(f):
                    if c.tag in (_t(W, "embedRegular"), _t(W, "embedBold"),
                                 _t(W, "embedItalic"), _t(W, "embedBoldItalic")):
                        embedded.append(nm)
                        break
            out["fonts_used"] = sorted(set(out["fonts_used"]) | set(declared))
            out["fonts_embedded"] = sorted(set(embedded))

        settings = _parse(zf, "word/settings.xml")
        if settings is not None:
            prot = settings.find(_t(W, "documentProtection"))
            if prot is not None:
                out["protected"] = True

        out["image_count"] = sum(1 for n in names if n.startswith("word/media/"))
    return out


def _pdf_page_count(data):
    n = len(PAGE_RE.findall(data))
    if n:
        return n
    total = 0
    for m in re.finditer(rb"stream\r?\n", data):
        start = m.end()
        end = data.find(b"endstream", start)
        if end == -1:
            continue
        try:
            dec = zlib.decompress(data[start:end])
        except zlib.error:
            continue
        total += len(PAGE_RE.findall(dec))
    if total:
        return total
    counts = [int(x) for x in re.findall(rb"/Count\s+(\d+)", data)]
    if counts:
        return max(counts)
    return None


def _pdf_fonts(data):
    names = set()
    for m in BASEFONT_RE.finditer(data):
        raw = m.group(1).decode("latin-1")
        raw = re.sub(r"^[A-Z]{6}\+", "", raw)   # 去掉子集前缀 ABCDEF+
        raw = raw.replace("#20", " ")
        if raw:
            names.add(raw)
    return names


def _probe_pdf(path, out):
    with open(path, "rb") as fh:
        data = fh.read()
    out["kind"] = "pdf"
    out["format"] = "pdf"
    m = re.match(rb"%PDF-(\d\.\d)", data[:16])
    out["pdf_version"] = m.group(1).decode("ascii") if m else None

    if ENCRYPT_RE.search(data):
        out["encrypted"] = True
        out["parse_error"] = "这是加密的 PDF，需要密码才能打开"
        return out

    out["pdf_linearized"] = b"/Linearized" in data[:2048]
    pages = _pdf_page_count(data)
    if pages:
        out["page_count"] = pages
        out["page_count_source"] = "pdf-page-objects"
    out["fonts_used"] = sorted(_pdf_fonts(data))
    out["embedded_font_files"] = len(FONTFILE_RE.findall(data))
    out["image_count"] = len(IMAGE_RE.findall(data))
    return out


def _probe_text(path, out, ext):
    with open(path, "rb") as fh:
        data = fh.read()
    enc = detect_encoding(data)
    out["kind"] = "text"
    out["format"] = ext.lstrip(".")
    out["encoding"] = enc
    text = data.decode(enc if enc != "unknown" else "utf-8", errors="replace")
    out["char_count"] = len(re.sub(r"\s+", "", text))
    out["word_count"] = out["char_count"]
    return out


def probe(path):
    out = _base(path)
    if not os.path.exists(path):
        out["parse_error"] = "文件不存在"
        return out
    try:
        with open(path, "rb") as fh:
            head = fh.read(8)
    except OSError as exc:
        out["parse_error"] = "无法读取文件：%s" % exc
        return out

    ext = os.path.splitext(path)[1].lower()
    if head[:len(OLE_MAGIC)] == OLE_MAGIC:
        return _probe_ole(path, out)
    if head[:5] == b"%PDF-":
        return _probe_pdf(path, out)
    if head[:2] == b"PK":
        return _probe_docx(path, out)
    if ext in TEXT_EXTS:
        return _probe_text(path, out, ext)

    out["format"] = ext.lstrip(".") or None
    out["parse_error"] = "无法识别的文件格式（既不是 DOCX、PDF，也不是文本讲义）"
    return out


def main(argv):
    if len(argv) < 2:
        print("用法：python probe_doc.py <文件>", file=sys.stderr)
        return 0
    result = probe(argv[1])
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
