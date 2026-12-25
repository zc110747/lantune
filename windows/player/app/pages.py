"""Pages and bars: HomePage, PlayerPage, PlaylistsPage, MiniPlayerBar."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QAction, QColor, QCursor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QSlider,
    QStackedWidget, QVBoxLayout, QWidget,
)

from . import icons, playlists, store, theme
from .lyrics import Lyrics
from .models import PlaylistInfo, Track
from .player import MODE_ORDER, MODE_REPEAT_ONE, MODE_SHUFFLE
from .row_list import RowList
from .util import format_clock
from .widgets import DiscWidget, ElidedLabel, IconButton, LyricsView, RoundButton, ThumbLabel

SORT_LABELS = ("默认顺序", "名称", "歌手", "时长")
SORT_FULL = ("默认顺序（导入 / 歌单顺序）", "名称", "歌手", "时长（短→长）")


# ===================================================================== Home

class HomePage(QWidget):
    trackActivated = Signal(object)
    trackMenuRequested = Signal(object, QPoint)
    importRequested = Signal()
    selectionDeleteRequested = Signal()
    selectionAddPlaylistRequested = Signal()
    selectionChanged = Signal()
    viewChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("page")
        self._all_tracks: list[Track] = []
        self._visible_tracks: list[Track] = []
        self._query = ""
        self._sort_mode = int(store.get_setting("sortMode", 0)) % 4
        self._selecting = False
        self._checked: set[str] = set()
        self._playing_path: str | None = None
        self._empty_mode = "empty"

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 20, 28, 10)
        root.setSpacing(12)

        hdr = QHBoxLayout()
        hdr.setSpacing(12)
        title_box = QVBoxLayout()
        title_box.setSpacing(1)
        self.title_btn = QPushButton("主页", self)
        self.title_btn.setObjectName("pageTitleBtn")
        self.title_btn.setCursor(QCursor(Qt.ArrowCursor))
        self.title_btn.setFocusPolicy(Qt.NoFocus)
        self.title_btn.setEnabled(False)
        self.subtitle = QLabel("0 首歌曲", self)
        self.subtitle.setObjectName("muted")
        self.subtitle.setStyleSheet("font-size: 12.5px;")
        title_box.addWidget(self.title_btn, 0, Qt.AlignLeft)
        title_box.addWidget(self.subtitle, 0, Qt.AlignLeft)
        hdr.addLayout(title_box)
        hdr.addStretch(1)

        self.controls = QWidget(self)
        cl = QHBoxLayout(self.controls)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(8)
        self.search = QLineEdit(self.controls)
        self.search.setObjectName("searchBox")
        self.search.setPlaceholderText("搜索音乐、歌曲名、歌手…")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(280)
        self.search.setMinimumHeight(36)
        self._search_action = self.search.addAction(
            icons.icon("search", theme.color("muted"), 16), QLineEdit.ActionPosition.LeadingPosition)
        self.search.textChanged.connect(self._on_search_changed)
        self.sort_btn = QPushButton("排序：默认顺序", self.controls)
        self.sort_btn.setObjectName("pill")
        self.sort_btn.setCursor(QCursor(Qt.PointingHandCursor))
        self.sort_btn.setFocusPolicy(Qt.NoFocus)
        self.sort_btn.setIcon(icons.icon("sort", theme.color("text_secondary"), 15))
        self.sort_btn.setIconSize(QSize(15, 15))
        self.sort_btn.clicked.connect(self._show_sort_menu)
        self.select_btn = QPushButton("多选", self.controls)
        self.select_btn.setObjectName("secondary")
        self.select_btn.setCursor(QCursor(Qt.PointingHandCursor))
        self.select_btn.setFocusPolicy(Qt.NoFocus)
        self.select_btn.clicked.connect(lambda: self.enter_selection(None))
        cl.addWidget(self.search)
        cl.addWidget(self.sort_btn)
        cl.addWidget(self.select_btn)
        hdr.addWidget(self.controls, 0, Qt.AlignBottom)
        root.addLayout(hdr)

        # selection header (replaces search / sort / multi-select)
        self.selection_bar = QWidget(self)
        sb = QHBoxLayout(self.selection_bar)
        sb.setContentsMargins(0, 0, 0, 0)
        sb.setSpacing(10)
        self.sel_cancel = QPushButton("取消", self.selection_bar)
        self.sel_cancel.setObjectName("ghost")
        self.sel_cancel.setCursor(QCursor(Qt.PointingHandCursor))
        self.sel_cancel.clicked.connect(self.exit_selection)
        self.sel_count = QLabel("已选 0 首", self.selection_bar)
        self.sel_count.setObjectName("sectionTitle")
        self.sel_all = QPushButton("全选", self.selection_bar)
        self.sel_all.setObjectName("secondary")
        self.sel_all.setCursor(QCursor(Qt.PointingHandCursor))
        self.sel_all.clicked.connect(self._toggle_select_all)
        sb.addWidget(self.sel_cancel)
        sb.addWidget(self.sel_count)
        sb.addStretch(1)
        sb.addWidget(self.sel_all)
        self.selection_bar.hide()
        root.addWidget(self.selection_bar)

        self.stack = QStackedWidget(self)
        self.list = RowList(self.stack, mode="home")
        self.list.rowClicked.connect(self._on_row_clicked)
        self.list.moreRequested.connect(self._on_more)
        self.list.contextRequested.connect(self._on_context)
        self.list.selectionToggled.connect(self._toggle_checked)
        self.stack.addWidget(self.list)

        self.empty_page = QWidget(self.stack)
        el = QVBoxLayout(self.empty_page)
        el.setContentsMargins(0, 0, 0, 40)
        el.addStretch(2)
        self.empty_icon = QLabel(self.empty_page)
        self.empty_icon.setAlignment(Qt.AlignCenter)
        el.addWidget(self.empty_icon)
        el.addSpacing(6)
        self.empty_title = QLabel("还没有音乐", self.empty_page)
        self.empty_title.setAlignment(Qt.AlignCenter)
        self.empty_title.setStyleSheet("font-size: 17px; font-weight: 600;")
        el.addWidget(self.empty_title)
        self.empty_desc = QLabel("导入本地文件、文件夹，或通过 B 站链接导入", self.empty_page)
        self.empty_desc.setObjectName("muted")
        self.empty_desc.setAlignment(Qt.AlignCenter)
        self.empty_desc.setWordWrap(True)
        el.addWidget(self.empty_desc)
        el.addSpacing(8)
        self.empty_btn = QPushButton("导入音乐", self.empty_page)
        self.empty_btn.setObjectName("primary")
        self.empty_btn.setCursor(QCursor(Qt.PointingHandCursor))
        self.empty_btn.clicked.connect(self.importRequested.emit)
        el.addWidget(self.empty_btn, 0, Qt.AlignHCenter)
        el.addStretch(3)
        self.stack.addWidget(self.empty_page)
        root.addWidget(self.stack, 1)

        self.selection_actions = QWidget(self)
        sa = QHBoxLayout(self.selection_actions)
        sa.setContentsMargins(0, 0, 0, 2)
        sa.setSpacing(10)
        hint = QLabel("点击歌曲勾选；批量删除会移除文件与相关缓存", self.selection_actions)
        hint.setObjectName("muted")
        hint.setStyleSheet("font-size: 12px;")
        self.sel_playlist = QPushButton("收藏到歌单", self.selection_actions)
        self.sel_playlist.setObjectName("secondary")
        self.sel_playlist.setCursor(QCursor(Qt.PointingHandCursor))
        self.sel_playlist.clicked.connect(self.selectionAddPlaylistRequested.emit)
        self.sel_delete = QPushButton("删除", self.selection_actions)
        self.sel_delete.setObjectName("danger")
        self.sel_delete.setCursor(QCursor(Qt.PointingHandCursor))
        self.sel_delete.clicked.connect(self.selectionDeleteRequested.emit)
        sa.addWidget(hint)
        sa.addStretch(1)
        sa.addWidget(self.sel_playlist)
        sa.addWidget(self.sel_delete)
        self.selection_actions.hide()
        root.addWidget(self.selection_actions)

        self._update_sort_text()
        self._update_empty_icon()

    # --------------------------------------------------------------- data
    def set_library(self, tracks: list[Track]) -> None:
        """Flat song list; no folder navigation."""
        if self._selecting:
            self.exit_selection(emit=False)
        self._all_tracks = list(tracks)
        self._rebuild(emit=True)

    def update_playing(self, path: str | None) -> None:
        self._playing_path = path
        self.list.set_playing(path)

    def visible_tracks(self) -> list[Track]:
        return list(self._visible_tracks)

    @staticmethod
    def _matches(t: Track, q: str) -> bool:
        name = Path(t.path).name
        return (q in (t.title or "").lower() or q in (t.song_title or "").lower()
                or q in (t.artist or "").lower() or q in name.lower())

    def _rebuild(self, emit: bool = True) -> None:
        q = self._query.lower()
        tracks = [t for t in self._all_tracks if not q or self._matches(t, q)]
        mode = self._sort_mode
        if mode == 1:
            tracks.sort(key=lambda t: (t.title or "").casefold())
        elif mode == 2:
            tracks.sort(key=lambda t: ((t.artist or "").casefold(), (t.title or "").casefold()))
        elif mode == 3:
            tracks.sort(key=lambda t: int(t.duration_ms or 0))
        self._visible_tracks = tracks

        rows = [{"type": "track", "track": t} for t in tracks]
        self.list.set_rows(rows)
        self.list.set_playing(self._playing_path)

        # title / subtitle
        self.title_btn.setText("主页")
        self.title_btn.setEnabled(False)
        self.title_btn.setCursor(QCursor(Qt.ArrowCursor))
        if q:
            self.subtitle.setText("找到 %d 首" % len(tracks))
        else:
            self.subtitle.setText("%d 首歌曲" % len(tracks))

        truly_empty = not self._all_tracks
        no_result = bool(q) and not tracks
        if truly_empty or no_result:
            self._empty_mode = "empty" if truly_empty else "search"
            self._apply_empty_text()
            self.stack.setCurrentIndex(1)
        else:
            self.stack.setCurrentIndex(0)
        self._update_selection_ui()
        if emit:
            self.viewChanged.emit()

    def _apply_empty_text(self) -> None:
        if self._empty_mode == "empty":
            self.empty_title.setText("还没有音乐")
            self.empty_desc.setText("导入本地文件、文件夹，或通过 B 站链接导入")
            self.empty_btn.show()
            self._update_empty_icon()
        else:
            self.empty_title.setText("没有匹配的内容")
            self.empty_desc.setText("换个关键词试试，或清空搜索框")
            self.empty_btn.hide()
            self.empty_icon.setPixmap(icons.pixmap("search", theme.color("glyph"), 46))

    def _update_empty_icon(self) -> None:
        if self._empty_mode == "empty":
            self.empty_icon.setPixmap(icons.pixmap("music", theme.color("glyph"), 46))

    # --------------------------------------------------------------- search / sort
    def _on_search_changed(self, text: str) -> None:
        if self._selecting:
            return
        self._query = (text or "").strip()
        self._rebuild(emit=True)

    def _update_sort_text(self) -> None:
        self.sort_btn.setText("排序：" + SORT_LABELS[self._sort_mode])

    def _show_sort_menu(self) -> None:
        menu = QMenu(self)
        for i, label in enumerate(SORT_FULL):
            act = QAction(label, menu)
            act.setCheckable(True)
            act.setChecked(i == self._sort_mode)
            act.triggered.connect(lambda _c=False, idx=i: self._set_sort(idx))
            menu.addAction(act)
        menu.exec(self.sort_btn.mapToGlobal(QPoint(0, self.sort_btn.height() + 4)))

    def _set_sort(self, idx: int) -> None:
        self._sort_mode = int(idx) % 4
        store.set_setting("sortMode", self._sort_mode)
        self._update_sort_text()
        self._rebuild(emit=True)

    # --------------------------------------------------------------- rows
    def _anchor_for_row(self, row: int) -> QPoint:
        rect = self.list.visualItemRect(self.list.item(row))
        return self.list.viewport().mapToGlobal(QPoint(rect.right() - 70, rect.bottom() - 6))

    def _on_row_clicked(self, row: int) -> None:
        data = self.list.row_data(row) or {}
        if data.get("type") == "track":
            t: Track = data["track"]
            if self._selecting:
                self._toggle_checked(t.path)
            else:
                self.trackActivated.emit(t)

    def _on_more(self, row: int) -> None:
        self._emit_menu(self.list.row_data(row) or {}, self._anchor_for_row(row))

    def _on_context(self, row: int, global_pos: QPoint) -> None:
        self._emit_menu(self.list.row_data(row) or {}, global_pos)

    def _emit_menu(self, data: dict, global_pos: QPoint) -> None:
        if self._selecting:
            return
        if data.get("type") == "track":
            self.trackMenuRequested.emit(data["track"], global_pos)

    # --------------------------------------------------------------- selection
    def enter_selection(self, initial_path: str | None = None) -> None:
        if not self._visible_tracks and initial_path is None:
            return
        self._selecting = True
        self._checked = {initial_path} if initial_path else set()
        self.list.set_selection_mode(True, self._checked)
        self.controls.hide()
        self.selection_bar.show()
        self.selection_actions.show()
        self._update_selection_ui()

    def exit_selection(self, emit: bool = True) -> None:
        if not self._selecting:
            return
        self._selecting = False
        self._checked = set()
        self.list.set_selection_mode(False)
        self.controls.show()
        self.selection_bar.hide()
        self.selection_actions.hide()
        if emit:
            self.selectionChanged.emit()

    def is_selecting(self) -> bool:
        return self._selecting

    def _toggle_checked(self, path: str) -> None:
        if path in self._checked:
            self._checked.discard(path)
        else:
            self._checked.add(path)
        self.list.set_checked(self._checked)
        self._update_selection_ui()

    def _toggle_select_all(self) -> None:
        if not self._visible_tracks:
            return
        if len(self._checked) == len(self._visible_tracks) and all(
                t.path in self._checked for t in self._visible_tracks):
            self._checked.clear()
        else:
            self._checked = {t.path for t in self._visible_tracks}
        self.list.set_checked(self._checked)
        self._update_selection_ui()

    def _update_selection_ui(self) -> None:
        n = len(self._checked)
        self.sel_count.setText("已选 %d 首" % n)
        all_checked = bool(self._visible_tracks) and n == len(self._visible_tracks)
        self.sel_all.setText("取消全选" if all_checked else "全选")
        self.sel_delete.setEnabled(n > 0)
        self.sel_playlist.setEnabled(n > 0)

    def selected_tracks(self) -> list[Track]:
        return [t for t in self._visible_tracks if t.path in self._checked]

    # --------------------------------------------------------------- theme
    def refresh_theme(self) -> None:
        self._search_action.setIcon(icons.icon("search", theme.color("muted"), 16))
        self.sort_btn.setIcon(icons.icon("sort", theme.color("text_secondary"), 15))
        if self._empty_mode == "empty":
            self._update_empty_icon()
        else:
            self._apply_empty_text()
        self.list.viewport().update()


# =================================================================== Player

class PlayerPage(QWidget):
    favoriteToggled = Signal()
    lyricsChooserRequested = Signal()
    queueRequested = Signal()
    offsetDeltaRequested = Signal(int)
    goHomeRequested = Signal()

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.setObjectName("page")
        self.controller = controller
        self._track_path: str | None = None
        self._lyrics: Lyrics | None = None
        self._offset_ms = 0
        self._duration_ms = 0
        self._position_ms = 0
        self._dragging = False
        self._press_pos: QPoint | None = None
        self._swiping = False

        root = QVBoxLayout(self)
        root.setContentsMargins(32, 16, 32, 16)
        root.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(8)
        cap = QLabel("正在播放", self)
        cap.setObjectName("muted")
        cap.setStyleSheet("font-size: 13px; font-weight: 600;")
        header.addWidget(cap)
        header.addStretch(1)
        self.queue_btn = QPushButton("播放队列", self)
        self.queue_btn.setObjectName("secondary")
        self.queue_btn.setCursor(QCursor(Qt.PointingHandCursor))
        self.queue_btn.setFocusPolicy(Qt.NoFocus)
        self.queue_btn.setIcon(icons.icon("queue", theme.color("text_secondary"), 16))
        self.queue_btn.setIconSize(QSize(16, 16))
        self.queue_btn.clicked.connect(self.queueRequested.emit)
        header.addWidget(self.queue_btn)
        root.addLayout(header)

        self.stack = QStackedWidget(self)
        root.addWidget(self.stack, 1)

        # ---------------- empty state
        empty = QWidget(self.stack)
        el = QVBoxLayout(empty)
        el.setContentsMargins(0, 0, 0, 20)
        el.addStretch(2)
        ic = QLabel(empty)
        ic.setAlignment(Qt.AlignCenter)
        ic.setPixmap(icons.pixmap("disc", theme.color("glyph"), 64))
        self._empty_icon = ic
        el.addWidget(ic)
        el.addSpacing(10)
        et = QLabel("还没有播放的歌曲", empty)
        et.setAlignment(Qt.AlignCenter)
        et.setStyleSheet("font-size: 18px; font-weight: 600;")
        el.addWidget(et)
        ed = QLabel("去主页选一首歌开始播放吧", empty)
        ed.setObjectName("muted")
        ed.setAlignment(Qt.AlignCenter)
        el.addWidget(ed)
        el.addSpacing(12)
        go_btn = QPushButton("去主页", empty)
        go_btn.setObjectName("primary")
        go_btn.setCursor(QCursor(Qt.PointingHandCursor))
        go_btn.clicked.connect(self.goHomeRequested.emit)
        el.addWidget(go_btn, 0, Qt.AlignHCenter)
        el.addStretch(3)
        self.stack.addWidget(empty)

        # ---------------- player
        page = QWidget(self.stack)
        page_outer = QHBoxLayout(page)
        page_outer.setContentsMargins(0, 0, 0, 0)
        page_outer.addStretch(1)
        column = QWidget(page)
        column.setFixedWidth(760)
        pl = QVBoxLayout(column)
        pl.setContentsMargins(20, 0, 20, 0)
        pl.setSpacing(0)
        page_outer.addWidget(column)
        page_outer.addStretch(1)
        pl.addStretch(1)

        self.disc = DiscWidget(page, size=286)
        pl.addWidget(self.disc, 0, Qt.AlignHCenter)
        pl.addSpacing(20)

        self.title_label = ElidedLabel("", page)
        self.title_label.setAlignment(Qt.AlignCenter)
        self.title_label.setStyleSheet("font-size: 20px; font-weight: 700;")
        self.title_label.setFixedHeight(30)
        pl.addWidget(self.title_label)
        self.artist_label = ElidedLabel("", page)
        self.artist_label.setAlignment(Qt.AlignCenter)
        self.artist_label.setObjectName("muted")
        self.artist_label.setStyleSheet("font-size: 13px;")
        self.artist_label.setFixedHeight(22)
        pl.addWidget(self.artist_label)
        pl.addSpacing(12)

        ctrl = QHBoxLayout()
        ctrl.setSpacing(14)
        ctrl.addStretch(1)
        self.btn_mode = RoundButton("repeat", 42, 21, fg="text_secondary", tooltip="播放模式")
        self.btn_prev = RoundButton("prev", 46, 23, fg="text", tooltip="上一首")
        self.btn_play = RoundButton("play", 62, 27, bg="accent", fg="on_accent", tooltip="播放 / 暂停")
        self.btn_next = RoundButton("next", 46, 23, fg="text", tooltip="下一首")
        self.btn_fav = RoundButton("heart", 44, 22, fg="text_secondary", active_kind="heart_filled",
                                   active_fg="danger", tooltip="收藏到「我喜欢」")
        self.btn_fav.setCheckable(True)
        ctrl.addWidget(self.btn_mode)
        ctrl.addWidget(self.btn_prev)
        ctrl.addWidget(self.btn_play)
        ctrl.addWidget(self.btn_next)
        ctrl.addWidget(self.btn_fav)
        ctrl.addStretch(1)
        pl.addLayout(ctrl)
        pl.addSpacing(14)

        prog = QHBoxLayout()
        prog.setSpacing(10)
        self.cur_time = QLabel("00:00", page)
        self.cur_time.setObjectName("muted")
        self.cur_time.setStyleSheet("font-size: 12px;")
        self.cur_time.setFixedWidth(42)
        self.cur_time.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.slider = QSlider(Qt.Horizontal, page)
        self.slider.setRange(0, 1000)
        self.slider.setValue(0)
        self.slider.setPageStep(50)
        self.slider.setSingleStep(10)
        self.slider.setCursor(QCursor(Qt.PointingHandCursor))
        self.slider.sliderPressed.connect(self._on_slider_pressed)
        self.slider.sliderMoved.connect(self._on_slider_moved)
        self.slider.sliderReleased.connect(self._on_slider_released)
        self.total_time = QLabel("00:00", page)
        self.total_time.setObjectName("muted")
        self.total_time.setStyleSheet("font-size: 12px;")
        self.total_time.setFixedWidth(42)
        self.total_time.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        prog.addWidget(self.cur_time)
        prog.addWidget(self.slider, 1)
        prog.addWidget(self.total_time)
        pl.addLayout(prog)

        # lyrics block: view + vertical offset column (+ above, - below) on the right
        self.lyrics_row = QWidget(page)
        lr = QHBoxLayout(self.lyrics_row)
        lr.setContentsMargins(0, 4, 0, 0)
        lr.setSpacing(4)
        self.lyrics_view = LyricsView(self.lyrics_row)
        self.lyrics_view.setFixedHeight(164)
        lr.addWidget(self.lyrics_view, 1)
        self.offset_col = QWidget(self.lyrics_row)
        self.offset_col.setFixedWidth(48)
        ol = QVBoxLayout(self.offset_col)
        ol.setContentsMargins(0, 0, 0, 0)
        ol.setSpacing(4)
        ol.addStretch(1)
        self.btn_plus = RoundButton("plus", 30, 15, bg="soft", fg="accent",
                                    tooltip="歌词快进 0.25 秒")
        self.offset_value = QLabel("0.00s", self.offset_col)
        self.offset_value.setAlignment(Qt.AlignCenter)
        self.offset_value.setObjectName("muted")
        self.offset_value.setStyleSheet(
            "font-family: Consolas, 'Courier New', monospace; font-size: 12px;")
        self.offset_value.setToolTip("当前歌词偏移")
        self.btn_minus = RoundButton("minus", 30, 15, bg="soft", fg="accent",
                                     tooltip="歌词减慢 0.25 秒")
        ol.addWidget(self.btn_plus, 0, Qt.AlignHCenter)
        ol.addWidget(self.offset_value, 0, Qt.AlignHCenter)
        ol.addWidget(self.btn_minus, 0, Qt.AlignHCenter)
        ol.addStretch(1)
        lr.addWidget(self.offset_col, 0, Qt.AlignVCenter)
        self.lyrics_row.hide()
        pl.addWidget(self.lyrics_row)

        pl.addStretch(1)
        self.lyrics_btn = QPushButton("可选歌词", page)
        self.lyrics_btn.setObjectName("pill")
        self.lyrics_btn.setCursor(QCursor(Qt.PointingHandCursor))
        self.lyrics_btn.setFocusPolicy(Qt.NoFocus)
        self.lyrics_btn.setIcon(icons.icon("lyrics", theme.color("text_secondary"), 15))
        self.lyrics_btn.setIconSize(QSize(15, 15))
        self.lyrics_btn.setToolTip("打开歌词备选，切换检索到的歌词候选")
        self.lyrics_btn.clicked.connect(self.lyricsChooserRequested.emit)
        pl.addWidget(self.lyrics_btn, 0, Qt.AlignHCenter)
        self.stack.addWidget(page)

        self._page = page
        self._empty_page = empty

        # controller wiring
        self.btn_play.clicked.connect(self.controller.toggle)
        self.btn_prev.clicked.connect(self.controller.prev)
        self.btn_next.clicked.connect(self.controller.next)
        self.btn_mode.clicked.connect(self.controller.cycle_mode)
        self.controller.modeChanged.connect(self._update_mode_btn)
        self.btn_fav.clicked.connect(self.favoriteToggled.emit)
        self.btn_plus.clicked.connect(lambda: self.offsetDeltaRequested.emit(250))
        self.btn_minus.clicked.connect(lambda: self.offsetDeltaRequested.emit(-250))
        self.lyrics_view.seekRequested.connect(self._on_lyric_seek)
        self.lyrics_view.swipeUp.connect(self.controller.next)
        self.lyrics_view.swipeDown.connect(self.controller.prev)
        self._update_mode_btn()

    # --------------------------------------------------------------- theme
    def refresh_theme(self) -> None:
        self.queue_btn.setIcon(icons.icon("queue", theme.color("text_secondary"), 16))
        self.lyrics_btn.setIcon(icons.icon("lyrics", theme.color("text_secondary"), 15))
        self._empty_icon.setPixmap(icons.pixmap("disc", theme.color("glyph"), 64))
        self.disc.update()
        self.lyrics_view.update()

    # --------------------------------------------------------------- mode
    def _update_mode_btn(self) -> None:
        mode = self.controller.get_mode()
        self.btn_mode.set_kind({MODE_ORDER: "repeat", MODE_REPEAT_ONE: "repeat_one",
                                MODE_SHUFFLE: "shuffle"}.get(mode, "repeat"))
        names = {MODE_ORDER: "顺序播放", MODE_REPEAT_ONE: "单曲循环", MODE_SHUFFLE: "随机播放"}
        self.btn_mode.setToolTip("播放模式：%s（点击切换）" % names.get(mode, "顺序播放"))

    # --------------------------------------------------------------- setters
    def set_track(self, track: Track | None, cover: QPixmap | None, favorite: bool) -> None:
        if track is None:
            self._track_path = None
            self.disc.set_cover(None)
            self.disc.reset_spin()
            self._set_lyrics_ui(None, 0)
            self.stack.setCurrentIndex(0)
            self.title_label.set_full_text("")
            self.artist_label.set_full_text("")
            self.btn_fav.setChecked(False)
            self._duration_ms = 0
            self._position_ms = 0
            self._render_progress()
            return
        changed = track.path != self._track_path
        self._track_path = track.path
        self.title_label.set_full_text(track.title)
        self.artist_label.set_full_text(track.artist or "未知歌手")
        self.disc.set_cover(cover)
        if changed:
            self.disc.reset_spin()
        self.btn_fav.setChecked(bool(favorite))
        self._duration_ms = int(track.duration_ms or 0)
        if changed:
            self._position_ms = 0
        self._render_progress()
        self.stack.setCurrentIndex(1)

    def set_cover(self, cover: QPixmap | None) -> None:
        self.disc.set_cover(cover)

    def set_playing(self, playing: bool) -> None:
        self.btn_play.set_kind("pause" if playing else "play")
        self.disc.set_spinning(playing)

    def set_duration(self, ms: int) -> None:
        if ms > 0:
            self._duration_ms = int(ms)
            self._render_progress()

    def update_position(self, ms: int) -> None:
        self._position_ms = max(0, int(ms))
        if not self._dragging:
            self._render_progress(update_slider=True)
        self._update_lyrics_position()

    def _render_progress(self, update_slider: bool = True) -> None:
        dur = max(0, self._duration_ms)
        pos = min(max(0, self._position_ms), dur) if dur > 0 else 0
        self.cur_time.setText(format_clock(pos))
        self.total_time.setText(format_clock(dur) if dur > 0 else "00:00")
        if update_slider and not self._dragging:
            self.slider.blockSignals(True)
            self.slider.setValue(int(round(pos * 1000.0 / dur)) if dur > 0 else 0)
            self.slider.blockSignals(False)

    # --------------------------------------------------------------- lyrics
    def set_lyrics(self, lyrics: Lyrics | None, offset_ms: int) -> None:
        """Show / hide synced lyrics and apply the cached manual offset."""
        self._lyrics = lyrics
        self._offset_ms = int(offset_ms or 0)
        show = lyrics is not None and not lyrics.is_empty()
        self.lyrics_view.set_lyrics(lyrics if show else None)
        self.lyrics_row.setVisible(show)
        self.disc.set_size(190 if show else 286)
        self._update_offset_label()
        self._update_lyrics_position()

    def _set_lyrics_ui(self, lyrics: Lyrics | None, offset_ms: int) -> None:
        self.set_lyrics(lyrics, offset_ms)

    def set_offset(self, offset_ms: int) -> None:
        self._offset_ms = int(offset_ms or 0)
        self._update_offset_label()
        self._update_lyrics_position()

    def _update_offset_label(self) -> None:
        if self._offset_ms == 0:
            self.offset_value.setText("0.00s")
        else:
            self.offset_value.setText("%+.2fs" % (self._offset_ms / 1000.0))

    def _update_lyrics_position(self) -> None:
        if self._lyrics is None or self._lyrics.is_empty():
            return
        self.lyrics_view.set_position(self._position_ms + self._offset_ms)

    def _on_lyric_seek(self, line_time_ms: int) -> None:
        target = max(0, int(line_time_ms) - self._offset_ms)
        self.controller.seek(target)

    # --------------------------------------------------------------- slider
    def _on_slider_pressed(self) -> None:
        self._dragging = True

    def _on_slider_moved(self, value: int) -> None:
        if self._duration_ms > 0:
            self.cur_time.setText(format_clock(int(value * self._duration_ms / 1000.0)))

    def _on_slider_released(self) -> None:
        self._dragging = False
        if self._duration_ms > 0:
            target = int(self.slider.value() * self._duration_ms / 1000.0)
            self.controller.seek(target)

    # --------------------------------------------------------------- swipe
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press_pos = event.position().toPoint()
            self._swiping = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press_pos is not None and (event.buttons() & Qt.LeftButton):
            dy = event.position().y() - self._press_pos.y()
            dx = event.position().x() - self._press_pos.x()
            if abs(dy) > 48 and abs(dy) > abs(dx) * 1.15:
                self._swiping = True
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._press_pos is not None:
            dy = event.position().y() - self._press_pos.y()
            dx = event.position().x() - self._press_pos.x()
            swiping = self._swiping
            self._press_pos = None
            self._swiping = False
            if swiping and abs(dy) > 48 and abs(dy) > abs(dx) * 1.15:
                if dy < 0:
                    self.controller.next()
                else:
                    self.controller.prev()
            event.accept()
            return
        super().mouseReleaseEvent(event)


# ================================================================ Mini bar

class MiniPlayerBar(QWidget):
    openPlayerRequested = Signal()

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.setObjectName("miniBar")
        self.setFixedHeight(70)
        self.controller = controller
        self._press_pos: QPoint | None = None
        hl = QHBoxLayout(self)
        hl.setContentsMargins(24, 0, 20, 0)
        hl.setSpacing(12)
        self.thumb = ThumbLabel(46, 10, self)
        hl.addWidget(self.thumb)
        tb = QVBoxLayout()
        tb.setSpacing(1)
        self.title = ElidedLabel("", self)
        self.title.setStyleSheet("font-size: 13.5px; font-weight: 600;")
        self.artist = ElidedLabel("", self)
        self.artist.setObjectName("muted")
        self.artist.setStyleSheet("font-size: 12px;")
        tb.addWidget(self.title)
        tb.addWidget(self.artist)
        hl.addLayout(tb, 1)
        self.btn_play = RoundButton("play", 38, 19, fg="text", tooltip="播放 / 暂停")
        self.btn_next = RoundButton("next", 38, 18, fg="text_secondary", tooltip="下一首")
        self.btn_play.clicked.connect(self.controller.toggle)
        self.btn_next.clicked.connect(self.controller.next)
        hl.addWidget(self.btn_play)
        hl.addWidget(self.btn_next)

    def set_track(self, track: Track | None, cover: QPixmap | None) -> None:
        if track is None:
            self.title.set_full_text("")
            self.artist.set_full_text("")
            self.thumb.set_cover(None)
        else:
            self.title.set_full_text(track.title)
            self.artist.set_full_text(track.artist or "未知歌手")
            self.thumb.set_cover(cover)

    def set_playing(self, playing: bool) -> None:
        self.btn_play.set_kind("pause" if playing else "play")

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press_pos = event.position().toPoint()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._press_pos is not None:
            if (event.position().toPoint() - self._press_pos).manhattanLength() <= 8:
                self.openPlayerRequested.emit()
            self._press_pos = None
            event.accept()
            return
        super().mouseReleaseEvent(event)


# ================================================================ Playlists

class PlaylistsPage(QWidget):
    openPlaylistRequested = Signal(str)
    playlistMenuRequested = Signal(object, QPoint)
    createPlaylistRequested = Signal()
    backRequested = Signal()
    addTracksRequested = Signal()
    trackActivated = Signal(object)
    removeTrackRequested = Signal(object)
    trackMenuRequested = Signal(object, QPoint)
    detailMoreRequested = Signal(QPoint)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("page")
        self._infos: list[PlaylistInfo] = []
        self._detail_id: str | None = None
        self._detail_tracks: list[Track] = []
        self._playing_path: str | None = None

        self.stack = QStackedWidget(self)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.stack)

        # ---- list view
        lv = QWidget(self.stack)
        ll = QVBoxLayout(lv)
        ll.setContentsMargins(28, 20, 28, 10)
        ll.setSpacing(12)
        lh = QHBoxLayout()
        lh.setSpacing(12)
        ltb = QVBoxLayout()
        ltb.setSpacing(1)
        lt = QLabel("歌单", lv)
        lt.setObjectName("pageTitle")
        self.list_subtitle = QLabel("我喜欢 · 最近播放 · 自建歌单", lv)
        self.list_subtitle.setObjectName("muted")
        self.list_subtitle.setStyleSheet("font-size: 12.5px;")
        ltb.addWidget(lt)
        ltb.addWidget(self.list_subtitle)
        lh.addLayout(ltb)
        lh.addStretch(1)
        self.new_btn = QPushButton("＋ 新建歌单", lv)
        self.new_btn.setObjectName("primary")
        self.new_btn.setCursor(QCursor(Qt.PointingHandCursor))
        self.new_btn.setFocusPolicy(Qt.NoFocus)
        self.new_btn.clicked.connect(self.createPlaylistRequested.emit)
        lh.addWidget(self.new_btn, 0, Qt.AlignBottom)
        ll.addLayout(lh)
        self.list = RowList(lv, mode="playlists")
        self.list.rowClicked.connect(self._on_list_clicked)
        self.list.moreRequested.connect(self._on_list_more)
        self.list.contextRequested.connect(self._on_list_context)
        self.list.blankClicked.connect(self.createPlaylistRequested.emit)
        ll.addWidget(self.list, 1)
        self.stack.addWidget(lv)

        # ---- detail view
        dv = QWidget(self.stack)
        dl = QVBoxLayout(dv)
        dl.setContentsMargins(28, 20, 28, 10)
        dl.setSpacing(12)
        dh = QHBoxLayout()
        dh.setSpacing(10)
        dtb = QVBoxLayout()
        dtb.setSpacing(1)
        self.back_btn = QPushButton("‹ 歌单", dv)
        self.back_btn.setObjectName("pageTitleBtn")
        self.back_btn.setCursor(QCursor(Qt.PointingHandCursor))
        self.back_btn.setFocusPolicy(Qt.NoFocus)
        self.back_btn.clicked.connect(self.backRequested.emit)
        self.detail_subtitle = QLabel("", dv)
        self.detail_subtitle.setObjectName("muted")
        self.detail_subtitle.setStyleSheet("font-size: 12.5px;")
        dtb.addWidget(self.back_btn, 0, Qt.AlignLeft)
        dtb.addWidget(self.detail_subtitle, 0, Qt.AlignLeft)
        dh.addLayout(dtb)
        dh.addStretch(1)
        self.add_btn = QPushButton("＋ 添加歌曲", dv)
        self.add_btn.setObjectName("secondary")
        self.add_btn.setCursor(QCursor(Qt.PointingHandCursor))
        self.add_btn.setFocusPolicy(Qt.NoFocus)
        self.add_btn.clicked.connect(self.addTracksRequested.emit)
        self.detail_more = IconButton("more", dv, icon_size=20, button_size=36,
                                      tooltip="歌单操作")
        self.detail_more.clicked.connect(
            lambda: self.detailMoreRequested.emit(self.detail_more.mapToGlobal(QPoint(0, 36))))
        dh.addWidget(self.add_btn, 0, Qt.AlignBottom)
        dh.addWidget(self.detail_more, 0, Qt.AlignBottom)
        dl.addLayout(dh)

        self.detail_stack = QStackedWidget(dv)
        self.detail_list = RowList(self.detail_stack, mode="playlist_detail")
        self.detail_list.rowClicked.connect(self._on_detail_clicked)
        self.detail_list.removeRequested.connect(self._on_detail_remove)
        self.detail_list.contextRequested.connect(self._on_detail_context)
        self.detail_stack.addWidget(self.detail_list)
        self.detail_empty = QLabel("歌单里还没有歌曲", self.detail_stack)
        self.detail_empty.setAlignment(Qt.AlignCenter)
        self.detail_empty.setWordWrap(True)
        self.detail_empty.setObjectName("muted")
        self.detail_stack.addWidget(self.detail_empty)
        dl.addWidget(self.detail_stack, 1)
        self.stack.addWidget(dv)

    # ------------------------------------------------------------- list view
    def set_infos(self, infos: list[PlaylistInfo]) -> None:
        self._infos = list(infos)
        self.list_subtitle.setText("%d 个歌单 · 点击空白处新建歌单" % len(self._infos))
        rows = [{"type": "playlist", "info": info} for info in self._infos]
        self.list.set_rows(rows)
        self.list.set_playing(self._playing_path)

    def show_list(self) -> None:
        self._detail_id = None
        self._detail_tracks = []
        self.stack.setCurrentIndex(0)
        self.set_infos(self._infos)

    def _on_list_clicked(self, row: int) -> None:
        data = self.list.row_data(row) or {}
        if data.get("type") == "playlist":
            self.openPlaylistRequested.emit(data["info"].id)

    def _anchor(self, view: RowList, row: int) -> QPoint:
        rect = view.visualItemRect(view.item(row))
        return view.viewport().mapToGlobal(QPoint(rect.right() - 60, rect.bottom() - 8))

    def _on_list_more(self, row: int) -> None:
        data = self.list.row_data(row) or {}
        if data.get("type") == "playlist":
            self.playlistMenuRequested.emit(data["info"], self._anchor(self.list, row))

    def _on_list_context(self, row: int, global_pos: QPoint) -> None:
        data = self.list.row_data(row) or {}
        if data.get("type") == "playlist":
            self.playlistMenuRequested.emit(data["info"], global_pos)

    # ----------------------------------------------------------- detail view
    def show_detail(self, pid: str, name: str, tracks: list[Track], recent: bool) -> None:
        self._detail_id = pid
        self._detail_tracks = list(tracks)
        self.stack.setCurrentIndex(1)
        self.back_btn.setText("‹ " + name)
        self.add_btn.setVisible(not recent)
        if recent:
            sub = ("%d 首歌曲 · 自动记录最近 %d 首 · 点击播放（歌单内循环）· 悬停歌曲显示删除"
                   % (len(tracks), playlists.RECENT_LIMIT))
            empty = "还没有播放记录\n播放过的歌曲会出现在这里"
        else:
            sub = "%d 首歌曲 · 点击播放（歌单内循环）· 悬停歌曲显示删除" % len(tracks)
            empty = "歌单里还没有歌曲\n点右上角「＋ 添加歌曲」从主页选择"
        self.detail_subtitle.setText(sub)
        self.detail_empty.setText(empty)
        self.detail_list.set_rows([{"type": "track", "track": t} for t in tracks])
        self.detail_list.set_playing(self._playing_path)
        self.detail_stack.setCurrentIndex(0 if tracks else 1)

    def detail_id(self) -> str | None:
        return self._detail_id

    def detail_tracks(self) -> list[Track]:
        return list(self._detail_tracks)

    def set_playing(self, path: str | None) -> None:
        self._playing_path = path
        self.list.set_playing(path)
        self.detail_list.set_playing(path)

    def _on_detail_clicked(self, row: int) -> None:
        data = self.detail_list.row_data(row) or {}
        if data.get("type") == "track":
            self.trackActivated.emit(data["track"])

    def _on_detail_remove(self, row: int) -> None:
        data = self.detail_list.row_data(row) or {}
        if data.get("type") == "track":
            self.removeTrackRequested.emit(data["track"])

    def _on_detail_context(self, row: int, global_pos: QPoint) -> None:
        data = self.detail_list.row_data(row) or {}
        if data.get("type") == "track":
            self.trackMenuRequested.emit(data["track"], global_pos)

    def refresh_theme(self) -> None:
        self.list.viewport().update()
        self.detail_list.viewport().update()
