"""LRC parser: timed lines sorted by timestamp, or plain (unsynced) lines with time -1.

Port of the Android Lyrics.java parser; pure Python (easy to unit test on the host).
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class Line:
    time_ms: int
    text: str


@dataclass
class Lyrics:
    lines: list[Line]
    synced: bool

    def is_empty(self) -> bool:
        return not self.lines

    def index_at(self, pos_ms: int) -> int:
        """Index of the line active at pos_ms; -1 for unsynced or empty lyrics."""
        if not self.synced or not self.lines:
            return -1
        lo = 0
        hi = len(self.lines) - 1
        ans = 0
        while lo <= hi:
            mid = (lo + hi) // 2
            if self.lines[mid].time_ms <= pos_ms:
                ans = mid
                lo = mid + 1
            else:
                hi = mid - 1
        return ans


TIME_TAG = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
OFFSET_TAG = re.compile(r"^\[offset:\s*([+-]?\d+)\s*\]$", re.IGNORECASE)


def parse(raw: str | None) -> Lyrics:
    timed: list[Line] = []
    plain: list[Line] = []
    if not raw:
        return Lyrics(timed, False)
    offset_ms = 0
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n")
    for raw_line in normalized.split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        om = OFFSET_TAG.match(line)
        if om:
            try:
                offset_ms = int(om.group(1))
            except ValueError:
                offset_ms = 0
            continue
        stamps: list[int] = []
        idx = 0
        for tm in TIME_TAG.finditer(line):
            if tm.start() != idx:
                break
            stamps.append(_to_millis(tm.group(1), tm.group(2), tm.group(3)))
            idx = tm.end()
        if stamps:
            text = line[idx:].strip()
            if not text:
                continue  # instrumental gap marker
            for t in stamps:
                timed.append(Line(t, text))
        elif not _is_tag_line(line):
            plain.append(Line(-1, line))
    if timed:
        if offset_ms != 0:
            timed = [Line(max(0, l.time_ms + offset_ms), l.text) for l in timed]
        timed.sort(key=lambda l: l.time_ms)
        return Lyrics(timed, True)
    if plain:
        return Lyrics(plain, False)
    return Lyrics(timed, False)


def _is_tag_line(line: str) -> bool:
    # Metadata tags like [ti:...], [ar:...], [al:...], [by:...], [length:...].
    return line.startswith("[") and line.endswith("]") and line.find(":") > 1


def _to_millis(min_str: str, sec_str: str, frac: str | None) -> int:
    m = int(min_str)
    s = int(sec_str)
    ms = 0
    if frac:
        v = int(frac)
        digits = len(frac)
        if digits == 1:
            ms = v * 100
        elif digits == 2:
            ms = v * 10
        else:
            ms = v
    return m * 60000 + s * 1000 + ms
