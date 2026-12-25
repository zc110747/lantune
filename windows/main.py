"""Entry point: launches the Music Extractor desktop app (or runs --selftest)."""
from __future__ import annotations

import sys


def _selftest(out_path: str) -> int:
    """Write a JSON report so frozen builds can be checked without a console."""
    import json
    from pathlib import Path

    import PySide6
    import yt_dlp

    from app.core import resolve_ffmpeg

    try:
        ffmpeg = resolve_ffmpeg()
        ffmpeg_str, ffmpeg_ok = str(ffmpeg), ffmpeg.is_file()
    except Exception as exc:  # noqa: BLE001 - report instead of crashing
        ffmpeg_str, ffmpeg_ok = "ERROR: %s" % exc, False
    data = {
        "frozen": bool(getattr(sys, "frozen", False)),
        "ffmpeg": ffmpeg_str,
        "ffmpeg_found": ffmpeg_ok,
        "ffmpeg_bundled": ffmpeg_ok and "runtime" in ffmpeg_str.replace("\\", "/"),
        "yt_dlp": getattr(yt_dlp.version, "__version__", "?"),
        "pyside6": PySide6.__version__,
    }
    Path(out_path).write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return 0 if ffmpeg_ok else 1


def _run_cli(argv: list[str]) -> int:
    """Headless mode; windowed builds have no stdio so logs go to a file instead."""
    from pathlib import Path

    argv = list(argv)
    log_path = ""
    if "--log" in argv:
        i = argv.index("--log")
        if i + 1 < len(argv):
            log_path = argv[i + 1]
            del argv[i : i + 2]
        else:
            del argv[i]
    if (sys.stdout is None or sys.stderr is None) and not log_path:
        log_path = str(Path.cwd() / "music_extractor_cli.log")
    if log_path:
        fh = open(log_path, "w", encoding="utf-8")
        if sys.stdout is None:
            sys.stdout = fh
        if sys.stderr is None:
            sys.stderr = fh
    # Keep CLI output UTF-8 regardless of the console code page (frozen builds use cp936).
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - stream may not support reconfigure
            pass

    from app.cli import main as cli_main

    return cli_main(argv)


def main() -> int:
    if len(sys.argv) >= 2 and sys.argv[1] == "--selftest":
        out = sys.argv[2] if len(sys.argv) >= 3 else "selftest.json"
        return _selftest(out)
    if len(sys.argv) >= 2 and sys.argv[1] == "--cli":
        return _run_cli(sys.argv[2:])
    from app.ui import main as run_ui

    return run_ui()


if __name__ == "__main__":
    sys.exit(main())
