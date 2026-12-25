"""Core pipeline: video URL -> full video download -> audio (WAV/MP3) named after title.

The module is UI-agnostic so both the desktop GUI and the CLI share it.
Bundled ffmpeg lives in runtime/ffmpeg next to the app; no system install needed.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import parse_qs, urlsplit

import yt_dlp


def app_root() -> Path:
    """Root directory holding runtime assets; valid for source runs and frozen builds."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


APP_DIR = app_root()
BUNDLED_FFMPEG_DIR = APP_DIR / "runtime" / "ffmpeg"
DEFAULT_OUT_DIR = r"D:\music"

_INVALID_FS_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WS = re.compile(r"\s+")
_URL_RE = re.compile(r'https?://[^\s<>"\'，。；、）)】]+', re.IGNORECASE)


def extract_urls(text: str) -> list[str]:
    """Pull http(s) URLs out of pasted share text (e.g. "【title】 https://b23.tv/xxx")."""
    out: list[str] = []
    for m in _URL_RE.finditer(text or ""):
        url = m.group(0).rstrip(".,;)]}>!")
        if url and url not in out:
            out.append(url)
    return out

ProgressCB = Callable[[float, str], None]
LogCB = Callable[[str], None]


class Cancelled(Exception):
    """Raised when the user cancels a running job."""


def resolve_ffmpeg() -> Path:
    """Return the bundled ffmpeg.exe, falling back to PATH only as convenience."""
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    bundled = BUNDLED_FFMPEG_DIR / exe
    if bundled.is_file():
        return bundled
    found = shutil.which("ffmpeg")
    if found:
        return Path(found)
    raise RuntimeError(
        "ffmpeg not found. Expected %s or ffmpeg on PATH." % bundled
    )


def sanitize_filename(title: str, max_len: int = 120) -> str:
    """Make a Windows-safe file stem from a video title, keeping CJK text."""
    s = _INVALID_FS_CHARS.sub("_", title or "")
    s = _WS.sub(" ", s).strip().strip(".")
    if len(s) > max_len:
        s = s[:max_len].rstrip(" .")
    return s or "untitled"


def unique_path(path: Path) -> Path:
    """Avoid overwriting an existing file: name.wav -> name (2).wav."""
    if not path.exists():
        return path
    stem, suffix, i = path.stem, path.suffix, 2
    while True:
        cand = path.with_name("%s (%d)%s" % (stem, i, suffix))
        if not cand.exists():
            return cand
        i += 1


def fmt_duration(seconds: Optional[float]) -> str:
    if not seconds or seconds <= 0:
        return "--:--"
    seconds = int(round(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return "%d:%02d:%02d" % (h, m, s) if h else "%02d:%02d" % (m, s)


def fmt_size(num_bytes: Optional[float]) -> str:
    if not num_bytes or num_bytes <= 0:
        return "?"
    val = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if val < 1024 or unit == "GB":
            return "%.1f %s" % (val, unit) if unit != "B" else "%d B" % val
        val /= 1024.0
    return "%.1f GB" % val


AUDIO_FORMATS = ("wav", "mp3")
MP3_BITRATES = (128, 192, 256, 320)


@dataclass
class ExtractOptions:
    """User-tunable knobs shared by GUI and CLI."""

    out_dir: Path = Path(DEFAULT_OUT_DIR)
    keep_video: bool = True
    playlist_all: bool = True
    audio_format: str = "wav"   # "wav" (default) or "mp3"
    sample_rate: int = 44100
    channels: int = 2
    bit_depth: int = 16         # WAV only: 16 or 24
    mp3_bitrate: int = 320      # MP3 only, kbps
    cookies_browser: str = ""   # "", "chrome", "edge", "firefox"
    cookies_file: str = ""


@dataclass
class ItemResult:
    url: str
    title: str = ""
    video_path: str = ""
    audio_path: str = ""
    duration: float = 0.0
    ok: bool = False
    error: str = ""


class Extractor:
    """Runs the full pipeline for one or more URLs, reporting progress via callbacks."""

    def __init__(
        self,
        options: ExtractOptions,
        on_log: Optional[LogCB] = None,
        on_progress: Optional[ProgressCB] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> None:
        self.opt = options
        self._log = on_log or (lambda _m: None)
        self._progress = on_progress or (lambda _f, _t: None)
        self._cancel = cancel_event or threading.Event()
        self.ffmpeg = resolve_ffmpeg()
        self.ffmpeg_dir = str(self.ffmpeg.parent)
        # Mutable per-job state (total items, index) used to compute overall progress.
        self._total_items = 0

    # ------------------------------------------------------------------ public

    def run(self, urls: list[str]) -> list[ItemResult]:
        """Process every URL sequentially; failures are collected, not raised."""
        out_dir = Path(self.opt.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        # Intermediate video files live in <out_dir>/tmp; final audio stays in <out_dir>.
        video_dir = out_dir / "tmp"
        self._log("输出目录: %s" % out_dir)
        self._log("中间文件目录: %s" % video_dir)
        self._log("输出格式: %s" % self._format_desc())
        self._log("ffmpeg: %s" % self.ffmpeg)

        targets = self._collect_targets(urls)
        if not targets:
            self._log("没有可处理的视频链接。")
            return []

        self._total_items = len(targets)
        results: list[ItemResult] = []
        for idx, (url, hint_title) in enumerate(targets, start=1):
            if self._cancel.is_set():
                self._log("任务已取消。")
                break
            self._log("")
            self._log("[%d/%d] %s" % (idx, self._total_items, hint_title or url))
            try:
                res = self._process_one(idx, url, video_dir, out_dir)
            except Cancelled:
                results.append(ItemResult(url=url, error="已取消"))
                break
            results.append(res)
            self._progress(
                idx / self._total_items,
                "完成 %d/%d" % (idx, self._total_items),
            )
        return results

    # --------------------------------------------------------------- targets

    def _collect_targets(self, urls: list[str]) -> list[tuple[str, str]]:
        """Expand user URLs into concrete (url, hint_title) download targets.

        A bilibili collection URL without ?p= expands to all parts (or only the
        first one when playlist_all is False). A URL with ?p=N stays single.
        """
        targets: list[tuple[str, str]] = []
        expanded: list[str] = []
        for raw in urls:
            found = extract_urls(raw)
            if found:
                expanded.extend(found)
            elif raw and raw.strip():
                expanded.append(raw.strip())
        for url in expanded:
            if not url:
                continue
            if self._is_single_part_url(url):
                targets.append((url, ""))
                continue
            self._log("解析链接: %s" % url)
            try:
                info = self._flat_probe(url)
            except Cancelled:
                raise
            except Exception as exc:  # noqa: BLE001 - surface the raw message to the log
                self._log("  解析失败，按单个视频处理: %s" % _short(str(exc)))
                targets.append((url, ""))
                continue

            entries = [e for e in (info.get("entries") or []) if e and e.get("url")]
            if info.get("_type") == "playlist" and entries:
                pl_title = info.get("title") or "合集"
                self._log("  检测到合集《%s》，共 %d 个视频" % (pl_title, len(entries)))
                chosen = entries if self.opt.playlist_all else entries[:1]
                if not self.opt.playlist_all and len(entries) > 1:
                    self._log("  按设置只处理第 1 个视频")
                for i, entry in enumerate(chosen, start=1):
                    targets.append((entry["url"], "%s - %d" % (pl_title, i)))
            else:
                targets.append((url, info.get("title") or ""))
        return targets

    @staticmethod
    def _is_single_part_url(url: str) -> bool:
        parts = urlsplit(url)
        return "p" in parse_qs(parts.query)

    def _flat_probe(self, url: str) -> dict:
        opts = self._base_ydl_opts()
        opts.update({"skip_download": True, "extract_flat": "in_playlist"})
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=False) or {}

    # -------------------------------------------------------------- per item

    def _process_one(
        self, idx: int, url: str, video_dir: Path, out_dir: Path
    ) -> ItemResult:
        res = ItemResult(url=url)
        base = idx - 1

        def inner_progress(frac: float, text: str) -> None:
            overall = (base + max(0.0, min(1.0, frac))) / max(1, self._total_items)
            self._progress(overall, text)

        try:
            self._check_cancel()
            info, video_path = self._download_video(url, video_dir, inner_progress)
            res.title = info.get("title") or video_path.stem
            res.duration = float(info.get("duration") or 0.0)
            res.video_path = str(video_path)
            self._log("  视频已保存: %s (%s)" % (video_path.name, fmt_size(video_path.stat().st_size)))

            self._check_cancel()
            audio_path = self._extract_audio(
                video_path, out_dir, res.title, res.duration, inner_progress
            )
            res.audio_path = str(audio_path)
            res.ok = True
            self._log("  %s 已生成: %s" % (self._audio_ext_label(), audio_path))
        except Cancelled:
            self._log("  已取消当前任务。")
            res.error = "已取消"
            raise
        except Exception as exc:  # noqa: BLE001 - log raw error and keep the batch going
            res.error = str(exc)
            self._log("  失败: %s" % _short(res.error))
            return res

        if not self.opt.keep_video:
            try:
                video_path.unlink(missing_ok=True)
                res.video_path = ""
                self._log("  已删除中间视频文件（未勾选保留视频）")
            except OSError as exc:
                self._log("  删除视频失败: %s" % _short(str(exc)))
        return res

    # ---------------------------------------------------------------- download

    def _base_ydl_opts(self) -> dict:
        opts: dict = {
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "noconsole": True,
            "consoletitle": False,
            "retries": 3,
            "fragment_retries": 3,
            "socket_timeout": 30,
            "ffmpeg_location": self.ffmpeg_dir,
            "noplaylist": True,
        }
        if self.opt.cookies_browser:
            opts["cookiesfrombrowser"] = (self.opt.cookies_browser,)
        if self.opt.cookies_file:
            opts["cookiefile"] = self.opt.cookies_file
        return opts

    def _download_video(
        self, url: str, video_dir: Path, inner_progress: ProgressCB
    ) -> tuple[dict, Path]:
        """Download the complete video (best video + audio merged into mp4)."""
        video_dir.mkdir(parents=True, exist_ok=True)
        state: dict = {
            "title": "",
            "duration": 0.0,
            "path": None,
            "n_streams": 0,
            "stream_idx": 0,
            "announced": False,
        }

        def hook(d: dict) -> None:
            if self._cancel.is_set():
                raise Cancelled()
            info = d.get("info_dict") or {}
            title = info.get("title") or state["title"]
            if info.get("title"):
                state["title"] = info["title"]
            if info.get("duration"):
                state["duration"] = float(info["duration"])
            if not state["announced"] and state["title"]:
                state["announced"] = True
                self._log("  标题: %s (%s)" % (state["title"], fmt_duration(state["duration"])))
            if state["n_streams"] == 0:
                req = info.get("requested_formats") or info.get("requested_downloads") or []
                state["n_streams"] = max(1, len(req))
            n = state["n_streams"]
            idx = min(state["stream_idx"], n - 1)
            status = d.get("status")
            if status == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                done = d.get("downloaded_bytes") or 0
                frac = (done / total) if total else 0.0
                # Spread progress across the parallel streams (video + audio).
                overall = (idx + frac) / n
                speed = d.get("speed") or 0
                eta = d.get("eta")
                parts = ["下载中 %d%%" % int(frac * 100)]
                if speed:
                    parts.append("%s/s" % fmt_size(speed))
                if eta:
                    parts.append("剩余 %s" % fmt_duration(eta))
                text = "%s · %s" % (title or "视频", " · ".join(parts))
                inner_progress(overall * 0.80, text)
            elif status == "finished":
                state["path"] = d.get("filepath") or d.get("filename")
                state["stream_idx"] = min(state["stream_idx"] + 1, n)
                overall = state["stream_idx"] / n
                if state["stream_idx"] < n:
                    text = "%s · 已下载 %d/%d 路流，继续…" % (title or "视频", state["stream_idx"], n)
                else:
                    text = "%s · 下载完成，正在合并音视频…" % (title or "视频")
                inner_progress(overall * 0.80, text)
            elif status == "error":
                state["error"] = True

        opts = self._base_ydl_opts()
        opts.update(
            {
                # Full video with audio: prefer H.264/AAC for compatibility, then any codec.
                "format": "bv*[vcodec^=avc1][ext=mp4]+ba[ext=m4a]/bv*[ext=mp4]+ba[ext=m4a]/bv*+ba/b",
                "merge_output_format": "mp4",
                "outtmpl": {"default": str(video_dir / "%(title)s [%(id)s].%(ext)s")},
                "progress_hooks": [hook],
            }
        )
        self._log("  正在获取视频信息并下载完整视频…")
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
        if not isinstance(info, dict):
            raise RuntimeError("yt-dlp returned no video info")

        path = self._resolve_downloaded_path(ydl, info, state)
        if path is None:
            raise RuntimeError("视频下载完成但未找到输出文件")
        return info, path

    def _resolve_downloaded_path(
        self, ydl: "yt_dlp.YoutubeDL", info: dict, state: dict
    ) -> Optional[Path]:
        candidates: list[str] = []
        if state.get("path"):
            candidates.append(str(state["path"]))
        for rd in info.get("requested_downloads") or []:
            if rd.get("filepath"):
                candidates.append(str(rd["filepath"]))
        if info.get("filepath"):
            candidates.append(str(info["filepath"]))
        try:
            candidates.append(ydl.prepare_filename(info))
        except Exception:  # noqa: BLE001 - best-effort candidate only
            pass
        for cand in candidates:
            p = Path(cand)
            if p.is_file():
                return p
        # Last resort: the merged file may differ by extension (e.g. .mkv/.mp4).
        stem = Path(candidates[0]).with_suffix("") if candidates else None
        if stem is not None and stem.parent.is_dir():
            matches = sorted(stem.parent.glob(stem.name + ".*"))
            if matches:
                return matches[0]
        return None

    # ----------------------------------------------------------- ffmpeg audio

    def _audio_format(self) -> str:
        fmt = (self.opt.audio_format or "wav").lower()
        return fmt if fmt in AUDIO_FORMATS else "wav"

    def _audio_ext_label(self) -> str:
        return self._audio_format().upper()

    def _format_desc(self) -> str:
        channels_text = "立体声" if self.opt.channels == 2 else "单声道"
        if self._audio_format() == "mp3":
            return "MP3 · %d kbps · %d Hz · %s" % (
                self.opt.mp3_bitrate, self.opt.sample_rate, channels_text
            )
        codec = "pcm_s24le" if self.opt.bit_depth == 24 else "pcm_s16le"
        return "WAV · %s · %d Hz · %s · %d bit" % (
            codec, self.opt.sample_rate, channels_text, self.opt.bit_depth
        )

    def _extract_audio(
        self,
        video_path: Path,
        out_dir: Path,
        title: str,
        duration: float,
        inner_progress: ProgressCB,
    ) -> Path:
        """Extract the audio track into WAV (PCM) or MP3 (LAME) using the bundled ffmpeg."""
        fmt = self._audio_format()
        out_path = unique_path(out_dir / (sanitize_filename(title) + "." + fmt))
        channels_text = "立体声" if self.opt.channels == 2 else "单声道"
        if fmt == "mp3":
            bitrate = int(self.opt.mp3_bitrate)
            codec_args = ["-acodec", "libmp3lame", "-b:a", "%dk" % bitrate]
            desc = "MP3 / libmp3lame / %d kbps / %d Hz / %s" % (
                bitrate, self.opt.sample_rate, channels_text
            )
        else:
            codec = "pcm_s24le" if self.opt.bit_depth == 24 else "pcm_s16le"
            codec_args = ["-acodec", codec]
            desc = "WAV / %s / %d Hz / %s / %d bit" % (
                codec, self.opt.sample_rate, channels_text, self.opt.bit_depth
            )
        cmd = [
            str(self.ffmpeg),
            "-y",
            "-hide_banner",
            "-loglevel", "error",
            "-nostats",
            "-i", str(video_path),
            "-vn",
            "-map", "0:a:0",
            "-map_metadata", "-1",
            *codec_args,
            "-ar", str(self.opt.sample_rate),
            "-ac", str(self.opt.channels),
            "-progress", "pipe:1",
            str(out_path),
        ]
        self._log("  正在提取音频: %s" % desc)

        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
        )
        tail: list[str] = []
        last_report = 0.0
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                if self._cancel.is_set():
                    proc.terminate()
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                    raise Cancelled()
                line = line.strip()
                if line.startswith("out_time_us="):
                    raw = line.split("=", 1)[1].strip()
                    if raw.lstrip("-").isdigit():
                        cur = int(raw) / 1_000_000.0
                        frac = (cur / duration) if duration and duration > 0 else 0.0
                        frac = max(0.0, min(1.0, frac))
                        now = time.monotonic()
                        if now - last_report >= 0.15 or frac >= 1.0:
                            last_report = now
                            inner_progress(
                                0.85 + frac * 0.15,
                                "提取音频 %d%% · %s" % (int(frac * 100), title),
                            )
                elif line and "=" not in line:
                    tail.append(line)
                    if len(tail) > 8:
                        tail.pop(0)
                elif line.startswith("progress=") and line.endswith("end"):
                    inner_progress(1.0, "音频提取完成")
            code = proc.wait()
        finally:
            if proc.poll() is None:
                proc.kill()
        if code != 0:
            detail = " | ".join(tail[-3:]) or ("ffmpeg exit code %d" % code)
            out_path.unlink(missing_ok=True)
            raise RuntimeError("ffmpeg 提取音频失败: %s" % _short(detail))
        if not out_path.is_file() or out_path.stat().st_size <= 44:
            out_path.unlink(missing_ok=True)
            raise RuntimeError("ffmpeg 未生成有效的 %s 文件" % fmt.upper())
        return out_path

    # ------------------------------------------------------------------ misc

    def _check_cancel(self) -> None:
        if self._cancel.is_set():
            raise Cancelled()


def run_batch(
    urls: list[str],
    options: ExtractOptions,
    on_log: Optional[LogCB] = None,
    on_progress: Optional[ProgressCB] = None,
    cancel_event: Optional[threading.Event] = None,
) -> dict:
    """Run the extractor over a batch and return a JSON-friendly summary."""
    log = on_log or (lambda _m: None)
    extractor = Extractor(options, on_log=log, on_progress=on_progress, cancel_event=cancel_event)
    results: list[ItemResult] = []
    cancelled = False
    try:
        results = extractor.run(urls)
    except Cancelled:
        cancelled = True
    ok = [r for r in results if r.ok]
    fail = [r for r in results if not r.ok]
    summary = {
        "total": len(results),
        "ok": len(ok),
        "failed": len(fail),
        "cancelled": cancelled,
        "items": [r.__dict__ for r in results],
    }
    log("")
    log("===== 汇总: 成功 %d, 失败 %d%s =====" % (len(ok), len(fail), "（已取消）" if cancelled else ""))
    for r in ok:
        log("  OK   %s" % r.audio_path)
    for r in fail:
        log("  FAIL %s -> %s" % (r.url, r.error))
    return summary


def _short(text: str, limit: int = 300) -> str:
    text = _WS.sub(" ", (text or "").strip())
    return text if len(text) <= limit else text[: limit - 1] + "…"
