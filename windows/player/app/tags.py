"""Audio metadata helpers: ffprobe reader + WAV LIST/INFO writer.

WAV files created by link import carry a RIFF LIST/INFO chunk (INAM title, IART artist,
UTF-8 + NUL) appended after the PCM data, mirroring the Android WavTranscoder. MP3 files
are tagged by ffmpeg (ID3v2.3 TIT2 / TPE1).
"""
from __future__ import annotations

import json
import os
import struct
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import paths


@dataclass
class AudioInfo:
    duration_ms: int = 0
    title: str = ""
    artist: str = ""


def _creationflags() -> int:
    if os.name == "nt":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return 0


def _tag(tags: dict | None, name: str) -> str:
    if not isinstance(tags, dict):
        return ""
    low = name.lower()
    for k, v in tags.items():
        if str(k).lower() == low and v is not None:
            s = str(v).strip()
            if s:
                return s
    return ""


def ffprobe_info(path: str | os.PathLike) -> AudioInfo:
    """Read duration and title/artist through the bundled ffprobe; never raises."""
    info = AudioInfo()
    try:
        cmd = [
            str(paths.ffprobe()), "-v", "error",
            "-print_format", "json", "-show_format", "-show_streams", str(path),
        ]
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=25, creationflags=_creationflags(),
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return info
        data = json.loads(proc.stdout)
    except Exception:
        return info
    fmt = data.get("format") or {}
    try:
        dur = float(fmt.get("duration") or 0.0)
        if dur > 0:
            info.duration_ms = int(round(dur * 1000.0))
    except Exception:
        pass
    tags = fmt.get("tags") or {}
    info.title = _tag(tags, "title")
    info.artist = _tag(tags, "artist")
    if not info.title or not info.artist:
        for stream in data.get("streams") or []:
            st = stream.get("tags") or {}
            if not info.title:
                info.title = _tag(st, "title")
            if not info.artist:
                info.artist = _tag(st, "artist")
            if info.title and info.artist:
                break
    return info


def _decode_text(raw: bytes) -> str:
    raw = raw.rstrip(b"\x00")
    if not raw:
        return ""
    try:
        return raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        return raw.decode("gb18030", errors="replace").strip()


def read_wav_info(path: str | os.PathLike) -> AudioInfo:
    """Parse a RIFF/WAVE header: duration from fmt/data and LIST/INFO INAM/IART."""
    info = AudioInfo()
    try:
        with open(path, "rb") as fh:
            head = fh.read(12)
            if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
                return info
            file_size = os.fstat(fh.fileno()).st_size
            byte_rate = 0
            data_size = 0
            pos = 12
            while pos + 8 <= file_size:
                fh.seek(pos)
                ch = fh.read(8)
                if len(ch) < 8:
                    break
                cid = ch[:4]
                size = struct.unpack("<I", ch[4:8])[0]
                if cid == b"fmt " and size >= 12:
                    fmt = fh.read(min(size, 16))
                    if len(fmt) >= 12:
                        byte_rate = struct.unpack("<I", fmt[8:12])[0]
                elif cid == b"data":
                    data_size = size
                elif cid == b"LIST" and size >= 4:
                    payload = fh.read(min(size, 1 << 20))
                    if payload[:4] == b"INFO":
                        off = 4
                        while off + 8 <= len(payload):
                            sid = payload[off:off + 4]
                            ssize = struct.unpack("<I", payload[off + 4:off + 8])[0]
                            off += 8
                            val = payload[off:off + ssize]
                            off += ssize + (ssize & 1)
                            if sid == b"INAM" and not info.title:
                                info.title = _decode_text(val)
                            elif sid == b"IART" and not info.artist:
                                info.artist = _decode_text(val)
                pos += 8 + size + (size & 1)
            if byte_rate > 0 and data_size > 0:
                info.duration_ms = int(round(data_size * 1000.0 / byte_rate))
    except Exception:
        return info
    return info


def read_audio_info(path: str | os.PathLike) -> AudioInfo:
    info = ffprobe_info(path)
    if str(path).lower().endswith(".wav"):
        wav = read_wav_info(path)
        if wav.duration_ms > 0 and info.duration_ms <= 0:
            info.duration_ms = wav.duration_ms
        # ffprobe may mis-decode UTF-8 INFO tags; our parser is authoritative for WAV.
        if wav.title:
            info.title = wav.title
        if wav.artist:
            info.artist = wav.artist
    return info


def write_wav_info(path: str | os.PathLike, title: str, artist: str) -> int:
    """Append a LIST/INFO chunk (INAM / IART) and patch the RIFF size. Returns bytes appended."""
    fields: list[tuple[bytes, str]] = []
    if title and title.strip():
        fields.append((b"INAM", title.strip()))
    if artist and artist.strip():
        fields.append((b"IART", artist.strip()))
    if not fields:
        return 0
    info = bytearray()
    for sid, value in fields:
        data = value.encode("utf-8") + b"\x00"
        if len(data) & 1:
            data += b"\x00"
        info += sid + struct.pack("<I", len(data)) + data
    chunk_payload = b"INFO" + bytes(info)
    chunk = b"LIST" + struct.pack("<I", len(chunk_payload)) + chunk_payload
    if len(chunk_payload) & 1:
        chunk += b"\x00"
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "ab") as fh:
        fh.write(chunk)
    total = p.stat().st_size
    riff_size = total - 8
    if riff_size <= 0xFFFFFFFF:
        with open(p, "r+b") as fh:
            fh.seek(4)
            fh.write(struct.pack("<I", riff_size))
    return len(chunk)
