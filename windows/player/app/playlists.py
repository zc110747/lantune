"""Favorites ("我喜欢"), fixed "最近播放" and user playlists in <data>/playlists.json.

Tracks are referenced by relative path under the music root. Same JSON shape as the
Android app: favorites[], recent[], playlists[{id, name, tracks[]}].
"""
from __future__ import annotations

import threading
import time

from . import paths
from .models import PlaylistInfo, Track
from .util import read_json, write_json

FAV_ID = "__fav__"
FAV_NAME = "我喜欢"
RECENT_ID = "__recent__"
RECENT_NAME = "最近播放"
RECENT_LIMIT = 20

_lock = threading.RLock()


def _rel_of(path: str) -> str:
    from . import library  # lazy import to avoid a cycle
    return library.rel_key(path)


def _read() -> dict:
    data = read_json(paths.playlists_file(), {})
    if not isinstance(data, dict):
        data = {}
    out = {
        "favorites": _strings(data.get("favorites")),
        "recent": _strings(data.get("recent")),
        "playlists": [],
    }
    for p in data.get("playlists") or []:
        if isinstance(p, dict) and p.get("id"):
            out["playlists"].append({
                "id": str(p.get("id")),
                "name": str(p.get("name") or "歌单"),
                "tracks": _strings(p.get("tracks")),
            })
    return out


def _strings(value) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(x) for x in value if isinstance(x, str) and x]


def _write(root: dict) -> None:
    write_json(paths.playlists_file(), root)


def _find(root: dict, pid: str) -> dict | None:
    for p in root["playlists"]:
        if p["id"] == pid:
            return p
    return None


def _rels_of(root: dict, pid: str) -> list[str]:
    if pid == FAV_ID:
        return list(root["favorites"])
    if pid == RECENT_ID:
        return list(root["recent"])
    p = _find(root, pid)
    return list(p["tracks"]) if p else []


def _put_rels(root: dict, pid: str, rels: list[str]) -> None:
    if pid == FAV_ID:
        root["favorites"] = rels
    elif pid == RECENT_ID:
        root["recent"] = rels
    else:
        p = _find(root, pid)
        if p is not None:
            p["tracks"] = rels


# ------------------------------------------------------------------ queries

def list_infos() -> list[PlaylistInfo]:
    with _lock:
        root = _read()
    out = [
        PlaylistInfo(FAV_ID, FAV_NAME, len(root["favorites"]), favorite=True, recent=False),
        PlaylistInfo(RECENT_ID, RECENT_NAME, len(root["recent"]), favorite=False, recent=True),
    ]
    for p in root["playlists"]:
        out.append(PlaylistInfo(p["id"], p["name"], len(p["tracks"])))
    return out


def name_of(pid: str) -> str:
    if pid == FAV_ID:
        return FAV_NAME
    if pid == RECENT_ID:
        return RECENT_NAME
    with _lock:
        p = _find(_read(), pid)
    return p["name"] if p else "歌单"


def load_tracks(pid: str) -> list[Track]:
    from . import library  # lazy
    with _lock:
        rels = _rels_of(_read(), pid)
    out: list[Track] = []
    seen: set[str] = set()
    for rel in rels:
        if rel in seen:
            continue
        seen.add(rel)
        t = library.read_track_at(rel)
        if t is not None:
            out.append(t)
    return out


def is_favorite(track: Track | None) -> bool:
    if track is None or not track.path:
        return False
    rel = _rel_of(track.path)
    with _lock:
        return rel in _read()["favorites"]


# ----------------------------------------------------------------- mutations

def toggle_favorite(track: Track | None) -> bool:
    """Toggle the track in 我喜欢; returns True when added."""
    if track is None or not track.path:
        return False
    rel = _rel_of(track.path)
    with _lock:
        root = _read()
        favs = root["favorites"]
        if rel in favs:
            favs = [r for r in favs if r != rel]
            added = False
        else:
            favs.append(rel)
            added = True
        root["favorites"] = favs
        _write(root)
    return added


def create(raw_name: str) -> str | None:
    name = (raw_name or "").strip()
    if not name or len(name) > 40:
        return None
    with _lock:
        root = _read()
        if any(p["name"] == name for p in root["playlists"]):
            return None
        pid = "p%d" % int(time.time() * 1000)
        while _find(root, pid) is not None:
            pid += "x"
        root["playlists"].append({"id": pid, "name": name, "tracks": []})
        _write(root)
    return pid


def add_to_playlist(pid: str, tracks: list[Track]) -> int:
    if not tracks or pid == RECENT_ID:
        return 0
    with _lock:
        root = _read()
        if pid != FAV_ID and _find(root, pid) is None:
            return 0
        rels = []
        seen: set[str] = set()
        for r in _rels_of(root, pid):
            if r not in seen:
                seen.add(r)
                rels.append(r)
        added = 0
        for t in tracks:
            if t is None or not t.path:
                continue
            rel = _rel_of(t.path)
            if rel and rel not in seen:
                seen.add(rel)
                rels.append(rel)
                added += 1
        if added:
            _put_rels(root, pid, rels)
            _write(root)
    return added


def record_recent(track: Track | None) -> None:
    if track is None or not track.path:
        return
    rel = _rel_of(track.path)
    if not rel:
        return
    with _lock:
        root = _read()
        recent = [r for r in root["recent"] if r != rel]
        recent.insert(0, rel)
        root["recent"] = recent[:RECENT_LIMIT]
        _write(root)


def remove_from_playlist(pid: str, track: Track) -> bool:
    rel = _rel_of(track.path)
    with _lock:
        root = _read()
        rels = _rels_of(root, pid)
        if rel not in rels:
            return False
        rels = [r for r in rels if r != rel]
        _put_rels(root, pid, rels)
        _write(root)
    return True


def rename(pid: str, raw_name: str) -> bool:
    if pid in (FAV_ID, RECENT_ID):
        return False
    name = (raw_name or "").strip()
    if not name or len(name) > 40:
        return False
    with _lock:
        root = _read()
        if any(p["name"] == name and p["id"] != pid for p in root["playlists"]):
            return False
        p = _find(root, pid)
        if p is None:
            return False
        p["name"] = name
        _write(root)
    return True


def delete(pid: str) -> bool:
    if pid in (FAV_ID, RECENT_ID):
        return False
    with _lock:
        root = _read()
        before = len(root["playlists"])
        root["playlists"] = [p for p in root["playlists"] if p["id"] != pid]
        if len(root["playlists"]) == before:
            return False
        _write(root)
    return True


def clear_playlist(pid: str) -> None:
    with _lock:
        root = _read()
        _put_rels(root, pid, [])
        _write(root)


# ------------------------------------------------------------- maintenance

def remove_track_everywhere(rel: str) -> None:
    with _lock:
        root = _read()
        root["favorites"] = [r for r in root["favorites"] if r != rel]
        root["recent"] = [r for r in root["recent"] if r != rel]
        for p in root["playlists"]:
            p["tracks"] = [r for r in p["tracks"] if r != rel]
        _write(root)


def migrate_track(old_rel: str, new_rel: str) -> None:
    if not old_rel or not new_rel or old_rel == new_rel:
        return
    with _lock:
        root = _read()
        root["favorites"] = [new_rel if r == old_rel else r for r in root["favorites"]]
        recent = [new_rel if r == old_rel else r for r in root["recent"]]
        # Keep deduped order if migration collides with an existing entry.
        seen: set[str] = set()
        root["recent"] = [r for r in recent if not (r in seen or seen.add(r))]
        for p in root["playlists"]:
            moved = [new_rel if r == old_rel else r for r in p["tracks"]]
            seen = set()
            p["tracks"] = [r for r in moved if not (r in seen or seen.add(r))]
        _write(root)


def migrate_prefix(old_prefix: str, new_prefix: str) -> None:
    if not old_prefix or not new_prefix or old_prefix == new_prefix:
        return
    pre = old_prefix + "/"
    with _lock:
        root = _read()

        def fix(r: str) -> str:
            return new_prefix + "/" + r[len(pre):] if r.startswith(pre) else r

        root["favorites"] = [fix(r) for r in root["favorites"]]
        root["recent"] = [fix(r) for r in root["recent"]]
        for p in root["playlists"]:
            p["tracks"] = [fix(r) for r in p["tracks"]]
        _write(root)


def clear_all() -> None:
    try:
        paths.playlists_file().unlink(missing_ok=True)
    except OSError:
        pass
