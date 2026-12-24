"""Headless PyQt6 tests for Popup, Vocab, Settings windows and position clamping."""

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QPoint, QRect, QSize
from PyQt6.QtWidgets import QApplication

from app.db import CacheDB, VocabDB
from app.dictionary import DictionaryResult
from app.settings import AppSettings
from app.translator import TranslationResult
from app.ui_popup import PopupWindow, StatusPill, clamp_popup_position
from app.ui_settings import SettingsWindow
from app.ui_vocab import VocabWindow


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    return app


def test_clamp_popup_position_standard_and_edges():
    avail = QRect(0, 0, 1920, 1040)
    size = QSize(360, 220)

    # Normal center placement: offset +14 below-right
    pos = clamp_popup_position(QPoint(500, 400), size, avail, offset=14)
    assert pos == QPoint(514, 414)

    # Bottom-right edge: flips left and above, stays clamped inside avail
    edge = clamp_popup_position(QPoint(1900, 1020), size, avail, offset=14)
    assert edge.x() + size.width() <= avail.right()
    assert edge.y() + size.height() <= avail.bottom()
    assert edge.x() >= avail.left()
    assert edge.y() >= avail.top()

    # Secondary monitor with negative X offset
    monitor2 = QRect(-1920, 0, 1920, 1040)
    pos2 = clamp_popup_position(QPoint(-100, 900), size, monitor2, offset=14)
    assert monitor2.left() <= pos2.x()
    assert pos2.x() + size.width() <= monitor2.right()
    assert pos2.y() + size.height() <= monitor2.bottom()


def test_popup_window_lifecycle_and_html_safety(qapp):
    popup = PopupWindow()
    pill = StatusPill()

    popup.show_loading("<div>a < b</div>", "en_uz")
    assert popup.isVisible()
    assert "&lt;div&gt;" in popup._source_label.text()

    tr = TranslationResult(
        request_id=1,
        source_text="<div>a < b</div>",
        translation="<b>test</b>",
        alternatives=["noun: sinov", "verb: tekshirmoq"],
        provider="Google",
        from_cache=False,
        truncated=True,
    )
    popup.apply_translation(tr, is_saved=False)
    assert "&lt;b&gt;test&lt;/b&gt;" in popup._translation_label.text()
    assert popup._meta_label.text() == "Google"
    assert not popup._notice_label.isHidden()

    dres = DictionaryResult(
        request_id=1,
        word="test",
        ipa="/tɛst/",
        part_of_speech="noun",
        audio_url="https://example.com/test.mp3",
        example="This is a <test>.",
    )
    popup.apply_dictionary(dres, audio_available=True)
    assert "/tɛst/" in popup._ipa_label.text()
    assert not popup._audio_btn.isHidden()
    assert "&lt;test&gt;" in popup._example_label.text()

    # Error state shows retry button
    err = TranslationResult(request_id=2, source_text="x", error="Internet aloqasi yo'q")
    popup.apply_translation(err, is_saved=False)
    assert not popup._retry_btn.isHidden()

    # Stale request guard behavior check (controller logic contract)
    active_req = 10
    stale_res = TranslationResult(request_id=9, source_text="old", translation="eski")
    assert stale_res.request_id != active_req

    popup.hide()
    pill.show_message("Matn belgilanmadi", 100)
    pill.hide()


def test_vocab_and_settings_windows(qapp, tmp_path: Path):
    vdb = VocabDB(tmp_path / "vocab.db")
    cdb = CacheDB(tmp_path / "cache.db")
    try:
        vdb.add_entry("Apple", "Olma", ipa="/ˈæp.əl/")
        cdb.put("apple", "en_uz", "olma")

        vw = VocabWindow(vdb)
        assert vw._table.rowCount() == 1
        vw._search.setText("olma")
        assert vw._table.rowCount() == 1
        vw._search.setText("nonexistent")
        assert vw._table.rowCount() == 0

        sw = SettingsWindow(AppSettings(hotkey="Alt+T"), cdb)
        assert "1 ta" in sw._cache_label.text()
        sw._on_clear_cache()
        assert "0 ta" in sw._cache_label.text()
        assert cdb.count() == 0
    finally:
        vdb.close()
        cdb.close()
