"""Online lyrics lookup (Netease Cloud Music search + LRC API) with local cache.

Port of the Android LyricsRepository. Cache files live in <data>/lyrics/<sha1(rel)>.json
and store the selected candidate index, manual offsetMs and every candidate (including
fetched LRC). Offline means "do not search" while cached lyrics keep working.
"""
from __future__ import annotations

import json
import re
import socket
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from . import lyrics, paths, title_parser
from .models import Track
from .util import read_json, sha1, write_json

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
REFERER = "https://music.163.com/"
SEARCH_URL = "https://music.163.com/api/search/get/web?s="
LYRIC_URL = "https://music.163.com/api/song/lyric?id="
MAX_CANDIDATES = 8
MAX_LYRIC_TRIES = 5
MIN_SCORE = 40

_online_cache: tuple[float, bool] | None = None
_online_lock = threading.Lock()


@dataclass
class Candidate:
    id: int = 0
    name: str = ""
    artist: str = ""
    album: str = ""
    duration_ms: int = 0
    lrc: str = ""


@dataclass
class Cached:
    selected: int = 0
    offset_ms: int = 0
    candidates: list[Candidate] = field(default_factory=list)


def is_online() -> bool:
    """Desktop connectivity probe; cached for 5 s. Offline -> skip online searches."""
    import os
    if os.environ.get("MUSICPLAYER_FORCE_ONLINE") == "1":
        return True
    if os.environ.get("MUSICPLAYER_OFFLINE") == "1":
        return False
    global _online_cache
    now = time.monotonic()
    with _online_lock:
        if _online_cache is not None and now - _online_cache[0] < 5.0:
            return _online_cache[1]
    ok = False
    try:
        with socket.create_connection(("music.163.com", 443), timeout=1.2):
            ok = True
    except OSError:
        ok = False
    with _online_lock:
        _online_cache = (now, ok)
    return ok


# ------------------------------------------------------------------- cache

def cache_file(audio: str | Path) -> Path:
    from . import library  # lazy
    rel = library.rel_key(audio)
    return paths.lyrics_dir() / (sha1(rel) + ".json")


def load_cache(track: Track | None) -> Cached | None:
    if track is None or not track.path:
        return None
    f = cache_file(track.path)
    if not f.is_file():
        return None
    try:
        root = json.loads(f.read_text(encoding="utf-8"))
        cached = Cached(selected=int(root.get("selected", 0)), offset_ms=int(root.get("offsetMs", 0) or 0))
        for o in root.get("candidates") or []:
            if not isinstance(o, dict):
                continue
            cached.candidates.append(Candidate(
                id=int(o.get("id", 0) or 0), name=str(o.get("name", "") or ""),
                artist=str(o.get("artist", "") or ""), album=str(o.get("album", "") or ""),
                duration_ms=int(o.get("durationMs", 0) or 0), lrc=str(o.get("lrc", "") or ""),
            ))
        if not cached.candidates or not (0 <= cached.selected < len(cached.candidates)):
            return None
        lrc = cached.candidates[cached.selected].lrc
        if not lrc.strip() or lyrics.parse(lrc).is_empty():
            return None
        return cached
    except Exception:
        try:
            f.unlink(missing_ok=True)
        except OSError:
            pass
        return None


def save_cache(track: Track, cached: Cached) -> bool:
    if track is None or not track.path or cached is None:
        return False
    root = {
        "selected": cached.selected,
        "offsetMs": int(cached.offset_ms),
        "candidates": [{
            "id": c.id, "name": c.name, "artist": c.artist, "album": c.album,
            "durationMs": c.duration_ms, "lrc": c.lrc,
        } for c in cached.candidates],
    }
    return write_json(cache_file(track.path), root)


def save_offset(track: Track, cached: Cached, offset_ms: int) -> bool:
    if track is None or cached is None or not track.path:
        return False
    cached.offset_ms = int(offset_ms)
    return save_cache(track, cached)


def remove_cache(audio: str | Path | None) -> None:
    if not audio:
        return
    try:
        cache_file(audio).unlink(missing_ok=True)
    except OSError:
        pass


def migrate_cache(old_audio: str | Path, new_audio: str | Path) -> None:
    if not old_audio or not new_audio:
        return
    old_f, new_f = cache_file(old_audio), cache_file(new_audio)
    if old_f.absolute() == new_f.absolute() or not old_f.is_file():
        return
    try:
        new_f.unlink(missing_ok=True)
        old_f.rename(new_f)
    except OSError:
        pass


def clear_all() -> None:
    d = paths.lyrics_dir()
    try:
        for f in d.iterdir():
            if f.is_file():
                f.unlink(missing_ok=True)
    except OSError:
        pass


# ------------------------------------------------------------------- http

def _http_get(url: str, deadline: float, cancel: threading.Event | None) -> str | None:
    remaining = deadline - time.monotonic()
    if remaining < 0.5 or (cancel is not None and cancel.is_set()):
        return None
    timeout = max(0.5, min(remaining, 4.0))
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": UA, "Referer": REFERER,
            "Accept": "application/json, text/plain, */*",
        })
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            chunks = []
            while True:
                if cancel is not None and cancel.is_set():
                    return None
                buf = resp.read(8192)
                if not buf:
                    break
                chunks.append(buf)
            return b"".join(chunks).decode("utf-8", errors="replace")
    except Exception:
        return None


def _search_netease(query: str, deadline: float, cancel) -> list[Candidate]:
    out: list[Candidate] = []
    try:
        url = SEARCH_URL + urllib.parse.quote(query, safe="") + "&type=1&limit=12&offset=0"
        body = _http_get(url, deadline, cancel)
        if not body:
            return out
        root = json.loads(body)
        if int(root.get("code", -1)) != 200:
            return out
        result = root.get("result") or {}
        songs = result.get("songs") or []
        for s in songs:
            if not isinstance(s, dict):
                continue
            sid = int(s.get("id", 0) or 0)
            name = str(s.get("name", "") or "").strip()
            if sid <= 0 or not name:
                continue
            artists = []
            for a in s.get("artists") or []:
                an = str((a or {}).get("name", "") or "").strip()
                if an:
                    artists.append(an)
            album = (s.get("album") or {}).get("name", "") or ""
            out.append(Candidate(id=sid, name=name, artist=" / ".join(artists),
                                 album=str(album), duration_ms=int(s.get("duration", 0) or 0)))
    except Exception:
        pass
    return out


def _fetch_lyric(song_id: int, deadline: float, cancel) -> str | None:
    body = _http_get(LYRIC_URL + str(song_id) + "&lv=1&kv=1&tv=-1", deadline, cancel)
    if not body:
        return None
    try:
        root = json.loads(body)
        if int(root.get("code", -1)) != 200:
            return None
        lrc = root.get("lrc") or {}
        text = lrc.get("lyric", "") if isinstance(lrc, dict) else ""
        return text if isinstance(text, str) else ""
    except Exception:
        return None


# ---------------------------------------------------------------- scoring

def _norm(s: str | None) -> str:
    return "".join(ch.lower() for ch in (s or "") if ch.isalnum())


def _score(c: Candidate, song: str, artist: str, track_duration_ms: int) -> int:
    score = 0
    cn, sn = _norm(c.name), _norm(song)
    if sn and cn:
        if cn == sn:
            score += 100
        elif sn in cn or cn in sn:
            score += 60
        else:
            score -= 60
    if artist:
        ca, ar = _norm(c.artist), _norm(artist)
        if ca and (ar in ca or ca in ar):
            score += 50
        elif ca:
            score -= 10
    if track_duration_ms > 0 and c.duration_ms > 0:
        diff = abs(track_duration_ms - c.duration_ms)
        if diff <= 2000:
            score += 30
        elif diff <= 5000:
            score += 20
        elif diff <= 10000:
            score += 10
        elif diff > 30000:
            score -= 20
    return score


def _rank(pool: list[Candidate], song: str, artist: str, track_duration_ms: int) -> list[Candidate]:
    unique: dict[int, Candidate] = {}
    for c in pool:
        if c.id not in unique:
            unique[c.id] = c
    scored = [c for c in unique.values() if _score(c, song, artist, track_duration_ms) >= MIN_SCORE]
    scored.sort(key=lambda c: _score(c, song, artist, track_duration_ms), reverse=True)
    return scored[:MAX_CANDIDATES]


def _query_fields(track: Track) -> tuple[str, str]:
    song = (track.song_title or "").strip()
    artist = (track.artist or "").strip()
    if artist == "未知歌手":
        artist = ""
    if not song:
        meta = title_parser.parse(track.title or "")
        song = meta.title.strip()
        if not artist:
            artist = meta.artist.strip()
    if not song:
        song = (track.title or "").strip()
    return song, artist


def search_and_cache(track: Track | None, timeout_ms: int = 10_000,
                     cancel: threading.Event | None = None) -> Cached | None:
    """Search by song title + artist, pick the best candidate with synced LRC and cache it."""
    if track is None or not track.path:
        return None
    if not is_online():
        return None
    deadline = time.monotonic() + max(1000, timeout_ms) / 1000.0
    song, artist = _query_fields(track)
    if not song:
        return None
    q1 = (song + " " + artist).strip() if artist else song
    q2 = song if artist and q1 != song else None

    pool = _search_netease(q1, deadline, cancel)
    ranked = _rank(pool, song, artist, track.duration_ms)
    if not ranked and q2 and (deadline - time.monotonic()) >= 1.5 and not (cancel and cancel.is_set()):
        pool.extend(_search_netease(q2, deadline, cancel))
        ranked = _rank(pool, song, artist, track.duration_ms)
    if not ranked:
        return None

    selected = -1
    plain_fallback = -1
    tries = 0
    for i, c in enumerate(ranked):
        if tries >= MAX_LYRIC_TRIES:
            break
        if (cancel and cancel.is_set()) or (deadline - time.monotonic()) < 0.5:
            break
        tries += 1
        lrc = _fetch_lyric(c.id, deadline, cancel)
        if lrc is None:
            continue
        c.lrc = lrc
        parsed = lyrics.parse(lrc)
        if parsed.is_empty():
            continue
        if parsed.synced:
            selected = i
            break
        if plain_fallback < 0:
            plain_fallback = i
    if selected < 0:
        selected = plain_fallback
    if selected < 0:
        return None
    cached = Cached(selected=selected, offset_ms=0, candidates=ranked)
    save_cache(track, cached)
    return cached


def select_candidate(track: Track, cached: Cached | None, index: int, timeout_ms: int = 8000,
                     cancel: threading.Event | None = None) -> Cached | None:
    """Switch to another candidate (lyric fallback), fetching its LRC on demand."""
    if cached is None or not (0 <= index < len(cached.candidates)):
        return None
    c = cached.candidates[index]
    if not (c.lrc or "").strip():
        if not is_online():
            return None
        deadline = time.monotonic() + max(1000, timeout_ms) / 1000.0
        lrc = _fetch_lyric(c.id, deadline, cancel)
        if not lrc or not lrc.strip():
            return None
        if lyrics.parse(lrc).is_empty():
            return None
        c.lrc = lrc
    cached.selected = index
    save_cache(track, cached)
    return cached
