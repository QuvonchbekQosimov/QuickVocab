"""Tests for QuickVocab v2.1 Design & UX Polish."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication

from app import icons, theme, win_effects
from app.db import CacheDB, VocabDB
from app.main import HistoryBuffer
from app.settings import AppSettings
from app.translator import TranslationResult
from app.tray import TrayController
from app.ui_popup import PopupWindow, StatusPill
from app.ui_settings import SettingsWindow
from app.ui_spotlight import SpotlightBar
from app.ui_vocab import VocabWindow


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_v21_svg_icons_render_dark_and_light(qapp):
    all_names = icons.available_icons()
    assert len(all_names) >= 15

    for name in all_names:
        dark_pm = icons.render_svg_pixmap(name, theme.DARK_PALETTE.text_primary, size=16, dpr=2.0)
        light_pm = icons.render_svg_pixmap(name, theme.LIGHT_PALETTE.text_primary, size=16, dpr=2.0)
        assert not dark_pm.isNull() and dark_pm.devicePixelRatio() == 2.0
        assert not light_pm.isNull() and light_pm.width() == 32

    # Dark vs Light rendered icon bytes must differ (real dynamic recoloring)
    dark_img = icons.render_svg_pixmap("star_filled", theme.DARK_PALETTE.accent, 18).toImage()
    light_img = icons.render_svg_pixmap("star_filled", theme.LIGHT_PALETTE.success, 18).toImage()
    assert dark_img != light_img

    # COLORREF conversion (#RRGGBB -> 0x00BBGGRR)
    assert icons.hex_to_colorref("#3B82F6") == 0x00F6823B


def test_v21_dwm_helper_graceful_fallback(qapp):
    # Invalid/zero HWND or None never crashes
    res_none = win_effects.apply_window_effects(None, is_dark=True)  # type: ignore[arg-type]
    assert res_none == {"dark_mode": False, "rounded": False, "backdrop": False, "border": False}

    # Simulated dwmapi failure (older Windows build / unsupported attr) degrades cleanly
    popup = PopupWindow()
    with patch.object(win_effects, "_dwmapi") as mock_dwm:
        mock_dwm.DwmSetWindowAttribute.return_value = -2147024809  # E_INVALIDARG
        out = win_effects.apply_titlebar_theme(popup, is_dark=True, border_hex="#2A2A32")
        assert out["dark_mode"] is False
        assert out["rounded"] is False
        assert out["backdrop"] is False

    # Non-win32 platform guard
    with patch.object(win_effects.sys, "platform", "linux"):
        out2 = win_effects.apply_popup_effects(popup, is_dark=False)
        assert out2["dark_mode"] is False
    popup.hide()


def test_v21_skeleton_loader_timer_stops_strictly(qapp):
    popup = PopupWindow()
    popup.show_loading("hello", "smart_en_uz")
    assert popup.is_shimmer_running() is True

    # Stops when translation arrives
    popup.apply_translation(
        TranslationResult(
            request_id=1,
            source_text="hello",
            translation="salom",
            resolved_direction="en_uz",
            detected_lang="en",
            provider="Google",
        )
    )
    assert popup.is_shimmer_running() is False

    # Starts again on OCR loading and stops cleanly on OCR error
    popup.show_ocr_loading()
    assert popup.is_shimmer_running() is True
    popup.show_ocr_error("Rasmda matn topilmadi")
    assert popup.is_shimmer_running() is False

    # Starts on loading and stops strictly on hideEvent (0.0% idle CPU)
    popup.show_loading("world", "smart_en_uz")
    assert popup.is_shimmer_running() is True
    popup.hide()
    assert popup.is_shimmer_running() is False


def test_v21_theme_auto_detection_and_live_switching(qapp, tmp_path: Path):
    assert AppSettings().theme == "auto"

    # Mock Windows registry AppsUseLightTheme = 1 -> light, 0 -> dark, error -> dark
    fake_winreg = MagicMock()
    ctx = MagicMock()
    fake_winreg.OpenKey.return_value.__enter__.return_value = ctx
    with patch.dict("sys.modules", {"winreg": fake_winreg}):
        fake_winreg.QueryValueEx.return_value = (1, 4)
        assert theme.resolve_theme("auto") == "light"
        fake_winreg.QueryValueEx.return_value = (0, 4)
        assert theme.resolve_theme("auto") == "dark"
        fake_winreg.QueryValueEx.side_effect = OSError("missing")
        assert theme.resolve_theme("auto") == "dark"

    assert theme.get_palette("light").bg_card == "#FFFFFF"
    assert theme.get_palette("dark").bg_surface == "#16161A"

    # Vector tray icon normal & paused states are valid multi-res HiDPI icons
    ico_on = theme.create_app_icon(paused=False)
    ico_off = theme.create_app_icon(paused=True)
    assert not ico_on.isNull() and not ico_off.isNull()
    assert ico_on.pixmap(32, 32).toImage() != ico_off.pixmap(32, 32).toImage()

    # Live switching across all UI surfaces without restart
    vdb = VocabDB(tmp_path / "vocab.db")
    cdb = CacheDB(tmp_path / "cache.db")
    try:
        vdb.add_entry("Book", "Kitob")
        popup = PopupWindow(theme.DARK_PALETTE)
        pill = StatusPill(theme.DARK_PALETTE)
        spot = SpotlightBar(theme.DARK_PALETTE)
        vocab = VocabWindow(vdb, theme.DARK_PALETTE)
        settings_win = SettingsWindow(AppSettings(theme="dark"), cdb, theme.DARK_PALETTE)
        tray = TrayController(theme.DARK_PALETTE)

        for w in (popup, pill, spot, vocab, settings_win, tray):
            w.apply_theme(theme.LIGHT_PALETTE)

        assert "#F8FAFC" in vocab.styleSheet()
        assert "#F8FAFC" in settings_win.styleSheet()
        assert "rgba(255, 255, 255" in popup.styleSheet()
        assert "rgba(255, 255, 255" in spot._card.styleSheet()

        # Verify theme combo previews live and saves 'light'
        emitted: list[str] = []
        settings_win.themePreviewChanged.connect(emitted.append)
        settings_win._theme_combo.setCurrentIndex(settings_win._theme_combo.findData("light"))
        assert emitted == ["light"]

        saved_cfg: list[AppSettings] = []
        settings_win.settingsApplied.connect(saved_cfg.append)
        settings_win._on_save()
        assert len(saved_cfg) == 1 and saved_cfg[0].theme == "light"

        # Confirm no emojis left in primary popup buttons
        for txt in (popup._audio_btn.text(), popup._pin_btn.text(), popup._close_btn.text()):
            assert txt == ""
    finally:
        vdb.close()
        cdb.close()


def test_v21_spotlight_20_item_history_cycling(qapp):
    buf = HistoryBuffer(maxlen=20)
    # Push 25 entries + 1 consecutive duplicate -> capped at 20, consecutive dup skipped
    for i in range(1, 26):
        res = TranslationResult(
            request_id=i,
            source_text=f"word{i}",
            translation=f"tarjima{i}",
            resolved_direction="en_uz",
            detected_lang="en",
            provider="Google",
        )
        buf.push(res)
        if i == 25:
            buf.push(res)  # consecutive duplicate

    snap = buf.snapshot()
    assert len(snap) == 20
    assert snap[0].source_text == "word25"
    assert snap[-1].source_text == "word6"

    bar = SpotlightBar()
    bar.set_history(snap)
    bar.open_bar()

    # Pressing Up recalls newest entry immediately without firing debounce
    up = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Up, Qt.KeyboardModifier.NoModifier)
    bar.keyPressEvent(up)
    assert bar._input.text() == "word25"
    assert "tarjima25" in bar._result_label.text()
    assert "Tarix 1/20" in bar._history_label.text()
    assert not bar._debounce.isActive()

    # Second Up moves to older entry
    bar.keyPressEvent(up)
    assert bar._input.text() == "word24"
    assert "Tarix 2/20" in bar._history_label.text()

    # Down moves back to newest, then Down again clears input & hides panel
    down = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier)
    bar.keyPressEvent(down)
    assert bar._input.text() == "word25"
    bar.keyPressEvent(down)
    assert bar._input.text() == ""
    assert bar._result_panel.isHidden()
    bar.hide()
