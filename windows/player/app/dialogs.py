"""Frameless rounded dialogs matching the light/dark theme (Windows desktop flows)."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QDialog, QFrame, QGraphicsDropShadowEffect,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit,
    QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from . import library, playlists, store, theme
from .row_list import RowList
from .util import format_clock, format_size
from .widgets import IconButton


# ============================================================ base dialog

class BaseDialog(QDialog):
    def __init__(self, parent=None, title: str = "", width: int = 460):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setModal(True)
        self._drag_offset: QPoint | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 20, 20, 20)
        outer.setSpacing(0)
        self.card = QFrame(self)
        self.card.setObjectName("dialogCard")
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(44)
        shadow.setOffset(0, 12)
        shadow.setColor(QColor(0, 0, 0, 90 if theme.is_dark() else 48))
        self.card.setGraphicsEffect(shadow)
        outer.addWidget(self.card)
        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)
        header = QHBoxLayout()
        header.setSpacing(8)
        self.title_label = QLabel(title, self.card)
        self.title_label.setObjectName("dialogTitle")
        header.addWidget(self.title_label, 1)
        self.close_btn = IconButton("close", self.card, icon_size=17, button_size=30,
                                    color_key="muted", tooltip="关闭")
        self.close_btn.clicked.connect(self.reject)
        header.addWidget(self.close_btn)
        lay.addLayout(header)
        self.body = QVBoxLayout()
        self.body.setSpacing(12)
        lay.addLayout(self.body)
        self.footer = QHBoxLayout()
        self.footer.setSpacing(8)
        self.footer.addStretch(1)
        lay.addSpacing(2)
        lay.addLayout(self.footer)
        self.setFixedWidth(width + 40)

    # footer helpers
    def add_button(self, text: str, style: str = "secondary", on_click=None, default: bool = False) -> QPushButton:
        btn = QPushButton(text, self.card)
        btn.setObjectName(style)
        btn.setCursor(QCursor(Qt.PointingHandCursor))
        btn.setMinimumWidth(84)
        btn.setAutoDefault(False)
        btn.setDefault(default)
        btn.clicked.connect(on_click or self.accept)
        self.footer.addWidget(btn)
        return btn

    def add_footer_widget(self, widget: QWidget) -> None:
        self.footer.insertWidget(0, widget)

    # draggable frameless card + centering
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.card.geometry().contains(event.position().toPoint()):
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and (event.buttons() & Qt.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self.adjustSize()
        self._center_on_parent()

    def _center_on_parent(self) -> None:
        parent = self.parentWidget()
        if parent is not None:
            top_left = parent.window().mapToGlobal(QPoint(0, 0))
            w, h = parent.window().width(), parent.window().height()
            self.move(top_left.x() + (w - self.width()) // 2, top_left.y() + (h - self.height()) // 2)
        else:
            screen = self.screen()
            if screen is not None:
                geo = screen.availableGeometry()
                self.move(geo.center().x() - self.width() // 2, geo.center().y() - self.height() // 2)


def _wrap_label(text: str, object_name: str | None = None, parent=None) -> QLabel:
    lbl = QLabel(text, parent)
    lbl.setWordWrap(True)
    lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
    if object_name:
        lbl.setObjectName(object_name)
    else:
        lbl.setStyleSheet("color: %s;" % theme.hexc("text_secondary"))
    return lbl


# ============================================================ message boxes

def message_box(parent, title: str, message: str, ok_text: str = "确定",
                cancel_text: str | None = None, danger: bool = False) -> bool:
    dlg = BaseDialog(parent, title, 430)
    lbl = _wrap_label(message, parent=dlg.card)
    dlg.body.addWidget(lbl)
    if cancel_text is not None:
        dlg.add_button(cancel_text, "secondary", dlg.reject)
    ok = dlg.add_button(ok_text, "danger" if danger else "primary", dlg.accept, default=True)
    ok.setAutoDefault(False)
    return dlg.exec() == QDialog.DialogCode.Accepted


def alert(parent, title: str, message: str, ok_text: str = "关闭") -> None:
    message_box(parent, title, message, ok_text=ok_text, cancel_text=None)


def confirm(parent, title: str, message: str, ok_text: str = "确定", danger: bool = False) -> bool:
    return message_box(parent, title, message, ok_text=ok_text, cancel_text="取消", danger=danger)


# ============================================================ text input

class TextInputDialog(BaseDialog):
    def __init__(self, parent, title: str, hint: str, initial: str = "", ok_text: str = "保存",
                 placeholder: str = "", validator=None, width: int = 420):
        super().__init__(parent, title, width)
        self._validator = validator
        if hint:
            self.body.addWidget(_wrap_label(hint, parent=self.card))
        self.edit = QLineEdit(self.card)
        self.edit.setText(initial or "")
        self.edit.setPlaceholderText(placeholder)
        self.edit.setMaxLength(60)
        self.edit.returnPressed.connect(self._on_ok)
        self.body.addWidget(self.edit)
        self.error = QLabel("", self.card)
        self.error.setObjectName("errorText")
        self.error.hide()
        self.body.addWidget(self.error)
        self.add_button("取消", "secondary", self.reject)
        self.add_button(ok_text, "primary", self._on_ok, default=True)
        QTimer.singleShot(0, lambda: (self.edit.setFocus(), self.edit.selectAll()))

    def _on_ok(self):
        text = self.edit.text().strip()
        if self._validator is not None:
            err = self._validator(text)
            if err:
                self.error.setText(err)
                self.error.show()
                self.adjustSize()
                return
        self.accept()

    def value(self) -> str:
        return self.edit.text().strip()


def ask_text(parent, title: str, hint: str = "", initial: str = "", ok_text: str = "保存",
             placeholder: str = "", validator=None) -> str | None:
    dlg = TextInputDialog(parent, title, hint, initial, ok_text, placeholder, validator)
    if dlg.exec() == QDialog.DialogCode.Accepted:
        return dlg.value()
    return None


# ============================================================ import confirm

class ImportConfirmDialog(BaseDialog):
    """Scrollable confirmation cards with three editable fields per imported item."""

    def __init__(self, parent, title: str, summary: str, items: list[dict], width: int = 600):
        super().__init__(parent, title, width)
        self._items = items
        self._edits: list[tuple[QLineEdit, QLineEdit, QLineEdit]] = []
        if summary:
            self.body.addWidget(_wrap_label(summary, parent=self.card))
        scroll = QScrollArea(self.card)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        holder = QWidget()
        holder.setStyleSheet("background: transparent;")
        box = QVBoxLayout(holder)
        box.setContentsMargins(0, 0, 6, 0)
        box.setSpacing(10)
        for idx, it in enumerate(items):
            card = QFrame()
            card.setObjectName("itemCard")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(14, 12, 14, 12)
            cl.setSpacing(5)
            t_lbl = QLabel(str(it.get("title", "")), card)
            t_lbl.setStyleSheet("font-weight: 600; font-size: 14px;")
            t_lbl.setWordWrap(True)
            cl.addWidget(t_lbl)
            info = str(it.get("info", "") or "")
            if info:
                i_lbl = QLabel(info, card)
                i_lbl.setStyleSheet("color: %s; font-size: 12px;" % theme.hexc("muted"))
                i_lbl.setWordWrap(True)
                cl.addWidget(i_lbl)
            edits = []
            for label, key, hint in (("歌曲名", "display", "列表显示的名称"),
                                     ("歌曲名称", "song", "歌曲信息中的歌曲名称"),
                                     ("歌手/作曲", "artist", "歌手或作曲者")):
                row = QHBoxLayout()
                row.setSpacing(8)
                lb = QLabel(label, card)
                lb.setFixedWidth(70)
                lb.setStyleSheet("color: %s; font-size: 12px;" % theme.hexc("muted"))
                ed = QLineEdit(card)
                ed.setMaxLength(60)
                ed.setPlaceholderText(hint)
                ed.setText(str(it.get(key, "") or ""))
                ed.setMinimumHeight(34)
                row.addWidget(lb)
                row.addWidget(ed, 1)
                cl.addLayout(row)
                edits.append(ed)
            self._edits.append(tuple(edits))
            box.addWidget(card)
        box.addStretch(1)
        scroll.setWidget(holder)
        n = len(items)
        scroll.setFixedHeight(min(430, max(96, n * 196 - 6)))
        self.body.addWidget(scroll)
        self.add_button("取消", "secondary", self.reject)
        self.add_button("导入", "primary", self.accept, default=True)

    def edits(self) -> list[dict]:
        """Return edits per item; empty fields keep the parsed value (Android behavior)."""
        out = []
        for it, (display, song, artist) in zip(self._items, self._edits):
            out.append({
                "display": display.text().strip() or str(it.get("display", "") or ""),
                "song": song.text().strip() or str(it.get("song", "") or ""),
                "artist": artist.text().strip() or str(it.get("artist", "") or ""),
            })
        return out


# ============================================================ rename track

class RenameTrackDialog(BaseDialog):
    def __init__(self, parent, title_initial: str, artist_initial: str):
        super().__init__(parent, "重命名", 440)
        self.body.addWidget(_wrap_label(
            "修改歌曲名会重命名本机文件，并同步歌曲信息中的「音乐名称」与「歌曲名称」；"
            "修改歌手只更新歌曲信息与元数据。", parent=self.card))
        self.name_edit = QLineEdit(self.card)
        self.name_edit.setText(title_initial or "")
        self.name_edit.setMaxLength(100)
        self.artist_edit = QLineEdit(self.card)
        self.artist_edit.setText(artist_initial or "")
        self.artist_edit.setPlaceholderText("未知歌手")
        self.artist_edit.setMaxLength(60)
        for label, edit in (("歌曲名", self.name_edit), ("歌手/作曲", self.artist_edit)):
            row = QHBoxLayout()
            lb = QLabel(label, self.card)
            lb.setFixedWidth(72)
            lb.setStyleSheet("color: %s; font-size: 13px;" % theme.hexc("muted"))
            edit.setMinimumHeight(36)
            row.addWidget(lb)
            row.addWidget(edit, 1)
            self.body.addLayout(row)
        self.error = QLabel("", self.card)
        self.error.setObjectName("errorText")
        self.error.hide()
        self.body.addWidget(self.error)
        self.add_button("取消", "secondary", self.reject)
        self.add_button("保存", "primary", self._on_ok, default=True)
        QTimer.singleShot(0, lambda: (self.name_edit.setFocus(), self.name_edit.selectAll()))

    def _on_ok(self):
        if not self.name_edit.text().strip():
            self.error.setText("歌曲名不能为空")
            self.error.show()
            self.adjustSize()
            return
        self.accept()

    def values(self) -> tuple[str, str]:
        artist = self.artist_edit.text().strip()
        if artist == "未知歌手":
            artist = ""
        return self.name_edit.text().strip(), artist


# ============================================================ track info

class TrackInfoDialog(BaseDialog):
    def __init__(self, parent, info: dict):
        super().__init__(parent, "歌曲信息", 440)
        card = QFrame(self.card)
        card.setObjectName("softPanel")
        grid = QVBoxLayout(card)
        grid.setContentsMargins(16, 12, 16, 12)
        grid.setSpacing(9)
        for key, value in info.items():
            row = QHBoxLayout()
            k = QLabel(key, card)
            k.setFixedWidth(86)
            k.setStyleSheet("color: %s; font-size: 12.5px;" % theme.hexc("muted"))
            v = QLabel(str(value), card)
            v.setWordWrap(True)
            v.setTextInteractionFlags(Qt.TextSelectableByMouse)
            v.setStyleSheet("font-size: 13.5px;")
            row.addWidget(k)
            row.addWidget(v, 1)
            grid.addLayout(row)
        self.body.addWidget(card)
        self.add_button("关闭", "primary", self.accept, default=True)


# ============================================================ settings

class SettingsDialog(BaseDialog):
    def __init__(self, parent):
        super().__init__(parent, "设置", 520)
        self.chosen: str | None = None
        self.new_theme: str | None = None
        self._fmt = store.get_setting("importFormat")
        self._theme = store.get_setting("theme")

        self.body.addWidget(self._section_label("导入音乐"))
        self.body.addWidget(self._action_panel(
            "导入文件（可多选）", "从本机选择 MP3 / WAV / FLAC 音频文件，确认后可修改歌曲名、歌曲名称与歌手",
            "选择文件…", lambda: self._pick("import_files")))
        self.body.addWidget(self._action_panel(
            "导入文件夹", "递归检索目录下的全部 MP3 / WAV / FLAC 音频",
            "选择文件夹…", lambda: self._pick("import_folder")))
        self.body.addWidget(self._action_panel(
            "链接导入（B 站视频链接）", "批量粘贴链接或分享文本，解析确认后下载并转换音频、抓取封面",
            "导入链接…", lambda: self._pick("link_import")))

        self.body.addWidget(self._section_label("输出与外观"))
        # format segment
        fmt_panel = QFrame(self.card)
        fmt_panel.setObjectName("softPanel")
        fl = QHBoxLayout(fmt_panel)
        fl.setContentsMargins(14, 10, 10, 10)
        fl.setSpacing(10)
        left = QVBoxLayout()
        left.setSpacing(2)
        fl_title = QLabel("链接导入输出格式", fmt_panel)
        fl_title.setStyleSheet("font-weight: 600;")
        self._fmt_desc = QLabel("", fmt_panel)
        self._fmt_desc.setStyleSheet("color: %s; font-size: 12px;" % theme.hexc("muted"))
        left.addWidget(fl_title)
        left.addWidget(self._fmt_desc)
        fl.addLayout(left, 1)
        seg_wrap = QFrame(fmt_panel)
        seg_wrap.setObjectName("fieldBox")
        sl = QHBoxLayout(seg_wrap)
        sl.setContentsMargins(3, 3, 3, 3)
        sl.setSpacing(2)
        self._fmt_group = QButtonGroup(self)
        self._fmt_group.setExclusive(True)
        for val, text in (("wav", "WAV"), ("mp3", "MP3")):
            b = QPushButton(text, seg_wrap)
            b.setObjectName("seg")
            b.setCheckable(True)
            b.setCursor(QCursor(Qt.PointingHandCursor))
            b.setChecked(self._fmt == val)
            b.clicked.connect(lambda _c=False, v=val: self._set_fmt(v))
            self._fmt_group.addButton(b)
            sl.addWidget(b)
        fl.addWidget(seg_wrap)
        self._update_fmt_desc()
        self.body.addWidget(fmt_panel)

        # theme segment
        th_panel = QFrame(self.card)
        th_panel.setObjectName("softPanel")
        tl = QHBoxLayout(th_panel)
        tl.setContentsMargins(14, 10, 10, 10)
        tl.setSpacing(10)
        th_left = QVBoxLayout()
        th_left.setSpacing(2)
        th_title = QLabel("主题", th_panel)
        th_title.setStyleSheet("font-weight: 600;")
        th_desc = QLabel("浅色（默认）/ 深色，切换后立即生效", th_panel)
        th_desc.setStyleSheet("color: %s; font-size: 12px;" % theme.hexc("muted"))
        th_left.addWidget(th_title)
        th_left.addWidget(th_desc)
        tl.addLayout(th_left, 1)
        th_wrap = QFrame(th_panel)
        th_wrap.setObjectName("fieldBox")
        thl = QHBoxLayout(th_wrap)
        thl.setContentsMargins(3, 3, 3, 3)
        thl.setSpacing(2)
        self._theme_group = QButtonGroup(self)
        self._theme_group.setExclusive(True)
        for val, text in (("light", "浅色"), ("dark", "深色")):
            b = QPushButton(text, th_wrap)
            b.setObjectName("seg")
            b.setCheckable(True)
            b.setCursor(QCursor(Qt.PointingHandCursor))
            b.setChecked(self._theme == val)
            b.clicked.connect(lambda _c=False, v=val: self._set_theme(v))
            self._theme_group.addButton(b)
            thl.addWidget(b)
        tl.addWidget(th_wrap)
        self.body.addWidget(th_panel)

        self.body.addWidget(self._section_label("数据"))
        clear_panel = QFrame(self.card)
        clear_panel.setObjectName("softPanel")
        cl = QHBoxLayout(clear_panel)
        cl.setContentsMargins(14, 10, 10, 10)
        cl_left = QVBoxLayout()
        cl_left.setSpacing(2)
        c_title = QLabel("清空播放列表", clear_panel)
        c_title.setStyleSheet("font-weight: 600;")
        c_desc = QLabel("删除全部歌曲、目录、歌单、歌词与封面缓存（不影响其他设置）", clear_panel)
        c_desc.setStyleSheet("color: %s; font-size: 12px;" % theme.hexc("muted"))
        cl_left.addWidget(c_title)
        cl_left.addWidget(c_desc)
        cl.addLayout(cl_left, 1)
        clear_btn = QPushButton("清空…", clear_panel)
        clear_btn.setObjectName("dangerSoft")
        clear_btn.setCursor(QCursor(Qt.PointingHandCursor))
        clear_btn.clicked.connect(lambda: self._pick("clear"))
        cl.addWidget(clear_btn)
        self.body.addWidget(clear_panel)

        self.add_button("关闭", "secondary", self.reject)

    def _section_label(self, text: str) -> QLabel:
        lbl = QLabel(text, self.card)
        lbl.setStyleSheet("color: %s; font-size: 12px; font-weight: 600; padding-top: 2px;"
                          % theme.hexc("muted"))
        return lbl

    def _action_panel(self, title: str, desc: str, btn_text: str, on_click) -> QFrame:
        panel = QFrame(self.card)
        panel.setObjectName("softPanel")
        hl = QHBoxLayout(panel)
        hl.setContentsMargins(14, 10, 10, 10)
        hl.setSpacing(10)
        left = QVBoxLayout()
        left.setSpacing(2)
        t = QLabel(title, panel)
        t.setStyleSheet("font-weight: 600;")
        d = QLabel(desc, panel)
        d.setStyleSheet("color: %s; font-size: 12px;" % theme.hexc("muted"))
        d.setWordWrap(True)
        left.addWidget(t)
        left.addWidget(d)
        hl.addLayout(left, 1)
        btn = QPushButton(btn_text, panel)
        btn.setObjectName("secondary")
        btn.setCursor(QCursor(Qt.PointingHandCursor))
        btn.clicked.connect(on_click)
        hl.addWidget(btn, 0, Qt.AlignVCenter)
        return panel

    def _pick(self, action: str):
        self.chosen = action
        self.accept()

    def _set_fmt(self, val: str):
        self._fmt = "mp3" if val == "mp3" else "wav"
        store.set_setting("importFormat", self._fmt)
        self._update_fmt_desc()

    def _update_fmt_desc(self):
        self._fmt_desc.setText("当前：WAV（无损 PCM 16-bit，默认）" if self._fmt == "wav"
                               else "当前：MP3（320 kbps，ID3v2.3 标签）")

    def _set_theme(self, val: str):
        self._theme = "dark" if val == "dark" else "light"
        store.set_setting("theme", self._theme)
        self.new_theme = self._theme
        self.accept()


# ============================================================ folder picker

class FolderPickerDialog(BaseDialog):
    def __init__(self, parent, initial: str = "", title: str = "保存到"):
        super().__init__(parent, title, 420)
        self.body.addWidget(_wrap_label("选择保存目录（支持多级目录，可在当前选中目录下新建目录）",
                                        parent=self.card))
        self.list = QListWidget(self.card)
        self.list.setObjectName("pickList")
        self.list.setMinimumHeight(240)
        self.list.setMaximumHeight(330)
        self.list.itemDoubleClicked.connect(lambda _i: self.accept())
        self.body.addWidget(self.list)
        self._initial = initial or ""
        self._reload(select_path=self._initial)
        new_btn = QPushButton("＋ 新建目录", self.card)
        new_btn.setObjectName("secondary")
        new_btn.setCursor(QCursor(Qt.PointingHandCursor))
        new_btn.clicked.connect(self._new_folder)
        self.add_footer_widget(new_btn)
        self.add_button("取消", "secondary", self.reject)
        self.add_button("确定", "primary", self.accept, default=True)

    def _reload(self, select_path: str = "") -> None:
        self.list.clear()
        self._add_row("音乐根目录", "")
        for f in library.all_folders():
            prefix = "　" * f.depth
            label = "%s%s（%d 首）" % (prefix, f.name, f.count)
            self._add_row(label, f.path)
        row = 0
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole) == select_path:
                row = i
                break
        self.list.setCurrentRow(row)

    def _add_row(self, text: str, path: str) -> None:
        item = QListWidgetItem(text)
        item.setData(Qt.UserRole, path)
        item.setSizeHint(QSize(10, 38))
        self.list.addItem(item)

    def _new_folder(self) -> None:
        cur = self.list.currentItem()
        parent_folder = cur.data(Qt.UserRole) if cur is not None else ""
        where = "「%s」" % (library.base_name(parent_folder) or "音乐根目录")
        name = ask_text(
            self, "新建目录", "在%s下创建新目录" % where, "", "创建",
            "输入目录名称",
            validator=lambda s: "目录名不能为空" if not s else (
                "目录名过长" if len(library.sanitize_title(s)) > 100 else None),
        )
        if name is None:
            return
        try:
            d = library.create_folder(parent_folder, name)
        except OSError as exc:
            alert(self, "创建目录失败", str(exc) or "未知错误")
            return
        new_path = library.rel_key(d)
        self._reload(select_path=new_path)

    def selected_folder(self) -> str:
        cur = self.list.currentItem()
        if cur is None:
            return ""
        return str(cur.data(Qt.UserRole) or "")


# ============================================================ link import

class LinkImportDialog(BaseDialog):
    def __init__(self, parent, target_folder: str = ""):
        super().__init__(parent, "链接导入", 540)
        self._target = target_folder or ""
        self.body.addWidget(_wrap_label(
            "粘贴 B 站视频链接（BV 号 / av 号 / b23.tv 短链均可），每行一条可批量导入；"
            "也可直接粘贴带标题的分享文本，自动提取网址。", parent=self.card))
        self.text = QPlainTextEdit(self.card)
        self.text.setPlaceholderText("每行一条 B 站链接，例如：\nhttps://www.bilibili.com/video/BV...\nhttps://b23.tv/...")
        self.text.setMinimumHeight(120)
        self.text.setMaximumHeight(150)
        self.body.addWidget(self.text)
        self.all_pages_cb = QCheckBox("多 P 合集导入全部分 P（不勾选时只导入第 1 P；带 ?p=N 的链接只导入该 P）", self.card)
        self.body.addWidget(self.all_pages_cb)
        folder_panel = QFrame(self.card)
        folder_panel.setObjectName("softPanel")
        fl = QHBoxLayout(folder_panel)
        fl.setContentsMargins(14, 8, 8, 8)
        fl.setSpacing(8)
        cap = QLabel("保存到", folder_panel)
        cap.setStyleSheet("color: %s; font-size: 12px;" % theme.hexc("muted"))
        self.folder_label = QLabel("", folder_panel)
        self.folder_label.setStyleSheet("font-weight: 600;")
        change = QPushButton("更改…", folder_panel)
        change.setObjectName("secondary")
        change.setCursor(QCursor(Qt.PointingHandCursor))
        change.clicked.connect(self._pick_folder)
        fl.addWidget(cap)
        fl.addWidget(self.folder_label, 1)
        fl.addWidget(change)
        self.body.addWidget(folder_panel)
        self._refresh_folder_label()
        fmt = str(store.get_setting("importFormat") or "wav").upper()
        note = QLabel(
            "当前输出格式：%s（可在 设置 → 链接导入输出格式 中切换 WAV / MP3）。"
            "解析完成后会先弹出确认弹窗（可修改歌曲名 / 歌曲名称 / 歌手），确认后再下载转换并抓取封面；"
            "中间文件无论成功失败都会自动清理。" % fmt, self.card)
        note.setWordWrap(True)
        note.setStyleSheet("color: %s; font-size: 12px;" % theme.hexc("muted"))
        self.body.addWidget(note)
        self.error = QLabel("", self.card)
        self.error.setObjectName("errorText")
        self.error.hide()
        self.body.addWidget(self.error)
        self.add_button("取消", "secondary", self.reject)
        self.add_button("解析并导入", "primary", self._on_ok, default=True)

    def _refresh_folder_label(self) -> None:
        self.folder_label.setText(self._target if self._target else "音乐根目录")

    def _pick_folder(self) -> None:
        dlg = FolderPickerDialog(self, self._target)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._target = dlg.selected_folder()
            self._refresh_folder_label()

    def _on_ok(self) -> None:
        if not self.text.toPlainText().strip():
            self.error.setText("请输入 B 站视频链接")
            self.error.show()
            self.adjustSize()
            return
        self.accept()

    def links_text(self) -> str:
        return self.text.toPlainText().strip()

    def all_pages(self) -> bool:
        return self.all_pages_cb.isChecked()

    def target_folder(self) -> str:
        return self._target


# ============================================================ lyrics chooser

class LyricsChooserDialog(BaseDialog):
    def __init__(self, parent, cached, track_title: str = ""):
        super().__init__(parent, "歌词备选（点击切换）", 480)
        self.chosen: int | None = None
        if track_title:
            self.body.addWidget(_wrap_label(track_title, parent=self.card))
        self.list = QListWidget(self.card)
        self.list.setObjectName("pickList")
        for i, c in enumerate(cached.candidates):
            dur = "  [%s]" % format_clock(c.duration_ms) if c.duration_ms > 0 else ""
            head = "%d. %s%s" % (i + 1, c.name, (" - " + c.artist) if c.artist else "")
            mark = "   ✓ 当前" if i == cached.selected else ""
            pending = "   （未缓存）" if not (c.lrc or "").strip() else ""
            item = QListWidgetItem(head + dur + mark + pending)
            item.setData(Qt.UserRole, i)
            item.setSizeHint(QSize(10, 40))
            self.list.addItem(item)
        self.list.setCurrentRow(cached.selected)
        self.list.setFixedHeight(min(330, max(96, len(cached.candidates) * 42 + 12)))
        self.list.itemClicked.connect(lambda it: self._pick(int(it.data(Qt.UserRole))))
        self.body.addWidget(self.list)
        self.add_button("关闭", "secondary", self.reject)

    def _pick(self, idx: int) -> None:
        self.chosen = idx
        self.accept()


class QueueDialog(BaseDialog):
    def __init__(self, parent, tracks: list, current_index: int):
        super().__init__(parent, "播放列表（%d）" % len(tracks), 460)
        self.chosen: int | None = None
        self.list = QListWidget(self.card)
        self.list.setObjectName("pickList")
        for i, t in enumerate(tracks):
            text = "%d. %s" % (i + 1, t.title)
            if t.artist and t.artist != "未知歌手":
                text += "  -  " + t.artist
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, i)
            item.setSizeHint(QSize(10, 40))
            self.list.addItem(item)
        if 0 <= current_index < len(tracks):
            self.list.setCurrentRow(current_index)
        self.list.setFixedHeight(min(360, max(96, len(tracks) * 42 + 12)))
        self.list.itemClicked.connect(lambda it: self._pick(int(it.data(Qt.UserRole))))
        self.body.addWidget(self.list)
        self.add_button("关闭", "secondary", self.reject)

    def _pick(self, idx: int) -> None:
        self.chosen = idx
        self.accept()


# ============================================================ add songs / playlists

def _ellipsis(text: str, limit: int) -> str:
    s = text or ""
    return s if len(s) <= limit else s[:max(1, limit - 1)] + "…"


class AddFromHomeDialog(BaseDialog):
    def __init__(self, parent, tracks: list, playlist_name: str = ""):
        super().__init__(parent, "从主页添加歌曲（%d）" % len(tracks), 540)
        self._tracks = tracks
        self._checks: list[QCheckBox] = []
        hint = "已在歌单中的歌曲不再列出" + ((" · " + playlist_name) if playlist_name else "")
        self.body.addWidget(_wrap_label(hint, parent=self.card))
        if not tracks:
            empty = _wrap_label("主页没有可添加的歌曲", parent=self.card)
            empty.setAlignment(Qt.AlignCenter)
            empty.setMinimumHeight(90)
            self.body.addWidget(empty)
        else:
            scroll = QScrollArea(self.card)
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            holder = QWidget()
            holder.setStyleSheet("background: transparent;")
            box = QVBoxLayout(holder)
            box.setContentsMargins(0, 0, 6, 0)
            box.setSpacing(2)
            for t in tracks:
                cb = QCheckBox(holder)
                cb.setObjectName("pickCheck")
                cb.setCursor(QCursor(Qt.PointingHandCursor))
                title = _ellipsis(t.title, 34)
                art = _ellipsis(t.artist or "未知歌手", 16)
                dur = format_clock(t.duration_ms) if t.duration_ms > 0 else "--:--"
                cb.setText("%s    ·  %s  ·  %s" % (title, art, dur))
                cb.setProperty("track_path", t.path)
                cb.toggled.connect(self._update_count)
                self._checks.append(cb)
                box.addWidget(cb)
            box.addStretch(1)
            scroll.setWidget(holder)
            scroll.setFixedHeight(min(390, max(120, len(tracks) * 42 + 8)))
            self.body.addWidget(scroll)
        self.count_label = QLabel("已选 0 首", self.card)
        self.count_label.setStyleSheet("color: %s; font-size: 12.5px;" % theme.hexc("muted"))
        self.footer.insertWidget(0, self.count_label)
        self.add_button("取消", "secondary", self.reject)
        self.add_btn = self.add_button("添加", "primary", self.accept, default=True)
        self.add_btn.setEnabled(False)

    def _update_count(self):
        n = len(self.selected_paths())
        self.count_label.setText("已选 %d 首" % n)
        self.add_btn.setEnabled(n > 0)
        self.add_btn.setText("添加（%d）" % n if n else "添加")

    def selected_paths(self) -> list[str]:
        return [str(cb.property("track_path")) for cb in self._checks if cb.isChecked()]

    def selected_tracks(self) -> list:
        paths = set(self.selected_paths())
        return [t for t in self._tracks if t.path in paths]


class AddToPlaylistDialog(BaseDialog):
    def __init__(self, parent, count: int, infos: list):
        super().__init__(parent, "添加到歌单（%d 首）" % count, 420)
        self.choice: str | None = None
        self.body.addWidget(_wrap_label("选择要添加到的歌单，或新建一个歌单", parent=self.card))
        scroll = QScrollArea(self.card)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        holder = QWidget()
        holder.setStyleSheet("background: transparent;")
        box = QVBoxLayout(holder)
        box.setContentsMargins(0, 0, 6, 0)
        box.setSpacing(6)
        for info in infos:
            b = QPushButton("%s（%d 首）" % (info.name, info.count), holder)
            b.setObjectName("listBtn")
            b.setCursor(QCursor(Qt.PointingHandCursor))
            b.clicked.connect(lambda _c=False, pid=info.id: self._choose(pid))
            box.addWidget(b)
        new_b = QPushButton("＋ 新建歌单…", holder)
        new_b.setObjectName("listBtn")
        new_b.setCursor(QCursor(Qt.PointingHandCursor))
        new_b.clicked.connect(lambda: self._choose("__new__"))
        box.addWidget(new_b)
        box.addStretch(1)
        scroll.setWidget(holder)
        scroll.setFixedHeight(min(340, max(100, (len(infos) + 1) * 48 + 10)))
        self.body.addWidget(scroll)
        self.add_button("取消", "secondary", self.reject)

    def _choose(self, pid: str) -> None:
        self.choice = pid
        self.accept()


class PlaylistSmallMenuDialog(BaseDialog):
    """Two-or-three item action chooser (playlist / folder actions)."""

    def __init__(self, parent, title: str, actions: list[tuple[str, str, str, bool]]):
        """actions: [(key, label, style, destructive)]"""
        super().__init__(parent, title, 360)
        self.choice: str | None = None
        for key, label, style, _destructive in actions:
            b = QPushButton(label, self.card)
            b.setObjectName(style)
            b.setCursor(QCursor(Qt.PointingHandCursor))
            b.clicked.connect(lambda _c=False, k=key: self._choose(k))
            self.body.addWidget(b)
        self.add_button("取消", "secondary", self.reject)

    def _choose(self, key: str) -> None:
        self.choice = key
        self.accept()
