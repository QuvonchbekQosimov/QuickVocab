"""Lazy-loaded 1-Step HiDPI multi-monitor Snip & Translate overlay."""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QBuffer, QIODevice, QPoint, QRect, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import QWidget

from app.theme import ACCENT

MIN_SNIP_SIZE = 8


def map_logical_rect_to_physical(
    selection: QRect,
    virtual_origin: QPoint,
    device_pixel_ratio: float = 1.0,
) -> QRect:
    """Convert a logical selection rect (possibly negative multi-monitor coords)
    into physical pixel coordinates relative to a stitched virtual-desktop image.
    """
    norm = selection.normalized()
    dpr = max(1.0, float(device_pixel_ratio))
    x = int(round((norm.x() - virtual_origin.x()) * dpr))
    y = int(round((norm.y() - virtual_origin.y()) * dpr))
    w = max(1, int(round(norm.width() * dpr)))
    h = max(1, int(round(norm.height() * dpr)))
    return QRect(x, y, w, h)


class SnipOverlay(QWidget):
    """Full virtual-desktop overlay capturing clean screenshot BEFORE showing tint."""

    regionCaptured = pyqtSignal(bytes)
    cancelled = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)

        self._desktop_pixmap: Optional[QPixmap] = None
        self._virtual_rect = QRect()
        self._dpr = 1.0
        self._origin: Optional[QPoint] = None
        self._current: Optional[QPoint] = None

    def start(self) -> None:
        """Capture clean desktop across all monitors BEFORE showing overlay."""
        screens = QGuiApplication.screens()
        if not screens:
            self.cancelled.emit()
            return

        virtual = QRect()
        max_dpr = 1.0
        for scr in screens:
            virtual = virtual.united(scr.geometry())
            max_dpr = max(max_dpr, float(scr.devicePixelRatio()))

        self._virtual_rect = virtual
        self._dpr = max_dpr

        # Stitch clean screenshots from all monitors at physical resolution
        canvas = QPixmap(
            max(1, int(round(virtual.width() * max_dpr))),
            max(1, int(round(virtual.height() * max_dpr))),
        )
        canvas.setDevicePixelRatio(max_dpr)
        canvas.fill(QColor(0, 0, 0))

        painter = QPainter(canvas)
        for scr in screens:
            grab = scr.grabWindow(0)
            geo = scr.geometry()
            painter.drawPixmap(geo.x() - virtual.x(), geo.y() - virtual.y(), grab)
        painter.end()

        self._desktop_pixmap = canvas
        self._origin = None
        self._current = None

        self.setGeometry(virtual)
        self.show()
        self.raise_()
        self.activateWindow()

    def _selection_rect(self) -> QRect:
        if self._origin is None or self._current is None:
            return QRect()
        return QRect(self._origin, self._current).normalized()

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        if self._desktop_pixmap is None:
            return
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._desktop_pixmap)

        # Dark translucent veil
        veil = QColor(10, 10, 14, 125)
        sel = self._selection_rect()
        if sel.isNull() or sel.width() < 2 or sel.height() < 2:
            painter.fillRect(self.rect(), veil)
            painter.end()
            return

        # Fill outside selection so inside stays crystal clear
        top_r = QRect(0, 0, self.width(), sel.top())
        bot_r = QRect(0, sel.bottom() + 1, self.width(), self.height() - sel.bottom() - 1)
        left_r = QRect(0, sel.top(), sel.left(), sel.height())
        right_r = QRect(sel.right() + 1, sel.top(), self.width() - sel.right() - 1, sel.height())
        for r in (top_r, bot_r, left_r, right_r):
            if r.width() > 0 and r.height() > 0:
                painter.fillRect(r, veil)

        # Crisp #3B82F6 selection border
        pen = QPen(QColor(ACCENT), 2)
        painter.setPen(pen)
        painter.drawRect(sel)

        # Live W x H pixel badge
        pw = int(round(sel.width() * self._dpr))
        ph = int(round(sel.height() * self._dpr))
        badge_text = f"{pw} × {ph}"
        font = QFont("Segoe UI Variable", 10, QFont.Weight.DemiBold)
        painter.setFont(font)
        fm = painter.fontMetrics()
        bw = fm.horizontalAdvance(badge_text) + 14
        bh = fm.height() + 8
        bx = max(4, min(sel.left(), self.width() - bw - 4))
        by = sel.top() - bh - 6 if sel.top() > bh + 10 else sel.bottom() + 6
        badge_rect = QRectF(bx, by, bw, bh)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(22, 22, 26, 225))
        painter.drawRoundedRect(badge_rect, 6, 6)
        painter.setPen(QColor("#F4F4F5"))
        painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_text)
        painter.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.RightButton:
            self._cancel()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            self._origin = pos
            self._current = pos
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if self._origin is not None:
            self._current = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if event.button() != Qt.MouseButton.LeftButton or self._origin is None:
            return
        self._current = event.position().toPoint()
        sel = self._selection_rect()
        self.hide()

        if sel.width() < MIN_SNIP_SIZE or sel.height() < MIN_SNIP_SIZE:
            self._desktop_pixmap = None
            self.cancelled.emit()
            return

        if self._desktop_pixmap is None:
            self.cancelled.emit()
            return

        # Crop exact physical region from the clean pre-captured screenshot
        global_sel = QRect(
            sel.x() + self._virtual_rect.x(),
            sel.y() + self._virtual_rect.y(),
            sel.width(),
            sel.height(),
        )
        phys = map_logical_rect_to_physical(
            global_sel, self._virtual_rect.topLeft(), self._dpr
        )
        img = self._desktop_pixmap.toImage()
        clamped = phys.intersected(img.rect())
        cropped = img.copy(clamped)
        self._desktop_pixmap = None

        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        cropped.save(buf, "PNG")
        png_bytes = bytes(buf.data())
        buf.close()

        self.regionCaptured.emit(png_bytes)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Escape:
            self._cancel()
            return
        super().keyPressEvent(event)

    def _cancel(self) -> None:
        self._desktop_pixmap = None
        self._origin = None
        self._current = None
        self.hide()
        self.cancelled.emit()
