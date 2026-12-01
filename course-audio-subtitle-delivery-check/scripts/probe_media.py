#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""音频与字幕元数据探测（零依赖优先）。

* 音频：内置解析 WAV / FLAC / MP3 / M4A(M4V/MP4) 文件头；
        其它格式回退到本机 ffprobe（如 wma / aac / ogg）。
* 字幕：内置解析 SRT / VTT / ASS(SSA)，并做编码探测与时间轴核对。

全程只读：不联网、不安装、不修改被检查的文件。

用法
----
    python probe_media.py <文件> [--ffprobe PATH] [--builtin]

输出
----
标准输出一行 JSON（UTF-8）。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import struct
import subprocess
import sys

FFPROBE_ENV = "FFPROBE"
AUDIO_EXTS = {
    ".wav", ".flac", ".mp3", ".m4a", ".mp4", ".mov", ".aac",
    ".ogg", ".oga", ".opus", ".wma", ".aiff", ".aif", ".ape",
}
SUBTITLE_EXTS = {".srt", ".vtt", ".ass", ".ssa"}
BUILTIN_AUDIO_EXTS = {".wav", ".flac", ".mp3", ".m4a", ".mp4", ".mov", ".m4v"}

FIXED_16_16 = 0x10000

# MP3 码率表： (MPEG 组, 层) -> 15 档码率(kbps)
MP3_BITRATE = {
    ("1", 1): [0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448],
    ("1", 2): [0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384],
    ("1", 3): [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320],
    ("2", 1): [0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256],
    ("2", 2): [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
    ("2", 3): [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
}
MP3_SAMPLE_RATE = {"1": [44100, 48000, 32000], "2": [22050, 24000, 16000], "2.5": [11025, 12000, 8000]}


# ==========================================================================
# 通用
# ==========================================================================
def kind_of(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in SUBTITLE_EXTS:
        return "subtitle"
    if ext in AUDIO_EXTS:
        return "audio"
    return "other"


def _size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _empty_audio(path, container):
    return {
        "file": path,
        "kind": "audio",
        "probe_source": "builtin",
        "container": container,
        "codec": None,
        "channels": None,
        "sample_rate": None,
        "bits_per_sample": None,
        "bitrate_kbps": None,
        "vbr": None,
        "duration_estimated": False,
        "duration_sec": None,
        "size_bytes": _size(path),
        "parse_error": None,
    }


# ==========================================================================
# WAV（RIFF）
# ==========================================================================
def _pcm_codec(fmt, bits):
    if fmt == 1:
        return {8: "pcm_u8", 16: "pcm_s16le", 24: "pcm_s24le", 32: "pcm_s32le"}.get(bits, "pcm_s16le")
    if fmt == 3:
        return "pcm_f32le"
    if fmt == 6:
        return "pcm_alaw"
    if fmt == 7:
        return "pcm_mulaw"
    if fmt == 0xFFFE:
        return {16: "pcm_s16le", 24: "pcm_s24le", 32: "pcm_s32le"}.get(bits, "pcm_s16le")
    return "wav_fmt_%d" % fmt


def _probe_wav(path):
    meta = _empty_audio(path, "wav")
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
                meta["parse_error"] = "不是标准 WAV（缺少 RIFF/WAVE 标识）"
                return meta
            fmt_info = None
            data_size = None
            while True:
                hdr = f.read(8)
                if len(hdr) < 8:
                    break
                cid, csize = struct.unpack("<4sI", hdr)
                if cid == b"fmt ":
                    body = f.read(csize)
                    if len(body) >= 16:
                        afmt, ch, rate, byte_rate, _align, bits = struct.unpack("<HHIIHH", body[:16])
                        fmt_info = (afmt, ch, rate, byte_rate, bits)
                    if csize % 2:
                        f.read(1)
                else:
                    if cid == b"data":
                        data_size = csize
                    if csize % 2:
                        csize += 1
                    f.seek(csize, os.SEEK_CUR)
            if fmt_info is None:
                meta["parse_error"] = "WAV 缺少 fmt 块，无法读取音频参数"
                return meta
            afmt, ch, rate, byte_rate, bits = fmt_info
            meta["codec"] = _pcm_codec(afmt, bits)
            meta["channels"] = ch or None
            meta["sample_rate"] = rate or None
            meta["bits_per_sample"] = bits or None
            if data_size in (None, 0xFFFFFFFF):
                data_size = max(0, meta["size_bytes"] - 44)
            if byte_rate:
                meta["duration_sec"] = round(data_size / byte_rate, 3)
            elif rate and ch and bits:
                meta["duration_sec"] = round(data_size / (rate * ch * bits / 8.0), 3)
            if meta["duration_sec"] and meta["duration_sec"] > 0:
                meta["bitrate_kbps"] = round(meta["size_bytes"] * 8 / meta["duration_sec"] / 1000, 1)
    except Exception as exc:  # 解析失败不中断整批检查
        meta["parse_error"] = "%s: %s" % (type(exc).__name__, exc)
    return meta


# ==========================================================================
# FLAC
# ==========================================================================
def _probe_flac(path):
    meta = _empty_audio(path, "flac")
    meta["codec"] = "flac"
    try:
        with open(path, "rb") as f:
            if f.read(4) != b"fLaC":
                meta["parse_error"] = "不是标准 FLAC（缺少 fLaC 标识）"
                return meta
            while True:
                hdr = f.read(4)
                if len(hdr) < 4:
                    break
                last = hdr[0] & 0x80
                btype = hdr[0] & 0x7F
                blen = int.from_bytes(hdr[1:4], "big")
                body = f.read(blen)
                if btype == 0 and len(body) >= 18:
                    val = int.from_bytes(body[10:18], "big")
                    rate = val >> 44
                    channels = ((val >> 41) & 0x07) + 1
                    bps = ((val >> 36) & 0x1F) + 1
                    total = val & ((1 << 36) - 1)
                    meta["sample_rate"] = rate or None
                    meta["channels"] = channels
                    meta["bits_per_sample"] = bps
                    if rate and total:
                        meta["duration_sec"] = round(total / rate, 3)
                    break
                if last:
                    break
            if meta["duration_sec"] and meta["duration_sec"] > 0:
                meta["bitrate_kbps"] = round(meta["size_bytes"] * 8 / meta["duration_sec"] / 1000, 1)
    except Exception as exc:
        meta["parse_error"] = "%s: %s" % (type(exc).__name__, exc)
    return meta


# ==========================================================================
# MP3
# ==========================================================================
def _skip_id3(f):
    head = f.read(10)
    if len(head) >= 10 and head[:3] == b"ID3":
        size = ((head[6] & 0x7F) << 21) | ((head[7] & 0x7F) << 14) | ((head[8] & 0x7F) << 7) | (head[9] & 0x7F)
        skip = 10 + size
        f.seek(skip)
        return skip
    f.seek(0)
    return 0


def _find_mp3_frame(f, start, end):
    f.seek(start)
    buf = f.read(min(end - start, 65536))
    i = 0
    while i + 4 <= len(buf):
        if buf[i] == 0xFF and (buf[i + 1] & 0xE0) == 0xE0:
            b1, b2 = buf[i + 1], buf[i + 2]
            version = (b1 >> 3) & 0x03
            layer = (b1 >> 1) & 0x03
            br_idx = (b2 >> 4) & 0x0F
            sr_idx = (b2 >> 2) & 0x03
            if version != 1 and layer != 0 and br_idx not in (0, 15) and sr_idx != 3:
                return start + i, version, layer, br_idx, sr_idx, buf[i + 3]
        i += 1
    return None


def _probe_mp3(path):
    meta = _empty_audio(path, "mp3")
    meta["codec"] = "mp3"
    try:
        size = meta["size_bytes"]
        with open(path, "rb") as f:
            audio_start = _skip_id3(f)
            found = _find_mp3_frame(f, audio_start, size)
            if not found:
                meta["parse_error"] = "未找到 MP3 帧同步头（可能不是 MP3，或文件已损坏）"
                return meta
            pos, version, layer, br_idx, sr_idx, b3 = found
            layer_num = {3: 1, 2: 2, 1: 3}[layer]
            version_tag = {0: "2.5", 2: "2", 3: "1"}[version]
            group = "1" if version_tag == "1" else "2"
            sample_rate = MP3_SAMPLE_RATE[version_tag][sr_idx]
            bitrate = MP3_BITRATE[(group, layer_num)][br_idx]
            channel_mode = (b3 >> 6) & 0x03
            channels = 1 if channel_mode == 3 else 2
            if layer_num == 1:
                spf = 384
            elif layer_num == 2:
                spf = 1152
            else:
                spf = 1152 if version_tag == "1" else 576
            if version_tag == "1":
                side = 32 if channels == 2 else 17
            else:
                side = 17 if channels == 2 else 9

            total_frames = None
            vbr = None
            try:
                f.seek(pos + 4 + side)
                tag = f.read(4)
                if tag in (b"Xing", b"Info"):
                    vbr = tag == b"Xing"
                    flags = struct.unpack(">I", f.read(4))[0]
                    if flags & 0x01:
                        total_frames = struct.unpack(">I", f.read(4))[0]
            except Exception:
                pass

            meta["sample_rate"] = sample_rate
            meta["channels"] = channels
            meta["bitrate_kbps"] = bitrate
            meta["vbr"] = bool(vbr)
            if total_frames:
                meta["duration_sec"] = round(total_frames * spf / sample_rate, 3)
            else:
                audio_bytes = max(0, size - audio_start)
                if bitrate:
                    meta["duration_sec"] = round(audio_bytes * 8 / (bitrate * 1000.0), 3)
                    meta["duration_estimated"] = True
            if meta["duration_sec"] and meta["duration_sec"] > 0:
                meta["bitrate_kbps"] = round(meta["size_bytes"] * 8 / meta["duration_sec"] / 1000, 1)
    except Exception as exc:
        meta["parse_error"] = "%s: %s" % (type(exc).__name__, exc)
    return meta


# ==========================================================================
# ISO-BMFF（M4A / M4V / MP4）
# ==========================================================================
def _boxes(f, start, end):
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        head = f.read(8)
        if len(head) < 8:
            return
        size, btype = struct.unpack(">I4s", head)
        btype = btype.decode("latin-1")
        header = 8
        if size == 1:
            ext = f.read(8)
            if len(ext) < 8:
                return
            size = struct.unpack(">Q", ext)[0]
            header = 16
        elif size == 0:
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


def _read_hdlr(f, bs, be):
    f.seek(bs + 8)
    return f.read(4).decode("latin-1").strip()


def _read_stsd(f, bs, be):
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
        f.seek(bs + 24)
        body = f.read(20)
        if len(body) >= 20:
            _, _, _, channels, _, _, _, sample_rate = struct.unpack(">HHIHHHHI", body)
            extra["channels"] = channels
            extra["sample_rate"] = sample_rate >> 16
    return codec, extra


def _iso_codec(codec):
    return {
        "mp4a": "aac", "alac": "alac", "lpcm": "pcm", "sowt": "pcm_s16le",
        "twos": "pcm_s16be", "ac-3": "ac3", "ec-3": "eac3", "opus": "opus", "fLaC": "flac",
    }.get(codec, codec)


def _probe_iso_audio(path, container):
    meta = _empty_audio(path, container)
    try:
        size = meta["size_bytes"]
        with open(path, "rb") as f:
            top = list(_boxes(f, 0, size))
            moov = next(((s, e) for t, s, e in top if t == "moov"), None)
            if moov is None:
                meta["parse_error"] = "未找到 moov 结构，可能不是标准 MP4/M4A"
                return meta
            mvhd = _find(f, moov[0], moov[1], "mvhd")
            if mvhd:
                timescale, duration = _read_mvhd(f, *mvhd)
                if timescale:
                    meta["duration_sec"] = round(duration / timescale, 3)
            for trak_s, trak_e in _find_all(f, moov[0], moov[1], "trak"):
                hdlr = _path(f, trak_s, trak_e, ["mdia", "hdlr"])
                handler = _read_hdlr(f, *hdlr) if hdlr else ""
                if handler != "soun":
                    continue
                stsd = _path(f, trak_s, trak_e, ["mdia", "minf", "stbl", "stsd"])
                codec, extra = _read_stsd(f, *stsd) if stsd else (None, {})
                meta["codec"] = _iso_codec(codec)
                meta["channels"] = extra.get("channels")
                meta["sample_rate"] = extra.get("sample_rate")
                break
            if meta["duration_sec"] and meta["duration_sec"] > 0:
                meta["bitrate_kbps"] = round(meta["size_bytes"] * 8 / meta["duration_sec"] / 1000, 1)
    except Exception as exc:
        meta["parse_error"] = "%s: %s" % (type(exc).__name__, exc)
    return meta


# ==========================================================================
# ffprobe（可选回退）
# ==========================================================================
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


def probe_audio_ffprobe(path, exe):
    cmd = [exe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or "").strip()[:400] or "ffprobe 返回非零状态")
    data = json.loads(proc.stdout or "{}")
    fmt = data.get("format", {}) or {}
    meta = _empty_audio(path, (fmt.get("format_name") or "").split(",")[0] or None)
    meta["probe_source"] = "ffprobe"
    meta["size_bytes"] = int(fmt.get("size") or _size(path))
    if fmt.get("duration"):
        meta["duration_sec"] = round(float(fmt["duration"]), 3)
    for stream in data.get("streams", []):
        if stream.get("codec_type") != "audio":
            continue
        meta["codec"] = stream.get("codec_name")
        meta["channels"] = stream.get("channels")
        meta["sample_rate"] = int(stream["sample_rate"]) if stream.get("sample_rate") else None
        break
    return meta


def probe_audio(path, ffprobe=None, force_builtin=False):
    if not os.path.isfile(path):
        return {"file": path, "kind": "audio", "probe_source": "none",
                "parse_error": "文件不存在", "size_bytes": 0, "duration_sec": None}
    ext = os.path.splitext(path)[1].lower()
    exe = None if force_builtin else find_ffprobe(ffprobe)
    if exe:
        try:
            return probe_audio_ffprobe(path, exe)
        except Exception as exc:
            fallback = probe_builtin_audio(path)
            fallback["parse_error"] = fallback["parse_error"] or ("ffprobe 失败：%s" % exc)
            return fallback
    if ext in BUILTIN_AUDIO_EXTS:
        return probe_builtin_audio(path)
    return {
        "file": path, "kind": "audio", "probe_source": "none",
        "container": ext.lstrip("."), "codec": None, "channels": None,
        "sample_rate": None, "bits_per_sample": None, "bitrate_kbps": None,
        "vbr": None, "duration_estimated": False, "duration_sec": None,
        "size_bytes": _size(path),
        "parse_error": "本机无 ffprobe，内置解析仅支持 %s" % "/".join(sorted(BUILTIN_AUDIO_EXTS)),
    }


def probe_builtin_audio(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".wav":
        return _probe_wav(path)
    if ext == ".flac":
        return _probe_flac(path)
    if ext == ".mp3":
        return _probe_mp3(path)
    if ext in (".m4a", ".mp4", ".mov", ".m4v"):
        return _probe_iso_audio(path, ext.lstrip("."))
    return {
        "file": path, "kind": "audio", "probe_source": "builtin",
        "container": ext.lstrip("."), "parse_error": "内置解析不支持该音频格式",
        "size_bytes": _size(path), "duration_sec": None, "codec": None,
        "channels": None, "sample_rate": None,
    }


# ==========================================================================
# 字幕（SRT / VTT / ASS）
# ==========================================================================
TC_RE = re.compile(
    r"(\d{1,3}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,3}):(\d{2}):(\d{2})[,.](\d{1,3})"
)
ASS_TC = re.compile(r"(\d{1,3}):(\d{2}):(\d{2})[.:](\d{1,3})")


def _read_text(path):
    with open(path, "rb") as f:
        raw = f.read()
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", "replace"), "utf-8-sig"
    if raw.startswith(b"\xff\xfe"):
        return raw.decode("utf-16", "replace"), "utf-16-le"
    if raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16", "replace"), "utf-16-be"
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode("gb18030"), "gbk"
    except UnicodeDecodeError:
        return raw.decode("utf-8", "replace"), "unknown"


def _to_sec(h, m, s, frac):
    value = int(frac)
    if len(str(frac)) == 1:
        value *= 100
    elif len(str(frac)) == 2:
        value *= 10
    return int(h) * 3600 + int(m) * 60 + int(s) + value / 1000.0


def _strip_tags(text):
    text = re.sub(r"<[^>]*>", "", text)
    text = re.sub(r"\{[^}]*\}", "", text)
    return text


def _parse_srt_vtt(text):
    cues = []
    bad = 0
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        m = TC_RE.search(line)
        if m:
            start = _to_sec(*m.group(1, 2, 3, 4))
            end = _to_sec(*m.group(5, 6, 7, 8))
            i += 1
            body = []
            while i < len(lines) and lines[i].strip() != "":
                body.append(lines[i])
                i += 1
            cues.append((start, end, "\n".join(body).strip()))
        elif "-->" in line:
            bad += 1
            i += 1
        else:
            i += 1
    return cues, bad


def _parse_ass(text):
    cues = []
    bad = 0
    in_events = False
    fmt = []
    for line in text.replace("\r\n", "\n").split("\n"):
        s = line.strip()
        if s.lower().startswith("[events]"):
            in_events = True
            continue
        if s.startswith("[") and s.endswith("]"):
            in_events = False
            continue
        if not in_events:
            continue
        if s.lower().startswith("format:"):
            fmt = [x.strip().lower() for x in s.split(":", 1)[1].split(",")]
        elif s.lower().startswith("dialogue:"):
            parts = s.split(":", 1)[1].split(",", (len(fmt) - 1) if fmt else 9)
            try:
                if fmt:
                    idx = {name: i for i, name in enumerate(fmt)}
                    st = parts[idx.get("start", 1)]
                    en = parts[idx.get("end", 2)]
                    tx = parts[idx.get("text", len(parts) - 1)]
                else:
                    st, en, tx = parts[1], parts[2], parts[-1]
            except Exception:
                bad += 1
                continue
            ms, me = ASS_TC.search(st), ASS_TC.search(en)
            if not ms or not me:
                bad += 1
                continue
            cues.append((_to_sec(*ms.group(1, 2, 3, 4)),
                         _to_sec(*me.group(1, 2, 3, 4)),
                         tx.replace("\\N", "\n").replace("\\n", "\n").strip()))
    return cues, bad


def probe_subtitle(path):
    meta = {
        "file": path,
        "kind": "subtitle",
        "format": os.path.splitext(path)[1].lstrip(".").lower(),
        "encoding": None,
        "cue_count": 0,
        "first_cue_sec": None,
        "last_cue_sec": None,
        "max_line_chars": 0,
        "max_cps": 0.0,
        "overlaps": 0,
        "out_of_order": 0,
        "unordered": 0,
        "overlong_cues": 0,
        "empty_cues": 0,
        "bad_timecodes": 0,
        "size_bytes": _size(path),
        "parse_error": None,
    }
    if not os.path.isfile(path):
        meta["parse_error"] = "文件不存在"
        return meta
    try:
        text, encoding = _read_text(path)
        meta["encoding"] = encoding
        if meta["format"] in ("ass", "ssa"):
            cues, bad = _parse_ass(text)
        else:
            cues, bad = _parse_srt_vtt(text)
        meta["bad_timecodes"] = bad
        meta["cue_count"] = len(cues)
        if not cues:
            meta["parse_error"] = "未解析到任何字幕条目（0 条）"
            return meta
        starts = [c[0] for c in cues]
        ends = [c[1] for c in cues]
        meta["first_cue_sec"] = round(min(starts), 3)
        meta["last_cue_sec"] = round(max(ends), 3)
        meta["overlaps"] = sum(1 for a, b in zip(cues, cues[1:]) if b[0] < a[1] - 0.001)
        meta["unordered"] = sum(1 for a, b in zip(cues, cues[1:]) if b[0] < a[0] - 0.001)
        meta["out_of_order"] = sum(1 for s, e, _ in cues if e <= s)
        meta["overlong_cues"] = sum(1 for s, e, _ in cues if e - s > 12)
        max_line = 0
        max_cps = 0.0
        empty = 0
        for s, e, t in cues:
            plain = _strip_tags(t)
            if not plain.strip():
                empty += 1
            for ln in plain.split("\n"):
                max_line = max(max_line, len(ln.strip()))
            dur = max(0.001, e - s)
            max_cps = max(max_cps, len(plain) / dur)
        meta["max_line_chars"] = max_line
        meta["max_cps"] = round(max_cps, 1)
        meta["empty_cues"] = empty
    except Exception as exc:
        meta["parse_error"] = "%s: %s" % (type(exc).__name__, exc)
    return meta


# ==========================================================================
# 统一入口
# ==========================================================================
def probe(path, ffprobe=None, force_builtin=False):
    kind = kind_of(path)
    if kind == "subtitle":
        return probe_subtitle(path)
    if kind == "audio":
        return probe_audio(path, ffprobe=ffprobe, force_builtin=force_builtin)
    return {"file": path, "kind": "other", "parse_error": "不支持的文件类型", "size_bytes": _size(path)}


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
    # 解析失败写在 json 的 parse_error 里，不用退出码表达，避免被误判为脚本崩溃
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
