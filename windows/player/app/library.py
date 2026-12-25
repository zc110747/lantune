"""Private music library: folders, audio files, metadata overrides and caches.

Port of the Android MusicLibrary (SAF replaced by local paths). Everything lives under
<data_dir>/music; metadata overrides live in <data_dir>/meta.json keyed by the relative
POSIX path so renaming / folder-renaming can migrate them together with lyric, cover and
playlist records.
"""
from __future__ import annotations

import os
import shutil
import threading
import time
from pathlib import Path

from . import covers, lyrics_repo, paths, playlists, tags, title_parser
from .models import FolderInfo, ImportResult, ImportSource, Track
from .util import read_json, write_json

SUPPORTED_EXT = (".mp3", ".wav", ".flac")
_INVALID_FS = '\\/:*?"<>|\x00-\x1f'
_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

_lock = threading.RLock()
_info_cache: dict[tuple, tags.AudioInfo] = {}


# ------------------------------------------------------------------ paths

def music_dir() -> Path:
    d = paths.music_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


def is_supported(name: str | None) -> bool:
    return bool(name) and name.lower().endswith(SUPPORTED_EXT)


def clean_rel(rel: str | None) -> str:
    if not rel:
        return ""
    parts = []
    for part in str(rel).replace("\\", "/").split("/"):
        if not part or part in (".", ".."):
            continue
        parts.append(part)
    return "/".join(parts)


def rel_key(file: str | os.PathLike) -> str:
    root = str(music_dir().resolve()).replace("\\", "/").rstrip("/")
    p = Path(file)
    try:
        resolved = str(p.resolve()).replace("\\", "/")
    except Exception:
        resolved = str(p.absolute()).replace("\\", "/")
    if resolved.startswith(root + "/"):
        return resolved[len(root) + 1:]
    return clean_rel(resolved)


def folder_dir(folder: str | None) -> Path:
    rel = clean_rel(folder)
    return music_dir() / rel if rel else music_dir()


def parent_of(folder: str | None) -> str:
    f = clean_rel(folder)
    if not f:
        return ""
    return f.rsplit("/", 1)[0] if "/" in f else ""


def base_name(folder: str | None) -> str:
    f = clean_rel(folder)
    return f.rsplit("/", 1)[-1] if f else ""


def folder_of_path(path: str | os.PathLike) -> str:
    root = music_dir().resolve()
    p = Path(path).resolve()
    parent = p.parent
    if parent == root:
        return ""
    try:
        rel = parent.relative_to(root)
    except ValueError:
        return ""
    return "" if str(rel) == "." else rel.as_posix()


# ------------------------------------------------------------- sanitizing

def sanitize_title(title: str | None) -> str:
    import re
    s = re.sub("[" + _INVALID_FS + "]", "_", title or "").strip()
    while s.startswith("."):
        s = s[1:].strip()
    if len(s) > 100:
        s = s[:100].strip()
    if s.upper() in _RESERVED:
        s += "_"
    return s


def sanitize(name: str | None) -> str:
    import re
    s = re.sub("[" + _INVALID_FS + "]", "_", name or "").strip()
    if not s:
        s = "track_%d.mp3" % int(time.time() * 1000)
    if len(s) > 100:
        dot = s.rfind(".")
        ext = s[dot:] if (dot > 0 and len(s) - dot <= 6) else ""
        s = s[:100 - len(ext)] + ext
    return s


def stem_of(name: str) -> str:
    s = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    dot = s.rfind(".")
    return s[:dot] if dot > 0 else s


def extension_of(name: str) -> str:
    dot = (name or "").rfind(".")
    return name[dot:] if (dot > 0 and len(name) - dot <= 6) else ""


def unique_target(directory: Path, name: str) -> Path:
    f = directory / name
    if not f.exists() and not f.name.startswith(".trash"):
        return f
    dot = name.rfind(".")
    stem = name[:dot] if dot > 0 else name
    ext = name[dot:] if dot > 0 else ""
    for i in range(2, 1000):
        cand = directory / ("%s (%d)%s" % (stem, i, ext))
        if not cand.exists():
            return cand
    return directory / ("%d%s" % (int(time.time() * 1000), ext))


# --------------------------------------------------------------- metadata

def _meta_path() -> Path:
    return paths.meta_file()


def _load_meta() -> dict:
    data = read_json(_meta_path(), {})
    if not isinstance(data, dict):
        data = {}
    tracks = data.get("tracks")
    if not isinstance(tracks, dict):
        tracks = {}
    return {"tracks": tracks}


def _save_meta(data: dict) -> None:
    write_json(_meta_path(), data)


def get_meta(rel: str) -> dict:
    with _lock:
        entry = _load_meta()["tracks"].get(rel)
        return dict(entry) if isinstance(entry, dict) else {}


def set_track_meta(file: str | os.PathLike, display_title: str | None,
                   song_title: str | None, artist: str | None) -> None:
    rel = rel_key(file)
    with _lock:
        data = _load_meta()
        entry = dict(data["tracks"].get(rel) or {})
        for field, value in (("display", display_title), ("songTitle", song_title), ("artist", artist)):
            v = (value or "").strip()
            if v:
                entry[field] = v
            else:
                entry.pop(field, None)
        if entry:
            data["tracks"][rel] = entry
        else:
            data["tracks"].pop(rel, None)
        _save_meta(data)


def _remove_meta(rel: str) -> None:
    with _lock:
        data = _load_meta()
        if rel in data["tracks"]:
            data["tracks"].pop(rel, None)
            _save_meta(data)


def _migrate_meta(old_rel: str, new_rel: str) -> None:
    if not old_rel or not new_rel or old_rel == new_rel:
        return
    with _lock:
        data = _load_meta()
        entry = data["tracks"].pop(old_rel, None)
        if entry:
            data["tracks"][new_rel] = entry
            _save_meta(data)


# ---------------------------------------------------------------- reading

def _cached_info(file: Path) -> tags.AudioInfo:
    key = None
    try:
        st = file.stat()
        key = (str(file), st.st_mtime_ns, st.st_size)
    except OSError:
        pass
    if key is not None:
        with _lock:
            hit = _info_cache.get(key)
            if hit is not None:
                return hit
    info = tags.read_audio_info(file)
    if key is not None:
        with _lock:
            _info_cache[key] = info
    return info


def read_track(file: str | os.PathLike, apply_override: bool = True) -> Track:
    p = Path(file)
    info = _cached_info(p)
    title = info.title.strip() if info.title else ""
    artist = info.artist.strip() if info.artist else ""
    song_title = title
    if not title:
        title = stem_of(p.name)
    if not artist:
        artist = "未知歌手"
    t = Track(path=str(p), title=title, artist=artist, song_title=song_title, duration_ms=info.duration_ms)
    if apply_override:
        meta = get_meta(rel_key(p))
        if meta.get("display"):
            t.title = meta["display"]
        if meta.get("songTitle"):
            t.song_title = meta["songTitle"]
        if meta.get("artist"):
            t.artist = meta["artist"]
    return t


def read_track_at(rel: str) -> Track | None:
    rel = clean_rel(rel)
    if not rel:
        return None
    f = music_dir() / rel
    if not f.is_file() or not is_supported(f.name):
        return None
    return read_track(f)


def _audio_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    files = [p for p in directory.iterdir() if p.is_file() and is_supported(p.name)]
    files.sort(key=lambda p: (p.stat().st_mtime_ns, p.name.casefold()))
    return files


def load(folder: str | None = "") -> list[Track]:
    d = folder_dir(folder)
    return [read_track(p) for p in _audio_files(d)]


def load_all() -> list[Track]:
    out = load("")
    for f in all_folders():
        try:
            out.extend(load(f.path))
        except OSError:
            continue
    return out


# ---------------------------------------------------------------- folders

def list_folders(parent: str | None = "") -> list[FolderInfo]:
    parent_rel = clean_rel(parent)
    root = folder_dir(parent_rel)
    out: list[FolderInfo] = []
    if not root.is_dir():
        return out
    for d in root.iterdir():
        if not d.is_dir() or d.name.startswith("."):
            continue
        path = d.name if not parent_rel else parent_rel + "/" + d.name
        count = len(_audio_files(d))
        sub = sum(1 for x in d.iterdir() if x.is_dir() and not x.name.startswith("."))
        out.append(FolderInfo(path=path, name=d.name, count=count, sub_count=sub))
    out.sort(key=lambda f: f.name.casefold())
    return out


def all_folders() -> list[FolderInfo]:
    out: list[FolderInfo] = []

    def collect(parent: str, depth: int) -> None:
        if depth > 16:
            return
        for f in list_folders(parent):
            out.append(FolderInfo(path=f.path, name=f.name, count=f.count,
                                  sub_count=f.sub_count, depth=depth))
            collect(f.path, depth + 1)

    collect("", 0)
    return out


def create_folder(parent: str | None, raw_name: str) -> Path:
    name = sanitize_title(raw_name)
    if not name:
        raise OSError("目录名不能为空")
    parent_dir = folder_dir(parent)
    if not parent_dir.is_dir():
        raise OSError("上级目录不存在")
    target = parent_dir / name
    if target.exists():
        raise OSError("目录已存在")
    try:
        target.mkdir(parents=True)
    except OSError as exc:
        raise OSError("创建目录失败") from exc
    return target


def _collect_rel_files(directory: Path) -> list[str]:
    out: list[str] = []
    for base, _dirs, files in os.walk(directory):
        for name in files:
            out.append(rel_key(Path(base) / name))
    return out


def migrate_track_records(old_path: str | os.PathLike, new_path: str | os.PathLike) -> None:
    """Move metadata / lyrics / cover / playlist references after a rename or move."""
    old_rel, new_rel = rel_key(old_path), rel_key(new_path)
    if not old_rel or not new_rel or old_rel == new_rel:
        return
    _migrate_meta(old_rel, new_rel)
    lyrics_repo.migrate_cache(Path(old_path), Path(new_path))
    covers.migrate_cache(Path(old_path), Path(new_path))
    playlists.migrate_track(old_rel, new_rel)


def rename_folder(folder: str, raw_name: str) -> str:
    folder = clean_rel(folder)
    if not folder:
        raise OSError("不能重命名根目录")
    name = sanitize_title(raw_name)
    if not name:
        raise OSError("目录名不能为空")
    src = folder_dir(folder)
    if not src.is_dir():
        raise OSError("目录不存在")
    parent = parent_of(folder)
    new_prefix = name if not parent else parent + "/" + name
    if new_prefix == folder:
        return new_prefix
    target = folder_dir(parent) / name
    if target.exists():
        raise OSError("同名目录已存在")
    rels = _collect_rel_files(src)
    try:
        src.rename(target)
    except OSError as exc:
        raise OSError("无法重命名目录") from exc
    from_prefix = folder + "/"
    for old_rel in rels:
        if old_rel.startswith(from_prefix):
            new_rel = new_prefix + "/" + old_rel[len(from_prefix):]
            old_path = music_dir() / old_rel
            new_path = music_dir() / new_rel
            _migrate_meta(old_rel, new_rel)
            lyrics_repo.migrate_cache(old_path, new_path)
            covers.migrate_cache(old_path, new_path)
            playlists.migrate_track(old_rel, new_rel)
    return new_prefix


def delete_folder(folder: str) -> None:
    folder = clean_rel(folder)
    if not folder:
        raise OSError("不能删除根目录")
    d = folder_dir(folder)
    if not d.is_dir():
        raise OSError("目录不存在")
    if any(d.iterdir()):
        raise OSError("目录内还有歌曲或子目录，请先移出")
    try:
        d.rmdir()
    except OSError as exc:
        raise OSError("删除目录失败") from exc


# ---------------------------------------------------------------- import

def inspect_source(src_path: str | os.PathLike) -> ImportSource:
    p = Path(src_path)
    ext = extension_of(p.name).lstrip(".").upper()
    stem = stem_of(p.name)
    size = 0
    try:
        size = p.stat().st_size
    except OSError:
        pass
    info = tags.read_audio_info(p)
    parsed = title_parser.parse(stem)
    has_title = bool(info.title.strip())
    has_artist = bool(info.artist.strip())
    return ImportSource(
        src_path=str(p), name=p.name,
        display_title=info.title.strip() if has_title else stem,
        song_title=info.title.strip() if has_title else parsed.title,
        artist=info.artist.strip() if has_artist else parsed.artist,
        format=ext, size=size, duration_ms=info.duration_ms,
    )


def import_sources(sources: list[ImportSource], progress=None) -> ImportResult:
    res = ImportResult()
    dest_dir = music_dir()
    total = len(sources)
    for idx, src in enumerate(sources, start=1):
        if progress:
            try:
                progress(idx, total, src.name)
            except Exception:
                pass
        if not is_supported(src.name):
            res.skipped += 1
            continue
        try:
            src_path = Path(src.src_path)
            safe = sanitize(src.name)
            existing = dest_dir / safe
            try:
                src_size = src_path.stat().st_size
            except OSError:
                res.failed += 1
                res.errors.append("%s：源文件不存在" % src.name)
                continue
            if existing.exists() and existing.stat().st_size == src_size:
                res.skipped += 1
                continue
            target = unique_target(dest_dir, safe)
            shutil.copyfile(src_path, target)
            if target.stat().st_size <= 0:
                target.unlink(missing_ok=True)
                res.failed += 1
                continue
            ts = time.time() + res.imported * 0.01
            os.utime(target, (ts, ts))
            set_track_meta(target, src.display_title, src.song_title, src.artist)
            res.imported += 1
        except Exception as exc:  # noqa: BLE001
            res.failed += 1
            res.errors.append("%s：%s" % (src.name, exc))
    return res


# ------------------------------------------------------- rename / delete / move

def rename(track: Track, new_title: str) -> None:
    display = sanitize_title(new_title)
    if not display:
        raise OSError("名称不能为空")
    old = Path(track.path)
    if not old.is_file():
        raise OSError("原文件不存在")
    ext = extension_of(old.name)
    safe = sanitize(display + ext)
    if display == track.title and safe == old.name:
        return
    if safe == old.name:
        target = old
    else:
        parent = old.parent if old.parent else music_dir()
        target = unique_target(parent, safe)
    old_rel, new_rel = rel_key(old), rel_key(target)
    # Capture the effective metadata before keys move.
    cur = read_track(old, apply_override=True)
    if target.absolute() != old.absolute():
        try:
            old.rename(target)
        except OSError as exc:
            raise OSError("无法重命名文件") from exc
        migrate_track_records(old, target)
    with _lock:
        data = _load_meta()
        entry = {}
        if cur.song_title:
            entry["songTitle"] = cur.song_title
        if cur.artist and cur.artist != "未知歌手":
            entry["artist"] = cur.artist
        entry["display"] = display
        data["tracks"][new_rel] = entry
        data["tracks"].pop(old_rel, None)
        _save_meta(data)
    track.title = display
    track.path = str(target)
    if not track.song_title:
        track.song_title = cur.song_title


def delete(track: Track) -> bool:
    f = Path(track.path)
    rel = rel_key(f)
    try:
        if f.exists():
            f.unlink()
    except OSError:
        return False
    lyrics_repo.remove_cache(f)
    covers.remove_cache(f)
    playlists.remove_track_everywhere(rel)
    _remove_meta(rel)
    with _lock:
        _info_cache.clear()
    return True


def move_tracks(tracks: list[Track], target_folder: str) -> ImportResult:
    dest = folder_dir(target_folder)
    if not dest.is_dir():
        raise OSError("目标目录不存在")
    res = ImportResult()
    for t in tracks:
        old = Path(t.path)
        if not old.is_file():
            res.failed += 1
            continue
        if old.parent.absolute() == dest.absolute():
            res.skipped += 1
            continue
        target = unique_target(dest, sanitize(old.name))
        try:
            old.rename(target)
        except OSError:
            res.failed += 1
            continue
        migrate_track_records(old, target)
        t.path = str(target)
        res.imported += 1
    return res


# ------------------------------------------------------------------ clear

def _delete_children(directory: Path) -> None:
    if not directory.is_dir():
        return
    for child in list(directory.iterdir()):
        if child.is_dir():
            shutil.rmtree(child, ignore_errors=True)
        else:
            try:
                child.unlink()
            except OSError:
                pass


def clear() -> None:
    _delete_children(music_dir())
    with _lock:
        _info_cache.clear()
        try:
            _meta_path().unlink(missing_ok=True)
        except OSError:
            pass
    lyrics_repo.clear_all()
    covers.clear_all()
    playlists.clear_all()
