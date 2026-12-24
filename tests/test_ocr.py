"""Tests for native WinRT OCR preprocessing, cleanup, fallbacks, and clipboard flow."""

import io
import os
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PyQt6.QtWidgets import QApplication

from app import clipboard_win32, ocr
from app.settings import AppSettings
from app.translator import TranslationResult
from app.ui_popup import PopupWindow


def _make_png_bytes(width: int, height: int, color=(20, 20, 24)) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (width, height), color)
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_preprocess_image_upscales_small_crop_and_pads():
    small = Image.new("RGB", (180, 60), (255, 255, 255))
    out = ocr.preprocess_image(small)
    # 2x upscale (360x120) + 16px border on all sides -> 392x152
    assert out.size == (180 * 2 + 32, 60 * 2 + 32)
    assert out.mode == "RGB"

    large = Image.new("RGB", (500, 300), (15, 15, 20))
    out_large = ocr.preprocess_image(large)
    # No upscale, only 16px padding on all sides -> 532x332
    assert out_large.size == (532, 332)


def test_clean_ocr_text_joins_broken_lines_and_preserves_paragraphs():
    raw = (
        "This is a broken\nsentence with an exam-\nple word.\n"
        "\n"
        "Second paragraph\nstarts right here."
    )
    cleaned = ocr.clean_ocr_text(raw)
    assert cleaned == (
        "This is a broken sentence with an example word.\n\n"
        "Second paragraph starts right here."
    )


def test_ocr_empty_and_missing_pack_graceful_fallback():
    png = _make_png_bytes(120, 40)

    # Empty text returned by engine
    with patch("app.ocr._run_winrt_ocr_bytes", return_value=("   ", "")):
        res = ocr.extract_text_from_image_bytes(png, request_id=4)
        assert not res.ok
        assert res.request_id == 4
        assert res.error == "Rasmda matn topilmadi"

    # Missing language pack / WinRT unavailable
    with patch("app.ocr._run_winrt_ocr_bytes", side_effect=ImportError("no winrt")):
        res2 = ocr.extract_text_from_image_bytes(png, request_id=5)
        assert not res2.ok
        assert res2.request_id == 5
        assert res2.error == "Windows OCR til paketi topilmadi"


def test_clipboard_image_fallback_flow_mocked():
    fake_png = _make_png_bytes(200, 80)

    with (
        patch.object(clipboard_win32, "_backup_clipboard", return_value=(10, [])),
        patch.object(clipboard_win32, "_wait_modifiers_released"),
        patch.object(clipboard_win32, "_send_ctrl_c"),
        patch.object(clipboard_win32.user32, "GetClipboardSequenceNumber", return_value=10),
        patch.object(clipboard_win32, "read_clipboard_image", return_value=fake_png) as mock_img,
        patch.object(clipboard_win32, "_restore_clipboard") as mock_restore,
        patch("app.clipboard_win32.time.sleep"),
    ):
        # Advance clock immediately past both polling windows (180ms + 200ms retry)
        with patch("app.clipboard_win32.time.monotonic", side_effect=[0.0, 0.5, 1.0, 1.5]):
            res = clipboard_win32.capture_selection(allow_image_fallback=True)
            assert res.status == "image"
            assert res.image_bytes == fake_png
            mock_img.assert_called_once()
            # Must NOT overwrite or restore clipboard when reading screenshot
            mock_restore.assert_not_called()


def test_settings_default_and_popup_ocr_ui():
    assert AppSettings().screenshot_ocr is True

    app = QApplication.instance() or QApplication([])
    popup = PopupWindow()
    popup.show_ocr_loading()
    assert "Rasmdan matn" in popup._source_label.text()
    assert "qilmoqda" in popup._source_label.text()
    assert popup._meta_label.text() == "OCR"
    assert not popup._meta_icon.isHidden()

    popup.show_loading("Hello world", "en_uz", is_ocr=True)
    assert not popup._copy_src_btn.isHidden()

    tr = TranslationResult(
        request_id=1,
        source_text="Hello world",
        translation="Salom dunyo",
        provider="Google",
        from_cache=False,
    )
    popup.apply_translation(tr, is_saved=False)
    assert "OCR" in popup._meta_label.text()
    assert "Google" in popup._meta_label.text()
    assert not popup._meta_icon.isHidden()

    popup.show_ocr_error("Rasmda matn topilmadi")
    assert popup._error_label.text() == "Rasmda matn topilmadi"
    assert popup._retry_btn.isHidden()
    popup.hide()
