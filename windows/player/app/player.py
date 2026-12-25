"""Playback controller wrapping QMediaPlayer: queue, modes, prev/next, seek, state."""
from __future__ import annotations

import random
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

from . import store
from .models import Track

MODE_ORDER = 0
MODE_REPEAT_ONE = 1
MODE_SHUFFLE = 2
MODE_LABELS = {MODE_ORDER: "顺序播放", MODE_REPEAT_ONE: "单曲循环", MODE_SHUFFLE: "随机播放"}


class PlaybackController(QObject):
    trackChanged = Signal(int)       # index in the current queue (-1 when not in queue)
    stateChanged = Signal()
    modeChanged = Signal()
    positionChanged = Signal(int)
    durationChanged = Signal(int)
    errorOccurred = Signal(str)
    metadataChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.queue: list[Track] = []
        self.playing_track: Track | None = None
        self.index = -1
        self.mode = int(store.get_setting("playMode", MODE_ORDER)) % 3
        self._prepared = False
        self._play_when_ready = False
        self._pending_seek_ms = 0
        self._shuffle_history: list[int] = []
        self._error_streak = 0
        self._random = random.Random()

        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.playbackStateChanged.connect(self._on_state)
        self.player.mediaStatusChanged.connect(self._on_status)
        self.player.positionChanged.connect(self._on_position)
        self.player.durationChanged.connect(self._on_duration)
        self.player.errorOccurred.connect(self._on_error)
        self.player.metaDataChanged.connect(self.metadataChanged.emit)

    # ------------------------------------------------------------- queue API
    def set_queue(self, tracks: list[Track]) -> None:
        """Replace the queue; playback keeps going if the current track is absent."""
        self.queue = list(tracks or [])
        if self.playing_track is not None:
            for i, t in enumerate(self.queue):
                if t.path == self.playing_track.path:
                    self.index = i
                    self.playing_track = self.queue[i]
                    return
        self.index = -1

    def get_track(self) -> Track | None:
        if self.playing_track is not None:
            return self.playing_track
        if 0 <= self.index < len(self.queue):
            return self.queue[self.index]
        return None

    def get_index(self) -> int:
        if self.playing_track is not None:
            if 0 <= self.index < len(self.queue) and self.queue[self.index].path == self.playing_track.path:
                return self.index
            return -1
        return self.index if 0 <= self.index < len(self.queue) else -1

    def size(self) -> int:
        return len(self.queue)

    # ------------------------------------------------------------- state API
    def is_playing(self) -> bool:
        return self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def get_position(self) -> int:
        if self._prepared:
            try:
                return max(0, int(self.player.position()))
            except Exception:
                return 0
        return 0

    def get_duration(self) -> int:
        if self._prepared:
            try:
                d = int(self.player.duration())
                if d > 0:
                    return d
            except Exception:
                pass
        t = self.get_track()
        return int(t.duration_ms) if t is not None else 0

    def get_mode(self) -> int:
        return self.mode

    def set_mode(self, mode: int) -> None:
        self.mode = ((int(mode) % 3) + 3) % 3
        self._shuffle_history.clear()
        store.set_setting("playMode", self.mode)
        self.modeChanged.emit()

    def cycle_mode(self) -> None:
        self.set_mode(self.mode + 1)

    # --------------------------------------------------------------- control
    def play_at(self, i: int) -> None:
        if i < 0 or i >= len(self.queue):
            return
        cur = self.playing_track
        if (i == self.index and cur is not None and cur.path == self.queue[i].path
                and self.player.source().isValid()):
            if self._prepared:
                self.player.setPosition(0)
                self.start()
            else:
                self._play_when_ready = True
            return
        self.index = i
        self._shuffle_history.clear()
        self._pending_seek_ms = 0
        self._load_current(True)

    def restore_at(self, i: int, position_ms: int, autoplay: bool = False) -> None:
        if i < 0 or i >= len(self.queue):
            return
        self.index = i
        self._shuffle_history.clear()
        self._pending_seek_ms = max(0, int(position_ms))
        self._load_current(bool(autoplay))

    def toggle(self) -> None:
        if self._prepared:
            if self.is_playing():
                self.pause()
            else:
                self.start()
            return
        if self.playing_track is not None:
            self._play_when_ready = True
            self.player.play()
            return
        if self.queue:
            if self.get_track() is None:
                self.play_at(0)
            else:
                self._load_current(True)

    def start(self) -> None:
        if self.playing_track is None and self.queue:
            if self.get_track() is None:
                self.play_at(0)
                return
            self._load_current(True)
            return
        if self.playing_track is None:
            return
        self._play_when_ready = True
        if self._prepared:
            self.player.play()
            self.stateChanged.emit()
        else:
            self.player.play()

    def pause(self) -> None:
        if self._prepared and self.is_playing():
            self._play_when_ready = False
            self.player.pause()
            self.stateChanged.emit()

    def next(self) -> None:
        if not self.queue:
            return
        self.index = self._next_index()
        self._pending_seek_ms = 0
        self._load_current(True)

    def prev(self) -> None:
        if not self.queue:
            return
        if self.mode == MODE_SHUFFLE and self._shuffle_history:
            i = self._shuffle_history.pop()
            if 0 <= i < len(self.queue):
                self.index = i
                self._pending_seek_ms = 0
                self._load_current(True)
                return
            self.index = self._random_index()
        elif self.index < 0:
            self.index = 0
        else:
            self.index = (self.index - 1) % len(self.queue)
        self._pending_seek_ms = 0
        self._load_current(True)

    def seek(self, ms: int) -> None:
        if self._prepared:
            dur = self.player.duration()
            v = max(0, int(ms))
            if dur > 0:
                v = min(v, int(dur))
            self.player.setPosition(v)
            self.positionChanged.emit(v)
        elif self.playing_track is not None:
            self._pending_seek_ms = max(0, int(ms))

    def stop_and_clear(self) -> None:
        self._release()
        self.playing_track = None
        self.queue = []
        self.index = -1
        self._play_when_ready = False
        self._shuffle_history.clear()
        self._error_streak = 0
        self.stateChanged.emit()

    def suspend_source(self) -> None:
        """Release the OS file handle while keeping the playing track / queue state."""
        self._prepared = False
        self._play_when_ready = False
        self._pending_seek_ms = 0
        try:
            self.player.stop()
            self.player.setSource(QUrl())
        except Exception:
            pass

    def resume_current(self, seek_ms: int = 0, autoplay: bool = False) -> None:
        """Reload the current track (after it was renamed on disk) at seek_ms."""
        t = self.get_track()
        if t is None:
            return
        self._pending_seek_ms = max(0, int(seek_ms))
        if (0 <= self.index < len(self.queue)
                and self.queue[self.index].path == t.path):
            self._load_current(bool(autoplay))
            return
        # The playing track is outside the current queue: load it directly, index stays -1.
        self._prepared = False
        self._play_when_ready = bool(autoplay)
        self.playing_track = t
        self.index = -1
        try:
            self.player.stop()
            self.player.setSource(QUrl.fromLocalFile(t.path))
            if autoplay:
                self.player.play()
        except Exception:
            return
        self.trackChanged.emit(-1)
        self.stateChanged.emit()

    def shutdown(self) -> None:
        self._play_when_ready = False
        try:
            self.player.stop()
        except Exception:
            pass

    # ------------------------------------------------------- external events
    def on_track_renamed(self, track: Track) -> None:
        if self.playing_track is not None and self.playing_track.path == track.path:
            self.playing_track = track
            self.trackChanged.emit(self.index)
            self.stateChanged.emit()

    def on_track_moved(self, old_path: str, new_path: str) -> None:
        for t in self.queue:
            if t.path == old_path:
                t.path = new_path
        if self.playing_track is not None and self.playing_track.path == old_path:
            self.playing_track.path = new_path

    def on_track_deleted(self, path: str) -> None:
        if self.playing_track is not None and self.playing_track.path == path:
            self._release()
            self.playing_track = None
            self.index = -1
            self._play_when_ready = False
            self._shuffle_history.clear()
            self._error_streak = 0
            self.trackChanged.emit(-1)
            self.stateChanged.emit()
            return
        # Keep the queue clean when a non-playing row was deleted.
        cur_path = self.playing_track.path if self.playing_track is not None else None
        self.queue = [t for t in self.queue if t.path != path]
        if cur_path is not None:
            self.index = next((i for i, t in enumerate(self.queue) if t.path == cur_path), -1)

    # -------------------------------------------------------------- internal
    def _next_index(self) -> int:
        if not self.queue:
            return -1
        if self.mode == MODE_SHUFFLE:
            self._shuffle_history.append(self.index)
            return self._random_index()
        if self.index < 0 or self.index >= len(self.queue):
            return 0
        return (self.index + 1) % len(self.queue)

    def _random_index(self) -> int:
        n = len(self.queue)
        if n <= 1:
            return 0
        i = self._random.randrange(n)
        while i == self.index:
            i = self._random.randrange(n)
        return i

    def _release(self) -> None:
        self._prepared = False
        try:
            self.player.stop()
            self.player.setSource(QUrl())
        except Exception:
            pass

    def _load_current(self, autoplay: bool) -> None:
        t = self.queue[self.index] if 0 <= self.index < len(self.queue) else None
        self._prepared = False
        self._play_when_ready = bool(autoplay)
        self.playing_track = t
        if t is None:
            self._release()
            self.trackChanged.emit(-1)
            self.stateChanged.emit()
            return
        if not Path(t.path).is_file():
            self._handle_failure("文件不存在: " + t.title)
            return
        self.player.stop()
        self.player.setSource(QUrl.fromLocalFile(t.path))
        if autoplay:
            self.player.play()
        self.trackChanged.emit(self.index)
        self.stateChanged.emit()

    def _on_state(self, _state) -> None:
        self.stateChanged.emit()

    def _on_status(self, status) -> None:
        S = QMediaPlayer.MediaStatus
        if status in (S.LoadedMedia, S.BufferedMedia, S.StalledMedia):
            if self.playing_track is None:
                return
            was_prepared = self._prepared
            self._prepared = True
            self._error_streak = 0
            if not was_prepared:
                dur = self.player.duration()
                if dur > 0 and self.playing_track is not None:
                    self.playing_track.duration_ms = int(dur)
                if self._pending_seek_ms > 0:
                    seek = self._pending_seek_ms
                    self._pending_seek_ms = 0
                    dur = self.player.duration()
                    if dur > 0:
                        seek = min(seek, max(0, int(dur) - 500))
                    self.player.setPosition(int(seek))
                if self._play_when_ready and self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
                    self.player.play()
            self.stateChanged.emit()
        elif status == S.EndOfMedia:
            self._on_completed()
        elif status in (S.InvalidMedia, S.NoMedia):
            if self.playing_track is not None and self.player.source().isValid():
                self._handle_failure("播放失败: " + self.playing_track.title)

    def _on_completed(self) -> None:
        if self.mode == MODE_REPEAT_ONE:
            self.player.setPosition(0)
            self._play_when_ready = True
            self.player.play()
            return
        self.index = self._next_index()
        self._pending_seek_ms = 0
        self._load_current(True)

    def _on_position(self, pos: int) -> None:
        self.positionChanged.emit(int(pos))

    def _on_duration(self, dur: int) -> None:
        if dur > 0 and self.playing_track is not None:
            self.playing_track.duration_ms = int(dur)
        self.durationChanged.emit(int(dur) if dur > 0 else self.get_duration())

    def _on_error(self, _error, error_string: str) -> None:
        if not self.player.source().isValid() or self.playing_track is None:
            return
        self._prepared = False
        self._handle_failure("播放失败: " + (self.playing_track.title if self.playing_track else ""))

    def _handle_failure(self, message: str) -> None:
        self.errorOccurred.emit(message)
        self._error_streak += 1
        if len(self.queue) > 1 and self._error_streak < len(self.queue):
            self.index = self._next_index()
            self._pending_seek_ms = 0
            self._load_current(True)
        else:
            self._error_streak = 0
            self._play_when_ready = False
            self._prepared = False
            self.stateChanged.emit()
