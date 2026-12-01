#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""视频元数据探测（零依赖优先）。

优先使用本机 ffprobe（可覆盖 mp4/mov/mkv/avi/webm 等）；
若本机没有 ffprobe，则回退到内置的 ISO-BMFF（MP4/MOV）解析器。

全程只读：不联网、不安装、不修改被检查的文件。

用法
----
    python probe_video.py <文件> [--ffprobe PATH] [--builtin]

输出
----
标准输出一行 JSON（UTF-8）。
"""
from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import sys

FFPROBE_ENV = "FFPROBE"
BUILTIN_EXTS = {".mp4", ".mov", ".m4v", ".m4a"}
FIXED_16_16 = 0x10000


# --------------------------------------------------------------------------
# ISO-BMFF（MP4/MOV）基础解析
# --------------------------------------------------------------------------
def _boxes(f, start, end):
    """迭代 [start, end) 区间内的同级 box：(类型, 内容起点, 内容终点)。"""
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        head = f.read(8)
        if len(head) < 8:
            return
        size, btype = struct.unpack(">I4s", head)
        btype = btype.decode("latin-1")
        header = 8
        if size == 1:  # 64 位长度
            ext = f.read(8)
            if len(ext) < 8:
                return
            size = struct.unpack(">Q", ext)[0]
            header = 16
        elif size == 0:  # 直到文件末尾
            size = end - pos
        if size < header or pos + size > end:
            return
        yield btype, pos + header, pos + size
        pos += size


def _find(f, start, end, wanted):
    for btype, bs, be in _boxes(f, start, end):
        if btype == wanted:
            return bs, be
    return None


def _find_all(f, start, end, wanted):
    return [(bs, be) for btype, bs, be in _boxes(f, start, end) if btype == wanted]


def _path(f, start, end, names):
    cur = (start, end)
    for want in names:
        nxt = _find(f, cur[0], cur[1], want)
        if nxt is None:
            return None
        cur = nxt
    return cur


def _read_mvhd(f, bs, be):
    f.seek(bs)
    version = f.read(1)[0]
    f.seek(bs + 4)
    if version == 1:
        _, _, timescale, duration = struct.unpack(">QQIQ", f.read(28))
    else:
        _, _, timescale, duration = struct.unpack(">IIII", f.read(16))
    return timescale, duration


def _read_tkhd(f, bs, be):
    f.seek(bs)
    version = f.read(1)[0]
    f.seek(bs + 4 + (32 if version == 1 else 20))
    f.read(12)  # reserved(8) + layer(2) + alternate_group(2)
    f.read(4)  # volume(2) + reserved(2)
    matrix = struct.unpack(">9i", f.read(36))
    width, height = struct.unpack(">II", f.read(8))
    return width / FIXED_16_16, height / FIXED_16_16, matrix


def _read_mdhd(f, bs, be):
    f.seek(bs)
    version = f.read(1)[0]
    f.seek(bs + 4)
    if version == 1:
        _, _, timescale, duration = struct.unpack(">QQIQ", f.read(28))
    else:
        _, _, timescale, duration = struct.unpack(">IIII", f.read(16))
    return timescale, duration


def _read_hdlr(f, bs, be):
    f.seek(bs + 8)  # version/flags(4) + predefined(4)
    return f.read(4).decode("latin-1").strip()


def _read_stsd(f, bs, be):
    """返回 (首个样本条目编码四字码, 附加信息)。"""
    f.seek(bs + 4)
    count = struct.unpack(">I", f.read(4))[0]
    if count < 1:
        return None, {}
    f.seek(bs + 8)
    raw = f.read(8)
    if len(raw) < 8:
        return None, {}
    _, entry_type = struct.unpack(">I4s", raw)
    codec = entry_type.decode("latin-1").strip()
    extra = {}
    if codec in ("mp4a", "alac", "lpcm", "sowt", "twos", "ac-3", "ec-3", "opus", "fLaC"):
        # AudioSampleEntry: reserved(6)+data_ref(2) 之后是音频字段
        f.seek(bs + 24)
        body = f.read(20)
        if len(body) >= 20:
            _, _, _, channels, _, _, _, sample_rate = struct.unpack(">HHIHHHHI", body)
            extra["channels"] = channels
            extra["sample_rate"] = sample_rate >> 16
    return codec, extra


def _read_stts_samples(f, bs, be):
    f.seek(bs + 4)
    count = struct.unpack(">I", f.read(4))[0]
    if count <= 0:
        return 0
    data = f.read(8 * count)
    total = 0
    for i in range(count):
        samples, _ = struct.unpack(">II", data[i * 8 : i * 8 + 8])
        total += samples
    return total


def _rotation_from_matrix(matrix):
    a, b, c, d = matrix[0], matrix[1], matrix[2], matrix[3]
    if abs(a) == FIXED_16_16 and abs(d) == FIXED_16_16:
        return 0 if a > 0 else 180
    if abs(b) == FIXED_16_16 and abs(c) == FIXED_16_16:
        return 90 if b > 0 else 270
    return 0


def probe_builtin(path):
    """内置 MP4/MOV 解析。失败时在 json 里写 parse_error，不抛异常。"""
    size = os.path.getsize(path)
    meta = {
        "file": path,
        "probe_source": "builtin-mp4",
        "format": os.path.splitext(path)[1].lstrip(".").lower(),
        "brands": [],
        "duration_sec": None,
        "size_bytes": size,
        "video": None,
        "audio": None,
        "has_audio": False,
        "faststart": None,
        "parse_error": None,
    }
    try:
        with open(path, "rb") as f:
            top = list(_boxes(f, 0, size))
            moov = next(((s, e) for t, s, e in top if t == "moov"), None)
            ftyp = next(((s, e) for t, s, e in top if t == "ftyp"), None)
            mdat = next(((s, e) for t, s, e in top if t == "mdat"), None)
            if moov is None:
                meta["parse_error"] = "未找到 moov 结构，可能不是标准 MP4/MOV"
                return meta

            if ftyp is not None:
                f.seek(ftyp[0])
                raw = f.read(ftyp[1] - ftyp[0])
                major = raw[:4].decode("latin-1").strip()
                compat = [
                    raw[i : i + 4].decode("latin-1").strip()
                    for i in range(8, len(raw) - 3, 4)
                ]
                meta["brands"] = [major] + [b for b in compat if b]

            if mdat is not None:
                meta["faststart"] = moov[0] < mdat[0]

            mvhd = _find(f, moov[0], moov[1], "mvhd")
            if mvhd:
                timescale, duration = _read_mvhd(f, *mvhd)
                if timescale:
                    meta["duration_sec"] = round(duration / timescale, 3)

            for trak_s, trak_e in _find_all(f, moov[0], moov[1], "trak"):
                hdlr = _path(f, trak_s, trak_e, ["mdia", "hdlr"])
                handler = _read_hdlr(f, *hdlr) if hdlr else ""
                stsd = _path(f, trak_s, trak_e, ["mdia", "minf", "stbl", "stsd"])
                codec, extra = _read_stsd(f, *stsd) if stsd else (None, {})

                if handler == "vide":
                    tkhd = _find(f, trak_s, trak_e, "tkhd")
                    width = height = 0.0
                    rotation = 0
                    if tkhd:
                        width, height, matrix = _read_tkhd(f, *tkhd)
                        rotation = _rotation_from_matrix(matrix)
                    mdhd = _path(f, trak_s, trak_e, ["mdia", "mdhd"])
                    fps = None
                    if mdhd:
                        ts, dur = _read_mdhd(f, *mdhd)
                        stts = _path(f, trak_s, trak_e, ["mdia", "minf", "stbl", "stts"])
                        if ts and dur and stts:
                            samples = _read_stts_samples(f, *stts)
                            if samples:
                                fps = round(samples / (dur / ts), 3)
                    if rotation in (90, 270):
                        width, height = height, width
                    meta["video"] = {
                        "codec": codec,
                        "width": int(round(width)) or None,
                        "height": int(round(height)) or None,
                        "rotation": rotation,
                        "fps": fps,
                    }
                elif handler == "soun":
                    meta["audio"] = {
                        "codec": codec,
                        "channels": extra.get("channels"),
                        "sample_rate": extra.get("sample_rate"),
                    }
                    meta["has_audio"] = True
    except Exception as exc:  # 解析失败不应中断整批检查
        meta["parse_error"] = f"{type(exc).__name__}: {exc}"
    return meta


# --------------------------------------------------------------------------
# ffprobe 路径
# --------------------------------------------------------------------------
def _probe_faststart(path):
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            top = list(_boxes(f, 0, size))
        moov = next((s for t, s, _ in top if t == "moov"), None)
        mdat = next((s for t, s, _ in top if t == "mdat"), None)
        if moov is None or mdat is None:
            return None
        return moov < mdat
    except Exception:
        return None


def _fps_from_rate(rate):
    try:
        if not rate or rate == "0/0":
            return None
        num, _, den = rate.partition("/")
        den = float(den or 1)
        if den == 0:
            return None
        return round(float(num) / den, 3)
    except Exception:
        return None


def probe_ffprobe(path, exe):
    cmd = [
        exe,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        path,
    ]
    proc = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or "").strip()[:400] or "ffprobe 返回非零状态")
    data = json.loads(proc.stdout or "{}")

    fmt = data.get("format", {}) or {}
    meta = {
        "file": path,
        "probe_source": "ffprobe",
        "format": (fmt.get("format_name") or "").split(",")[0] or None,
        "brands": [],
        "duration_sec": None,
        "size_bytes": int(fmt.get("size") or os.path.getsize(path)),
        "video": None,
        "audio": None,
        "has_audio": False,
        "faststart": None,
        "parse_error": None,
    }
    if fmt.get("duration"):
        meta["duration_sec"] = round(float(fmt["duration"]), 3)

    for stream in data.get("streams", []):
        kind = stream.get("codec_type")
        if kind == "video" and meta["video"] is None:
            rotation = 0
            tag_rot = (stream.get("tags") or {}).get("rotate")
            if tag_rot is not None:
                rotation = int(float(tag_rot)) % 360
            for side in stream.get("side_data_list") or []:
                if "rotation" in side:
                    rotation = int(float(side["rotation"])) % 360
            if rotation < 0:
                rotation += 360
            width, height = stream.get("width"), stream.get("height")
            if rotation in (90, 270) and width and height:
                width, height = height, width
            meta["video"] = {
                "codec": stream.get("codec_name"),
                "width": width,
                "height": height,
                "rotation": rotation,
                "fps": _fps_from_rate(stream.get("avg_frame_rate")),
            }
        elif kind == "audio" and meta["audio"] is None:
            meta["audio"] = {
                "codec": stream.get("codec_name"),
                "channels": stream.get("channels"),
                "sample_rate": int(stream["sample_rate"]) if stream.get("sample_rate") else None,
            }
            meta["has_audio"] = True

    if os.path.splitext(path)[1].lower() in BUILTIN_EXTS:
        meta["faststart"] = _probe_faststart(path)
    return meta


def find_ffprobe(explicit=None):
    if explicit:
        return explicit if os.path.isfile(explicit) else None
    env = os.environ.get(FFPROBE_ENV)
    if env and os.path.isfile(env):
        return env
    found = shutil.which("ffprobe")
    if found:
        return found
    if os.name == "nt":
        for base in (
            os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links"),
            r"C:\ffmpeg\bin",
            r"C:\Program Files\ffmpeg\bin",
            os.path.expandvars(r"%USERPROFILE%\scoop\shims"),
            r"C:\ProgramData\chocolatey\bin",
        ):
            candidate = os.path.join(base, "ffprobe.exe")
            if os.path.isfile(candidate):
                return candidate
    return None


def probe(path, ffprobe=None, force_builtin=False):
    if not os.path.isfile(path):
        return {
            "file": path,
            "probe_source": "none",
            "parse_error": "文件不存在",
            "size_bytes": 0,
            "has_audio": False,
            "video": None,
            "audio": None,
            "duration_sec": None,
            "faststart": None,
            "format": None,
            "brands": [],
        }
    ext = os.path.splitext(path)[1].lower()
    exe = None if force_builtin else find_ffprobe(ffprobe)
    if exe:
        try:
            return probe_ffprobe(path, exe)
        except Exception as exc:
            fallback = probe_builtin(path)
            fallback["probe_source"] = "builtin-mp4"
            fallback["parse_error"] = fallback["parse_error"] or f"ffprobe 失败：{exc}"
            return fallback
    if ext in BUILTIN_EXTS:
        return probe_builtin(path)
    return {
        "file": path,
        "probe_source": "none",
        "format": ext.lstrip("."),
        "brands": [],
        "duration_sec": None,
        "size_bytes": os.path.getsize(path),
        "video": None,
        "audio": None,
        "has_audio": False,
        "faststart": None,
        "parse_error": f"本机无 ffprobe，内置解析仅支持 {'/'.join(sorted(BUILTIN_EXTS))}",
    }


def main(argv):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = [a for a in argv if not a.startswith("--")]
    if not args:
        print(__doc__.strip())
        return 2
    ffprobe = None
    if "--ffprobe" in argv:
        idx = argv.index("--ffprobe")
        if idx + 1 < len(argv):
            ffprobe = argv[idx + 1]
    path = next(a for a in args if a != ffprobe)
    result = probe(path, ffprobe=ffprobe, force_builtin="--builtin" in argv)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    # 解析失败信息写在 json 的 parse_error 里，不用退出码表达，避免被误判为脚本崩溃
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
