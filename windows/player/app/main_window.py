"""Main window: top navigation, three tabs (主页 / 播放 / 歌单), playback wiring, dialogs."""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from PySide6.QtCore import QBuffer, QPoint, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtMultimedia import QMediaMetaData
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QFileDialog, QHBoxLayout, QLabel, QMainWindow,
    QMenu, QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

from . import bili, covers, icons, lan_sync, library, lyrics_repo, paths, playlists, store, theme, workers
from . import lyrics as lyrics_mod
from .dialogs import (
    AddFromHomeDialog, AddToPlaylistDialog, FolderPickerDialog, ImportConfirmDialog,
    LinkImportDialog, LyricsChooserDialog, QueueDialog, RenameTrackDialog, SettingsDialog,
    TextInputDialog, TrackInfoDialog, alert, ask_text, confirm,
)
from .models import LinkPlan, PlaylistInfo, Track
from .pages import HomePage, MiniPlayerBar, PlayerPage, PlaylistsPage
from .player import MODE_LABELS, MODE_ORDER, PlaybackController
from .util import format_clock, format_size
from .widgets import IconButton, ToastLabel
from .workers import run_async

APP_TITLE = "音乐播放器"
MAX_LYRIC_OFFSET_MS = 30_000
LYRIC_OFFSET_STEP_MS = 250
LYRICS_TIMEOUT_MS = 10_000


def _norm(path: str | None) -> str:
    if not path:
        return ""
    return os.path.normcase(os.path.abspath(path))


def _ellipsis(text: str, limit: int) -> str:
    s = text or ""
    return s if len(s) <= limit else s[:max(1, limit - 1)] + "…"


def _join_errors(errors: list[str]) -> str:
    limit = min(len(errors), 4)
    lines = list(errors[:limit])
    if len(errors) > limit:
        lines.append("… 另有 %d 条错误" % (len(errors) - limit))
    return "\n".join(lines) if lines else "未知错误"


def app_icon_path() -> Path:
    """Shared app icon shipped with both source and PyInstaller bundles."""
    return Path(__file__).resolve().parent.parent / "resources" / "app_icon.png"


def app_icon() -> QIcon:
    return QIcon(str(app_icon_path()))


def _logo_pixmap(size: int = 30) -> QPixmap:
    pm = QPixmap(str(app_icon_path()))
    if pm.isNull():
        pm = QPixmap(size * 2, size * 2)
        pm.setDevicePixelRatio(2.0)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        p.setBrush(theme.color("accent"))
        p.drawRoundedRect(QRectF(0, 0, size, size), size * 0.3, size * 0.3)
        p.save()
        p.translate(size * 0.2, size * 0.2)
        icons.draw_icon(p, "music", theme.color("on_accent"), int(size * 0.6))
        p.restore()
        p.end()
        return pm
    out = pm.scaled(size * 2, size * 2, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    out.setDevicePixelRatio(2.0)
    return out


class MainWindow(QMainWindow):
    statusText = Signal(str)

    def __init__(self, initial_folder: str | None = None, restore_state: bool = True, parent=None):
        super().__init__(parent)
        self.setWindowTitle(APP_TITLE)
        self.setWindowIcon(app_icon())
        self.resize(1160, 840)
        self.setMinimumSize(1000, 720)

        self.importing = False
        self.current_tab = "home"
        self.current_playlist: str | None = None
        self.queue_owner = "home"
        self._lib_seq = 0
        self._lyrics_seq = 0
        self._lyrics_cancel: threading.Event | None = None
        self._cached: lyrics_repo.Cached | None = None
        self._current_lyrics: lyrics_mod.Lyrics | None = None
        self._lyrics_track_path: str | None = None
        self._cover_path: str | None = None
        self._restoring = False
        self._was_playing = False
        self._recent_marked: str | None = None
        self._last_import_dir = ""
        self._closing = False
        self._pending_restore: dict | None = None
        self._pending_resume: dict | None = None
        self.sync_bridge: lan_sync.QtSyncBridge | None = None
        self.sync_node: lan_sync.SyncNode | None = None

        self.player = PlaybackController(self)
        self._build_ui()
        self._wire_signals()

        self.statusText.connect(self._apply_status_text)
        self._save_timer = QTimer(self)
        self._save_timer.setInterval(5000)
        self._save_timer.timeout.connect(self._save_state)
        self._save_timer.start()

        # initial library + restore last playback (paused)
        if restore_state:
            state = store.load_state()
            saved_path = str(state.get("path") or "")
            if saved_path and Path(saved_path).is_file():
                try:
                    Path(saved_path).resolve().relative_to(library.music_dir().resolve())
                    self._pending_restore = {"path": saved_path, "pos": int(state.get("posMs") or 0)}
                except Exception:
                    pass
        self._refresh_playlists()
        self.load_home()

    # ================================================================== UI
    def _build_ui(self) -> None:
        central = QWidget(self)
        central.setObjectName("rootBg")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- top navigation bar
        self.top_bar = QWidget(central)
        self.top_bar.setObjectName("topBar")
        self.top_bar.setFixedHeight(64)
        tb = QHBoxLayout(self.top_bar)
        tb.setContentsMargins(24, 0, 18, 0)
        tb.setSpacing(10)
        self.logo = QLabel(self.top_bar)
        self.logo.setPixmap(_logo_pixmap(30))
        self.logo.setFixedSize(30, 30)
        tb.addWidget(self.logo)
        brand = QLabel("音乐播放器", self.top_bar)
        brand.setStyleSheet("font-size: 15px; font-weight: 700;")
        tb.addWidget(brand)
        tb.addSpacing(14)

        self.tab_group = QButtonGroup(self)
        self.tab_group.setExclusive(True)
        self.tab_buttons: dict[str, QPushButton] = {}
        for key, text in (("home", "主页"), ("player", "播放"), ("playlists", "歌单")):
            b = QPushButton(text, self.top_bar)
            b.setObjectName("tabBtn")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setMinimumWidth(82)
            b.setFixedHeight(38)
            b.clicked.connect(lambda _c=False, k=key: self.switch_tab(k))
            self.tab_group.addButton(b)
            self.tab_buttons[key] = b
            tb.addWidget(b)
        tb.addStretch(1)
        self.status_label = QLabel("", self.top_bar)
        self.status_label.setObjectName("muted")
        self.status_label.setStyleSheet("font-size: 12.5px;")
        self.status_label.setMaximumWidth(360)
        self.status_label.hide()
        tb.addWidget(self.status_label)
        self.sync_btn = IconButton("sync", self.top_bar, icon_size=21, button_size=38,
                                   color_key="text_secondary", tooltip="局域网同步")
        self.sync_btn.clicked.connect(self.show_sync)
        tb.addWidget(self.sync_btn)
        self.settings_btn = IconButton("settings", self.top_bar, icon_size=21, button_size=38,
                                       color_key="text_secondary", tooltip="设置")
        self.settings_btn.clicked.connect(self.show_settings)
        tb.addWidget(self.settings_btn)
        root.addWidget(self.top_bar)

        # ---- pages
        self.stack = QStackedWidget(central)
        self.home = HomePage(self.stack)
        self.player_page = PlayerPage(self.player, self.stack)
        self.playlists_page = PlaylistsPage(self.stack)
        self.stack.addWidget(self.home)
        self.stack.addWidget(self.player_page)
        self.stack.addWidget(self.playlists_page)
        root.addWidget(self.stack, 1)

        # ---- mini player bar
        self.mini = MiniPlayerBar(self.player, central)
        self.mini.hide()
        root.addWidget(self.mini)

        # ---- toast overlay
        self.toast_label = ToastLabel(central)
        self._update_tabs()

    def _wire_signals(self) -> None:
        # controller
        self.player.trackChanged.connect(self.on_track_changed)
        self.player.stateChanged.connect(self.on_state_changed)
        self.player.modeChanged.connect(self.on_mode_changed)
        self.player.positionChanged.connect(self.on_position_changed)
        self.player.durationChanged.connect(self.on_duration_changed)
        self.player.errorOccurred.connect(self.toast)
        self.player.metadataChanged.connect(self.on_metadata_changed)

        # home page
        self.home.trackActivated.connect(self.on_home_track_activated)
        self.home.trackMenuRequested.connect(lambda t, p: self.show_track_menu(t, p, "home"))
        self.home.importRequested.connect(self.show_settings)
        self.home.selectionDeleteRequested.connect(self.delete_selected_tracks)
        self.home.selectionAddPlaylistRequested.connect(self.add_selected_to_playlist)
        self.home.selectionChanged.connect(self._update_mini_visibility)
        self.home.viewChanged.connect(self._on_home_view_changed)

        # player page
        self.player_page.favoriteToggled.connect(self.toggle_fav_current)
        self.player_page.lyricsChooserRequested.connect(self.show_current_lyrics_dialog)
        self.player_page.queueRequested.connect(self.show_queue_dialog)
        self.player_page.offsetDeltaRequested.connect(self.adjust_lyric_offset)
        self.player_page.goHomeRequested.connect(lambda: self.switch_tab("home"))

        # mini bar
        self.mini.openPlayerRequested.connect(lambda: self.switch_tab("player"))

        # playlist page
        self.playlists_page.openPlaylistRequested.connect(self.open_playlist)
        self.playlists_page.playlistMenuRequested.connect(self.show_playlist_menu)
        self.playlists_page.createPlaylistRequested.connect(self.create_playlist)
        self.playlists_page.backRequested.connect(self.playlist_back)
        self.playlists_page.addTracksRequested.connect(self.add_tracks_to_current_playlist)
        self.playlists_page.trackActivated.connect(self.on_playlist_track_activated)
        self.playlists_page.removeTrackRequested.connect(self.remove_track_from_current_playlist)
        self.playlists_page.trackMenuRequested.connect(
            lambda t, p: self.show_track_menu(t, p, "playlist"))
        self.playlists_page.detailMoreRequested.connect(self.show_current_playlist_menu)

    # ================================================================== theme
    def apply_theme(self, name: str) -> None:
        name = "dark" if name == "dark" else "light"
        theme.set_current(name)
        store.set_setting("theme", name)
        app = QApplication.instance()
        if app is not None:
            theme.apply_palette(app)
            app.setStyleSheet(theme.build_qss())
        self.logo.setPixmap(_logo_pixmap(30))
        for w in (self.home, self.player_page, self.playlists_page, self.mini, self.settings_btn,
                  self.sync_btn):
            fn = getattr(w, "refresh_theme", None)
            if callable(fn):
                fn()
        self.centralWidget().update()
        self.update()

    # ================================================================== helpers
    def toast(self, text: str) -> None:
        if self._closing:
            return
        self.toast_label.show_message(text)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "toast_label") and self.toast_label.isVisible():
            self.toast_label.reposition()

    def _update_tabs(self) -> None:
        for key, btn in self.tab_buttons.items():
            btn.setChecked(key == self.current_tab)
        self.stack.setCurrentIndex({"home": 0, "player": 1, "playlists": 2}[self.current_tab])
        self._update_mini_visibility()

    def _update_mini_visibility(self) -> None:
        has = self.player.get_track() is not None
        selecting = self.home.is_selecting() and self.current_tab == "home"
        show = has and not selecting and self.current_tab != "player"
        self.mini.setVisible(show)
        if show:
            cur = self.player.get_track()
            pm = self._cover_pixmap_for(cur.path) if cur is not None else None
            self.mini.set_track(cur, pm)
            self.mini.set_playing(self.player.is_playing())

    def _update_list_playing(self) -> None:
        t = self.player.get_track()
        path = t.path if t is not None else None
        self.home.update_playing(path)
        self.playlists_page.set_playing(path)

    def switch_tab(self, tab: str) -> None:
        if tab == self.current_tab:
            if tab == "playlists" and self.current_playlist is not None:
                self.playlist_back()
            self._update_tabs()
            return
        if self.home.is_selecting():
            self.home.exit_selection()
        self.current_tab = tab
        self._update_tabs()
        if tab == "player":
            cur = self.player.get_track()
            self.player_page.set_playing(self.player.is_playing())
            self.player_page.update_position(self.player.get_position())
            # refresh favorite icon when entering the page
            if cur is not None:
                self.player_page.btn_fav.setChecked(playlists.is_favorite(cur))
        elif tab == "playlists":
            self._refresh_playlists()

    # ================================================================== library loading
    def load_home(self, on_done=None) -> None:
        """Load all songs as a flat list; home page has no folder navigation."""
        self._lib_seq += 1
        seq = self._lib_seq

        def work():
            return library.load_all()

        def done(tracks):
            if seq != self._lib_seq or self._closing:
                return
            self.home.set_library(tracks)
            self._post_library_applied()
            if on_done is not None:
                on_done()

        def error(msg):
            if seq == self._lib_seq and not self._closing:
                self.toast("加载音乐库失败：" + msg)

        run_async(work, done, error)

    def _on_home_view_changed(self) -> None:
        if self.queue_owner == "home":
            self.player.set_queue(self.home.visible_tracks())
        self._update_list_playing()

    def _post_library_applied(self) -> None:
        pr = self._pending_restore
        if pr:
            self._pending_restore = None
            tracks = self.home.visible_tracks()
            target = _norm(pr["path"])
            idx = next((i for i, t in enumerate(tracks) if _norm(t.path) == target), -1)
            if idx >= 0:
                self.queue_owner = "home"
                self.player.set_queue(tracks)
                self._restoring = True
                pos = max(0, int(pr["pos"])) if pr.get("pos") else 0
                self.player.restore_at(idx, pos, autoplay=False)
                QTimer.singleShot(1500, self._clear_restoring)
        resume = self._pending_resume
        if resume:
            self._pending_resume = None
            self.player.resume_current(int(resume.get("pos") or 0), bool(resume.get("autoplay")))

    def _clear_restoring(self) -> None:
        self._restoring = False

    # ================================================================== home
    def on_home_track_activated(self, track: Track) -> None:
        tracks = self.home.visible_tracks()
        target = _norm(track.path)
        idx = next((i for i, t in enumerate(tracks) if _norm(t.path) == target), -1)
        if idx < 0:
            return
        self.queue_owner = "home"
        self.player.set_queue(tracks)
        self.player.play_at(idx)

    def delete_selected_tracks(self) -> None:
        selected = self.home.selected_tracks()
        if not selected:
            self.toast("请先选择歌曲")
            return
        if not confirm(self, "删除歌曲", "将删除选中的 %d 首歌曲（含歌词 / 封面缓存与歌单记录），确定吗？" % len(selected),
                       "删除", danger=True):
            return
        ok = 0
        for t in selected:
            if self._delete_track_file(t):
                ok += 1
        self.toast("已删除 %d 首" % ok)
        self.home.exit_selection()
        self.load_home()
        self._refresh_playlists()
        self._reload_detail_if_open()

    def _delete_track_file(self, track: Track) -> bool:
        """Delete a track, releasing QMediaPlayer's handle first when it is the playing file."""
        cur = self.player.get_track()
        is_current = cur is not None and _norm(cur.path) == _norm(track.path)
        suspended = None
        if is_current:
            suspended = (self.player.is_playing(), self.player.get_position())
            self.player.suspend_source()
        path = track.path
        ok = library.delete(track)
        if not ok:
            if suspended is not None:
                self.player.resume_current(suspended[1], suspended[0])
            return False
        self.player.on_track_deleted(path)
        return True

    def add_selected_to_playlist(self) -> None:
        selected = self.home.selected_tracks()
        if not selected:
            self.toast("请先选择歌曲")
            return
        self.add_to_playlist_dialog(selected)

    # ------------------------------------------------------------ folder menus/handlers
    def _menu_action(self, menu: QMenu, text: str, icon_kind: str | None, callback,
                     danger: bool = False) -> QAction:
        act = QAction(text, menu)
        if icon_kind:
            color = theme.color("danger" if danger else "text_secondary")
            act.setIcon(icons.icon(icon_kind, color, 16))
        act.triggered.connect(lambda _c=False: callback())
        menu.addAction(act)
        return act

    # ------------------------------------------------------------ track menus/handlers
    def show_track_menu(self, track: Track, global_pos: QPoint, context: str = "home") -> None:
        menu = QMenu(self)
        if context == "home":
            self._menu_action(menu, "重命名", "edit",
                              lambda: self._handle_track_action("rename", track, context))
            self._menu_action(menu, "歌词", "lyrics",
                              lambda: self._handle_track_action("lyrics", track, context))
            self._menu_action(menu, "添加到歌单", "plus",
                              lambda: self._handle_track_action("add", track, context))
            self._menu_action(menu, "删除", "trash",
                              lambda: self._handle_track_action("delete", track, context), danger=True)
            menu.addSeparator()
            self._menu_action(menu, "多选", "check",
                              lambda: self._handle_track_action("multi", track, context))
            self._menu_action(menu, "歌曲信息", "info",
                              lambda: self._handle_track_action("info", track, context))
        else:
            self._menu_action(menu, "从歌单移除", "close",
                              lambda: self._handle_track_action("remove", track, context))
            self._menu_action(menu, "歌曲信息", "info",
                              lambda: self._handle_track_action("info", track, context))
        menu.exec(global_pos)

    def _handle_track_action(self, action: str, track: Track, context: str = "home") -> None:
        if action == "rename":
            self.rename_track(track)
        elif action == "lyrics":
            self.show_lyrics_dialog(track)
        elif action == "add":
            self.add_to_playlist_dialog([track])
        elif action == "delete":
            self.confirm_delete_track(track)
        elif action == "multi":
            self.home.enter_selection(track.path)
            self._update_mini_visibility()
        elif action == "info":
            self.show_track_info(track)
        elif action == "remove":
            self.remove_track_from_current_playlist(track)

    def rename_track(self, track: Track) -> None:
        initial_artist = "" if track.artist == "未知歌手" else track.artist
        dlg = RenameTrackDialog(self, track.title, initial_artist)
        if dlg.exec() != RenameTrackDialog.DialogCode.Accepted:
            return
        name, artist = dlg.values()
        name_changed = name != track.title
        artist_changed = artist != initial_artist
        if not name_changed and not artist_changed:
            return
        if name_changed:
            old_path = track.path
            cur = self.player.get_track()
            is_current = cur is not None and _norm(cur.path) == _norm(old_path)
            suspended = None
            if is_current:
                # Windows locks the playing file; suspend playback and reload at the same spot.
                suspended = (self.player.is_playing(), self.player.get_position())
                self.player.suspend_source()
            try:
                library.rename(track, name)
            except OSError as exc:
                if suspended is not None:
                    self.player.resume_current(suspended[1], suspended[0])
                self.toast("重命名失败：" + (str(exc) or "未知错误"))
                return
            # Keep the metadata song title in sync with the renamed track title.
            track.song_title = track.title
            library.set_track_meta(track.path, track.title, track.song_title or "", artist)
            track.artist = artist if artist else "未知歌手"
            if is_current:
                cur = self.player.get_track()
                if cur is not None and cur is not track:
                    cur.path = track.path
                    cur.title = track.title
                    cur.song_title = track.song_title
                    cur.artist = track.artist
                self.player.on_track_moved(old_path, track.path)
                for qt in self.player.queue:
                    if _norm(qt.path) == _norm(track.path):
                        qt.title = track.title
                        qt.song_title = track.song_title
                        qt.artist = track.artist
                self.player.resume_current(suspended[1], suspended[0])
            else:
                self.player.on_track_renamed(track)
        else:
            library.set_track_meta(track.path, track.title, track.song_title or "", artist)
            track.artist = artist if artist else "未知歌手"
            self.player.on_track_renamed(track)
        self.toast(("已重命名为「%s」" % track.title) if name_changed else ("已更新歌手「%s」" % track.artist))
        self.load_home()
        self._refresh_playlists()
        self._reload_detail_if_open()
        self._sync_owned_playlist_queue()

    def _sync_owned_playlist_queue(self) -> None:
        if self.queue_owner.startswith("playlist:"):
            pid = self.queue_owner.split(":", 1)[1]
            self.player.set_queue(playlists.load_tracks(pid))
            self._update_list_playing()

    def confirm_delete_track(self, track: Track) -> None:
        if not confirm(self, "删除歌曲", "将删除「%s」的文件及其歌词 / 封面缓存与歌单记录，确定吗？" % track.title,
                       "删除", danger=True):
            return
        if not self._delete_track_file(track):
            self.toast("删除失败：文件无法删除")
            return
        self.toast("已删除「%s」" % track.title)
        self.load_home()
        self._refresh_playlists()
        self._reload_detail_if_open()
        self._sync_owned_playlist_queue()

    def show_track_info(self, track: Track) -> None:
        f = Path(track.path)
        ext = f.suffix.lstrip(".").upper() if f.suffix else ""
        size = 0
        try:
            size = f.stat().st_size
        except OSError:
            pass
        info = {"音乐名称": track.title}
        if track.song_title:
            info["歌曲名称"] = track.song_title
        info.update({
            "歌手/作曲": track.artist,
            "时长": format_clock(track.duration_ms),
            "格式": ext or "未知",
            "大小": format_size(size),
            "文件名": f.name,
            "收藏": "已在「%s」" % playlists.FAV_NAME if playlists.is_favorite(track) else "未收藏",
        })
        TrackInfoDialog(self, info).exec()

    # ================================================================== player events
    def on_track_changed(self, _index: int) -> None:
        t = self.player.get_track()
        self._update_list_playing()
        if t is None:
            self._clear_lyrics_state()
            self.player_page.set_track(None, None, False)
            self.mini.set_track(None, None)
            self._update_mini_visibility()
            return
        self._cover_path = t.path
        pm = self._cover_pixmap_for(t.path)
        fav = playlists.is_favorite(t)
        self.player_page.set_track(t, pm, fav)
        self.mini.set_track(t, pm)
        self._update_mini_visibility()
        if pm is None:
            path_at = t.path
            run_async(lambda p=path_at: covers.extract_embedded(p),
                      lambda data, p=path_at: self._on_embedded_cover(p, data), lambda _m: None)
        if not self._restoring:
            self._save_state()
        self._load_lyrics_for(t)

    def on_state_changed(self) -> None:
        playing = self.player.is_playing()
        self.player_page.set_playing(playing)
        self.mini.set_playing(playing)
        self._update_mini_visibility()
        t = self.player.get_track()
        if t is not None and not self._restoring:
            if playing and not self._was_playing:
                playlists.record_recent(t)
                self._refresh_playlists()
                if self.current_playlist == playlists.RECENT_ID:
                    self._reload_detail_if_open()
            self._save_state()
        self._was_playing = playing

    def on_position_changed(self, ms: int) -> None:
        self.player_page.update_position(ms)

    def on_duration_changed(self, ms: int) -> None:
        self.player_page.set_duration(ms)
        t = self.player.get_track()
        if t is not None and ms > 0:
            t.duration_ms = int(ms)

    def on_mode_changed(self) -> None:
        mode = self.player.get_mode()
        self.toast(MODE_LABELS.get(mode, "顺序播放"))

    def _save_state(self) -> None:
        if self._restoring or self._closing:
            return
        t = self.player.get_track()
        if t is None:
            store.save_state(None, 0, "")
        else:
            store.save_state(t.path, self.player.get_position(), "")

    # ================================================================== covers
    def _cover_pixmap_for(self, path: str | None) -> QPixmap | None:
        if not path:
            return None
        data = covers.load(path)
        if data:
            pm = QPixmap()
            if pm.loadFromData(data) and not pm.isNull():
                return pm
        pm = self._cover_from_metadata(path)
        if pm is not None:
            return pm
        return None

    def _cover_from_metadata(self, path: str | None) -> QPixmap | None:
        t = self.player.get_track()
        if t is None or path is None or _norm(t.path) != _norm(path):
            return None
        try:
            val = self.player.player.metaData().value(QMediaMetaData.Key.CoverArtImage)
        except Exception:
            return None
        img = val if isinstance(val, QImage) else None
        if img is None or img.isNull():
            return None
        pm = QPixmap.fromImage(img)
        if pm.isNull():
            return None
        try:
            buf = QBuffer()
            buf.open(QBuffer.OpenModeFlag.WriteOnly)
            img.save(buf, "PNG")
            data = bytes(buf.data())
            if data:
                covers.save(t.path, data)
        except Exception:
            pass
        return pm

    def _on_embedded_cover(self, path: str, data: bytes | None) -> None:
        if not data:
            return
        covers.save(path, data)
        cur = self.player.get_track()
        if cur is None or _norm(cur.path) != _norm(path):
            return
        pm = QPixmap()
        if pm.loadFromData(data) and not pm.isNull():
            self.player_page.set_cover(pm)
            self.mini.set_track(cur, pm)

    def on_metadata_changed(self) -> None:
        t = self.player.get_track()
        if t is None:
            return
        pm = self._cover_from_metadata(t.path)
        if pm is not None:
            self.player_page.set_cover(pm)
            self.mini.set_track(t, pm)

    # ================================================================== favorite
    def toggle_fav_current(self) -> None:
        cur = self.player.get_track()
        if cur is None:
            return
        added = playlists.toggle_favorite(cur)
        self.toast("已添加到「%s」" % playlists.FAV_NAME if added else "已从「%s」移除" % playlists.FAV_NAME)
        self.player_page.btn_fav.setChecked(added)
        self._refresh_playlists()
        if self.current_playlist == playlists.FAV_ID:
            self._reload_detail_if_open()

    # ================================================================== lyrics
    def _cancel_lyrics_task(self) -> None:
        if self._lyrics_cancel is not None:
            self._lyrics_cancel.set()
            self._lyrics_cancel = None

    def _clear_lyrics_state(self) -> None:
        self._cancel_lyrics_task()
        self._lyrics_seq += 1
        self._cached = None
        self._current_lyrics = None
        self._lyrics_track_path = None
        self.player_page.set_lyrics(None, 0)

    def _load_lyrics_for(self, track: Track) -> None:
        self._cancel_lyrics_task()
        self._lyrics_seq += 1
        self._cached = None
        self._current_lyrics = None
        self._lyrics_track_path = None
        self.player_page.set_lyrics(None, 0)
        cached = lyrics_repo.load_cache(track)
        if cached is not None:
            self._apply_lyrics(track, cached)
            return
        if not lyrics_repo.is_online():
            return
        seq = self._lyrics_seq
        cancel = threading.Event()
        self._lyrics_cancel = cancel
        path_at = track.path

        def work():
            return lyrics_repo.search_and_cache(track, LYRICS_TIMEOUT_MS, cancel)

        def done(res):
            self._on_lyrics_search_done(seq, path_at, res)

        run_async(work, done, lambda _m: None)

    def _on_lyrics_search_done(self, seq: int, path: str, res) -> None:
        if seq != self._lyrics_seq or self._closing:
            return
        cur = self.player.get_track()
        if cur is None or _norm(cur.path) != _norm(path):
            return
        if res is not None:
            self._apply_lyrics(cur, res)

    def _apply_lyrics(self, track: Track, cached: lyrics_repo.Cached | None) -> None:
        if cached is None or not (0 <= cached.selected < len(cached.candidates)):
            self.player_page.set_lyrics(None, 0)
            return
        c = cached.candidates[cached.selected]
        parsed = lyrics_mod.parse(c.lrc or "")
        if parsed.is_empty():
            self.player_page.set_lyrics(None, 0)
            return
        self._cached = cached
        self._current_lyrics = parsed
        self._lyrics_track_path = track.path
        self.player_page.set_lyrics(parsed, cached.offset_ms)

    def adjust_lyric_offset(self, delta_ms: int) -> None:
        if self._cached is None or self._current_lyrics is None:
            return
        cur = self.player.get_track()
        if cur is None:
            return
        target = int(self._cached.offset_ms) + int(delta_ms)
        if abs(target) > MAX_LYRIC_OFFSET_MS:
            self.toast("歌词偏移已达上限（±30 秒）")
            return
        if not lyrics_repo.save_offset(cur, self._cached, target):
            self.toast("歌词偏移保存失败")
            return
        self.player_page.set_offset(target)

    def show_current_lyrics_dialog(self) -> None:
        t = self.player.get_track()
        if t is None:
            return
        self.show_lyrics_dialog(t)

    def show_lyrics_dialog(self, track: Track) -> None:
        cur = self.player.get_track()
        is_current = cur is not None and _norm(cur.path) == _norm(track.path)
        cached = self._cached if (is_current and self._cached is not None) else lyrics_repo.load_cache(track)
        if cached is not None and cached.candidates:
            self._show_lyrics_chooser(track, cached)
            return
        if not lyrics_repo.is_online():
            self.toast("未联网，无法搜索歌词")
            return
        self.toast("正在搜索歌词…")
        path_at = track.path

        def work():
            return lyrics_repo.search_and_cache(track, LYRICS_TIMEOUT_MS, None)

        def done(res):
            if self._closing:
                return
            if res is None:
                self.toast("未找到歌词")
                return
            cur_now = self.player.get_track()
            if cur_now is not None and _norm(cur_now.path) == _norm(path_at):
                self._apply_lyrics(cur_now, res)
            self._show_lyrics_chooser(track, res)

        run_async(work, done, lambda _m: self.toast("未找到歌词"))

    def _show_lyrics_chooser(self, track: Track, cached: lyrics_repo.Cached) -> None:
        dlg = LyricsChooserDialog(self, cached, track.title)
        if dlg.exec() != LyricsChooserDialog.DialogCode.Accepted or dlg.chosen is None:
            return
        self._select_lyrics_candidate(track, cached, dlg.chosen)

    def _select_lyrics_candidate(self, track: Track, cached: lyrics_repo.Cached, which: int) -> None:
        if not (0 <= which < len(cached.candidates)):
            return
        c = cached.candidates[which]
        has_lrc = bool((c.lrc or "").strip())
        if not has_lrc and not lyrics_repo.is_online():
            self.toast("未联网，无法加载该候选歌词")
            return
        if not has_lrc:
            self.toast("正在加载歌词…")
        path_at = track.path

        def work():
            return lyrics_repo.select_candidate(track, cached, which, 8000, None)

        def done(updated):
            if self._closing:
                return
            if updated is None:
                self.toast("该候选暂无歌词")
                return
            cur = self.player.get_track()
            if cur is not None and _norm(cur.path) == _norm(path_at):
                self._apply_lyrics(cur, updated)
            picked = updated.candidates[updated.selected]
            self.toast("已切换歌词：" + picked.name + ((" - " + picked.artist) if picked.artist else ""))

        run_async(work, done, lambda _m: self.toast("该候选暂无歌词"))

    # ================================================================== queue
    def show_queue_dialog(self) -> None:
        q = list(self.player.queue)
        if not q:
            self.toast("播放队列为空")
            return
        dlg = QueueDialog(self, q, self.player.get_index())
        if dlg.exec() == QueueDialog.DialogCode.Accepted and dlg.chosen is not None:
            self.player.play_at(dlg.chosen)

    # ================================================================== playlists
    def _refresh_playlists(self) -> None:
        infos = playlists.list_infos()
        self.playlists_page.set_infos(infos)
        if self.current_playlist is not None:
            name = playlists.name_of(self.current_playlist)
            self.playlists_page.back_btn.setText("‹ " + name)

    def _reload_detail_if_open(self) -> None:
        pid = self.current_playlist
        if pid is None:
            return
        tracks = playlists.load_tracks(pid)
        self.playlists_page.show_detail(pid, playlists.name_of(pid), tracks, pid == playlists.RECENT_ID)
        if self.queue_owner == "playlist:" + pid:
            self.player.set_queue(tracks)
        self._update_list_playing()

    def open_playlist(self, pid: str) -> None:
        self.current_playlist = pid
        tracks = playlists.load_tracks(pid)
        self.playlists_page.show_detail(pid, playlists.name_of(pid), tracks, pid == playlists.RECENT_ID)
        if self.queue_owner == "playlist:" + pid:
            self.player.set_queue(tracks)
        self._update_list_playing()

    def playlist_back(self) -> None:
        self.current_playlist = None
        self._refresh_playlists()
        self.playlists_page.show_list()

    def on_playlist_track_activated(self, track: Track) -> None:
        pid = self.current_playlist
        if pid is None or self.player is None:
            return
        tracks = self.playlists_page.detail_tracks()
        target = _norm(track.path)
        idx = next((i for i, t in enumerate(tracks) if _norm(t.path) == target), -1)
        if idx < 0:
            return
        self.queue_owner = "playlist:" + pid
        self.player.set_queue(tracks)
        self.player.play_at(idx)

    def remove_track_from_current_playlist(self, track: Track) -> None:
        pid = self.current_playlist
        if pid is None:
            return
        if playlists.remove_from_playlist(pid, track):
            self.toast("已从歌单移除")
            self._refresh_playlists()
            self._reload_detail_if_open()

    def add_tracks_to_current_playlist(self) -> None:
        pid = self.current_playlist
        if pid is None or pid == playlists.RECENT_ID:
            return
        name = playlists.name_of(pid)
        existing = {_norm(t.path) for t in playlists.load_tracks(pid)}
        candidates = [t for t in library.load_all() if _norm(t.path) not in existing]
        dlg = AddFromHomeDialog(self, candidates, name)
        if dlg.exec() != AddFromHomeDialog.DialogCode.Accepted:
            return
        selected = dlg.selected_tracks()
        if not selected:
            return
        n = playlists.add_to_playlist(pid, selected)
        self.toast("歌曲已在该歌单中" if n == 0 else "已添加 %d 首到「%s」" % (n, name))
        self._refresh_playlists()
        self._reload_detail_if_open()

    def create_playlist(self) -> None:
        name = ask_text(self, "新建歌单", "输入歌单名称，创建后可在歌单详情右上角添加歌曲", "", "创建",
                        "歌单名称", self._playlist_name_validator())
        if name is None:
            return
        pid = playlists.create(name)
        if not pid:
            self.toast("歌单已存在或名称无效")
            return
        self.toast("已创建歌单「%s」" % name)
        self._refresh_playlists()

    def _playlist_name_validator(self, exclude_id: str | None = None):
        def validate(name: str) -> str | None:
            if not name:
                return "歌单名称不能为空"
            if len(name) > 40:
                return "歌单名称不能超过 40 个字"
            for info in playlists.list_infos():
                if info.favorite or info.recent:
                    continue
                if info.name == name and info.id != exclude_id:
                    return "同名歌单已存在"
            return None
        return validate

    def show_playlist_menu(self, info: PlaylistInfo, global_pos: QPoint) -> None:
        menu = QMenu(self)
        self._menu_action(menu, "打开", "folder_open", lambda: self._handle_playlist_action("open", info))
        if info.favorite or info.recent:
            self._menu_action(menu, "清空列表", "trash", lambda: self._handle_playlist_action("clear", info))
        else:
            self._menu_action(menu, "重命名", "edit", lambda: self._handle_playlist_action("rename", info))
            self._menu_action(menu, "删除歌单", "trash",
                              lambda: self._handle_playlist_action("delete", info), danger=True)
        menu.exec(global_pos)

    def show_current_playlist_menu(self, global_pos: QPoint) -> None:
        pid = self.current_playlist
        if pid is None:
            return
        name = playlists.name_of(pid)
        fixed = pid in (playlists.FAV_ID, playlists.RECENT_ID)
        info = PlaylistInfo(pid, name, 0, favorite=pid == playlists.FAV_ID,
                            recent=pid == playlists.RECENT_ID)
        # Detail "more" shows the same actions as the playlist list row.
        self.show_playlist_menu(info, global_pos)

    def _handle_playlist_action(self, action: str, info: PlaylistInfo) -> None:
        if action == "open":
            self.current_tab = "playlists"
            self._update_tabs()
            self.open_playlist(info.id)
        elif action == "clear":
            self._clear_playlist(info)
        elif action == "rename":
            self._rename_playlist(info)
        elif action == "delete":
            self._delete_playlist(info)

    def _clear_playlist(self, info: PlaylistInfo) -> None:
        what = "播放记录" if info.recent else "歌曲"
        if not confirm(self, "清空列表", "将清空「%s」里的全部%s（不删除文件），确定吗？" % (info.name, what),
                       "清空", danger=False):
            return
        playlists.clear_playlist(info.id)
        self.toast("已清空「%s」" % info.name)
        self._refresh_playlists()
        if self.current_playlist == info.id:
            self._reload_detail_if_open()

    def _rename_playlist(self, info: PlaylistInfo) -> None:
        name = ask_text(self, "重命名歌单", "输入新的歌单名称", info.name, "保存", "歌单名称",
                        self._playlist_name_validator(exclude_id=info.id))
        if name is None or name == info.name:
            return
        if playlists.rename(info.id, name):
            self.toast("已重命名为「%s」" % name)
            self._refresh_playlists()
            if self.current_playlist == info.id:
                self.playlists_page.back_btn.setText("‹ " + name)
        else:
            self.toast("重命名失败：名称已存在或无效")

    def _delete_playlist(self, info: PlaylistInfo) -> None:
        if not confirm(self, "删除歌单", "将删除歌单「%s」（不删除歌曲文件），确定吗？" % info.name,
                       "删除", danger=True):
            return
        if not playlists.delete(info.id):
            self.toast("删除歌单失败")
            return
        self.toast("已删除歌单「%s」" % info.name)
        if self.current_playlist == info.id:
            self.current_playlist = None
            self.playlists_page.show_list()
        self._refresh_playlists()

    # ================================================================== add to playlist
    def add_to_playlist_dialog(self, tracks: list[Track]) -> None:
        if not tracks:
            self.toast("请先选择歌曲")
            return
        infos = [i for i in playlists.list_infos() if not i.recent]
        dlg = AddToPlaylistDialog(self, len(tracks), infos)
        if dlg.exec() != AddToPlaylistDialog.DialogCode.Accepted or not dlg.choice:
            return
        if dlg.choice == "__new__":
            name = ask_text(self, "新建歌单", "输入歌单名称，创建后添加所选歌曲", "", "创建并添加",
                            "歌单名称", self._playlist_name_validator())
            if name is None:
                return
            pid = playlists.create(name)
            if not pid:
                self.toast("歌单已存在或名称无效")
                return
            n = playlists.add_to_playlist(pid, tracks)
            self.toast("已添加 %d 首到「%s」" % (n, name))
            self._refresh_playlists()
            return
        pid = dlg.choice
        name = playlists.name_of(pid)
        n = playlists.add_to_playlist(pid, tracks)
        self.toast("歌曲已在该歌单中" if n == 0 else "已添加 %d 首到「%s」" % (n, name))
        self._refresh_playlists()
        if self.current_playlist == pid:
            self._reload_detail_if_open()

    # ================================================================== settings
    def _set_importing(self, on: bool, text: str | None = None) -> None:
        self.importing = on
        self.settings_btn.setEnabled(not on)
        if on:
            self._apply_status_text(text or "正在导入…")
        else:
            self.status_label.clear()
            self.status_label.hide()

    def _apply_status_text(self, text: str) -> None:
        if not self.importing:
            return
        self.status_label.setText(_ellipsis(text, 44))
        self.status_label.setToolTip(text)
        self.status_label.show()

    def show_settings(self) -> None:
        if self.importing:
            self.toast("正在导入，请稍候…")
            return
        dlg = SettingsDialog(self)
        dlg.exec()
        if store.get_setting("theme") != theme.current():
            self.apply_theme(store.get_setting("theme"))
        if dlg.chosen == "import_files":
            self.pick_local_files()
        elif dlg.chosen == "import_folder":
            self.pick_import_folder()
        elif dlg.chosen == "link_import":
            self.open_link_import()
        elif dlg.chosen == "clear":
            self.confirm_clear_library()

    def _start_dir(self) -> str:
        if self._last_import_dir and os.path.isdir(self._last_import_dir):
            return self._last_import_dir
        from PySide6.QtCore import QStandardPaths
        for loc in (QStandardPaths.StandardLocation.MusicLocation,
                    QStandardPaths.StandardLocation.DownloadLocation):
            d = QStandardPaths.writableLocation(loc)
            if d and os.path.isdir(d):
                return d
        return ""

    def pick_local_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self, "导入文件（可多选）", self._start_dir(), "音频文件 (*.mp3 *.wav *.flac)")
        if not files:
            return
        self._last_import_dir = str(Path(files[0]).parent)
        self.start_local_import(files)

    def pick_import_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "导入文件夹（自动检索 MP3 / WAV / FLAC）", self._start_dir())
        if not d:
            return
        self._last_import_dir = d
        self.start_folder_import(d)

    def start_folder_import(self, folder: str) -> None:
        files: list[str] = []
        for base, dirs, names in os.walk(folder):
            dirs.sort()
            for name in sorted(names):
                if library.is_supported(name):
                    files.append(os.path.join(base, name))
        if not files:
            self.toast("所选目录没有支持的音频文件（MP3 / WAV / FLAC）")
            return
        self.start_local_import(files)

    def start_local_import(self, files: list[str]) -> None:
        if self.importing:
            self.toast("正在导入，请稍候…")
            return
        supported = [f for f in files if library.is_supported(Path(f).name) and Path(f).is_file()]
        if not supported:
            self.toast("没有可导入的音频文件（支持 MP3 / WAV / FLAC）")
            return
        self._set_importing(True, "正在解析文件信息… 0/%d" % len(supported))
        done_count = [0]

        def work():
            out = []
            for f in supported:
                out.append(library.inspect_source(f))
                done_count[0] += 1
                self.statusText.emit("正在解析文件信息… %d/%d" % (done_count[0], len(supported)))
            return out

        run_async(work, self._on_local_inspected, self._on_import_error)

    def _on_local_inspected(self, sources) -> None:
        self._set_importing(False)
        if self._closing:
            return
        self.show_local_confirm(list(sources))

    def _on_import_error(self, msg: str) -> None:
        self._set_importing(False)
        self.toast("导入失败：" + msg)

    def show_local_confirm(self, sources: list) -> None:
        items = []
        for s in sources:
            parts = []
            if s.format:
                parts.append(s.format)
            if s.size > 0:
                parts.append(format_size(s.size))
            if s.duration_ms > 0:
                parts.append(format_clock(s.duration_ms))
            if s.name:
                parts.append("文件：" + s.name)
            items.append({
                "title": s.display_title, "info": " · ".join(parts),
                "display": s.display_title, "song": s.song_title, "artist": s.artist,
            })
        summary = ("解析到 %d 个音频文件，确认后复制到音乐库\n可修改：歌曲名（列表显示）/ 歌曲名称（歌曲信息）/ 歌手/作曲"
                   % len(sources))
        title = "确认导入" if len(sources) == 1 else "确认导入（%d 首）" % len(sources)
        dlg = ImportConfirmDialog(self, title, summary, items)
        if dlg.exec() != ImportConfirmDialog.DialogCode.Accepted:
            return
        edits = dlg.edits()
        for s, e in zip(sources, edits):
            s.display_title = e["display"]
            s.song_title = e["song"]
            s.artist = e["artist"]
        self.start_import_sources(sources)

    def start_import_sources(self, sources: list) -> None:
        if self.importing:
            return
        self._set_importing(True, "正在导入 0/%d" % len(sources))

        def progress(done: int, total: int, name: str) -> None:
            self.statusText.emit("正在导入 %d/%d · %s" % (done, total, _ellipsis(name, 14)))

        def work():
            return library.import_sources(sources, progress)

        run_async(work, self._on_import_done, self._on_import_error)

    def _on_import_done(self, r) -> None:
        self._set_importing(False)
        if self._closing:
            return
        msg = "已导入 %d 首" % r.imported
        if r.skipped > 0:
            msg += "，跳过 %d 个" % r.skipped
        if r.failed > 0:
            msg += "，失败 %d 个" % r.failed
        self.toast(msg)
        self._refresh_playlists()
        self.load_home()

    # ------------------------------------------------------------ link import
    def open_link_import(self) -> None:
        if self.importing:
            self.toast("正在导入，请稍候…")
            return
        dlg = LinkImportDialog(self, "")
        if dlg.exec() != LinkImportDialog.DialogCode.Accepted:
            return
        self.start_link_import(dlg.links_text(), dlg.all_pages(), dlg.target_folder())

    def start_link_import(self, links_text: str, all_pages: bool, target_folder: str) -> None:
        if self.importing:
            self.toast("正在导入，请稍候…")
            return
        self._set_importing(True, "正在解析链接…")

        def work():
            return bili.prepare(links_text, all_pages)

        def done(plan):
            self._set_importing(False)
            if self._closing:
                return
            self._on_link_prepared(plan, target_folder)

        def error(msg):
            self._set_importing(False)
            alert(self, "导入失败", msg)

        run_async(work, done, error)

    def _on_link_prepared(self, plan: LinkPlan, target_folder: str) -> None:
        if not plan.items:
            alert(self, "导入失败", _join_errors(plan.errors))
            return
        fmt = str(store.get_setting("importFormat") or "wav").upper()
        where = "音乐根目录" if not target_folder else "「%s」" % target_folder
        summary = ("解析到 %d 首 · 输出格式 %s · 保存到 %s\n可修改：歌曲名（列表显示）/ 歌曲名称（歌曲信息）/ 歌手/作曲，确认后开始下载并转换"
                   % (len(plan.items), fmt, where))
        if plan.failed > 0:
            summary += "\n另有 %d 条链接解析失败，完成后会提示原因" % plan.failed
        items = []
        for it in plan.items:
            parts = [fmt, format_clock(it.duration_ms)]
            if it.page_count > 1:
                parts.append("第 %d P" % it.page)
            if it.artist:
                parts.append("歌手：" + it.artist)
            items.append({
                "title": it.raw_name, "info": " · ".join(parts),
                "display": it.raw_name, "song": it.song_title, "artist": it.artist,
            })
        dlg = ImportConfirmDialog(self, "确认导入", summary, items)
        if dlg.exec() != ImportConfirmDialog.DialogCode.Accepted:
            return
        for it, e in zip(plan.items, dlg.edits()):
            it.raw_name = e["display"]
            it.song_title = e["song"]
            it.artist = e["artist"]
        self.start_link_execute(plan, target_folder)

    def start_link_execute(self, plan: LinkPlan, target_folder: str) -> None:
        if self.importing:
            return
        fmt = str(store.get_setting("importFormat") or "wav")
        self._set_importing(True, "正在准备下载…")

        def progress(text: str) -> None:
            self.statusText.emit(text)

        def work():
            return bili.execute(plan, target_folder, progress=progress, fmt=fmt)

        run_async(work, lambda r: self._on_link_executed(r, target_folder), self._on_import_error)

    def _on_link_executed(self, r, target_folder: str) -> None:
        self._set_importing(False)
        if self._closing:
            return
        where = "音乐根目录" if not target_folder else "「%s」" % target_folder
        self.load_home()
        self._refresh_playlists()
        if r.failed == 0 and r.imported > 0:
            self.toast("已导入 %d 首到%s" % (r.imported, where))
        elif r.imported > 0:
            alert(self, "部分导入成功", "已导入 %d 首到%s，失败 %d 首\n%s"
                  % (r.imported, where, r.failed, _join_errors(r.errors)))
        else:
            alert(self, "导入失败", _join_errors(r.errors))

    # ------------------------------------------------------------ clear library
    def confirm_clear_library(self) -> None:
        if not confirm(self, "清空播放列表", "将删除全部歌曲、目录、歌单、歌词与封面缓存（不删除系统设置），确定吗？",
                       "清空", danger=True):
            return
        self.do_clear_library()

    def do_clear_library(self) -> None:
        self.player.stop_and_clear()
        self._clear_lyrics_state()
        library.clear()
        self.current_playlist = None
        self.queue_owner = "home"
        self._was_playing = False
        self._recent_marked = None
        self.playlists_page.show_list()
        self._refresh_playlists()
        self.load_home()
        store.save_state(None, 0, "")
        self.toast("已清空播放列表")

    # ================================================================== window events
    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            if self.home.is_selecting() and self.current_tab == "home":
                self.home.exit_selection()
                event.accept()
                return
            if self.current_tab == "playlists" and self.current_playlist is not None:
                self.playlist_back()
                event.accept()
                return
        super().keyPressEvent(event)

    def _ensure_sync_node(self) -> lan_sync.SyncNode:
        if self.sync_node is not None:
            return self.sync_node
        self.sync_bridge = lan_sync.QtSyncBridge(self)
        self.sync_bridge.notice.connect(self.toast)
        self.sync_bridge.devicesChanged.connect(self._on_sync_devices_changed)
        self.sync_node = lan_sync.SyncNode(
            paths.data_dir(), platform=lan_sync.PLATFORM_WINDOWS,
            confirm_pair=self.sync_bridge.confirm_pair, listener=self.sync_bridge.listener)
        self.sync_node.start()
        return self.sync_node

    def _on_sync_devices_changed(self) -> None:
        if self.sync_node is not None and self.sync_node.consume_library_dirty():
            self.load_home()
            self._refresh_playlists()
            self.toast("同步完成，音乐库已刷新")

    def show_sync(self) -> None:
        if self.importing:
            self.toast("正在导入，请稍候…")
            return
        try:
            node = self._ensure_sync_node()
        except OSError as exc:
            self.toast("无法启动局域网同步服务：" + (str(exc) or "端口被占用"))
            return
        dlg = lan_sync.SyncDialog(self, node)
        dlg.exec()

    def closeEvent(self, event):
        self._closing = True
        self._cancel_lyrics_task()
        self._save_timer.stop()
        try:
            if self.sync_node is not None:
                try:
                    self.sync_node.stop()
                except Exception:
                    pass
            if not self._restoring:
                self._save_state()
        finally:
            self.player.shutdown()
        event.accept()
