"""Lazy-instantiated Settings window with 4 Hotkey Recorders, Theme switcher, SVG icons & DWM."""

from __future__ import annotations

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.db import CacheDB
from app.icons import render_svg_icon
from app.settings import (
    DIRECTION_LABELS,
    THEME_LABELS,
    VALID_DIRECTIONS,
    VALID_THEMES,
    AppSettings,
    check_hotkey_conflicts,
    normalize_hotkey,
    validate_hotkey,
)
from app.theme import DARK_PALETTE, ThemePalette, build_window_qss, create_app_icon
from app.win_effects import apply_titlebar_theme

_KEY_NAMES = {
    Qt.Key.Key_Space: "Space",
    Qt.Key.Key_Tab: "Tab",
    Qt.Key.Key_Return: "Enter",
    Qt.Key.Key_Enter: "Enter",
    Qt.Key.Key_Escape: "Esc",
    Qt.Key.Key_Up: "Up",
    Qt.Key.Key_Down: "Down",
    Qt.Key.Key_Left: "Left",
    Qt.Key.Key_Right: "Right",
    Qt.Key.Key_Home: "Home",
    Qt.Key.Key_End: "End",
    Qt.Key.Key_PageUp: "PgUp",
    Qt.Key.Key_PageDown: "PgDown",
    Qt.Key.Key_Insert: "Insert",
    Qt.Key.Key_Delete: "Delete",
}


class HotkeyRecorder(QLineEdit):
    """Interactive hotkey recorder widget."""

    hotkeyChanged = pyqtSignal(str)

    def __init__(self, initial: str = "Alt+T", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setReadOnly(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setPlaceholderText("Tugmalar birikmasini bosing...")
        self.setText(initial)
        self.setFixedWidth(160)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # type: ignore[override]
        key = event.key()
        if key in (
            Qt.Key.Key_Control,
            Qt.Key.Key_Alt,
            Qt.Key.Key_Shift,
            Qt.Key.Key_Meta,
            Qt.Key.Key_unknown,
        ):
            return

        mods = event.modifiers()
        parts: list[str] = []
        if mods & Qt.KeyboardModifier.ControlModifier:
            parts.append("Ctrl")
        if mods & Qt.KeyboardModifier.AltModifier:
            parts.append("Alt")
        if mods & Qt.KeyboardModifier.ShiftModifier:
            parts.append("Shift")
        if mods & Qt.KeyboardModifier.MetaModifier:
            parts.append("Win")

        if key in _KEY_NAMES:
            key_name = _KEY_NAMES[key]
        elif Qt.Key.Key_F1 <= key <= Qt.Key.Key_F12:
            key_name = f"F{key - Qt.Key.Key_F1 + 1}"
        elif Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
            key_name = chr(key)
        elif Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
            key_name = chr(key)
        else:
            txt = event.text().strip()
            key_name = txt.upper() if len(txt) == 1 else ""

        if not key_name:
            return
        combo = normalize_hotkey("+".join(parts + [key_name]))
        self.setText(combo)
        self.hotkeyChanged.emit(combo)


class SettingsWindow(QWidget):
    """Fluent settings window with 4 hotkeys, live theme switcher & self-conflict validation."""

    settingsApplied = pyqtSignal(object)  # emits AppSettings
    themePreviewChanged = pyqtSignal(str)  # emits "auto" | "dark" | "light"
    cacheCleared = pyqtSignal()

    def __init__(
        self,
        settings: AppSettings,
        cache_db: CacheDB,
        palette: ThemePalette = DARK_PALETTE,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._cache_db = cache_db
        self._settings = settings.sanitized()
        self._palette = palette

        self.setObjectName("MainWindow")
        self.setWindowTitle("QuickVocab — Sozlamalar")
        self.setWindowIcon(create_app_icon())
        self.setFixedWidth(490)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        title = QLabel("Sozlamalar", self)
        title.setObjectName("PageTitle")
        root.addWidget(title)

        # Hotkeys Card
        hk_card = QFrame(self)
        hk_card.setObjectName("Card")
        hk_lay = QVBoxLayout(hk_card)
        hk_lay.setContentsMargins(14, 12, 14, 12)
        hk_lay.setSpacing(8)

        hk_title = QLabel("Global tezkor tugmalar", hk_card)
        hk_title.setObjectName("SectionTitle")
        hk_lay.addWidget(hk_title)

        self._recorder = self._add_hk_row(hk_lay, "Tarjima (Popup)", self._settings.hotkey)
        self._snip_recorder = self._add_hk_row(hk_lay, "1-qadamli Snip OCR", self._settings.snip_hotkey)
        self._replace_recorder = self._add_hk_row(hk_lay, "Joyida almashtirish", self._settings.replace_hotkey)
        self._spotlight_recorder = self._add_hk_row(hk_lay, "Spotlight paneli", self._settings.spotlight_hotkey)

        self._hotkey_hint = QLabel("", hk_card)
        self._hotkey_hint.setWordWrap(True)
        self._hotkey_hint.setStyleSheet("font-size: 11px;")
        self._hotkey_hint.hide()
        hk_lay.addWidget(self._hotkey_hint)
        root.addWidget(hk_card)

        # Direction & Theme Card
        pref_card = QFrame(self)
        pref_card.setObjectName("Card")
        pref_lay = QVBoxLayout(pref_card)
        pref_lay.setContentsMargins(14, 10, 14, 10)
        pref_lay.setSpacing(8)

        dir_row = QHBoxLayout()
        dir_label = QLabel("Tarjima yo'nalishi", pref_card)
        dir_label.setObjectName("SectionTitle")
        dir_row.addWidget(dir_label)
        dir_row.addStretch(1)
        self._dir_combo = QComboBox(pref_card)
        for key in VALID_DIRECTIONS:
            self._dir_combo.addItem(DIRECTION_LABELS[key], key)
        idx = self._dir_combo.findData(self._settings.direction)
        self._dir_combo.setCurrentIndex(max(0, idx))
        dir_row.addWidget(self._dir_combo)
        pref_lay.addLayout(dir_row)

        theme_row = QHBoxLayout()
        theme_label = QLabel("Mavzu (Theme)", pref_card)
        theme_label.setObjectName("SectionTitle")
        theme_row.addWidget(theme_label)
        theme_row.addStretch(1)
        self._theme_combo = QComboBox(pref_card)
        for key in VALID_THEMES:
            self._theme_combo.addItem(THEME_LABELS[key], key)
        t_idx = self._theme_combo.findData(self._settings.theme)
        self._theme_combo.setCurrentIndex(max(0, t_idx))
        self._theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        theme_row.addWidget(self._theme_combo)
        pref_lay.addLayout(theme_row)
        root.addWidget(pref_card)

        # Toggles Card
        toggles_card = QFrame(self)
        toggles_card.setObjectName("Card")
        t_lay = QVBoxLayout(toggles_card)
        t_lay.setContentsMargins(14, 12, 14, 12)
        t_lay.setSpacing(9)

        self._double_cc_cb = QCheckBox("Ikki marta Ctrl+C bilan tarjima qilish (380ms)", toggles_card)
        self._double_cc_cb.setChecked(self._settings.double_ctrl_c)
        t_lay.addWidget(self._double_cc_cb)

        self._empty_notice_cb = QCheckBox("Matn belgilanmasa xabar ko'rsatish", toggles_card)
        self._empty_notice_cb.setChecked(self._settings.show_empty_notice)
        t_lay.addWidget(self._empty_notice_cb)

        self._autostart_cb = QCheckBox("Windows bilan birga ishga tushirish", toggles_card)
        self._autostart_cb.setChecked(self._settings.start_with_windows)
        t_lay.addWidget(self._autostart_cb)

        self._ocr_cb = QCheckBox("Skrinshotdan OCR tarjima", toggles_card)
        self._ocr_cb.setChecked(self._settings.screenshot_ocr)
        t_lay.addWidget(self._ocr_cb)
        root.addWidget(toggles_card)

        # Cache Card
        cache_card = QFrame(self)
        cache_card.setObjectName("Card")
        c_lay = QHBoxLayout(cache_card)
        c_lay.setContentsMargins(14, 10, 14, 10)
        self._cache_label = QLabel("Kesh: 0 ta yozuv", cache_card)
        self._cache_label.setObjectName("SubText")
        c_lay.addWidget(self._cache_label)
        c_lay.addStretch(1)

        self._clear_cache_btn = QPushButton("Keshni tozalash", cache_card)
        self._clear_cache_btn.setObjectName("SecondaryBtn")
        self._clear_cache_btn.setIconSize(QSize(14, 14))
        self._clear_cache_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._clear_cache_btn.clicked.connect(self._on_clear_cache)
        c_lay.addWidget(self._clear_cache_btn)
        root.addWidget(cache_card)

        # Status & Save
        self._status_label = QLabel("", self)
        self._status_label.setWordWrap(True)
        self._status_label.setStyleSheet("font-size: 12px;")
        self._status_label.hide()
        root.addWidget(self._status_label)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self._save_btn = QPushButton("Saqlash va qo'llash", self)
        self._save_btn.setObjectName("AccentBtn")
        self._save_btn.setIconSize(QSize(14, 14))
        self._save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._save_btn.clicked.connect(self._on_save)
        btn_row.addWidget(self._save_btn)
        root.addLayout(btn_row)

        self.apply_theme(palette)
        self.refresh_cache_count()
        self._validate_all_hints()

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.setStyleSheet(build_window_qss(palette))
        self._clear_cache_btn.setIcon(
            render_svg_icon("trash", palette.text_secondary, 14, active_color=palette.danger)
        )
        self._save_btn.setIcon(render_svg_icon("check", "#FFFFFF", 14))
        self._validate_all_hints()
        if self.isVisible():
            apply_titlebar_theme(self, is_dark=palette.is_dark, border_hex=palette.border)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        apply_titlebar_theme(self, is_dark=self._palette.is_dark, border_hex=self._palette.border)

    def _on_theme_changed(self) -> None:
        mode = str(self._theme_combo.currentData())
        self.themePreviewChanged.emit(mode)

    def _add_hk_row(self, parent_layout: QVBoxLayout, label: str, initial: str) -> HotkeyRecorder:
        row = QHBoxLayout()
        lbl = QLabel(label, self)
        lbl.setObjectName("SubText")
        row.addWidget(lbl)
        row.addStretch(1)
        rec = HotkeyRecorder(initial, self)
        rec.hotkeyChanged.connect(lambda _c: self._validate_all_hints())
        row.addWidget(rec)
        parent_layout.addLayout(row)
        return rec

    def _hotkey_map(self) -> dict[str, str]:
        return {
            "Tarjima": self._recorder.text().strip(),
            "Snip OCR": self._snip_recorder.text().strip(),
            "Almashtirish": self._replace_recorder.text().strip(),
            "Spotlight": self._spotlight_recorder.text().strip(),
        }

    def _validate_all_hints(self) -> tuple[bool, str]:
        p = self._palette
        hk_map = self._hotkey_map()
        warnings: list[str] = []
        for name, combo in hk_map.items():
            valid, _norm, msg = validate_hotkey(combo)
            if not valid:
                self._hotkey_hint.setStyleSheet(f"color: {p.danger}; font-size: 11px;")
                self._hotkey_hint.setText(f"{name}: {msg}")
                self._hotkey_hint.show()
                return False, f"{name}: {msg}"
            if msg:
                warnings.append(f"{name} ({msg})")

        conflicts = check_hotkey_conflicts(hk_map)
        if conflicts:
            a, b, combo = conflicts[0]
            err = f"Ziddiyat: '{a}' va '{b}' bir xil tugmaga ({combo}) biriktirilgan."
            self._hotkey_hint.setStyleSheet(f"color: {p.danger}; font-size: 11px;")
            self._hotkey_hint.setText(err)
            self._hotkey_hint.show()
            return False, err

        if warnings:
            self._hotkey_hint.setStyleSheet(f"color: {p.warning}; font-size: 11px;")
            self._hotkey_hint.setText(warnings[0])
            self._hotkey_hint.show()
        else:
            self._hotkey_hint.hide()
        return True, ""

    def refresh_cache_count(self) -> None:
        self._cache_label.setText(f"Kesh: {self._cache_db.count()} ta yozuv")

    def set_hotkey_feedback(self, ok: bool, message: str) -> None:
        if not message:
            self._status_label.hide()
            return
        color = self._palette.success if ok else self._palette.danger
        self._status_label.setStyleSheet(f"color: {color}; font-size: 12px;")
        self._status_label.setText(message)
        self._status_label.show()

    def _on_clear_cache(self) -> None:
        self._cache_db.clear()
        self.refresh_cache_count()
        self.cacheCleared.emit()
        self.set_hotkey_feedback(True, "Kesh tozalandi.")

    def _on_save(self) -> None:
        ok, err = self._validate_all_hints()
        if not ok:
            self.set_hotkey_feedback(False, err)
            return

        new_settings = AppSettings(
            hotkey=normalize_hotkey(self._recorder.text().strip()),
            snip_hotkey=normalize_hotkey(self._snip_recorder.text().strip()),
            replace_hotkey=normalize_hotkey(self._replace_recorder.text().strip()),
            spotlight_hotkey=normalize_hotkey(self._spotlight_recorder.text().strip()),
            double_ctrl_c=self._double_cc_cb.isChecked(),
            show_empty_notice=self._empty_notice_cb.isChecked(),
            start_with_windows=self._autostart_cb.isChecked(),
            screenshot_ocr=self._ocr_cb.isChecked(),
            direction=str(self._dir_combo.currentData()),
            theme=str(self._theme_combo.currentData()),
        )
        self._settings = new_settings
        self.settingsApplied.emit(new_settings)

    def closeEvent(self, event) -> None:  # type: ignore[override]
        event.ignore()
        self.hide()
