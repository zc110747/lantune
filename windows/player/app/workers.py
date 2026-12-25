"""Run blocking work on daemon threads and deliver results on the UI thread.

A QObject created on the UI thread carries queued signals; plain Python threads keep the
latency low and never block application exit (daemon=True).
"""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Qt, Signal


class _Poster(QObject):
    done = Signal(object)
    failed = Signal(str)


_pending: dict[int, tuple[_Poster, threading.Thread]] = {}


def run_async(fn, on_done, on_error=None) -> None:
    poster = _Poster()
    key = id(poster)

    def finish_done(result):
        _pending.pop(key, None)
        if on_done is not None:
            try:
                on_done(result)
            except RuntimeError:
                pass

    def finish_error(message):
        _pending.pop(key, None)
        if on_error is not None:
            try:
                on_error(message)
            except RuntimeError:
                pass

    poster.done.connect(finish_done, Qt.ConnectionType.QueuedConnection)
    poster.failed.connect(finish_error, Qt.ConnectionType.QueuedConnection)

    def worker():
        try:
            result = fn()
        except Exception as exc:  # noqa: BLE001
            msg = str(exc) or exc.__class__.__name__
            try:
                poster.failed.emit(msg)
            except RuntimeError:
                pass
        else:
            try:
                poster.done.emit(result)
            except RuntimeError:
                pass

    t = threading.Thread(target=worker, name="mp-worker", daemon=True)
    _pending[key] = (poster, t)
    t.start()


def pending_count() -> int:
    return len(_pending)
