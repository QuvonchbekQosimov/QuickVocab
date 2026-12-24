"""Tests for QuickVocab v2 features: Snip, Replace, Flashcards SRS, Spotlight, 429 breaker, Power resume."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QPoint, QRect, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication

from app import clipboard_win32, hotkey
from app.db import CacheDB, VocabDB, next_srs_interval
from app.settings import AppSettings, check_hotkey_conflicts
from app.translator import GTX_COOLDOWN_SECONDS, TranslationResult, TranslatorService
from app.ui_settings import SettingsWindow
from app.ui_snipper import map_logical_rect_to_physical
from app.ui_spotlight import SpotlightBar
from app.ui_vocab import VocabWindow


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_v2_snip_crop_coordinate_mapping():
    # Standard 100% single monitor
    r1 = map_logical_rect_to_physical(QRect(100, 50, 200, 80), QPoint(0, 0), 1.0)
    assert r1 == QRect(100, 50, 200, 80)

    # HiDPI 150% scaling
    r2 = map_logical_rect_to_physical(QRect(100, 100, 200, 100), QPoint(0, 0), 1.5)
    assert r2 == QRect(150, 150, 300, 150)

    # Multi-monitor with negative left origin (-1920, 0) at 125%
    r3 = map_logical_rect_to_physical(QRect(-1000, 200, 320, 160), QPoint(-1920, 0), 1.25)
    assert r3 == QRect(1150, 250, 400, 200)


def test_v2_replace_in_place_restores_clipboard_and_guards():
    backup = [(clipboard_win32.CF_DIB, b"img")]
    with (
        patch.object(clipboard_win32, "_backup_clipboard", return_value=(10, backup)),
        patch.object(clipboard_win32, "_wait_modifiers_released"),
        patch.object(clipboard_win32, "set_clipboard_text", return_value=True) as mock_set,
        patch.object(clipboard_win32.user32, "GetClipboardSequenceNumber", return_value=11),
        patch.object(clipboard_win32, "_send_ctrl_v") as mock_paste,
        patch.object(clipboard_win32, "_restore_clipboard") as mock_restore,
        patch("app.clipboard_win32.time.sleep"),
    ):
        assert clipboard_win32.replace_selection_with_text("Salom") is True
        mock_set.assert_called_once_with("Salom")
        mock_paste.assert_called_once()
        mock_restore.assert_called_once_with(11, backup)

    # Empty text must NEVER send Ctrl+V
    with patch.object(clipboard_win32, "_send_ctrl_v") as mock_paste:
        assert clipboard_win32.replace_selection_with_text("") is False
        mock_paste.assert_not_called()


def test_v2_vocab_migration_and_flashcard_srs(qapp, tmp_path: Path):
    db_path = tmp_path / "legacy_vocab.db"
    # Create legacy schema WITHOUT SRS columns and insert an existing word
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE vocab (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            normalized_source TEXT NOT NULL UNIQUE,
            source_text TEXT NOT NULL,
            translation TEXT NOT NULL,
            ipa TEXT NOT NULL DEFAULT '',
            example TEXT NOT NULL DEFAULT '',
            direction TEXT NOT NULL DEFAULT 'en_uz',
            created_at REAL NOT NULL
        )
        """
    )
    conn.execute(
        "INSERT INTO vocab (normalized_source, source_text, translation, created_at) "
        "VALUES ('apple', 'Apple', 'Olma', 1000.0)"
    )
    conn.commit()
    conn.close()

    # Open with VocabDB -> non-destructive migration preserves 'Apple'
    vdb = VocabDB(db_path)
    try:
        entries = vdb.list_entries()
        assert len(entries) == 1
        e = entries[0]
        assert e.source_text == "Apple" and e.interval_days == 0 and e.review_count == 0

        # Verify SRS progression: 0 -> 1 -> 3 -> 7 -> 14 -> 30 -> 30
        assert [next_srs_interval(d) for d in (0, 1, 3, 7, 14, 30)] == [1, 3, 7, 14, 30, 30]

        u1 = vdb.record_review(e.id, knew_it=True)
        assert u1 is not None and u1.interval_days == 1 and u1.review_count == 1
        u2 = vdb.record_review(e.id, knew_it=True)
        assert u2 is not None and u2.interval_days == 3 and u2.review_count == 2
        u3 = vdb.record_review(e.id, knew_it=False)
        assert u3 is not None and u3.interval_days == 0 and u3.review_count == 3

        # Flashcards UI flow
        vw = VocabWindow(vdb)
        vw.start_flashcard_session()
        assert vw._fc_word.text() == "Apple"
        assert vw._fc_answer.isHidden()
        vw.flip_card()
        assert not vw._fc_answer.isHidden()
        vw.answer_card(False)  # re-queues in session
        assert len(vw._deck) == 1
        vw.answer_card(True)   # completes session
        assert len(vw._deck) == 0
    finally:
        vdb.close()


def test_v2_spotlight_input_debounce_and_escape(qapp):
    bar = SpotlightBar()
    requested: list[str] = []
    bar.translateRequested.connect(requested.append)

    bar.open_bar()
    assert bar.isVisible()
    bar._input.setText("salom")
    assert bar._debounce.isActive()
    bar._trigger_now()
    assert requested == ["salom"]

    bar.apply_translation(
        TranslationResult(
            request_id=1,
            source_text="salom",
            translation="hello",
            resolved_direction="uz_en",
            detected_lang="uz",
            provider="Google",
        ),
        is_saved=False,
    )
    assert not bar._result_panel.isHidden()
    assert bar._dir_badge.text() == "UZ → EN"

    esc = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
    bar.keyPressEvent(esc)
    assert not bar.isVisible()


def test_v2_gtx_429_circuit_breaker_and_recovery(tmp_path: Path):
    cache = CacheDB(tmp_path / "cache.db")
    try:
        session = MagicMock()
        r_429 = MagicMock(status_code=429)
        r_mm = MagicMock(status_code=200)
        r_mm.json.return_value = {"responseStatus": 200, "responseData": {"translatedText": "bir"}}
        r_gtx_ok = MagicMock(status_code=200)
        r_gtx_ok.json.return_value = [[["ikki", "two", None, None, 10]], None, "en"]

        session.get.side_effect = [r_429, r_mm, r_mm, r_gtx_ok]
        svc = TranslatorService(cache, session=session)

        # Call 1: GTX 429 -> enters 60s cooldown -> falls back to MyMemory
        with patch("app.translator.time.monotonic", return_value=100.0):
            res1 = svc.translate("one", "en_uz", 1)
            assert res1.ok and res1.provider == "MyMemory"
            assert svc._gtx_cooldown_until == 100.0 + GTX_COOLDOWN_SECONDS

        # Call 2 (during cooldown at t=120): skips GTX completely, hits MyMemory directly
        with patch("app.translator.time.monotonic", return_value=120.0):
            res2 = svc.translate("three", "en_uz", 2)
            assert res2.ok and res2.provider == "MyMemory"
            assert session.get.call_count == 3  # 429 + mm + mm (no wasted GTX retry!)

        # Call 3 (after cooldown expires at t=161): resumes GTX automatically
        with patch("app.translator.time.monotonic", return_value=161.0):
            res3 = svc.translate("two", "en_uz", 3)
            assert res3.ok and res3.provider == "Google" and res3.translation == "ikki"
    finally:
        cache.close()


def test_v2_power_resume_and_settings_self_conflicts(qapp, tmp_path: Path):
    hm = hotkey.HotkeyManager()
    hm._desired_combos = {"translate": "Alt+T", "snip": "Alt+S"}
    with patch.object(hm, "reregister_all") as mock_reg:
        hm._on_power_resume()
        assert hm._resume_timer.isActive()
        # Simulate timer firing
        hm._resume_timer.stop()
        hm.reregister_all()
        mock_reg.assert_called_once()

    # Self-conflict detection
    conflicts = check_hotkey_conflicts({
        "Tarjima": "Alt+T",
        "Snip OCR": "alt + t",
        "Almashtirish": "Alt+R",
    })
    assert len(conflicts) == 1
    assert conflicts[0][2] == "Alt+T"

    # SettingsWindow rejects duplicate app hotkeys
    cdb = CacheDB(tmp_path / "cache.db")
    try:
        sw = SettingsWindow(AppSettings(), cdb)
        sw._snip_recorder.setText("Alt+T")
        ok, err = sw._validate_all_hints()
        assert ok is False and "Ziddiyat" in err
    finally:
        cdb.close()
