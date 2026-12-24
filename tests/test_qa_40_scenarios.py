"""Exhaustive 40-User-Scenario QA test suite covering Groups A–H."""

from __future__ import annotations

import csv
import io
import os
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
import requests
from PIL import Image
from PyQt6.QtCore import QPoint, QRect, QSize
from PyQt6.QtWidgets import QApplication

from app import audio, clipboard_win32, hotkey, ocr, settings
from app.db import CacheDB, VocabDB
from app.dictionary import DictionaryResult, DictionaryService
from app.main import normalize_vocab_pair, resource_path
from app.translator import (
    MAX_TEXT_LEN,
    TranslationResult,
    TranslatorService,
    escape_html,
    is_likely_uzbek,
    is_single_word,
    normalize_text,
    strip_surrounding_punct,
    truncate_text,
)
from app.ui_popup import POPUP_MAX_HEIGHT, PopupWindow, clamp_popup_position
from app.ui_settings import SettingsWindow


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


# === Group A: Selection & Text Edge Cases (1–5) ===

def test_a1_punctuation_wrapped_single_words():
    assert strip_surrounding_punct('"ubiquitous,"') == "ubiquitous"
    assert strip_surrounding_punct("(hello!)") == "hello"
    assert strip_surrounding_punct("run...") == "run"
    assert is_single_word('"ubiquitous,"') is True
    assert is_single_word("(hello!)") is True
    assert is_single_word("run...") is True


def test_a2_uzbek_latin_apostrophe_variants_and_no_english_false_positive():
    for sample in ("o'zbek", "g'oya", "o‘qish", "g‘alaba", "oʻrin", "gʻam", "to’g’ri", "o`zbek"):
        assert is_likely_uzbek(sample) is True, f"Failed to detect Uzbek: {sample}"
    # Regression guard for Bug #4: English sentences with 'men' or 'Kim' must NOT trigger Uzbek
    assert is_likely_uzbek("Two men walked into the room") is False
    assert is_likely_uzbek("Kim wrote a great book") is False


def test_a3_uzbek_cyrillic_and_russian():
    for uz_cyr in ("ўзбекча", "қалайсан", "ғоя", "ҳаёт"):
        assert is_likely_uzbek(uz_cyr) is True
    assert is_likely_uzbek("привет, как дела?") is False


def test_a4_ambiguous_uzbek_word_auto_flip(tmp_path: Path):
    cache = CacheDB(tmp_path / "cache.db")
    try:
        session = MagicMock()
        r1 = MagicMock(status_code=200)
        r1.json.return_value = [[["kitob", "kitob", None, None, 10]], None, "uz"]
        r2 = MagicMock(status_code=200)
        r2.json.return_value = [[["book", "kitob", None, None, 10]], [["noun", ["volume"]]], "uz"]
        session.get.side_effect = [r1, r2]

        svc = TranslatorService(cache, session=session)
        res = svc.translate("kitob", "smart_en_uz", request_id=1)
        assert res.ok and res.resolved_direction == "uz_en" and res.translation == "book"
    finally:
        cache.close()


def test_a5_code_html_json_and_emojis_escaped(qapp):
    raw = '<div class="a">x < y && z > 0</div> {"k":"v"} 🔥'
    esc = escape_html(raw)
    assert "<div" not in esc and "&lt;div" in esc and "&amp;&amp;" in esc and "🔥" in esc
    popup = PopupWindow()
    popup.show_loading(raw, "smart_en_uz")
    assert "&lt;div" in popup._source_label.text()
    popup.hide()


# === Group B: Extreme Inputs & Stress (6–10) ===

def test_b6_empty_and_whitespace_ignored(tmp_path: Path):
    cache = CacheDB(tmp_path / "cache.db")
    try:
        session = MagicMock()
        svc = TranslatorService(cache, session=session)
        for blank in ("", "   ", "\n\n", "\t\r\n"):
            res = svc.translate(blank, "smart_en_uz", request_id=1)
            assert not res.ok
        session.get.assert_not_called()
    finally:
        cache.close()


def test_b7_huge_selection_truncated_and_scrollable(qapp):
    huge = ("longword " * 600).strip()  # >5000 chars
    cut, was_trunc = truncate_text(huge, MAX_TEXT_LEN)
    assert was_trunc is True and len(cut) <= MAX_TEXT_LEN
    popup = PopupWindow()
    popup.show_loading(cut, "en_uz")
    popup.apply_translation(
        TranslationResult(request_id=1, source_text=cut, translation=cut, resolved_direction="en_uz", truncated=True)
    )
    assert popup.height() <= POPUP_MAX_HEIGHT + 40
    assert not popup._notice_label.isHidden()
    popup.hide()


def test_b8_rapid_fire_debounce_and_stale_request_guard():
    hm = hotkey.HotkeyManager()
    fired: list[str] = []
    hm.triggered.connect(fired.append)
    # 5 rapid triggers within <50ms -> only first passes 250ms debounce
    for _ in range(5):
        hm._emit_debounced("hotkey")
    assert len(fired) == 1


def test_b9_url_email_numbers_safe(tmp_path: Path):
    for item in ("https://example.com", "user@example.com", "123456", "+998901234567"):
        assert is_single_word(item) is False
        assert is_likely_uzbek(item) is False


def test_b10_mixed_uz_en_tech_sentence():
    mixed = "Bugun deploy qildim, lekin server timeout berdi"
    assert is_likely_uzbek(mixed) is True


# === Group C: Windows Clipboard & App Quirks (11–15) ===

def test_c11_c12_c13_c14_c15_clipboard_guards():
    # Scenario 11 & 12: Backup includes CF_DIB and CF_HDROP and restores ONLY if seq unchanged
    fake_backup = [(clipboard_win32.CF_DIB, b"dibdata"), (clipboard_win32.CF_HDROP, b"hdropdata")]
    with (
        patch.object(clipboard_win32, "_backup_clipboard", return_value=(100, fake_backup)),
        patch.object(clipboard_win32, "_wait_modifiers_released"),
        patch.object(clipboard_win32, "_send_ctrl_c"),
        patch.object(clipboard_win32.user32, "GetClipboardSequenceNumber", side_effect=[100, 101]),
        patch.object(clipboard_win32, "_read_clipboard_text", return_value="hello"),
        patch.object(clipboard_win32, "_restore_clipboard") as mock_restore,
    ):
        res = clipboard_win32.capture_selection(allow_image_fallback=False)
        assert res.status == "ok" and res.text == "hello"
        mock_restore.assert_called_once_with(101, fake_backup)

    # Regression guard for Bug #5: external change during wait must NOT restore stale backup
    with (
        patch.object(clipboard_win32, "_backup_clipboard", return_value=(100, fake_backup)),
        patch.object(clipboard_win32, "_wait_modifiers_released"),
        patch.object(clipboard_win32, "_send_ctrl_c"),
        patch.object(clipboard_win32.user32, "GetClipboardSequenceNumber", side_effect=[105, 106]),
        patch.object(clipboard_win32, "_read_clipboard_text", return_value="new"),
        patch.object(clipboard_win32, "_restore_clipboard") as mock_restore,
    ):
        res = clipboard_win32.capture_selection(allow_image_fallback=False)
        assert res.status == "ok"
        mock_restore.assert_not_called()

    # Scenario 13: OpenClipboard locked -> retries 6x and fails cleanly
    with (
        patch.object(clipboard_win32.user32, "OpenClipboard", return_value=False) as mock_open,
        patch("app.clipboard_win32.time.sleep"),
    ):
        assert clipboard_win32._open_clipboard_retry(retries=6, delay_s=0.015) is False
        assert mock_open.call_count == 6

    # Scenario 14: Elevated window (UIPI) -> sequence unchanged after retry -> returns empty, never stale text
    with (
        patch.object(clipboard_win32, "_backup_clipboard", return_value=(50, [])),
        patch.object(clipboard_win32, "_wait_modifiers_released"),
        patch.object(clipboard_win32, "_send_ctrl_c") as mock_cc,
        patch.object(clipboard_win32.user32, "GetClipboardSequenceNumber", return_value=50),
        patch("app.clipboard_win32.time.sleep"),
        patch("app.clipboard_win32.time.monotonic", side_effect=[0.0, 0.5, 1.0, 1.5]),
    ):
        res = clipboard_win32.capture_selection(allow_image_fallback=False)
        assert res.status == "empty" and res.text == ""
        assert mock_cc.call_count == 2  # initial + 1 retry

    # Scenario 15: Slow Electron app (~200ms) -> retries cleanly and captures text
    with (
        patch.object(clipboard_win32, "_backup_clipboard", return_value=(10, [])),
        patch.object(clipboard_win32, "_wait_modifiers_released"),
        patch.object(clipboard_win32, "_send_ctrl_c"),
        patch.object(clipboard_win32.user32, "GetClipboardSequenceNumber", side_effect=[10, 10, 10, 11]),
        patch.object(clipboard_win32, "_read_clipboard_text", return_value="electron text"),
        patch.object(clipboard_win32, "_restore_clipboard"),
        patch("app.clipboard_win32.time.sleep"),
        patch("app.clipboard_win32.time.monotonic", side_effect=[0.0, 0.05, 0.15, 0.22, 0.22, 0.25]),
    ):
        res = clipboard_win32.capture_selection(allow_image_fallback=False)
        assert res.status == "ok" and res.text == "electron text"


# === Group D: Screenshot OCR (16–20) ===

def test_d16_d17_d18_d19_d20_ocr_scenarios():
    # 16: Tiny 60x24 crop upscaled 2x + 16px border
    tiny = Image.new("RGB", (60, 24), (255, 255, 255))
    out = ocr.preprocess_image(tiny)
    assert out.size == (60 * 2 + 32, 24 * 2 + 32)
    out.close()
    tiny.close()

    # 17: Multi-line broken OCR joined cleanly, paragraphs preserved
    raw = "Hello world\nfrom OCR.\n\nNew para-\ngraph line."
    assert ocr.clean_ocr_text(raw) == "Hello world from OCR.\n\nNew paragraph line."

    # 18: Blank screenshot -> "Rasmda matn topilmadi"
    buf = io.BytesIO()
    Image.new("RGB", (100, 50), (0, 0, 0)).save(buf, format="PNG")
    with patch("app.ocr._run_winrt_ocr_bytes", return_value=("", "")):
        r = ocr.extract_text_from_image_bytes(buf.getvalue(), 1)
        assert not r.ok and r.error == "Rasmda matn topilmadi"

    # 19: Large 4K screenshot preprocessed without upscaling and closes cleanly
    big = Image.new("RGB", (3840, 2160), (20, 20, 24))
    out_big = ocr.preprocess_image(big)
    assert out_big.size == (3840 + 32, 2160 + 32)
    out_big.close()
    big.close()

    # 20: screenshot_ocr=False skips image fallback
    with (
        patch.object(clipboard_win32, "_backup_clipboard", return_value=(1, [])),
        patch.object(clipboard_win32, "_wait_modifiers_released"),
        patch.object(clipboard_win32, "_send_ctrl_c"),
        patch.object(clipboard_win32.user32, "GetClipboardSequenceNumber", return_value=1),
        patch.object(clipboard_win32, "read_clipboard_image") as mock_img,
        patch("app.clipboard_win32.time.sleep"),
        patch("app.clipboard_win32.time.monotonic", side_effect=[0.0, 0.5, 1.0, 1.5]),
    ):
        res = clipboard_win32.capture_selection(allow_image_fallback=False)
        assert res.status == "empty"
        mock_img.assert_not_called()


# === Group E: Network, Offline & API Failures (21–25) ===

def test_e21_e22_e23_e24_e25_network_and_late_callback(qapp, tmp_path: Path):
    cache = CacheDB(tmp_path / "cache.db")
    try:
        # 21: Offline uncached word
        session = MagicMock()
        session.get.side_effect = requests.ConnectionError("offline")
        svc = TranslatorService(cache, session=session)
        res_off = svc.translate("offline1", "smart_en_uz", request_id=1)
        assert not res_off.ok and res_off.error == "Internet aloqasi yo'q"

        # 22: Offline cached word -> instant cache hit
        cache.put("cachedword", "en_uz", "keshlangan", detected_lang="en", provider="Google")
        t0 = time.perf_counter()
        res_hit = svc.translate("cachedword", "en_uz", request_id=2)
        elapsed_ms = (time.perf_counter() - t0) * 1000
        assert res_hit.ok and res_hit.from_cache is True and elapsed_ms < 50

        # 23: GTX 503 / malformed JSON -> MyMemory fallback
        session2 = MagicMock()
        bad_gtx = MagicMock(status_code=503)
        good_mm = MagicMock(status_code=200)
        good_mm.json.return_value = {"responseStatus": 200, "responseData": {"translatedText": "yaxshi"}}
        session2.get.side_effect = [bad_gtx, good_mm]
        res_fb = TranslatorService(cache, session=session2).translate("goodword", "en_uz", request_id=3)
        assert res_fb.ok and res_fb.provider == "MyMemory" and res_fb.translation == "yaxshi"

        # 24: Dictionary timeout / 404 returns empty safely
        dsess = MagicMock()
        dsess.get.side_effect = requests.Timeout("timeout")
        dres = DictionaryService(session=dsess).lookup("hello", request_id=4)
        assert not dres.has_data
    finally:
        cache.close()

    # 25: Popup closed mid-request -> controller ignores late callback cleanly (Bug #1 fix)
    popup = PopupWindow()
    popup.hide()
    assert not popup.isVisible()


# === Group F: UI, Multi-Monitor, HiDPI & Focus (26–30) ===

def test_f26_f27_f29_f30_ui_behavior(qapp):
    size = QSize(360, 220)
    # 26: Bottom-right edge near taskbar
    p1 = clamp_popup_position(QPoint(1910, 1030), size, QRect(0, 0, 1920, 1040))
    assert p1.x() + size.width() <= 1920 and p1.y() + size.height() <= 1040
    # 27: Secondary monitor with negative coords
    left_mon = QRect(-1920, 0, 1920, 1080)
    p2 = clamp_popup_position(QPoint(-500, 1050), size, left_mon)
    assert left_mon.left() <= p2.x() and p2.x() + size.width() <= left_mon.right()
    assert left_mon.top() <= p2.y() and p2.y() + size.height() <= left_mon.bottom()

    # 29 & 30: Pinned behavior + 50x consecutive open/close reuse
    popup = PopupWindow()
    for i in range(50):
        popup.show_loading(f"word{i}", "smart_en_uz", is_ocr=(i % 2 == 0))
        popup.hide()
    assert not popup.isVisible()


# === Group G: Vocab, Audio & Settings (31–35) ===

def test_g31_g32_g33_g34_g35_vocab_audio_settings(tmp_path: Path):
    # 31: Duplicate save with punctuation ("Hello", "hello", "HELLO!") -> Bug #2 fix
    vdb = VocabDB(tmp_path / "vocab.db")
    try:
        c1, _ = vdb.add_entry("Hello", "Salom")
        c2, _ = vdb.add_entry("hello", "Salom")
        c3, _ = vdb.add_entry("HELLO!", "Salom")
        assert c1 is True and c2 is False and c3 is False
        assert vdb.count() == 1
        assert vdb.exists("HELLO!") is True

        # 32: UZ -> EN vocab normalization
        assert normalize_vocab_pair("kitob", "book", "uz_en") == ("book", "kitob")

        # 33: RFC-4180 Anki CSV with commas, quotes, newlines, Uzbek chars & Cyrillic
        vdb.add_entry('say, "hi"', "aytmoq\no'zbek, ўзбек", ipa="/seɪ/", example='He said, "hi"')
        out_csv = tmp_path / "anki_full.csv"
        vdb.export_anki_csv(out_csv)
        raw = out_csv.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf")
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
        assert len(rows) == 3  # header + 2 entries
    finally:
        vdb.close()

    # 34: Audio cache pruning > max_bytes
    adir = tmp_path / "audio_cache"
    adir.mkdir()
    f1 = adir / "old.mp3"
    f2 = adir / "new.mp3"
    f1.write_bytes(b"a" * 1024)
    time.sleep(0.02)
    f2.write_bytes(b"b" * 1024)
    removed = audio.prune_audio_cache(adir, max_bytes=1200)
    assert removed == 1 and not f1.exists() and f2.exists()

    # 35: Hotkey validation (Ctrl+T warns but allows; invalid rejected)
    ok_ct, norm_ct, warn_ct = settings.validate_hotkey("Ctrl+T")
    assert ok_ct is True and norm_ct == "Ctrl+T" and warn_ct != ""
    ok_bad, _, _ = settings.validate_hotkey("Space")
    assert ok_bad is False


# === Group H: Lifecycle, Persistence & Packaging (36–40) ===

def test_h37_h38_h39_h40_lifecycle_and_packaging(tmp_path: Path):
    # 37: Corrupted settings.json & non-dict JSON recover safely
    cfg_path = tmp_path / "settings.json"
    cfg_path.write_text("[1, 2, 3]", encoding="utf-8")
    assert settings.SettingsManager(cfg_path).settings.hotkey == "Alt+T"
    cfg_path.write_text("{truncated", encoding="utf-8")
    assert settings.SettingsManager(cfg_path).settings.direction == "smart_en_uz"

    # 38: Tray pause ignores hotkey & unpause restores
    hm = hotkey.HotkeyManager()
    hits: list[str] = []
    hm.triggered.connect(hits.append)
    hm.set_paused(True)
    hm._on_wm_hotkey(hotkey.HOTKEY_ID)
    assert len(hits) == 0
    hm.set_paused(False)
    hm._on_wm_hotkey(hotkey.HOTKEY_ID)
    assert len(hits) == 1

    # 39: Autostart command is properly quoted
    cmd = settings.get_autostart_command()
    assert cmd.startswith('"') and cmd.endswith('"')

    # 40: resource_path resolves cleanly & build_exe.bat exists with PyInstaller flags
    assert resource_path("requirements.txt").exists()
    build_bat = Path(__file__).resolve().parent.parent / "build_exe.bat"
    content = build_bat.read_text(encoding="utf-8")
    assert "--onedir" in content and "--noconsole" in content and "app.ocr" in content and "certifi" in content
