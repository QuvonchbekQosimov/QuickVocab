"""Tests for Smart Bidirectional Auto-Translation (EN <-> UZ)."""

import os
from pathlib import Path
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from app.db import CacheDB
from app.main import normalize_vocab_pair
from app.settings import AppSettings
from app.translator import (
    TranslationResult,
    TranslatorService,
    format_direction_badge,
    is_likely_uzbek,
)
from app.ui_popup import PopupWindow


def test_default_direction_is_smart_en_uz():
    assert AppSettings().direction == "smart_en_uz"


def test_local_uzbek_heuristic_latin_and_cyrillic():
    # Single-word Uzbek Latin apostrophe variants
    assert is_likely_uzbek("o'zbekcha") is True
    assert is_likely_uzbek("g‘alaba") is True
    assert is_likely_uzbek("toʻgʻri") is True
    # Multi-word Uzbek requires >= 2 unambiguous words
    assert is_likely_uzbek("Bu juda yaxshi dastur") is True
    assert is_likely_uzbek("Menga yordam kerak") is True
    assert is_likely_uzbek("qanday qilish mumkin") is True
    assert is_likely_uzbek("Salom, ishlar qalay?") is True
    assert is_likely_uzbek("O'zbek tilidan inglizchaga") is True
    # Uzbek Cyrillic
    assert is_likely_uzbek("ўзбек тили") is True
    assert is_likely_uzbek("қарор") is True
    assert is_likely_uzbek("ғоя") is True
    assert is_likely_uzbek("ҳаёт") is True
    # English (including contractions & possessives with o'/g') MUST NOT match
    assert is_likely_uzbek("The quick brown fox jumps") is False
    assert is_likely_uzbek("serendipity") is False
    assert is_likely_uzbek("Don't worry, it's 5 o'clock") is False
    assert is_likely_uzbek("Who's taking the dog's toy outside?") is False
    assert is_likely_uzbek("The blog's layout looks super clean") is False
    assert is_likely_uzbek("I can't believe you're already done") is False
    assert is_likely_uzbek("Let's review this code carefully") is False


def test_identity_guard_and_mymemory_no_auto(tmp_path: Path):
    cache = CacheDB(tmp_path / "cache.db")
    try:
        # Identity guard: if uz->en returns identical Latin text, retries as en->uz
        session = MagicMock()
        r_same = MagicMock(status_code=200)
        r_same.json.return_value = [[["Hello world", "Hello world", None, None, 10]], None, "en"]
        r_fixed = MagicMock(status_code=200)
        r_fixed.json.return_value = [[["Salom dunyo", "Hello world", None, None, 10]], None, "en"]
        session.get.side_effect = [r_same, r_fixed]

        svc = TranslatorService(cache, session=session)
        res = svc.translate("Hello world", "uz_en", request_id=10)
        assert res.ok and res.resolved_direction == "en_uz" and res.translation == "Salom dunyo"

        # MyMemory NEVER receives 'auto|...'
        mm_session = MagicMock()
        mm_resp = MagicMock(status_code=200)
        mm_resp.json.return_value = {"responseStatus": 200, "responseData": {"translatedText": "salom"}}
        mm_session.get.return_value = mm_resp
        svc_mm = TranslatorService(cache, session=mm_session)
        svc_mm._call_mymemory("hello", "auto", "uz")
        called_params = mm_session.get.call_args.kwargs["params"]
        assert called_params["langpair"] == "en|uz"
    finally:
        cache.close()


def test_ambiguous_uzbek_word_auto_flips_via_gtx_detected_lang(tmp_path: Path):
    cache = CacheDB(tmp_path / "cache.db")
    try:
        session = MagicMock()
        # First call (auto -> uz) detects Uzbek ("uz")
        first_resp = MagicMock(status_code=200)
        first_resp.json.return_value = [
            [["salom", "salom", None, None, 10]],
            None,
            "uz",
        ]
        # Second call (uz -> en) returns English translation
        second_resp = MagicMock(status_code=200)
        second_resp.json.return_value = [
            [["hello", "salom", None, None, 10]],
            [["interjection", ["hi", "greetings"]]],
            "uz",
        ]
        session.get.side_effect = [first_resp, second_resp]

        svc = TranslatorService(cache, session=session)
        res = svc.translate("salom", "smart_en_uz", request_id=1)
        assert res.ok
        assert res.translation == "hello"
        assert res.resolved_direction == "uz_en"
        assert res.detected_lang == "uz"
        assert session.get.call_count == 2
        assert format_direction_badge(res.resolved_direction, res.detected_lang) == "UZ → EN"
    finally:
        cache.close()


def test_obvious_uzbek_uses_single_http_call(tmp_path: Path):
    cache = CacheDB(tmp_path / "cache.db")
    try:
        session = MagicMock()
        resp = MagicMock(status_code=200)
        resp.json.return_value = [
            [["I need help", "Menga yordam kerak", None, None, 10]],
            None,
            "uz",
        ]
        session.get.return_value = resp

        svc = TranslatorService(cache, session=session)
        res = svc.translate("Menga yordam kerak", "smart_en_uz", request_id=2)
        assert res.ok
        assert res.translation == "I need help"
        assert res.resolved_direction == "uz_en"
        assert session.get.call_count == 1
    finally:
        cache.close()


def test_english_to_uzbek_normal_flow_and_cache_isolation(tmp_path: Path):
    cache = CacheDB(tmp_path / "cache.db")
    try:
        # Pre-seed same key in both directions to verify isolation
        cache.put("term", "en_uz", "atama", detected_lang="en", provider="Google")
        cache.put("term", "uz_en", "term_en", detected_lang="uz", provider="Google")

        en_hit = cache.get("term", "en_uz")
        uz_hit = cache.get("term", "uz_en")
        assert en_hit is not None and en_hit.translation == "atama"
        assert uz_hit is not None and uz_hit.translation == "term_en"

        session = MagicMock()
        resp = MagicMock(status_code=200)
        resp.json.return_value = [
            [["olma", "apple", None, None, 10]],
            [["noun", ["olma"]]],
            "en",
        ]
        session.get.return_value = resp

        svc = TranslatorService(cache, session=session)
        res = svc.translate("apple", "smart_en_uz", request_id=3)
        assert res.ok
        assert res.translation == "olma"
        assert res.resolved_direction == "en_uz"
        assert session.get.call_count == 1
        assert format_direction_badge("en_uz", "en") == "EN → UZ"
        assert format_direction_badge("ru_uz", "ru") == "RU → UZ"
    finally:
        cache.close()


def test_uz_en_vocab_normalization_and_popup_badge():
    # uz_en swaps so English is always stored as Word and Uzbek as Translation
    word, tr = normalize_vocab_pair("kitob", "book", "uz_en")
    assert (word, tr) == ("book", "kitob")

    word2, tr2 = normalize_vocab_pair("book", "kitob", "en_uz")
    assert (word2, tr2) == ("book", "kitob")

    app = QApplication.instance() or QApplication([])
    popup = PopupWindow()
    popup.show_loading("salom", "smart_en_uz")
    popup.apply_translation(
        TranslationResult(
            request_id=1,
            source_text="salom",
            translation="hello",
            detected_lang="uz",
            resolved_direction="uz_en",
            provider="Google",
        )
    )
    assert not popup._dir_badge.isHidden()
    assert popup._dir_badge.text() == "UZ → EN"
    popup.hide()
