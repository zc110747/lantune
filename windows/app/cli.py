"""Command-line front end for the same pipeline the GUI uses.

Example:
    python -m app.cli "https://www.bilibili.com/video/BV1su4y1T7Sg/" --first
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .core import DEFAULT_OUT_DIR, MP3_BITRATES, ExtractOptions, run_batch


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="music-extractor",
        description="Download the complete video, extract its audio and save it as WAV/MP3 named after the title.",
    )
    p.add_argument("urls", nargs="+", help="video page URL(s)")
    p.add_argument("-o", "--out", default=DEFAULT_OUT_DIR, help="output directory (default: %(default)s)")
    p.add_argument("--first", action="store_true", help="for collections, only process the first video")
    p.add_argument("--no-video", action="store_true", help="delete the intermediate video after audio extraction")
    p.add_argument("-f", "--format", default="wav", choices=("wav", "mp3"), help="output audio format (default: %(default)s)")
    p.add_argument("--sample-rate", type=int, default=44100, choices=(22050, 44100, 48000))
    p.add_argument("--channels", type=int, default=2, choices=(1, 2))
    p.add_argument("--bit-depth", type=int, default=16, choices=(16, 24), help="WAV only")
    p.add_argument("--bitrate", type=int, default=320, choices=MP3_BITRATES, help="MP3 only, kbps (default: %(default)s)")
    p.add_argument("--cookies-browser", default="", choices=("", "chrome", "edge", "firefox"))
    p.add_argument("--cookies-file", default="", help="path to a Netscape cookies.txt file")
    p.add_argument("--report", default="", help="write a JSON summary to this path")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    opts = ExtractOptions(
        out_dir=Path(args.out),
        keep_video=not args.no_video,
        playlist_all=not args.first,
        audio_format=args.format,
        sample_rate=args.sample_rate,
        channels=args.channels,
        bit_depth=args.bit_depth,
        mp3_bitrate=args.bitrate,
        cookies_browser=args.cookies_browser,
        cookies_file=args.cookies_file,
    )

    def on_log(msg: str) -> None:
        print(msg, flush=True)

    def on_progress(frac: float, text: str) -> None:
        sys.stdout.write("\r  [%3d%%] %s\x1b[K" % (int(frac * 100), text[:100]))
        sys.stdout.flush()

    start = time.monotonic()
    summary = run_batch(args.urls, opts, on_log=on_log, on_progress=on_progress)
    sys.stdout.write("\n")
    elapsed = time.monotonic() - start
    print("耗时 %.1f 秒" % elapsed)
    if args.report:
        summary["elapsed"] = round(elapsed, 2)
        Path(args.report).write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return 0 if summary["failed"] == 0 and summary["ok"] > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
