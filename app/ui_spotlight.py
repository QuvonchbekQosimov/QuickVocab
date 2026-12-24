"""Lazy-loaded Spotlight Quick-Translate Bar with SVG icons & 20-item history navigation."""

from __future__ import annotations

from typing import List

from PyQt6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QCursor, QGuiApplication, QKeyEvent
from PyQt6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.icons import render_svg_icon, render_svg_pixmap
from app.theme import DARK_PALETTE, ThemePalette, build_spotlight_qss
from app.translator import TranslationResult, escape_html, format_direction_badge
from app.win_effects import apply_popup_effects, force_foreground_window

SPOTLIGHT_WIDTH = 480
SHADOW_MARGIN = 14
DEBOUNCE_MS = 400


class SpotlightBar(QWidget):
    """Sleek frameless 480px quick-translate bar with Up/Down history recall."""

    translateRequested = pyqtSignal(str)
    copyRequested = pyqtSignal(str)
    saveToggled = pyqtSignal(dict)
    savedStateCheckRequested = pyqtSignal(str)  # emits normalized source check hint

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

        self._current_source = ""
        self._current_translation = ""
        self._current_resolved_dir = ""
        self._is_saved = False
        self._copy_confirmed = False
        self._history: List[TranslationResult] = []
        self._history_idx: int = -1
        self._suppress_debounce = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(SHADOW_MARGIN, SHADOW_MARGIN, SHADOW_MARGIN, SHADOW_MARGIN)

        self._card = QWidget(self)
        self._card.setObjectName("SpotCard")
        self._card.setFixedWidth(SPOTLIGHT_WIDTH)

        self._shadow = QGraphicsDropShadowEffect(self._card)
        self._shadow.setBlurRadius(28)
        self._shadow.setOffset(0, 8)
        self._shadow.setColor(QColor(0, 0, 0, palette.shadow_alpha))
        self._card.setGraphicsEffect(self._shadow)
        outer.addWidget(self._card)

        lay = QVBoxLayout(self._card)
        lay.setContentsMargins(16, 10, 16, 12)
        lay.setSpacing(8)

        input_row = QHBoxLayout()
        input_row.setSpacing(8)
        self._search_icon = QLabel(self._card)
        self._search_icon.setFixedSize(18, 18)
        input_row.addWidget(self._search_icon)

        self._input = QLineEdit(self._card)
        self._input.setObjectName("SpotInput")
        self._input.setPlaceholderText("So'z yoki gap kiriting (EN ↔ UZ) · ↑ tarix")
        self._input.textChanged.connect(self._on_text_changed)
        self._input.returnPressed.connect(self._trigger_now)
        self._input.installEventFilter(self)
        input_row.addWidget(self._input, 1)

        self._close_btn = QPushButton("", self._card)
        self._close_btn.setFixedSize(26, 26)
        self._close_btn.setIconSize(QSize(15, 15))
        self._close_btn.setFlat(True)
        self._close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close_btn.setToolTip("Yopish (Esc)")
        self._close_btn.clicked.connect(self.hide)
        input_row.addWidget(self._close_btn)

        lay.addLayout(input_row)

        # Expandable result panel
        self._result_panel = QWidget(self._card)
        self._result_panel.hide()
        r_lay = QVBoxLayout(self._result_panel)
        r_lay.setContentsMargins(0, 0, 0, 0)
        r_lay.setSpacing(8)

        div = QFrame(self._result_panel)
        div.setObjectName("SpotDivider")
        div.setFrameShape(QFrame.Shape.HLine)
        r_lay.addWidget(div)

        self._result_label = QLabel("", self._result_panel)
        self._result_label.setObjectName("SpotResult")
        self._result_label.setTextFormat(Qt.TextFormat.RichText)
        self._result_label.setWordWrap(True)
        r_lay.addWidget(self._result_label)

        footer = QHBoxLayout()
        footer.setSpacing(6)
        self._copy_btn = QPushButton("Nusxalash", self._result_panel)
        self._copy_btn.setObjectName("SpotBtn")
        self._copy_btn.setIconSize(QSize(14, 14))
        self._copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._copy_btn.clicked.connect(self._on_copy)
        footer.addWidget(self._copy_btn)

        self._save_btn = QPushButton("Saqlash", self._result_panel)
        self._save_btn.setObjectName("SpotBtn")
        self._save_btn.setIconSize(QSize(14, 14))
        self._save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._save_btn.clicked.connect(self._on_save)
        footer.addWidget(self._save_btn)

        footer.addStretch(1)

        self._history_icon = QLabel(self._result_panel)
        self._history_icon.setFixedSize(13, 13)
        self._history_icon.hide()
        footer.addWidget(self._history_icon)

        self._history_label = QLabel("", self._result_panel)
        self._history_label.setObjectName("SpotMeta")
        self._history_label.hide()
        footer.addWidget(self._history_label)

        self._dir_badge = QLabel("", self._result_panel)
        self._dir_badge.setObjectName("SpotBadge")
        footer.addWidget(self._dir_badge)

        r_lay.addLayout(footer)
        lay.addWidget(self._result_panel)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(DEBOUNCE_MS)
        self._debounce.timeout.connect(self._trigger_now)

        self._copy_timer = QTimer(self)
        self._copy_timer.setSingleShot(True)
        self._copy_timer.timeout.connect(self._reset_copy_btn)

        self.apply_theme(palette)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._card.setStyleSheet(build_spotlight_qss(palette))
        self._shadow.setColor(QColor(0, 0, 0, palette.shadow_alpha))
        self._search_icon.setPixmap(render_svg_pixmap("search", palette.text_muted, 17))
        self._history_icon.setPixmap(render_svg_pixmap("history", palette.text_muted, 13))
        self._close_btn.setIcon(render_svg_icon("close", palette.text_muted, 15, active_color=palette.text_primary))
        self._close_btn.setStyleSheet(
            f"QPushButton {{ border: none; border-radius: 6px; background: transparent; }}"
            f"QPushButton:hover {{ background: {palette.bg_hover}; }}"
        )
        self._refresh_copy_btn()
        self.set_saved_state(self._is_saved)
        if self.isVisible():
            apply_popup_effects(self, is_dark=palette.is_dark)

    def _refresh_copy_btn(self) -> None:
        p = self._palette
        if self._copy_confirmed:
            self._copy_btn.setText("Nusxalandi")
            self._copy_btn.setIcon(render_svg_icon("check", p.success, 14))
        else:
            self._copy_btn.setText("Nusxalash")
            self._copy_btn.setIcon(render_svg_icon("copy", p.text_secondary, 14, active_color=p.text_primary))

    def set_history(self, items: List[TranslationResult]) -> None:
        """Set recent completed translations list (newest at index 0)."""
        self._history = list(items)
        self._history_idx = -1

    def open_bar(self) -> None:
        self._suppress_debounce = True
        self._input.clear()
        self._suppress_debounce = False
        self._history_idx = -1
        self._history_icon.hide()
        self._history_label.hide()
        self._result_panel.hide()
        self._current_source = ""
        self._current_translation = ""
        self._is_saved = False
        self._copy_confirmed = False
        self._refresh_copy_btn()
        self.adjustSize()

        cursor = QCursor.pos()
        screen = QGuiApplication.screenAt(cursor) or QGuiApplication.primaryScreen()
        if screen is not None:
            avail: QRect = screen.availableGeometry()
            x = avail.left() + (avail.width() - self.width()) // 2
            y = avail.top() + max(40, int(avail.height() * 0.22))
            self.move(QPoint(x, y))

        self.show()
        apply_popup_effects(self, is_dark=self._palette.is_dark)
        force_foreground_window(self)
        self.raise_()
        self.activateWindow()
        self._input.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    def navigate_history(self, step: int) -> bool:
        """Cycle through recent history. step=+1 (Up) goes older, step=-1 (Down) goes newer."""
        if not self._history:
            return False
        new_idx = self._history_idx + step
        if new_idx < 0:
            self._history_idx = -1
            self._suppress_debounce = True
            self._input.clear()
            self._suppress_debounce = False
            self._history_icon.hide()
            self._history_label.hide()
            self._result_panel.hide()
            self._current_source = ""
            self._current_translation = ""
            self.adjustSize()
            return True

        new_idx = min(new_idx, len(self._history) - 1)
        self._history_idx = new_idx
        item = self._history[new_idx]

        self._debounce.stop()
        self._suppress_debounce = True
        self._input.setText(item.source_text)
        self._suppress_debounce = False

        self.apply_translation(item, is_saved=False, from_history=True)
        self.savedStateCheckRequested.emit(item.source_text)
        return True

    def apply_translation(
        self,
        result: TranslationResult,
        is_saved: bool = False,
        from_history: bool = False,
    ) -> None:
        if result.error:
            self._result_label.setText(escape_html(result.error))
            self._dir_badge.setText("")
            self._history_icon.hide()
            self._history_label.hide()
            self._copy_btn.setEnabled(False)
            self._save_btn.setEnabled(False)
        else:
            self._current_source = result.source_text
            self._current_translation = result.translation
            self._current_resolved_dir = result.resolved_direction
            self._result_label.setText(escape_html(result.translation))
            self._dir_badge.setText(
                format_direction_badge(result.resolved_direction, result.detected_lang)
            )
            if from_history and self._history_idx >= 0:
                self._history_label.setText(f"Tarix {self._history_idx + 1}/{len(self._history)}")
                self._history_icon.show()
                self._history_label.show()
            else:
                self._history_icon.hide()
                self._history_label.hide()
            self._copy_btn.setEnabled(True)
            self._save_btn.setEnabled(True)
            self.set_saved_state(is_saved)

        self._result_panel.show()
        self.adjustSize()

    def set_saved_state(self, saved: bool) -> None:
        self._is_saved = saved
        p = self._palette
        if saved:
            self._save_btn.setText("Saqlangan")
            self._save_btn.setObjectName("SpotSaved")
            self._save_btn.setIcon(render_svg_icon("star_filled", p.success, 14, fill=p.success))
        else:
            self._save_btn.setText("Saqlash")
            self._save_btn.setObjectName("SpotBtn")
            self._save_btn.setIcon(render_svg_icon("star", p.text_secondary, 14, active_color=p.accent))
        self._save_btn.style().unpolish(self._save_btn)
        self._save_btn.style().polish(self._save_btn)

    def _on_text_changed(self, text: str) -> None:
        if self._suppress_debounce:
            return
        self._history_idx = -1
        self._history_icon.hide()
        self._history_label.hide()
        if not text.strip():
            self._debounce.stop()
            self._result_panel.hide()
            self.adjustSize()
            return
        self._debounce.start(DEBOUNCE_MS)

    def _trigger_now(self) -> None:
        self._debounce.stop()
        text = self._input.text().strip()
        if text:
            self.translateRequested.emit(text)

    def _on_copy(self) -> None:
        if not self._current_translation:
            return
        self.copyRequested.emit(self._current_translation)
        self._copy_confirmed = True
        self._refresh_copy_btn()
        self._copy_timer.start(1400)

    def _reset_copy_btn(self) -> None:
        self._copy_confirmed = False
        self._refresh_copy_btn()

    def _on_save(self) -> None:
        if not self._current_translation:
            return
        self.saveToggled.emit({
            "source_text": self._current_source,
            "translation": self._current_translation,
            "ipa": "",
            "example": "",
            "direction": self._current_resolved_dir or "en_uz",
            "resolved_direction": self._current_resolved_dir or "en_uz",
            "currently_saved": self._is_saved,
        })

    def eventFilter(self, obj, event) -> bool:  # type: ignore[override]
        if obj is self._input and event.type() == QEvent.Type.KeyPress:
            ke: QKeyEvent = event
            if ke.key() == Qt.Key.Key_Up:
                if self.navigate_history(+1):
                    return True
            elif ke.key() == Qt.Key.Key_Down:
                if self.navigate_history(-1):
                    return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            return
        if event.key() == Qt.Key.Key_Up:
            if self.navigate_history(+1):
                return
        if event.key() == Qt.Key.Key_Down:
            if self.navigate_history(-1):
                return
        super().keyPressEvent(event)

    def changeEvent(self, event: QEvent) -> None:  # type: ignore[override]
        if event.type() == QEvent.Type.ActivationChange:
            if not self.isActiveWindow() and self.isVisible():
                self.hide()
        super().changeEvent(event)

    def hideEvent(self, event) -> None:  # type: ignore[override]
        self._debounce.stop()
        self._copy_timer.stop()
        super().hideEvent(event)
