"""Custom painted widgets: icon/round buttons, vinyl disc, synced lyrics view."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QAbstractButton, QLabel, QPushButton, QWidget

from . import icons, theme
from .lyrics import Lyrics


class IconButton(QPushButton):
    """Flat square button with a vector glyph; kind/colour refresh with the theme."""

    def __init__(self, kind: str, parent=None, icon_size: int = 20, button_size: int = 36,
                 color_key: str = "text_secondary", tooltip: str = "", active_kind: str | None = None,
                 active_color_key: str = "accent"):
        super().__init__(parent)
        self._kind = kind
        self._active_kind = active_kind
        self._icon_size = icon_size
        self._color_key = color_key
        self._active_color_key = active_color_key
        self.setObjectName("iconBtn")
        self.setFixedSize(button_size, button_size)
        self.setIconSize(QSize(icon_size, icon_size))
        self.setCursor(QCursor(Qt.PointingHandCursor))
        if tooltip:
            self.setToolTip(tooltip)
        self.refresh_theme()

    def set_kind(self, kind: str) -> None:
        if kind != self._kind:
            self._kind = kind
            self.refresh_theme()

    def refresh_theme(self) -> None:
        kind = self._active_kind if (self.isCheckable() and self.isChecked() and self._active_kind) else self._kind
        key = self._active_color_key if (self.isCheckable() and self.isChecked() and self._active_kind) else self._color_key
        self.setIcon(icons.icon(kind, theme.color(key), self._icon_size))


class RoundButton(QAbstractButton):
    """Circular icon button used on the player page (play / prev / next / mode / heart)."""

    def __init__(self, kind: str, diameter: int = 44, icon_size: int = 22,
                 bg: str = "transparent", fg: str = "text", parent=None,
                 active_kind: str | None = None, active_fg: str = "danger",
                 hover_bg: str = "surface_alt", tooltip: str = ""):
        super().__init__(parent)
        self._kind = kind
        self._diameter = diameter
        self._icon_size = icon_size
        self._bg = bg
        self._fg = fg
        self._active_kind = active_kind
        self._active_fg = active_fg
        self._hover_bg = hover_bg
        self._hovered = False
        self.setFixedSize(diameter, diameter)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setFocusPolicy(Qt.NoFocus)
        if tooltip:
            self.setToolTip(tooltip)

    def set_kind(self, kind: str) -> None:
        if kind != self._kind:
            self._kind = kind
            self.update()

    def set_colors(self, bg: str | None = None, fg: str | None = None,
                   active_kind: str | None = None) -> None:
        if bg is not None:
            self._bg = bg
        if fg is not None:
            self._fg = fg
        if active_kind is not None:
            self._active_kind = active_kind
        self.update()

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        d = float(self._diameter)
        rect = QRectF(0.5, 0.5, d - 1.0, d - 1.0)
        pressed = self.isDown()
        if self._bg == "accent":
            col = theme.color("accent_hover" if (self._hovered and self.isEnabled()) else "accent")
            if not self.isEnabled():
                col = theme.color("border")
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            p.drawEllipse(rect)
            fg = theme.color("on_accent" if self.isEnabled() else "muted")
        elif self._bg == "soft":
            p.setPen(Qt.NoPen)
            p.setBrush(theme.color("accent_soft"))
            p.drawEllipse(rect)
            fg = theme.color("accent")
        else:
            if self._hovered and self.isEnabled():
                p.setPen(Qt.NoPen)
                p.setBrush(theme.color(self._hover_bg))
                p.drawEllipse(rect)
            kind = self._kind
            if kind == "heart" and self.isChecked():
                fg = theme.color(self._active_fg)
                kind = "heart_filled"
            elif kind == "heart":
                fg = theme.color("text_secondary")
            else:
                fg = theme.color(self._fg if self.isEnabled() else "muted")
        if self._bg in ("accent", "soft"):
            kind = self._kind
            if kind == "heart" and self.isChecked():
                kind = "heart_filled"
        if pressed:
            p.setOpacity(0.75)
        p.save()
        p.translate((d - self._icon_size) / 2.0, (d - self._icon_size) / 2.0)
        icons.draw_icon(p, kind, fg, self._icon_size)
        p.restore()
        p.end()


class DiscWidget(QWidget):
    """Spinning vinyl record: dark disc with grooves and circular cover art."""

    def __init__(self, parent=None, size: int = 286):
        super().__init__(parent)
        self._base_size = size
        self._size = size
        self._cover: QPixmap | None = None
        self._angle = 0.0
        self._spinning = False
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def set_size(self, size: int) -> None:
        self._size = size
        self.setFixedSize(size, size)
        self.update()

    def set_cover(self, pixmap: QPixmap | None) -> None:
        if pixmap is not None and not pixmap.isNull():
            self._cover = pixmap.scaled(560, 560, Qt.KeepAspectRatioByExpanding,
                                        Qt.SmoothTransformation)
        else:
            self._cover = None
        self.update()

    def reset_spin(self) -> None:
        self._angle = 0.0
        self.update()

    def set_spinning(self, on: bool) -> None:
        self._spinning = bool(on)
        if self._spinning and not self._timer.isActive():
            self._timer.start()
        elif not self._spinning and self._timer.isActive():
            self._timer.stop()

    def _tick(self) -> None:
        self._angle = (self._angle + 0.28) % 360.0
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        s = float(self._size)
        cx, cy = s / 2.0, s / 2.0
        r = s / 2.0 - 4.0
        # Soft shadow under the record.
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 26 if not theme.is_dark() else 90))
        p.drawEllipse(QPointF(cx, cy + 3.0), r, r)
        # Vinyl body.
        p.setBrush(theme.color("vinyl"))
        p.drawEllipse(QPointF(cx, cy), r - 2.0, r - 2.0)
        # Grooves.
        pen = p.pen()
        pen.setColor(theme.color("vinyl_ring"))
        for frac in (0.985, 0.94, 0.895, 0.85, 0.805):
            pen.setWidthF(1.0 if frac != 0.985 else 1.4)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(cx, cy), (r - 2.0) * frac, (r - 2.0) * frac)
        # Rotating label / cover.
        label_r = (r - 2.0) * 0.655
        p.save()
        p.translate(cx, cy)
        p.rotate(self._angle)
        clip = QPainterPath()
        clip.addEllipse(QPointF(0, 0), label_r, label_r)
        p.setClipPath(clip)
        if self._cover is not None:
            w = label_r * 2.0
            src = self._cover
            # Center-crop the square cover to the circle bounds.
            scale = max(w / src.width(), w / src.height())
            dw, dh = src.width() * scale, src.height() * scale
            p.drawPixmap(QRectF(-dw / 2.0, -dh / 2.0, dw, dh), src, QRectF(src.rect()))
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(theme.color("accent_soft"))
            p.drawEllipse(QPointF(0, 0), label_r, label_r)
            note = int(label_r * 1.1)
            p.save()
            p.translate(-note / 2.0, -note / 2.0)
            icons.draw_icon(p, "music", theme.color("accent"), note)
            p.restore()
        p.restore()
        # Ring around the label + spindle hole.
        pen.setColor(QColor(255, 255, 255, 40 if theme.is_dark() else 60))
        pen.setWidthF(1.2)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(cx, cy), label_r + 1.5, label_r + 1.5)
        if self._cover is not None:
            p.setPen(Qt.NoPen)
            p.setBrush(theme.color("vinyl"))
            p.drawEllipse(QPointF(cx, cy), max(4.0, label_r * 0.09), max(4.0, label_r * 0.09))
        p.end()


class LyricsView(QWidget):
    """5-line synced lyrics: active line bold, neighbours fade and interpolate smoothly.

    Tap a line to seek (emitted as seekRequested(raw line time)); vertical drags bubble up
    as swipeUp / swipeDown so the player can switch tracks.
    """

    seekRequested = Signal(int)
    swipeUp = Signal()
    swipeDown = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lines: list = []
        self._synced = False
        self._current = -1
        self._line_frac = 0.0
        self._position = 0
        self._last_pos = -1
        self._down_x = 0.0
        self._down_y = 0.0
        self._swiping = False
        self.setMinimumHeight(150)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)

    def set_lyrics(self, lyrics: Lyrics | None) -> None:
        self._lines = []
        self._synced = False
        self._current = -1
        self._line_frac = 0.0
        self._last_pos = -1
        if lyrics is not None and not lyrics.is_empty():
            self._lines = list(lyrics.lines)
            self._synced = bool(lyrics.synced)
            self._current = 0 if self._synced else -1
        self.update()

    def set_position(self, pos_ms: int) -> None:
        if not self._lines:
            return
        pos = max(0, int(pos_ms))
        if pos == self._last_pos:
            return
        self._last_pos = pos
        self._position = pos
        if self._synced:
            idx = self._index_at(pos)
            self._current = idx
            self._line_frac = self._fraction_at(idx, pos)
        self.update()

    def _index_at(self, pos: int) -> int:
        lo, hi, ans = 0, len(self._lines) - 1, 0
        while lo <= hi:
            mid = (lo + hi) // 2
            if self._lines[mid].time_ms <= pos:
                ans = mid
                lo = mid + 1
            else:
                hi = mid - 1
        return ans

    def _fraction_at(self, idx: int, pos: int) -> float:
        if idx < 0 or idx + 1 >= len(self._lines):
            return 0.0
        t0, t1 = self._lines[idx].time_ms, self._lines[idx + 1].time_ms
        if t1 <= t0:
            return 0.0
        return max(0.0, min(1.0, (pos - t0) / float(t1 - t0)))

    @staticmethod
    def _blend(a: QColor, b: QColor, t: float) -> QColor:
        k = max(0.0, min(1.0, t))
        return QColor(
            int(round(a.red() + (b.red() - a.red()) * k)),
            int(round(a.green() + (b.green() - a.green()) * k)),
            int(round(a.blue() + (b.blue() - a.blue()) * k)),
        )

    def paintEvent(self, _event):
        n = len(self._lines)
        if n == 0:
            return
        w, h = float(self.width()), float(self.height())
        if w <= 0 or h <= 0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        line_h = 34.0
        cy = h / 2.0
        cur = 0 if self._current < 0 else min(self._current, n - 1)
        frac = self._line_frac if self._synced else 0.0
        span = max(2, int(round(h / 2.0 / line_h)))
        max_width = max(80.0, w - 96.0)
        active_c = theme.color("text")
        inactive_c = theme.color("muted")
        family = self.font().family()
        for i in range(cur - span, cur + span + 1):
            if i < 0 or i >= n:
                continue
            d = abs(i - cur - frac)
            scale = max(0.0, 1.0 - d / (span + 0.6))
            if i == cur:
                scale = max(scale, 0.85)
            size_px = 14.0 + 6.0 * scale
            font = QFont(family)
            font.setPixelSize(int(round(size_px)))
            font.setBold(i == cur)
            fm = QFontMetrics(font)
            text = fm.elidedText(self._lines[i].text, Qt.ElideRight, int(max_width))
            p.setFont(font)
            p.setPen(self._blend(inactive_c, active_c, scale))
            yc = cy + (i - cur - frac) * line_h
            rect = QRectF(0.0, yc - line_h / 2.0, w, line_h)
            p.drawText(rect, Qt.AlignHCenter | Qt.AlignVCenter, text)
        p.end()

    # ---- tap / vertical swipe -------------------------------------------------
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._down_x = event.position().x()
            self._down_y = event.position().y()
            self._swiping = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if not (event.buttons() & Qt.LeftButton):
            return
        dx = event.position().x() - self._down_x
        dy = event.position().y() - self._down_y
        if abs(dy) > 28 and abs(dy) > abs(dx):
            self._swiping = True
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton:
            super().mouseReleaseEvent(event)
            return
        dx = event.position().x() - self._down_x
        dy = event.position().y() - self._down_y
        if self._swiping:
            if dy < 0:
                self.swipeUp.emit()
            else:
                self.swipeDown.emit()
        elif abs(dx) < 12 and abs(dy) < 12:
            self._handle_tap(event.position().y())
        self._swiping = False
        event.accept()

    def _handle_tap(self, y: float) -> None:
        if not self._synced or not self._lines:
            return
        cur = 0 if self._current < 0 else min(self._current, len(self._lines) - 1)
        line_h = 34.0
        idx = cur + int(round((y - self.height() / 2.0) / line_h + self._line_frac))
        if 0 <= idx < len(self._lines) and self._lines[idx].time_ms >= 0:
            self.seekRequested.emit(int(self._lines[idx].time_ms))


class ElidedLabel(QLabel):
    """Single-line label that elides its text with an ellipsis at the available width."""

    def __init__(self, text: str = "", parent=None, mode: Qt.TextElideMode = Qt.ElideRight):
        super().__init__(parent)
        self._full = text or ""
        self._mode = mode
        self.setTextInteractionFlags(Qt.NoTextInteraction)
        super().setText(self._full)

    def set_full_text(self, text: str) -> None:
        self._full = text or ""
        self._apply()
        self.updateGeometry()

    def full_text(self) -> str:
        return self._full

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply()

    def _apply(self) -> None:
        fm = QFontMetrics(self.font())
        avail = max(10, self.width())
        super().setText(fm.elidedText(self._full, self._mode, avail))

    def sizeHint(self):
        fm = QFontMetrics(self.font())
        return QSize(fm.horizontalAdvance(self._full) + 4, fm.height() + 4)


class ThumbLabel(QWidget):
    """Small rounded cover thumbnail with placeholder music glyph."""

    def __init__(self, size: int = 44, radius: float = 9.0, parent=None):
        super().__init__(parent)
        self._size = size
        self._radius = radius
        self._pix: QPixmap | None = None
        self._placeholder_kind = "music"
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def set_cover(self, pixmap: QPixmap | None) -> None:
        self._pix = pixmap if (pixmap is not None and not pixmap.isNull()) else None
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        rect = QRectF(0, 0, self._size, self._size)
        path = QPainterPath()
        path.addRoundedRect(rect, self._radius, self._radius)
        p.setClipPath(path)
        if self._pix is not None:
            src = self._pix
            scale = max(self.width() / max(1, src.width()), self.height() / max(1, src.height()))
            dw, dh = src.width() * scale, src.height() * scale
            p.drawPixmap(QRectF((self.width() - dw) / 2.0, (self.height() - dh) / 2.0, dw, dh), src,
                         QRectF(src.rect()))
        else:
            p.fillRect(rect, theme.color("accent_soft"))
            ic = int(self._size * 0.5)
            p.save()
            p.translate((self._size - ic) / 2.0, (self._size - ic) / 2.0)
            icons.draw_icon(p, self._placeholder_kind, theme.color("accent"), ic)
            p.restore()
        p.end()


class ToastLabel(QLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("toast")
        self.setAlignment(Qt.AlignCenter)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.hide()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def show_message(self, text: str, duration_ms: int = 1900) -> None:
        self.setText(text)
        self.adjustSize()
        self.reposition()
        self.raise_()
        self.show()
        self._timer.start(duration_ms)

    def reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        self.adjustSize()
        x = (parent.width() - self.width()) // 2
        y = parent.height() - self.height() - 120
        self.move(max(12, x), max(12, y))
