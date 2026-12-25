"""Small JSON-backed stores: app settings and last playback state."""
from __future__ import annotations

import threading

from . import paths
from .util import read_json, write_json

DEFAULTS = {
    "theme": "light",        # light (default) / dark
    "importFormat": "wav",   # wav (default) / mp3
    "sortMode": 0,           # 0 default, 1 name, 2 artist, 3 duration
    "playMode": 0,           # 0 order, 1 repeat one, 2 shuffle
}

_lock = threading.RLock()


def load_settings() -> dict:
    with _lock:
        data = read_json(paths.settings_file(), {})
        out = dict(DEFAULTS)
        if isinstance(data, dict):
            out.update({k: v for k, v in data.items() if k in DEFAULTS})
        if out["theme"] not in ("light", "dark"):
            out["theme"] = "light"
        if out["importFormat"] not in ("wav", "mp3"):
            out["importFormat"] = "wav"
        try:
            out["sortMode"] = int(out["sortMode"]) % 4
        except Exception:
            out["sortMode"] = 0
        try:
            out["playMode"] = int(out["playMode"]) % 3
        except Exception:
            out["playMode"] = 0
        return out


def get_setting(key: str, default=None):
    return load_settings().get(key, DEFAULTS.get(key, default))


def set_setting(key: str, value) -> None:
    with _lock:
        data = load_settings()
        data[key] = value
        write_json(paths.settings_file(), data)


def load_state() -> dict:
    data = read_json(paths.state_file(), {})
    if not isinstance(data, dict):
        data = {}
    return data


def save_state(path: str | None, pos_ms: int, folder: str) -> None:
    with _lock:
        write_json(paths.state_file(), {
            "path": path or "",
            "posMs": max(0, int(pos_ms or 0)),
            "folder": folder or "",
        })
