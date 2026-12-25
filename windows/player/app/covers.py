"""Cover cache: filesDir/covers/<sha1(relative audio path)>.

Link imports store the Bilibili cover here; embedded artwork of local files is extracted
on demand with ffmpeg and cached the same way. Rename / delete / folder-rename keep the
cache in sync through library hooks.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from . import paths
from .util import sha1, write_bytes_atomic


def _rel_of(path: str | os.PathLike) -> str:
    from . import library  # lazy import to avoid a cycle
    return library.rel_key(path)


def cover_file_for_path(path: str | os.PathLike) -> Path:
    return paths.covers_dir() / sha1(_rel_of(path))


def save(path: str | os.PathLike, data: bytes | None) -> bool:
    if not data or len(data) < 128:
        return False
    return write_bytes_atomic(cover_file_for_path(path), data)


def load(path: str | os.PathLike) -> bytes | None:
    f = cover_file_for_path(path)
    try:
        if f.is_file() and f.stat().st_size > 0:
            return f.read_bytes()
    except OSError:
        pass
    return None


def remove_cache(path: str | os.PathLike) -> None:
    try:
        cover_file_for_path(path).unlink(missing_ok=True)
    except OSError:
        pass


def migrate_cache(old_path: str | os.PathLike, new_path: str | os.PathLike) -> None:
    old_rel, new_rel = _rel_of(old_path), _rel_of(new_path)
    if not old_rel or not new_rel or old_rel == new_rel:
        return
    old_file = paths.covers_dir() / sha1(old_rel)
    new_file = paths.covers_dir() / sha1(new_rel)
    if old_file.absolute() == new_file.absolute() or not old_file.is_file():
        return
    try:
        new_file.unlink(missing_ok=True)
        os.replace(old_file, new_file)
    except OSError:
        pass


def clear_all() -> None:
    d = paths.covers_dir()
    try:
        for f in d.iterdir():
            if f.is_file() or f.is_symlink():
                try:
                    f.unlink()
                except OSError:
                    pass
    except OSError:
        pass


def extract_embedded(path: str | os.PathLike) -> bytes | None:
    """Extract embedded artwork (ID3 APIC / FLAC PICTURE) via ffmpeg; None when absent."""
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        flags = 0
    cmd = [
        str(paths.ffmpeg()), "-v", "error", "-i", str(path),
        "-map", "0:v:0", "-an", "-c:v", "copy", "-f", "image2pipe", "pipe:1",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=20, creationflags=flags)
    except Exception:
        return None
    data = proc.stdout
    if proc.returncode != 0 or len(data) < 128:
        return None
    return data
