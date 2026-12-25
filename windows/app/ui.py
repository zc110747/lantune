"""Dark minimalist PySide6 desktop UI for the music extractor."""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .core import DEFAULT_OUT_DIR, ExtractOptions, app_root, run_batch

# ------------------------------------------------------------------ theme
BG = "#0f1013"
CARD = "#17191e"
BORDER = "#252932"
FIELD = "#111318"
TEXT = "#e8eaed"
MUTED = "#8b919c"
ERR = "#e08a8a"
OK = "#8fc79a"

_ASSET_DIR = (app_root() / "assets").as_posix()

QSS = f"""
* {{
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 10pt;
    color: {TEXT};
}}
QMainWindow, QWidget#root {{
    background: {BG};
}}
QFrame#card {{
    background: {CARD};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
QLabel#title {{
    font-size: 19pt;
    font-weight: 700;
}}
QLabel#subtitle, QLabel#hint, QLabel#caption {{
    color: {MUTED};
    font-size: 9pt;
}}
QLineEdit, QPlainTextEdit, QComboBox {{
    background: {FIELD};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 6px 8px;
    selection-background-color: #3a4150;
    selection-color: {TEXT};
}}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{
    border: 1px solid #4a5160;
}}
QComboBox::drop-down {{
    border: none;
    width: 22px;
}}
QComboBox::down-arrow {{
    image: url("{_ASSET_DIR}/arrow.png");
    width: 11px;
    height: 7px;
}}
QComboBox QAbstractItemView {{
    background: #1b1e24;
    border: 1px solid {BORDER};
    selection-background-color: #2c313c;
    outline: none;
}}
QComboBox:disabled, QLineEdit:disabled {{
    color: #565c68;
    background: #14161a;
    border-color: #1c1f25;
}}
QComboBox::down-arrow:disabled {{
    image: none;
}}
QPushButton {{
    background: {FIELD};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 7px 16px;
}}
QPushButton:hover {{
    background: #1c1f26;
    border-color: #3a404c;
}}
QPushButton:pressed {{
    background: #0c0d10;
}}
QPushButton:disabled {{
    color: #555b66;
    background: #131519;
    border-color: #1c1f25;
}}
QPushButton#primary {{
    background: {TEXT};
    color: {BG};
    border: none;
    font-weight: 700;
    padding: 9px 26px;
}}
QPushButton#primary:hover {{
    background: #ffffff;
}}
QPushButton#primary:disabled {{
    background: #2a2e36;
    color: #6b7280;
}}
QCheckBox {{
    spacing: 8px;
}}
QCheckBox::indicator {{
    width: 15px;
    height: 15px;
    border: 1px solid #3a404c;
    border-radius: 4px;
    background: {FIELD};
}}
QCheckBox::indicator:checked {{
    background: {TEXT};
    border-color: {TEXT};
    image: url("{_ASSET_DIR}/check.png");
}}
QProgressBar {{
    background: {FIELD};
    border: none;
    border-radius: 4px;
    max-height: 8px;
    min-height: 8px;
}}
QProgressBar::chunk {{
    background: {TEXT};
    border-radius: 4px;
}}
"""


class ExtractWorker(QThread):
    """Runs the batch pipeline off the UI thread and forwards callbacks as signals."""

    log = Signal(str)
    progress = Signal(float, str)
    done = Signal(dict)

    def __init__(self, urls: list[str], options: ExtractOptions, parent=None) -> None:
        super().__init__(parent)
        self._urls = urls
        self._options = options
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        summary = {"total": 0, "ok": 0, "failed": 0, "cancelled": True, "items": []}
        try:
            summary = run_batch(
                self._urls,
                self._options,
                on_log=self.log.emit,
                on_progress=self.progress.emit,
                cancel_event=self._cancel,
            )
        except Exception as exc:  # noqa: BLE001 - last-resort guard for the thread
            self.log.emit("任务异常: %s" % exc)
        self.done.emit(summary)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("音乐提取器 · 视频转 WAV / MP3")
        self.resize(860, 760)
        self.setMinimumSize(720, 640)
        self._worker: ExtractWorker | None = None
        self._last_out_dir = DEFAULT_OUT_DIR
        self._build_ui()

    # ------------------------------------------------------------------ ui
    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(22, 18, 22, 16)
        outer.setSpacing(12)

        # Header
        head = QVBoxLayout()
        head.setSpacing(2)
        title = QLabel("音乐提取器")
        title.setObjectName("title")
        subtitle = QLabel("粘贴视频链接  →  下载完整视频  →  提取音频  →  按标题命名生成 WAV / MP3")
        subtitle.setObjectName("subtitle")
        head.addWidget(title)
        head.addWidget(subtitle)
        outer.addLayout(head)

        # URL card
        url_card = self._card()
        url_lay = QVBoxLayout(url_card)
        url_lay.setContentsMargins(14, 12, 14, 12)
        url_lay.setSpacing(8)
        cap = QLabel("视频链接（每行一个，支持 B 站 / YouTube 等）")
        cap.setObjectName("caption")
        self.url_edit = QPlainTextEdit()
        self.url_edit.setPlaceholderText("粘贴视频链接，例如  https://www.bilibili.com/video/BVxxxxxxxxxx/")
        self.url_edit.setFixedHeight(88)
        url_lay.addWidget(cap)
        url_lay.addWidget(self.url_edit)
        outer.addWidget(url_card)

        # Settings card
        set_card = self._card()
        grid = QGridLayout(set_card)
        grid.setContentsMargins(14, 12, 14, 12)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)

        out_cap = QLabel("输出目录")
        out_cap.setObjectName("caption")
        self.out_edit = QLineEdit(DEFAULT_OUT_DIR)
        self.out_edit.setPlaceholderText(DEFAULT_OUT_DIR)
        self.out_edit.setToolTip("默认 %s，目录不存在时自动创建" % DEFAULT_OUT_DIR)
        browse_btn = QPushButton("浏览…")
        browse_btn.clicked.connect(self._on_browse)
        grid.addWidget(out_cap, 0, 0)
        grid.addWidget(self.out_edit, 0, 1, 1, 3)
        grid.addWidget(browse_btn, 0, 4)

        # Row 1: output format and audio parameters
        params = QHBoxLayout()
        params.setSpacing(8)
        self.fmt_combo = self._combo(
            ["WAV", "MP3"], "输出音频格式：WAV 无损（默认）/ MP3 有损压缩"
        )
        self.sr_combo = self._combo(
            ["44100 Hz", "48000 Hz", "22050 Hz"], "采样率（44100 Hz 为标准 CD 采样率）"
        )
        self.ch_combo = self._combo(["立体声", "单声道"], "输出声道数")
        self.bits_combo = self._combo(["16 bit", "24 bit"], "WAV 采样位深（仅 WAV 格式有效）")
        params.addWidget(self._inline("格式", self.fmt_combo))
        params.addWidget(self._inline("采样率", self.sr_combo))
        params.addWidget(self._inline("声道", self.ch_combo))
        params.addWidget(self._inline("位深", self.bits_combo))
        params.addStretch(1)
        grid.addLayout(params, 1, 0, 1, 5)

        # Row 2: mp3 bitrate, cookies, collection mode, keep video
        extras = QHBoxLayout()
        extras.setSpacing(8)
        self.bitrate_combo = self._combo(
            ["320 kbps", "256 kbps", "192 kbps", "128 kbps"], "MP3 码率（仅 MP3 格式有效）"
        )
        self.cookie_combo = self._combo(
            ["不使用", "Chrome", "Edge", "Firefox"],
            "高清 / 会员视频需要登录，读取浏览器中的 Cookie",
        )
        self.pl_combo = self._combo(
            ["全部处理", "仅第一个"], "链接为合集时：全部下载或只处理第 1 个视频"
        )
        extras.addWidget(self._inline("码率", self.bitrate_combo))
        extras.addWidget(self._inline("Cookies", self.cookie_combo))
        extras.addWidget(self._inline("合集", self.pl_combo))
        extras.addStretch(1)
        self.keep_check = QCheckBox("保留完整视频")
        self.keep_check.setChecked(True)
        self.keep_check.setToolTip("视频作为中间文件保存到 输出目录\\tmp，不勾选则提取音频后自动删除")
        extras.addWidget(self.keep_check)
        grid.addLayout(extras, 2, 0, 1, 5)
        self.fmt_combo.currentIndexChanged.connect(self._sync_format_controls)
        self._sync_format_controls()
        outer.addWidget(set_card)

        # Progress card
        prog_card = self._card()
        prog_lay = QVBoxLayout(prog_card)
        prog_lay.setContentsMargins(14, 12, 14, 12)
        prog_lay.setSpacing(8)
        top_row = QHBoxLayout()
        self.status_label = QLabel("就绪")
        self.percent_label = QLabel("0%")
        self.percent_label.setObjectName("caption")
        top_row.addWidget(self.status_label, 1)
        top_row.addWidget(self.percent_label)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        prog_lay.addLayout(top_row)
        prog_lay.addWidget(self.progress_bar)
        outer.addWidget(prog_card)

        # Actions
        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.start_btn = QPushButton("开始提取")
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(self._on_start)
        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._on_cancel)
        self.open_btn = QPushButton("打开输出目录")
        self.open_btn.clicked.connect(self._on_open_out)
        actions.addWidget(self.start_btn)
        actions.addWidget(self.cancel_btn)
        actions.addStretch(1)
        actions.addWidget(self.open_btn)
        outer.addLayout(actions)

        # Log card
        log_card = self._card()
        log_lay = QVBoxLayout(log_card)
        log_lay.setContentsMargins(14, 10, 14, 10)
        log_lay.setSpacing(6)
        log_cap = QLabel("日志")
        log_cap.setObjectName("caption")
        self.log_edit = QPlainTextEdit()
        self.log_edit.setReadOnly(True)
        self.log_edit.setFont(QFont("Consolas", 9))
        self.log_edit.setMinimumHeight(120)
        self.log_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        log_lay.addWidget(log_cap)
        log_lay.addWidget(self.log_edit)
        outer.addWidget(log_card, 1)

    @staticmethod
    def _card() -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        return card

    @staticmethod
    def _combo(items: list[str], tip: str = "") -> QComboBox:
        box = QComboBox()
        box.addItems(items)
        if tip:
            box.setToolTip(tip)
        box.setMinimumWidth(110)
        return box

    @staticmethod
    def _inline(caption: str, widget: QWidget) -> QWidget:
        holder = QWidget()
        lay = QHBoxLayout(holder)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        label = QLabel(caption)
        label.setObjectName("caption")
        lay.addWidget(label)
        lay.addWidget(widget)
        return holder

    # ------------------------------------------------------------- actions
    def _sync_format_controls(self) -> None:
        """Enable bit depth for WAV and bitrate for MP3; the other one is greyed out."""
        is_mp3 = self.fmt_combo.currentIndex() == 1
        self.bits_combo.setEnabled(not is_mp3)
        self.bitrate_combo.setEnabled(is_mp3)

    def _on_browse(self) -> None:
        start_dir = self.out_edit.text().strip() or self._last_out_dir
        chosen = QFileDialog.getExistingDirectory(self, "选择输出目录", start_dir)
        if chosen:
            self.out_edit.setText(str(Path(chosen)))

    def _on_open_out(self) -> None:
        target = Path(self.out_edit.text().strip() or DEFAULT_OUT_DIR)
        try:
            target.mkdir(parents=True, exist_ok=True)
            os.startfile(str(target))  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            self._log("打开输出目录失败: %s" % exc)

    def _on_start(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        urls = [line.strip() for line in self.url_edit.toPlainText().splitlines() if line.strip()]
        # De-duplicate while keeping order.
        seen: set[str] = set()
        urls = [u for u in urls if not (u in seen or seen.add(u))]
        if not urls:
            self._set_status("请先粘贴至少一个视频链接", ERR)
            return

        out_text = self.out_edit.text().strip() or DEFAULT_OUT_DIR
        out_dir = Path(out_text).expanduser()
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._set_status("无法创建输出目录: %s" % exc, ERR)
            return
        self._last_out_dir = str(out_dir)

        options = ExtractOptions(
            out_dir=out_dir,
            keep_video=self.keep_check.isChecked(),
            playlist_all=self.pl_combo.currentIndex() == 0,
            audio_format=["wav", "mp3"][self.fmt_combo.currentIndex()],
            sample_rate=[44100, 48000, 22050][self.sr_combo.currentIndex()],
            channels=2 if self.ch_combo.currentIndex() == 0 else 1,
            bit_depth=24 if self.bits_combo.currentIndex() == 1 else 16,
            mp3_bitrate=[320, 256, 192, 128][self.bitrate_combo.currentIndex()],
            cookies_browser=["", "chrome", "edge", "firefox"][self.cookie_combo.currentIndex()],
        )

        self.log_edit.clear()
        self.progress_bar.setValue(0)
        self.percent_label.setText("0%")
        self._log("开始处理 %d 个链接 · 输出目录 %s" % (len(urls), out_dir))
        self._set_status("正在解析链接…", MUTED)
        self._set_running(True)

        self._worker = ExtractWorker(urls, options, self)
        self._worker.log.connect(self._on_log)
        self._worker.progress.connect(self._on_progress)
        self._worker.done.connect(self._on_done)
        self._worker.start()

    def _on_cancel(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            self.cancel_btn.setEnabled(False)
            self._set_status("正在取消…", MUTED)
            self._log("用户请求取消，等待当前步骤结束…")

    def _on_log(self, text: str) -> None:
        self._log(text)

    def _on_progress(self, frac: float, text: str) -> None:
        pct = max(0, min(100, int(round(frac * 100))))
        self.progress_bar.setValue(pct)
        self.percent_label.setText("%d%%" % pct)
        if text:
            self._set_status(text, TEXT, elide=True)

    def _on_done(self, summary: dict) -> None:
        self._set_running(False)
        ok, failed = summary.get("ok", 0), summary.get("failed", 0)
        if summary.get("cancelled"):
            self._set_status("已取消（成功 %d，失败 %d）" % (ok, failed), MUTED)
        elif failed:
            self._set_status("完成：成功 %d，失败 %d" % (ok, failed), ERR)
            self.progress_bar.setValue(self.progress_bar.value())
        else:
            self._set_status("完成：成功 %d" % ok, OK)
            self.progress_bar.setValue(100)
            self.percent_label.setText("100%")
        self._worker = None

    # ------------------------------------------------------------- helpers
    def _set_running(self, running: bool) -> None:
        self.start_btn.setEnabled(not running)
        self.start_btn.setText("提取中…" if running else "开始提取")
        self.cancel_btn.setEnabled(running)

    def _log(self, text: str) -> None:
        if text == "":
            self.log_edit.appendPlainText("")
            return
        stamp = time.strftime("%H:%M:%S")
        for i, line in enumerate(text.splitlines()):
            prefix = "[%s] " % stamp if i == 0 else "           "
            self.log_edit.appendPlainText(prefix + line)
        bar = self.log_edit.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _set_status(self, text: str, color: str = TEXT, elide: bool = False) -> None:
        if elide and len(text) > 64:
            text = text[:62] + "…"
        self.status_label.setText(text)
        self.status_label.setStyleSheet("color: %s;" % color)
        self.status_label.setToolTip(text if elide else "")

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt naming
        worker = self._worker
        if worker is not None and worker.isRunning():
            worker.cancel()
            worker.wait(5000)
        event.accept()


def main() -> int:
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(QSS)
    window = MainWindow()
    window.show()
    return app.exec()
