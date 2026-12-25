"""Custom-painted list rows (folders, tracks, playlists) on a QListWidget.

Rows carry a dict in Qt.UserRole:
  {"type": "folder", "folder": FolderInfo}
  {"type": "track", "track": Track}
  {"type": "playlist", "info": PlaylistInfo}
Modes: "home" (folders + tracks + selection), "playlists", "playlist_detail" (hover 删除).
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QAbstractItemView, QListWidget, QListWidgetItem, QStyledItemDelegate

from . import icons, theme
from .util import format_clock


def row_height(kind: str) -> int:
    if kind == "folder":
        return 62
    if kind == "playlist":
        return 78
    return 64


def _font(px: float, bold: bool = False) -> QFont:
    f = QFont("Microsoft YaHei UI")
    f.setPixelSize(int(round(px)))
    if bold:
        f.setWeight(QFont.DemiBold)
    return f


def _draw_icon_at(p: QPainter, kind: str, color: QColor, size: int, center: QPoint) -> None:
    p.save()
    p.translate(center.x() - size / 2.0, center.y() - size / 2.0)
    icons.draw_icon(p, kind, color, size)
    p.restore()


class RowDelegate(QStyledItemDelegate):
    def __init__(self, view: "RowList"):
        super().__init__(view)
        self.view = view

    def sizeHint(self, option, index) -> QSize:
        data = index.data(Qt.UserRole) or {}
        return QSize(10, row_height(data.get("type", "track")))

    def paint(self, p: QPainter, option, index) -> None:
        data = index.data(Qt.UserRole) or {}
        kind = data.get("type", "track")
        row = index.row()
        hovered = row == self.view.hover_row
        rect = option.rect
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        if kind == "folder":
            self._paint_folder(p, rect, data, hovered)
        elif kind == "playlist":
            self._paint_playlist(p, rect, data, hovered)
        else:
            self._paint_track(p, rect, data, hovered)
        p.restore()

    # ------------------------------------------------------------- folder row
    def _paint_folder(self, p: QPainter, rect: QRect, data: dict, hovered: bool) -> None:
        f = data.get("folder")
        if f is None:
            return
        selecting = self.view.selection_mode
        p.setOpacity(0.45 if selecting else 1.0)
        bg = QRect(rect.adjusted(8, 3, -8, -3))
        if hovered and not selecting:
            p.setBrush(theme.color("surface_hover"))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(QRectF(bg), 11, 11)
        tile = QRect(bg.left() + 14, bg.center().y() - 18, 36, 36)
        p.setBrush(theme.color("accent_soft"))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(tile), 10, 10)
        _draw_icon_at(p, "folder", theme.color("accent"), 20, tile.center())

        title_font = _font(15, True)
        sub_font = _font(12.5)
        tx = tile.right() + 14
        avail = max(40, bg.width() - (tx - bg.left()) - 64)
        p.setFont(title_font)
        p.setPen(theme.color("text"))
        p.drawText(QRect(tx, bg.center().y() - 21, avail, 22), Qt.AlignVCenter | Qt.AlignLeft,
                   QFontMetrics(title_font).elidedText(f.name, Qt.ElideRight, avail))
        sub = "%d 首歌曲 · %d 个子目录" % (f.count, f.sub_count)
        p.setFont(sub_font)
        p.setPen(theme.color("muted"))
        p.drawText(QRect(tx, bg.center().y() + 2, avail, 20), Qt.AlignVCenter | Qt.AlignLeft,
                   QFontMetrics(sub_font).elidedText(sub, Qt.ElideRight, avail))
        if not selecting:
            if hovered:
                br = self.view.more_button_rect(rect)
                p.setBrush(theme.color("surface_alt"))
                p.setPen(Qt.NoPen)
                p.drawRoundedRect(QRectF(br), 8, 8)
                _draw_icon_at(p, "more", theme.color("text_secondary"), 20, br.center())
            else:
                _draw_icon_at(p, "chevron_right", theme.color("muted"), 18,
                              QPoint(bg.right() - 24, bg.center().y()))
        p.setOpacity(1.0)

    # ----------------------------------------------------------- playlist row
    def _paint_playlist(self, p: QPainter, rect: QRect, data: dict, hovered: bool) -> None:
        info = data.get("info")
        if info is None:
            return
        bg = QRect(rect.adjusted(8, 3, -8, -3))
        if hovered:
            p.setBrush(theme.color("surface_hover"))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(QRectF(bg), 11, 11)
        tile = QRect(bg.left() + 14, bg.center().y() - 21, 42, 42)
        p.setBrush(theme.color("accent_soft") if (info.favorite or info.recent) else theme.color("surface_alt"))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(tile), 12, 12)
        if info.favorite:
            kind, col = "heart_filled", theme.color("danger")
        elif info.recent:
            kind, col = "clock", theme.color("accent")
        else:
            kind, col = "playlist", theme.color("text_secondary")
        _draw_icon_at(p, kind, col, 22, tile.center())
        if info.favorite:
            sub_desc = "收藏的歌曲"
        elif info.recent:
            sub_desc = "自动记录最近 20 首"
        else:
            sub_desc = "自建歌单"
        tx = tile.right() + 14
        avail = max(40, bg.right() - 44 - tx)
        title_font = _font(15, True)
        sub_font = _font(12.5)
        p.setFont(title_font)
        p.setPen(theme.color("text"))
        p.drawText(QRect(tx, bg.center().y() - 22, avail, 23), Qt.AlignVCenter | Qt.AlignLeft,
                   QFontMetrics(title_font).elidedText(info.name, Qt.ElideRight, avail))
        sub = "%s · %d 首" % (sub_desc, info.count)
        p.setFont(sub_font)
        p.setPen(theme.color("muted"))
        p.drawText(QRect(tx, bg.center().y() + 2, avail, 20), Qt.AlignVCenter | Qt.AlignLeft,
                   QFontMetrics(sub_font).elidedText(sub, Qt.ElideRight, avail))
        if hovered:
            br = self.view.more_button_rect(rect)
            p.setBrush(theme.color("surface_alt"))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(QRectF(br), 8, 8)
            _draw_icon_at(p, "more", theme.color("text_secondary"), 20, br.center())
        else:
            _draw_icon_at(p, "chevron_right", theme.color("muted"), 18,
                          QPoint(bg.right() - 24, bg.center().y()))

    # -------------------------------------------------------------- track row
    def _paint_track(self, p: QPainter, rect: QRect, data: dict, hovered: bool) -> None:
        t = data.get("track")
        if t is None:
            return
        mode = self.view.mode
        selecting = self.view.selection_mode and mode == "home"
        playing = bool(self.view.playing_path and t.path == self.view.playing_path)
        checked = t.path in self.view.checked_paths
        bg = QRect(rect.adjusted(8, 3, -8, -3))
        if hovered or (playing and not selecting):
            p.setBrush(theme.color("surface_hover" if hovered else "row_playing_bg"))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(QRectF(bg), 11, 11)

        left = bg.left() + 18
        if selecting:
            box = QRectF(left, bg.center().y() - 9, 18, 18)
            if checked:
                p.setPen(Qt.NoPen)
                p.setBrush(theme.color("accent"))
                p.drawRoundedRect(box, 5, 5)
                _draw_icon_at(p, "check", theme.color("on_accent"), 13, box.center().toPoint())
            else:
                p.setPen(QPen(theme.color("accent" if hovered else "border_strong"), 1.6))
                p.setBrush(theme.color("surface"))
                p.drawRoundedRect(box, 5, 5)
                p.setPen(Qt.NoPen)
        elif playing:
            for i, hh in enumerate((7.0, 14.0, 10.0)):
                bx = left + 1 + i * 5.0
                p.setPen(Qt.NoPen)
                p.setBrush(theme.color("accent"))
                p.drawRoundedRect(QRectF(bx, bg.center().y() - hh / 2.0, 3.0, hh), 1.5, 1.5)

        tx = bg.left() + 48
        show_delete = mode == "playlist_detail" and hovered
        show_more = mode != "playlist_detail" and hovered and not selecting
        if show_delete:
            br = self.view.delete_button_rect(rect)
            p.setPen(Qt.NoPen)
            p.setBrush(theme.color("danger_soft"))
            p.drawRoundedRect(QRectF(br), 8, 8)
            p.setFont(_font(12.5, True))
            p.setPen(theme.color("danger"))
            p.drawText(br, Qt.AlignCenter, "删除")
            content_right = br.left() - 10
        elif show_more:
            br = self.view.more_button_rect(rect)
            p.setPen(Qt.NoPen)
            p.setBrush(theme.color("surface_alt"))
            p.drawRoundedRect(QRectF(br), 8, 8)
            _draw_icon_at(p, "more", theme.color("text_secondary"), 20, br.center())
            content_right = br.left() - 10
        else:
            dur_text = format_clock(t.duration_ms) if t.duration_ms > 0 else "--:--"
            p.setFont(_font(12.5))
            p.setPen(theme.color("muted"))
            p.drawText(QRect(bg.right() - 96, bg.center().y() - 10, 80, 20),
                       Qt.AlignVCenter | Qt.AlignRight, dur_text)
            content_right = bg.right() - 100

        title_font = _font(14.5, True)
        sub_font = _font(12.5)
        width = max(30, content_right - tx)
        p.setFont(title_font)
        p.setPen(theme.color("accent" if playing and not selecting else "text"))
        p.drawText(QRect(tx, bg.center().y() - 22, width, 23), Qt.AlignVCenter | Qt.AlignLeft,
                   QFontMetrics(title_font).elidedText(t.title, Qt.ElideRight, width))
        sub = t.artist or "未知歌手"
        if t.song_title and t.song_title != t.title:
            sub = sub + "  ·  " + t.song_title
        p.setFont(sub_font)
        p.setPen(theme.color("muted"))
        p.drawText(QRect(tx, bg.center().y() + 2, width, 20), Qt.AlignVCenter | Qt.AlignLeft,
                   QFontMetrics(sub_font).elidedText(sub, Qt.ElideRight, width))


class RowList(QListWidget):
    rowClicked = Signal(int)
    moreRequested = Signal(int)
    removeRequested = Signal(int)
    contextRequested = Signal(int, QPoint)
    blankClicked = Signal()
    selectionToggled = Signal(str)

    def __init__(self, parent=None, mode: str = "home"):
        super().__init__(parent)
        self.mode = mode
        self.selection_mode = False
        self.checked_paths: set[str] = set()
        self.playing_path: str | None = None
        self.hover_row = -1
        self._press_row = -1
        self._press_pos: QPoint | None = None
        self._button_pressed = False
        self.setItemDelegate(RowDelegate(self))
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setUniformItemSizes(False)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setCursor(QCursor(Qt.ArrowCursor))
        self.verticalScrollBar().setSingleStep(28)

    # ------------------------------------------------------------- data API
    def set_rows(self, rows: list[dict]) -> None:
        self.clear()
        for data in rows:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, data)
            item.setSizeHint(QSize(10, row_height(data.get("type", "track"))))
            self.addItem(item)
        self.hover_row = -1
        self.viewport().update()

    def rows(self) -> list[dict]:
        return [self.item(i).data(Qt.UserRole) or {} for i in range(self.count())]

    def row_data(self, row: int) -> dict | None:
        if 0 <= row < self.count():
            return self.item(row).data(Qt.UserRole) or {}
        return None

    def set_selection_mode(self, on: bool, checked: set[str] | None = None) -> None:
        self.selection_mode = bool(on)
        self.checked_paths = set(checked or ())
        self.hover_row = -1
        self.viewport().update()

    def set_checked(self, paths: set[str]) -> None:
        self.checked_paths = set(paths)
        self.viewport().update()

    def set_playing(self, path: str | None) -> None:
        self.playing_path = path
        self.viewport().update()

    # ----------------------------------------------------------- hit geometry
    @staticmethod
    def more_button_rect(rect: QRect) -> QRect:
        return QRect(rect.right() - 54, rect.center().y() - 17, 34, 34)

    @staticmethod
    def delete_button_rect(rect: QRect) -> QRect:
        return QRect(rect.right() - 86, rect.center().y() - 16, 62, 32)

    def _action_at(self, row: int, pos: QPoint) -> str | None:
        data = self.row_data(row)
        if not data:
            return None
        rect = self.visualItemRect(self.item(row))
        kind = data.get("type")
        if kind == "track":
            if self.mode == "playlist_detail":
                if self.delete_button_rect(rect).contains(pos):
                    return "remove"
                return None
            if self.mode == "home" and not self.selection_mode:
                if self.more_button_rect(rect).contains(pos):
                    return "more"
            return None
        if kind == "folder":
            if not self.selection_mode and self.more_button_rect(rect).contains(pos):
                return "more"
        elif kind == "playlist":
            if self.more_button_rect(rect).contains(pos):
                return "more"
        return None

    # -------------------------------------------------------------- events
    def _update_hover(self, pos: QPoint) -> None:
        idx = self.indexAt(pos)
        row = idx.row() if idx.isValid() else -1
        if row != self.hover_row:
            self.hover_row = row
            self.viewport().update()
        if row >= 0:
            act = self._action_at(row, pos)
            self.viewport().setCursor(QCursor(Qt.PointingHandCursor if act else Qt.ArrowCursor))
        else:
            self.viewport().setCursor(QCursor(Qt.ArrowCursor))

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        if (event.buttons() & Qt.LeftButton) and self._press_pos is not None:
            if (pos - self._press_pos).manhattanLength() > 8:
                self._press_row = -1
        self._update_hover(pos)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self.hover_row != -1:
            self.hover_row = -1
            self.viewport().update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        pos = event.position().toPoint()
        idx = self.indexAt(pos)
        row = idx.row() if idx.isValid() else -1
        if event.button() == Qt.RightButton:
            if row >= 0:
                self.contextRequested.emit(row, self.viewport().mapToGlobal(pos))
            event.accept()
            return
        if event.button() == Qt.LeftButton:
            if row >= 0:
                act = self._action_at(row, pos)
                if act:
                    self._button_pressed = True
                    self._press_row = -1
                    if act == "more":
                        self.moreRequested.emit(row)
                    elif act == "remove":
                        self.removeRequested.emit(row)
                    event.accept()
                    return
            self._press_row = row
            self._press_pos = pos
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            pos = event.position().toPoint()
            if self._button_pressed:
                self._button_pressed = False
                event.accept()
                return
            row = self._press_row
            self._press_row = -1
            if self._press_pos is not None and (pos - self._press_pos).manhattanLength() <= 8:
                if row >= 0:
                    data = self.row_data(row) or {}
                    if data.get("type") == "track" and self.selection_mode and self.mode == "home":
                        self.selectionToggled.emit(data["track"].path)
                    else:
                        self.rowClicked.emit(row)
                else:
                    self.blankClicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        # The first release already handled the click; swallow the double-click press.
        event.accept()
