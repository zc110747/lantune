"""Entry point: python main.py [--data-dir DIR] [--folder REL] [--no-restore] [--self-check OUT]."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app import paths, store, theme  # noqa: E402
from app.main_window import MainWindow, app_icon  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="音乐播放器（Windows 桌面端）")
    parser.add_argument("--data-dir", default="", help="数据目录（默认 %%LOCALAPPDATA%%\\MusicPlayerDesktop）")
    parser.add_argument("--folder", default=None, help="启动时打开的目录（相对音乐根目录）")
    parser.add_argument("--no-restore", action="store_true", help="不恢复上次播放的歌曲与进度")
    parser.add_argument("--self-check", default="", metavar="OUT",
                        help="离屏启动并自检（ffmpeg / 主窗口 / 同步节点），结果 JSON 写入 OUT 后退出")
    args, qt_args = parser.parse_known_args(argv)
    if args.data_dir:
        paths.set_data_dir(args.data_dir)
    if args.self_check:
        return self_check(args.self_check, args.folder)

    app = QApplication([sys.argv[0]] + list(qt_args))
    app.setApplicationName("MusicPlayer")
    app.setApplicationDisplayName("音乐播放器")
    app.setWindowIcon(app_icon())
    app.setStyle("Fusion")
    font = QFont("Microsoft YaHei UI")
    font.setPixelSize(13)
    app.setFont(font)
    theme.set_current(store.get_setting("theme"))
    theme.apply_palette(app)
    app.setStyleSheet(theme.build_qss())

    win = MainWindow(initial_folder=args.folder, restore_state=not args.no_restore)
    win.show()
    code = app.exec()
    return int(code)


def self_check(out_path: str, folder: str | None = None) -> int:
    """Offscreen smoke test used to validate the packaged single-file exe."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QTimer

    result: dict = {"ok": False}
    try:
        app = QApplication([sys.argv[0]])
        app.setApplicationName("MusicPlayer")
        app.setStyle("Fusion")
        font = QFont("Microsoft YaHei UI")
        font.setPixelSize(13)
        app.setFont(font)
        theme.set_current(store.get_setting("theme"))
        theme.apply_palette(app)
        app.setStyleSheet(theme.build_qss())
        win = MainWindow(initial_folder=folder or "", restore_state=False)
        win.show()
        node = win._ensure_sync_node()
        ff = paths.ffmpeg()
        fp = paths.ffprobe()
        result.update({
            "frozen": bool(getattr(sys, "frozen", False)),
            "ffmpeg": ff.is_file(),
            "ffprobe": fp.is_file(),
            "sync_started": bool(node.started),
            "sync_port": node.port,
            "sync_explore": bool(node.explore),
            "device_name": node.identity.name,
            "device_uuid": node.identity.uuid,
            "window": [win.width(), win.height()],
        })
        QTimer.singleShot(250, app.quit)
        app.exec()
        if win.sync_node is not None:
            win.sync_node.stop()
        result["ok"] = bool(result["ffmpeg"] and result["ffprobe"] and result["sync_started"])
    except Exception as exc:  # noqa: BLE001
        result["error"] = repr(exc)
    try:
        Path(out_path).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
