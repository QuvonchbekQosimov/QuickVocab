"""Single reused Fluent PopupWindow with SVG icons, Skeleton shimmer, DWM & dual theme."""

from __future__ import annotations

import math
import time
from typing import Optional

from PyQt6.QtCore import (
    QEasingCurve,
    QEvent,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QRect,
    QSize,
    Qt,
    QTimer,
    pyqtProperty,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QColor,
    QCursor,
    QGuiApplication,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
)
from PyQt6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
    QWidgetItem,
)

from app.dictionary import DictionaryResult
from app.icons import render_svg_icon, render_svg_pixmap
from app.theme import DARK_PALETTE, ThemePalette, build_popup_qss
from app.translator import TranslationResult, escape_html, format_direction_badge
from app.win_effects import apply_popup_effects

SHADOW_MARGIN = 14
POPUP_MIN_WIDTH = 320
POPUP_MAX_WIDTH = 420
POPUP_MAX_HEIGHT = 420
CURSOR_OFFSET = 14


def clamp_popup_position(
    cursor_pos: QPoint,
    popup_size: QSize,
    avail_rect: QRect,
    offset: int = CURSOR_OFFSET,
    pad: int = 8,
) -> QPoint:
    """Place popup offset below-right of cursor, clamped strictly inside avail_rect."""
    x = cursor_pos.x() + offset
    y = cursor_pos.y() + offset

    if x + popup_size.width() > avail_rect.right() - pad:
        x = cursor_pos.x() - popup_size.width() - offset
    if y + popup_size.height() > avail_rect.bottom() - pad:
        y = cursor_pos.y() - popup_size.height() - offset

    min_x = avail_rect.left() + pad
    max_x = max(min_x, avail_rect.right() - popup_size.width() - pad)
    min_y = avail_rect.top() + pad
    max_y = max(min_y, avail_rect.bottom() - popup_size.height() - pad)

    x = max(min_x, min(x, max_x))
    y = max(min_y, min(y, max_y))
    return QPoint(x, y)


class FlowLayout(QLayout):
    """Compact wrapping layout for alternative meaning chips."""

    def __init__(self, parent: QWidget | None = None, spacing: int = 6) -> None:
        super().__init__(parent)
        self._items: list[QWidgetItem] = []
        self._spacing = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item) -> None:  # type: ignore[override]
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):  # type: ignore[override]
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int):  # type: ignore[override]
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def clear_widgets(self) -> None:
        while self._items:
            item = self._items.pop()
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def expandingDirections(self):  # type: ignore[override]
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        x = rect.x()
        y = rect.y()
        line_height = 0
        sp = self._spacing
        for item in self._items:
            sz = item.sizeHint()
            next_x = x + sz.width() + sp
            if next_x - sp > rect.right() and line_height > 0:
                x = rect.x()
                y += line_height + sp
                next_x = x + sz.width() + sp
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), sz))
            x = next_x
            line_height = max(line_height, sz.height())
        return y + line_height - rect.y()


def _blend_color(base: QColor, hi: QColor, t: float) -> QColor:
    clamped = max(0.0, min(1.0, t))
    return QColor(
        int(round(base.red() + (hi.red() - base.red()) * clamped)),
        int(round(base.green() + (hi.green() - base.green()) * clamped)),
        int(round(base.blue() + (hi.blue() - base.blue()) * clamped)),
    )


class SkeletonLoader(QWidget):
    """Two sleek rounded skeleton bars (78% and 52% width) with smooth pulse animation.

    Animation runs ONLY while loading; strictly stopped on result arrival or hideEvent (0.0% idle CPU).
    """

    def __init__(self, palette: ThemePalette = DARK_PALETTE, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._phase = 0.0
        self._base_color = QColor(palette.shimmer_base)
        self._hi_color = QColor(palette.shimmer_hi)
        self.setFixedHeight(42)

        self._anim = QPropertyAnimation(self, b"phase", self)
        self._anim.setDuration(1100)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setLoopCount(-1)

    @pyqtProperty(float)
    def phase(self) -> float:
        return self._phase

    @phase.setter
    def phase(self, val: float) -> None:
        self._phase = val
        self.update()

    def set_palette(self, palette: ThemePalette) -> None:
        self._base_color = QColor(palette.shimmer_base)
        self._hi_color = QColor(palette.shimmer_hi)
        self.update()

    def is_running(self) -> bool:
        return self._anim.state() == QPropertyAnimation.State.Running

    def start(self) -> None:
        self.show()
        if not self.is_running():
            self._anim.start()

    def stop(self) -> None:
        if self.is_running():
            self._anim.stop()
        self._phase = 0.0
        self.hide()

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        t1 = 0.5 - 0.5 * math.cos(self._phase * 2.0 * math.pi)
        t2 = 0.5 - 0.5 * math.cos(((self._phase + 0.18) % 1.0) * 2.0 * math.pi)

        bar1_w = max(60.0, w * 0.78)
        bar2_w = max(40.0, w * 0.52)

        p1 = QPainterPath()
        p1.addRoundedRect(0.0, 2.0, bar1_w, 15.0, 7.5, 7.5)
        painter.fillPath(p1, _blend_color(self._base_color, self._hi_color, t1))

        p2 = QPainterPath()
        p2.addRoundedRect(0.0, 24.0, bar2_w, 13.0, 6.5, 6.5)
        painter.fillPath(p2, _blend_color(self._base_color, self._hi_color, t2))
        painter.end()


# Keep alias for backwards compatibility
ShimmerBar = SkeletonLoader


class StatusPill(QWidget):
    """Tiny non-intrusive 1.2s status pill near the cursor (theme-aware)."""

    def __init__(
        self,
        palette: ThemePalette = DARK_PALETTE,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._label = QLabel(self)
        layout.addWidget(self._label)
        self.apply_theme(palette)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._label.setStyleSheet(
            f"""
            QLabel {{
                background-color: {palette.pill_bg};
                border: 1px solid {palette.pill_border};
                border-radius: 10px;
                color: {palette.text_primary};
                font-family: "Segoe UI Variable", "Segoe UI", sans-serif;
                font-size: 12px;
                font-weight: 500;
                padding: 7px 14px;
            }}
            """
        )

    def show_message(self, text: str, duration_ms: int = 1200) -> None:
        self._label.setText(text)
        self.adjustSize()
        cursor = QCursor.pos()
        screen = QGuiApplication.screenAt(cursor) or QGuiApplication.primaryScreen()
        if screen is not None:
            pos = clamp_popup_position(cursor, self.size(), screen.availableGeometry(), offset=14)
            self.move(pos)
        self.show()
        self._timer.start(duration_ms)


class PopupWindow(QWidget):
    """Single reused Fluent popup window with monochrome SVG icons & Skeleton loader."""

    retryRequested = pyqtSignal(str)
    copyRequested = pyqtSignal(str)
    saveToggled = pyqtSignal(dict)
    audioRequested = pyqtSignal(str)

    def __init__(
        self,
        palette: ThemePalette = DARK_PALETTE,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self._pinned = False
        self._drag_offset: Optional[QPoint] = None
        self._current_source = ""
        self._current_translation = ""
        self._current_ipa = ""
        self._current_example = ""
        self._current_audio_url = ""
        self._current_direction = "smart_en_uz"
        self._current_resolved_direction = ""
        self._is_saved = False
        self._is_ocr = False
        self._copy_confirmed = False
        self._copy_src_confirmed = False
        self._meta_icon_kind = ""  # "", "ocr", "cache"
        self._shown_at = 0.0

        # Outer layout provides space for soft drop shadow
        outer = QVBoxLayout(self)
        outer.setContentsMargins(SHADOW_MARGIN, SHADOW_MARGIN, SHADOW_MARGIN, SHADOW_MARGIN)

        self._card = QWidget(self)
        self._card.setObjectName("PopupCard")
        self._card.setMinimumWidth(POPUP_MIN_WIDTH)
        self._card.setMaximumWidth(POPUP_MAX_WIDTH)

        self._shadow = QGraphicsDropShadowEffect(self._card)
        self._shadow.setBlurRadius(24)
        self._shadow.setOffset(0, 6)
        self._shadow.setColor(QColor(0, 0, 0, palette.shadow_alpha))
        self._card.setGraphicsEffect(self._shadow)
        outer.addWidget(self._card)

        card_layout = QVBoxLayout(self._card)
        card_layout.setContentsMargins(14, 12, 14, 12)
        card_layout.setSpacing(8)

        # --- Header ---
        self._header = QWidget(self._card)
        self._header.installEventFilter(self)
        header_layout = QHBoxLayout(self._header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(6)

        src_box = QVBoxLayout()
        src_box.setContentsMargins(0, 0, 0, 0)
        src_box.setSpacing(3)

        self._source_label = QLabel("", self._header)
        self._source_label.setObjectName("SourceText")
        self._source_label.setTextFormat(Qt.TextFormat.RichText)
        self._source_label.setWordWrap(True)
        self._source_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        src_box.addWidget(self._source_label)

        self._ipa_label = QLabel("", self._header)
        self._ipa_label.setObjectName("IpaChip")
        self._ipa_label.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self._ipa_label.hide()
        src_box.addWidget(self._ipa_label)

        header_layout.addLayout(src_box, 1)

        self._copy_src_btn = QPushButton("", self._header)
        self._copy_src_btn.setObjectName("IconBtn")
        self._copy_src_btn.setIconSize(QSize(15, 15))
        self._copy_src_btn.setToolTip("Ajratilgan matnni nusxalash")
        self._copy_src_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._copy_src_btn.clicked.connect(self._on_copy_source_clicked)
        self._copy_src_btn.hide()
        header_layout.addWidget(self._copy_src_btn, 0, Qt.AlignmentFlag.AlignTop)

        self._audio_btn = QPushButton("", self._header)
        self._audio_btn.setObjectName("IconBtn")
        self._audio_btn.setIconSize(QSize(16, 16))
        self._audio_btn.setToolTip("Talaffuzni tinglash")
        self._audio_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._audio_btn.clicked.connect(self._on_audio_clicked)
        self._audio_btn.hide()
        header_layout.addWidget(self._audio_btn, 0, Qt.AlignmentFlag.AlignTop)

        self._pin_btn = QPushButton("", self._header)
        self._pin_btn.setObjectName("IconBtn")
        self._pin_btn.setIconSize(QSize(15, 15))
        self._pin_btn.setCheckable(True)
        self._pin_btn.setToolTip("Oynani mahkamlash (Pin)")
        self._pin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pin_btn.toggled.connect(self._on_pin_toggled)
        header_layout.addWidget(self._pin_btn, 0, Qt.AlignmentFlag.AlignTop)

        self._close_btn = QPushButton("", self._header)
        self._close_btn.setObjectName("IconBtn")
        self._close_btn.setIconSize(QSize(15, 15))
        self._close_btn.setToolTip("Yopish (Esc)")
        self._close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close_btn.clicked.connect(self.hide)
        header_layout.addWidget(self._close_btn, 0, Qt.AlignmentFlag.AlignTop)

        card_layout.addWidget(self._header)

        # --- Divider ---
        divider = QFrame(self._card)
        divider.setObjectName("Divider")
        divider.setFrameShape(QFrame.Shape.HLine)
        card_layout.addWidget(divider)

        # --- Scrollable Body ---
        self._scroll = QScrollArea(self._card)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)

        self._body = QWidget()
        self._body.setStyleSheet("background: transparent;")
        self._body_layout = QVBoxLayout(self._body)
        self._body_layout.setContentsMargins(0, 2, 2, 2)
        self._body_layout.setSpacing(8)

        self._skeleton = SkeletonLoader(palette, self._body)
        self._body_layout.addWidget(self._skeleton)

        self._translation_label = QLabel("", self._body)
        self._translation_label.setObjectName("TranslationText")
        self._translation_label.setTextFormat(Qt.TextFormat.RichText)
        self._translation_label.setWordWrap(True)
        self._translation_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._body_layout.addWidget(self._translation_label)

        self._translit_label = QLabel("", self._body)
        self._translit_label.setObjectName("TranslitText")
        self._translit_label.setTextFormat(Qt.TextFormat.RichText)
        self._translit_label.setWordWrap(True)
        self._translit_label.hide()
        self._body_layout.addWidget(self._translit_label)

        self._notice_label = QLabel("", self._body)
        self._notice_label.setObjectName("NoticeText")
        self._notice_label.setWordWrap(True)
        self._notice_label.hide()
        self._body_layout.addWidget(self._notice_label)

        self._error_label = QLabel("", self._body)
        self._error_label.setObjectName("ErrorText")
        self._error_label.setWordWrap(True)
        self._error_label.hide()
        self._body_layout.addWidget(self._error_label)

        self._retry_btn = QPushButton("Qayta urinish", self._body)
        self._retry_btn.setObjectName("PrimaryBtn")
        self._retry_btn.setIconSize(QSize(14, 14))
        self._retry_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._retry_btn.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self._retry_btn.clicked.connect(lambda: self.retryRequested.emit(self._current_source))
        self._retry_btn.hide()
        self._body_layout.addWidget(self._retry_btn)

        # Alternative meaning chips container
        self._alts_widget = QWidget(self._body)
        self._alts_layout = FlowLayout(self._alts_widget, spacing=6)
        self._alts_widget.hide()
        self._body_layout.addWidget(self._alts_widget)

        # Example sentence
        self._example_label = QLabel("", self._body)
        self._example_label.setObjectName("ExampleText")
        self._example_label.setTextFormat(Qt.TextFormat.RichText)
        self._example_label.setWordWrap(True)
        self._example_label.hide()
        self._body_layout.addWidget(self._example_label)

        self._body_layout.addStretch(1)
        self._scroll.setWidget(self._body)
        card_layout.addWidget(self._scroll)

        # --- Footer ---
        self._footer = QHBoxLayout()
        self._footer.setContentsMargins(0, 2, 0, 0)
        self._footer.setSpacing(6)

        self._copy_btn = QPushButton("Nusxalash", self._card)
        self._copy_btn.setObjectName("FooterBtn")
        self._copy_btn.setIconSize(QSize(14, 14))
        self._copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._copy_btn.clicked.connect(self._on_copy_clicked)
        self._footer.addWidget(self._copy_btn)

        self._save_btn = QPushButton("Saqlash", self._card)
        self._save_btn.setObjectName("FooterBtn")
        self._save_btn.setIconSize(QSize(14, 14))
        self._save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._save_btn.clicked.connect(self._on_save_clicked)
        self._footer.addWidget(self._save_btn)

        self._footer.addStretch(1)

        self._dir_badge = QLabel("", self._card)
        self._dir_badge.setObjectName("IpaChip")
        self._dir_badge.hide()
        self._footer.addWidget(self._dir_badge)

        self._meta_icon = QLabel(self._card)
        self._meta_icon.setFixedSize(13, 13)
        self._meta_icon.hide()
        self._footer.addWidget(self._meta_icon)

        self._meta_label = QLabel("", self._card)
        self._meta_label.setObjectName("MetaBadge")
        self._footer.addWidget(self._meta_label)

        card_layout.addLayout(self._footer)

        # Timers & animations (reusable, stopped on hide -> 0.0% idle CPU)
        self._copy_reset_timer = QTimer(self)
        self._copy_reset_timer.setSingleShot(True)
        self._copy_reset_timer.timeout.connect(self._reset_copy_label)

        self._copy_src_reset_timer = QTimer(self)
        self._copy_src_reset_timer.setSingleShot(True)
        self._copy_src_reset_timer.timeout.connect(self._reset_copy_src_icon)

        self._anim_group = QParallelAnimationGroup(self)
        self._opacity_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._opacity_anim.setDuration(120)
        self._opacity_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._pos_anim = QPropertyAnimation(self, b"pos", self)
        self._pos_anim.setDuration(120)
        self._pos_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim_group.addAnimation(self._opacity_anim)
        self._anim_group.addAnimation(self._pos_anim)

        self.apply_theme(palette)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.setStyleSheet(build_popup_qss(palette))
        self._shadow.setColor(QColor(0, 0, 0, palette.shadow_alpha))
        self._skeleton.set_palette(palette)
        self._refresh_icons()
        if self.isVisible():
            apply_popup_effects(self, is_dark=palette.is_dark)

    def _refresh_icons(self) -> None:
        p = self._palette
        self._audio_btn.setIcon(render_svg_icon("volume", p.text_secondary, 16, active_color=p.accent))
        self._close_btn.setIcon(render_svg_icon("close", p.text_secondary, 15, active_color=p.text_primary))
        self._retry_btn.setIcon(render_svg_icon("refresh", "#FFFFFF", 14))
        self._refresh_pin_icon()
        self._refresh_copy_src_icon()
        self._refresh_copy_btn_icon()
        self._refresh_save_visual()
        self._refresh_meta_icon()

    def _refresh_pin_icon(self) -> None:
        p = self._palette
        if self._pinned:
            self._pin_btn.setIcon(render_svg_icon("pin_filled", p.accent, 15, fill=p.accent))
        else:
            self._pin_btn.setIcon(render_svg_icon("pin", p.text_secondary, 15, active_color=p.accent))

    def _refresh_copy_src_icon(self) -> None:
        p = self._palette
        if self._copy_src_confirmed:
            self._copy_src_btn.setIcon(render_svg_icon("check", p.success, 15))
        else:
            self._copy_src_btn.setIcon(render_svg_icon("copy", p.text_secondary, 15, active_color=p.text_primary))

    def _refresh_copy_btn_icon(self) -> None:
        p = self._palette
        if self._copy_confirmed:
            self._copy_btn.setIcon(render_svg_icon("check", p.success, 14))
        else:
            self._copy_btn.setIcon(render_svg_icon("copy", p.text_secondary, 14, active_color=p.text_primary))

    def _refresh_save_visual(self) -> None:
        p = self._palette
        if self._is_saved:
            self._save_btn.setText("Saqlangan")
            self._save_btn.setObjectName("SavedBtn")
            self._save_btn.setIcon(render_svg_icon("star_filled", p.success, 14, fill=p.success))
        else:
            self._save_btn.setText("Saqlash")
            self._save_btn.setObjectName("FooterBtn")
            self._save_btn.setIcon(render_svg_icon("star", p.text_secondary, 14, active_color=p.accent))
        self._save_btn.style().unpolish(self._save_btn)
        self._save_btn.style().polish(self._save_btn)

    def _refresh_meta_icon(self) -> None:
        p = self._palette
        if self._meta_icon_kind == "ocr":
            self._meta_icon.setPixmap(render_svg_pixmap("camera", p.text_muted, 13))
            self._meta_icon.show()
        elif self._meta_icon_kind == "cache":
            self._meta_icon.setPixmap(render_svg_pixmap("zap", p.accent, 13))
            self._meta_icon.show()
        else:
            self._meta_icon.hide()

    def is_shimmer_running(self) -> bool:
        return self._skeleton.is_running()

    def show_ocr_loading(self) -> None:
        """Show popup immediately with skeleton loader while WinRT OCR runs."""
        self._current_source = ""
        self._current_translation = ""
        self._current_ipa = ""
        self._current_example = ""
        self._current_audio_url = ""
        self._is_saved = False
        self._is_ocr = True

        self._source_label.setText(escape_html("Rasmdan matn o'qilmoqda..."))
        self._ipa_label.hide()
        self._copy_src_btn.hide()
        self._audio_btn.hide()
        self._translation_label.hide()
        self._translit_label.hide()
        self._notice_label.hide()
        self._error_label.hide()
        self._retry_btn.hide()
        self._alts_layout.clear_widgets()
        self._alts_widget.hide()
        self._example_label.hide()
        self._dir_badge.hide()
        self._meta_icon_kind = "ocr"
        self._refresh_meta_icon()
        self._meta_label.setText("OCR")
        self._copy_btn.setEnabled(False)
        self._save_btn.setEnabled(False)
        self._refresh_save_visual()
        self._reset_copy_label()

        self._skeleton.start()
        self._fit_and_position(animate=not self.isVisible())
        self._shown_at = time.monotonic()
        self.show()
        apply_popup_effects(self, is_dark=self._palette.is_dark)
        self.raise_()
        self.activateWindow()

    def show_ocr_error(self, message: str) -> None:
        """Display clean OCR error without triggering a translation retry."""
        self._skeleton.stop()
        self._source_label.setText(escape_html("Skrinshot OCR"))
        self._copy_src_btn.hide()
        self._translation_label.hide()
        self._retry_btn.hide()
        self._error_label.setText(message)
        self._error_label.show()
        self._copy_btn.setEnabled(False)
        self._save_btn.setEnabled(False)
        self._meta_icon_kind = "ocr"
        self._refresh_meta_icon()
        self._meta_label.setText("OCR")
        self._fit_and_position(animate=False)

    def show_loading(self, source_text: str, direction: str, is_ocr: bool = False) -> None:
        """Show popup immediately (<30ms) with smooth skeleton shimmer."""
        self._current_source = source_text
        self._current_translation = ""
        self._current_ipa = ""
        self._current_example = ""
        self._current_audio_url = ""
        self._current_direction = direction
        self._is_saved = False
        self._is_ocr = is_ocr
        self._copy_src_reset_timer.stop()
        self._copy_src_confirmed = False
        self._refresh_copy_src_icon()

        preview = source_text if len(source_text) <= 120 else source_text[:117] + "..."
        self._source_label.setText(escape_html(preview))
        self._ipa_label.hide()
        self._copy_src_btn.setVisible(is_ocr and bool(source_text))
        self._audio_btn.hide()
        self._translation_label.hide()
        self._translit_label.hide()
        self._notice_label.hide()
        self._error_label.hide()
        self._retry_btn.hide()
        self._alts_layout.clear_widgets()
        self._alts_widget.hide()
        self._example_label.hide()
        self._meta_icon_kind = "ocr" if is_ocr else ""
        self._refresh_meta_icon()
        self._meta_label.setText("OCR" if is_ocr else "")
        self._dir_badge.hide()
        self._copy_btn.setEnabled(False)
        self._save_btn.setEnabled(False)
        self._refresh_save_visual()
        self._reset_copy_label()

        self._skeleton.start()
        self._fit_and_position(animate=not self.isVisible())
        self._shown_at = time.monotonic()
        self.show()
        apply_popup_effects(self, is_dark=self._palette.is_dark)
        self.raise_()
        self.activateWindow()

    def apply_translation(self, result: TranslationResult, is_saved: bool = False) -> None:
        self._skeleton.stop()

        if result.error:
            self._error_label.setText(result.error)
            self._error_label.show()
            self._retry_btn.show()
            self._translation_label.hide()
            self._copy_btn.setEnabled(False)
            self._save_btn.setEnabled(False)
            self._meta_icon_kind = ""
            self._refresh_meta_icon()
            self._meta_label.setText("")
            self._fit_and_position(animate=False)
            return

        self._current_source = result.source_text
        self._current_translation = result.translation
        self._current_resolved_direction = result.resolved_direction or self._current_direction
        self._error_label.hide()
        self._retry_btn.hide()

        self._translation_label.setText(escape_html(result.translation))
        self._translation_label.show()

        if result.transliteration:
            self._translit_label.setText(escape_html(result.transliteration))
            self._translit_label.show()
        else:
            self._translit_label.hide()

        if result.truncated:
            self._notice_label.setText("Matn 1500 belgiga qisqartirildi.")
            self._notice_label.show()
        else:
            self._notice_label.hide()

        self._alts_layout.clear_widgets()
        if result.alternatives:
            for alt in result.alternatives[:8]:
                chip = QLabel(escape_html(alt), self._alts_widget)
                chip.setObjectName("AltChip")
                chip.setTextFormat(Qt.TextFormat.RichText)
                self._alts_layout.addWidget(chip)
            self._alts_widget.show()
        else:
            self._alts_widget.hide()

        dir_text = format_direction_badge(result.resolved_direction, result.detected_lang)
        self._dir_badge.setText(dir_text)
        self._dir_badge.show()

        if result.from_cache:
            self._meta_icon_kind = "ocr" if self._is_ocr else "cache"
            badge = "OCR · Kesh" if self._is_ocr else "Kesh"
        else:
            self._meta_icon_kind = "ocr" if self._is_ocr else ""
            provider = result.provider or "Google"
            badge = f"OCR · {provider}" if self._is_ocr else provider
        self._refresh_meta_icon()
        self._meta_label.setText(badge)

        self._copy_btn.setEnabled(True)
        self._save_btn.setEnabled(True)
        self._is_saved = is_saved
        self._refresh_save_visual()

        self._fit_and_position(animate=False)

    def apply_dictionary(self, result: DictionaryResult, audio_available: bool = True) -> None:
        if result.ipa:
            self._current_ipa = result.ipa
            label_text = result.ipa
            if result.part_of_speech:
                label_text = f"{result.ipa}  ·  {result.part_of_speech}"
            self._ipa_label.setText(label_text)
            self._ipa_label.show()

        if result.audio_url and audio_available:
            self._current_audio_url = result.audio_url
            self._audio_btn.setEnabled(True)
            self._audio_btn.show()
        elif result.audio_url and not audio_available:
            self._current_audio_url = ""
            self._audio_btn.setEnabled(False)
            self._audio_btn.show()

        if result.example:
            self._current_example = result.example
            self._example_label.setText(f'“{escape_html(result.example)}”')
            self._example_label.show()

        self._fit_and_position(animate=False)

    def set_saved_state(self, is_saved: bool) -> None:
        self._is_saved = is_saved
        self._refresh_save_visual()

    def _fit_and_position(self, animate: bool) -> None:
        self._body.adjustSize()
        self._card.adjustSize()
        hint_h = self._body_layout.sizeHint().height() + 12
        max_body_h = POPUP_MAX_HEIGHT - 120
        self._scroll.setFixedHeight(max(48, min(hint_h, max_body_h)))
        self._card.adjustSize()
        self.adjustSize()

        w = max(POPUP_MIN_WIDTH + SHADOW_MARGIN * 2, min(self.width(), POPUP_MAX_WIDTH + SHADOW_MARGIN * 2))
        h = min(self.height(), POPUP_MAX_HEIGHT + SHADOW_MARGIN * 2)
        self.resize(w, h)

        if self._pinned and self.isVisible():
            return

        cursor = QCursor.pos()
        screen = QGuiApplication.screenAt(cursor) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        target = clamp_popup_position(cursor, self.size(), screen.availableGeometry(), offset=CURSOR_OFFSET)

        if animate:
            self._anim_group.stop()
            self.setWindowOpacity(0.0)
            start_pos = QPoint(target.x(), target.y() + 6)
            self.move(start_pos)
            self._opacity_anim.setStartValue(0.0)
            self._opacity_anim.setEndValue(1.0)
            self._pos_anim.setStartValue(start_pos)
            self._pos_anim.setEndValue(target)
            self._anim_group.start()
        else:
            self.move(target)

    def _on_copy_source_clicked(self) -> None:
        if not self._current_source:
            return
        self.copyRequested.emit(self._current_source)
        self._copy_src_confirmed = True
        self._refresh_copy_src_icon()
        self._copy_src_reset_timer.start(1200)

    def _reset_copy_src_icon(self) -> None:
        self._copy_src_confirmed = False
        self._refresh_copy_src_icon()

    def _on_copy_clicked(self) -> None:
        if not self._current_translation:
            return
        self.copyRequested.emit(self._current_translation)
        self._copy_confirmed = True
        self._copy_btn.setText("Nusxalandi")
        self._refresh_copy_btn_icon()
        self._copy_reset_timer.start(1500)

    def _reset_copy_label(self) -> None:
        self._copy_confirmed = False
        self._copy_btn.setText("Nusxalash")
        self._refresh_copy_btn_icon()

    def _on_save_clicked(self) -> None:
        if not self._current_translation:
            return
        self.saveToggled.emit({
            "source_text": self._current_source,
            "translation": self._current_translation,
            "ipa": self._current_ipa,
            "example": self._current_example,
            "direction": self._current_resolved_direction or self._current_direction,
            "resolved_direction": self._current_resolved_direction,
            "currently_saved": self._is_saved,
        })

    def _on_audio_clicked(self) -> None:
        if self._current_audio_url:
            self.audioRequested.emit(self._current_audio_url)

    def _on_pin_toggled(self, checked: bool) -> None:
        self._pinned = checked
        self._refresh_pin_icon()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            return
        super().keyPressEvent(event)

    def changeEvent(self, event: QEvent) -> None:  # type: ignore[override]
        if event.type() == QEvent.Type.ActivationChange:
            # Anti-self-dismiss guard: ignore spurious deactivate within 180ms of show()
            if (time.monotonic() - self._shown_at) < 0.180:
                super().changeEvent(event)
                return
            if not self.isActiveWindow() and not self._pinned and self.isVisible():
                self.hide()
        super().changeEvent(event)

    def hideEvent(self, event) -> None:  # type: ignore[override]
        self._skeleton.stop()
        self._anim_group.stop()
        self._copy_reset_timer.stop()
        self._copy_src_reset_timer.stop()
        super().hideEvent(event)

    def eventFilter(self, obj, event) -> bool:  # type: ignore[override]
        if obj is self._header and self._pinned:
            if event.type() == QEvent.Type.MouseButtonPress:
                me: QMouseEvent = event
                if me.button() == Qt.MouseButton.LeftButton:
                    self._drag_offset = me.globalPosition().toPoint() - self.frameGeometry().topLeft()
                    return True
            elif event.type() == QEvent.Type.MouseMove and self._drag_offset is not None:
                me = event
                self.move(me.globalPosition().toPoint() - self._drag_offset)
                return True
            elif event.type() == QEvent.Type.MouseButtonRelease:
                self._drag_offset = None
                return True
        return super().eventFilter(obj, event)
