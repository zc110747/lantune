"""Vector icons drawn with QPainter on a 24x24 grid (theme-coloured, HiDPI aware)."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap


def _setup(painter: QPainter, size: int) -> None:
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.scale(size / 24.0, size / 24.0)


def _stroke(painter: QPainter, color: QColor, width: float = 1.9) -> None:
    pen = QPen(color, width)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)


def _fill(painter: QPainter, color: QColor) -> None:
    painter.setPen(Qt.NoPen)
    painter.setBrush(color)


def _polyline(painter: QPainter, pts: list[tuple[float, float]]) -> None:
    path = QPainterPath(QPointF(*pts[0]))
    for pt in pts[1:]:
        path.lineTo(QPointF(*pt))
    painter.drawPath(path)


def _heart_path() -> QPainterPath:
    p = QPainterPath()
    p.moveTo(12, 20.6)
    p.cubicTo(5.2, 15.9, 3.0, 12.8, 3.0, 9.2)
    p.cubicTo(3.0, 6.2, 5.1, 4.1, 7.8, 4.1)
    p.cubicTo(9.7, 4.1, 11.2, 5.2, 12.0, 6.8)
    p.cubicTo(12.8, 5.2, 14.3, 4.1, 16.2, 4.1)
    p.cubicTo(18.9, 4.1, 21.0, 6.2, 21.0, 9.2)
    p.cubicTo(21.0, 12.8, 18.8, 15.9, 12.0, 20.6)
    p.closeSubpath()
    return p


def draw_icon(painter: QPainter, kind: str, color: QColor, size: int) -> None:
    painter.save()
    _setup(painter, size)
    _stroke(painter, color)
    k = kind
    if k == "play":
        _fill(painter, color)
        path = QPainterPath()
        path.moveTo(8.2, 5.2)
        path.lineTo(19.2, 12.0)
        path.lineTo(8.2, 18.8)
        path.closeSubpath()
        painter.setPen(QPen(color, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPath(path)
    elif k == "pause":
        _fill(painter, color)
        painter.drawRoundedRect(QRectF(6.4, 5.0, 3.8, 14.0), 1.4, 1.4)
        painter.drawRoundedRect(QRectF(13.8, 5.0, 3.8, 14.0), 1.4, 1.4)
    elif k == "prev":
        _fill(painter, color)
        painter.drawRoundedRect(QRectF(5.0, 5.6, 2.2, 12.8), 1.0, 1.0)
        path = QPainterPath()
        path.moveTo(18.2, 6.0)
        path.lineTo(9.0, 12.0)
        path.lineTo(18.2, 18.0)
        path.closeSubpath()
        painter.setPen(QPen(color, 1.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPath(path)
    elif k == "next":
        _fill(painter, color)
        painter.drawRoundedRect(QRectF(16.8, 5.6, 2.2, 12.8), 1.0, 1.0)
        path = QPainterPath()
        path.moveTo(5.8, 6.0)
        path.lineTo(15.0, 12.0)
        path.lineTo(5.8, 18.0)
        path.closeSubpath()
        painter.setPen(QPen(color, 1.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPath(path)
    elif k == "heart":
        painter.drawPath(_heart_path())
    elif k == "heart_filled":
        _fill(painter, color)
        painter.drawPath(_heart_path())
    elif k == "settings":
        for y, kx in ((6.5, 9.5), (12.0, 15.0), (17.5, 7.0)):
            painter.drawLine(QPointF(4.0, y), QPointF(kx - 2.8, y))
            painter.drawLine(QPointF(kx + 2.8, y), QPointF(20.0, y))
            _fill(painter, color)
            painter.drawEllipse(QPointF(kx, y), 2.5, 2.5)
            _stroke(painter, color)
    elif k == "more":
        _fill(painter, color)
        for x in (5.2, 12.0, 18.8):
            painter.drawEllipse(QPointF(x, 12.0), 1.7, 1.7)
    elif k == "plus":
        painter.drawLine(QPointF(12.0, 5.2), QPointF(12.0, 18.8))
        painter.drawLine(QPointF(5.2, 12.0), QPointF(18.8, 12.0))
    elif k == "minus":
        painter.drawLine(QPointF(5.2, 12.0), QPointF(18.8, 12.0))
    elif k == "back":
        _polyline(painter, [(14.6, 5.4), (8.0, 12.0), (14.6, 18.6)])
    elif k == "chevron_right":
        _polyline(painter, [(9.4, 5.4), (16.0, 12.0), (9.4, 18.6)])
    elif k == "chevron_down":
        _polyline(painter, [(5.4, 9.4), (12.0, 16.0), (18.6, 9.4)])
    elif k == "close":
        painter.drawLine(QPointF(6.2, 6.2), QPointF(17.8, 17.8))
        painter.drawLine(QPointF(17.8, 6.2), QPointF(6.2, 17.8))
    elif k == "check":
        _polyline(painter, [(5.2, 12.4), (10.0, 17.0), (18.8, 7.4)])
    elif k == "search":
        painter.drawEllipse(QPointF(10.8, 10.8), 6.2, 6.2)
        painter.drawLine(QPointF(15.4, 15.4), QPointF(19.8, 19.8))
    elif k == "queue":
        for y in (6.5, 12.0, 17.5):
            painter.drawLine(QPointF(9.5, y), QPointF(20.0, y))
            _fill(painter, color)
            painter.drawEllipse(QPointF(5.0, y), 1.7, 1.7)
        _stroke(painter, color)
    elif k == "lyrics":
        painter.drawRoundedRect(QRectF(3.5, 5.0, 17.0, 14.0), 2.8, 2.8)
        painter.drawLine(QPointF(7.2, 9.6), QPointF(16.8, 9.6))
        painter.drawLine(QPointF(7.2, 12.8), QPointF(14.2, 12.8))
        painter.drawLine(QPointF(7.2, 15.6), QPointF(10.6, 15.6))
    elif k == "sort":
        painter.drawLine(QPointF(4.5, 7.0), QPointF(19.5, 7.0))
        painter.drawLine(QPointF(4.5, 12.0), QPointF(15.5, 12.0))
        painter.drawLine(QPointF(4.5, 17.0), QPointF(11.5, 17.0))
    elif k == "folder":
        _fill(painter, color)
        path = QPainterPath()
        path.moveTo(3.0, 7.2)
        path.quadTo(3.0, 5.4, 4.8, 5.4)
        path.lineTo(9.2, 5.4)
        path.lineTo(11.2, 8.0)
        path.lineTo(19.2, 8.0)
        path.quadTo(21.0, 8.0, 21.0, 9.8)
        path.lineTo(21.0, 17.2)
        path.quadTo(21.0, 19.0, 19.2, 19.0)
        path.lineTo(4.8, 19.0)
        path.quadTo(3.0, 19.0, 3.0, 17.2)
        path.closeSubpath()
        painter.drawPath(path)
    elif k == "folder_open":
        _stroke(painter, color)
        path = QPainterPath()
        path.moveTo(3.5, 18.5)
        path.lineTo(3.5, 6.8)
        path.quadTo(3.5, 5.5, 4.8, 5.5)
        path.lineTo(9.2, 5.5)
        path.lineTo(11.2, 8.0)
        path.lineTo(18.5, 8.0)
        path.quadTo(19.8, 8.0, 19.8, 9.3)
        path.lineTo(19.8, 10.0)
        painter.drawPath(path)
        painter.drawLine(QPointF(3.5, 18.5), QPointF(6.0, 10.2))
        painter.drawLine(QPointF(6.0, 10.2), QPointF(21.0, 10.2))
        painter.drawLine(QPointF(21.0, 10.2), QPointF(18.5, 18.5))
        painter.drawLine(QPointF(18.5, 18.5), QPointF(3.5, 18.5))
    elif k == "clock":
        painter.drawEllipse(QPointF(12.0, 12.0), 8.4, 8.4)
        _polyline(painter, [(12.0, 7.2), (12.0, 12.2), (15.4, 14.2)])
    elif k == "playlist":
        for y in (7.0, 12.0, 17.0):
            painter.drawLine(QPointF(4.5, y), QPointF(20.0 if y == 7.0 else 14.5, y))
        _polyline(painter, [(15.0, 14.4), (19.8, 17.0), (15.0, 19.6)])
    elif k == "trash":
        painter.drawLine(QPointF(4.8, 7.0), QPointF(19.2, 7.0))
        _polyline(painter, [(9.2, 7.0), (9.8, 4.8), (14.2, 4.8), (14.8, 7.0)])
        painter.drawRoundedRect(QRectF(6.4, 7.0, 11.2, 12.6), 2.0, 2.0)
        painter.drawLine(QPointF(10.0, 10.6), QPointF(10.0, 16.2))
        painter.drawLine(QPointF(14.0, 10.6), QPointF(14.0, 16.2))
    elif k == "music":
        _fill(painter, color)
        painter.drawEllipse(QPointF(7.0, 17.0), 2.8, 2.2)
        painter.drawEllipse(QPointF(17.0, 15.2), 2.8, 2.2)
        _stroke(painter, color, 1.8)
        painter.drawLine(QPointF(9.6, 16.8), QPointF(9.6, 6.6))
        painter.drawLine(QPointF(19.6, 15.0), QPointF(19.6, 4.8))
        painter.drawLine(QPointF(9.6, 6.6), QPointF(19.6, 4.8))
        painter.drawLine(QPointF(9.6, 9.6), QPointF(19.6, 7.8))
    elif k == "repeat":
        painter.drawLine(QPointF(5.2, 9.2), QPointF(16.8, 9.2))
        _polyline(painter, [(14.2, 6.6), (17.0, 9.2), (14.2, 11.8)])
        painter.drawLine(QPointF(18.8, 14.8), QPointF(7.2, 14.8))
        _polyline(painter, [(9.8, 12.2), (7.0, 14.8), (9.8, 17.4)])
    elif k == "repeat_one":
        painter.drawLine(QPointF(5.2, 9.2), QPointF(16.8, 9.2))
        _polyline(painter, [(14.2, 6.6), (17.0, 9.2), (14.2, 11.8)])
        painter.drawLine(QPointF(18.8, 14.8), QPointF(7.2, 14.8))
        _polyline(painter, [(9.8, 12.2), (7.0, 14.8), (9.8, 17.4)])
        _stroke(painter, color, 1.6)
        painter.drawLine(QPointF(12.0, 9.8), QPointF(12.0, 13.6))
    elif k == "shuffle":
        p1 = QPainterPath(QPointF(4.2, 7.2))
        p1.lineTo(7.4, 7.2)
        p1.cubicTo(12.0, 7.2, 12.0, 16.8, 16.6, 16.8)
        p1.lineTo(19.8, 16.8)
        painter.drawPath(p1)
        _polyline(painter, [(17.2, 14.2), (19.8, 16.8), (17.2, 19.4)])
        p2 = QPainterPath(QPointF(4.2, 16.8))
        p2.lineTo(7.4, 16.8)
        p2.cubicTo(12.0, 16.8, 12.0, 7.2, 16.6, 7.2)
        p2.lineTo(19.8, 7.2)
        painter.drawPath(p2)
        _polyline(painter, [(17.2, 4.6), (19.8, 7.2), (17.2, 9.8)])
    elif k == "disc":
        painter.drawEllipse(QPointF(12.0, 12.0), 8.6, 8.6)
        painter.drawEllipse(QPointF(12.0, 12.0), 2.2, 2.2)
    elif k == "check_circle":
        _fill(painter, color)
        painter.drawEllipse(QPointF(12.0, 12.0), 9.0, 9.0)
        white = QColor("#FFFFFF")
        _stroke(painter, white, 2.0)
        _polyline(painter, [(7.6, 12.2), (10.8, 15.4), (16.6, 8.8)])
    elif k == "edit":
        _polyline(painter, [(4.5, 19.5), (5.2, 15.6), (15.8, 5.0), (19.0, 8.2), (8.4, 18.8), (4.5, 19.5)])
        painter.drawLine(QPointF(13.8, 7.0), QPointF(17.0, 10.2))
    elif k == "sync":
        _polyline(painter, [(5.2, 9.6), (17.4, 9.6)])
        _polyline(painter, [(14.0, 6.0), (17.8, 9.6), (14.0, 13.2)])
        _polyline(painter, [(18.8, 14.4), (6.6, 14.4)])
        _polyline(painter, [(10.0, 10.8), (6.2, 14.4), (10.0, 18.0)])
    elif k == "info":
        painter.drawEllipse(QPointF(12.0, 12.0), 8.6, 8.6)
        painter.drawLine(QPointF(12.0, 11.0), QPointF(12.0, 16.4))
        _fill(painter, color)
        painter.drawEllipse(QPointF(12.0, 7.9), 1.0, 1.0)
    else:
        painter.drawEllipse(QPointF(12.0, 12.0), 7.0, 7.0)
    painter.restore()


def pixmap(kind: str, color: str | QColor, size: int = 20, dpr: float = 2.0) -> QPixmap:
    c = QColor(color) if not isinstance(color, QColor) else QColor(color)
    px = QPixmap(int(size * dpr), int(size * dpr))
    px.fill(Qt.transparent)
    px.setDevicePixelRatio(dpr)
    p = QPainter(px)
    draw_icon(p, kind, c, size)
    p.end()
    return px


def icon(kind: str, color: str | QColor, size: int = 20) -> QIcon:
    ic = QIcon()
    ic.addPixmap(pixmap(kind, color, size))
    return ic
