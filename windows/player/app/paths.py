"""Runtime paths: private data folder (music / lyrics / covers / playlists / state) and ffmpeg."""
from __future__ import annotations

import os
import sys
from pathlib import Path

_DATA_DIR: Path | None = None


def app_root() -> Path:
    """Program root: source folder (windows/player) or PyInstaller _MEIPASS."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


def _tool(name: str) -> Path:
    exe = name + (".exe" if os.name == "nt" else "")
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        candidates.append(app_root() / "runtime" / "ffmpeg" / exe)
    candidates.append(app_root() / "runtime" / "ffmpeg" / exe)
    # Source run: reuse the extractor's bundled runtime in windows/runtime/ffmpeg.
    candidates.append(app_root().parent / "runtime" / "ffmpeg" / exe)
    for c in candidates:
        if c.is_file():
            return c
    raise RuntimeError("找不到 %s（期望随程序放在 runtime/ffmpeg/）: %s" % (exe, candidates[0]))


def ffmpeg() -> Path:
    return _tool("ffmpeg")


def ffprobe() -> Path:
    return _tool("ffprobe")


def set_data_dir(path: str | os.PathLike | None) -> None:
    """Override the private data folder (used by --data-dir and tests)."""
    global _DATA_DIR
    _DATA_DIR = Path(path) if path else None


def data_dir() -> Path:
    global _DATA_DIR
    if _DATA_DIR is None:
        env = os.environ.get("MUSICPLAYER_DATA_DIR", "").strip()
        if env:
            _DATA_DIR = Path(env)
        else:
            base = os.environ.get("LOCALAPPDATA") or str(Path.home())
            _DATA_DIR = Path(base) / "MusicPlayerDesktop"
    _DATA_DIR.mkdir(parents=True, exist_ok=True)
    return _DATA_DIR


def music_dir() -> Path:
    d = data_dir() / "music"
    d.mkdir(parents=True, exist_ok=True)
    return d


def lyrics_dir() -> Path:
    d = data_dir() / "lyrics"
    d.mkdir(parents=True, exist_ok=True)
    return d


def covers_dir() -> Path:
    d = data_dir() / "covers"
    d.mkdir(parents=True, exist_ok=True)
    return d


def playlists_file() -> Path:
    return data_dir() / "playlists.json"


def meta_file() -> Path:
    return data_dir() / "meta.json"


def state_file() -> Path:
    return data_dir() / "state.json"


def settings_file() -> Path:
    return data_dir() / "settings.json"


def log_file() -> Path:
    return data_dir() / "musicplayer.log"
