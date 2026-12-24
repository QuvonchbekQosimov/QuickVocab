"""Tests for GTX parser, MyMemory fallback, offline errors, and dictionary parser."""

from pathlib import Path
from unittest.mock import MagicMock

import requests

from app.db import CacheDB
from app.dictionary import parse_dictionary_response
from app.translator import (
    TranslatorService,
    parse_gtx_response,
    parse_mymemory_response,
)


def test_parse_gtx_response():
    payload = [
        [
            ["Salom ", "Hello ", None, None, 10],
            ["dunyo", "world", None, None, 10],
            [None, None, "Hello world", "Salom dunyo"],
        ],
        [
            ["interjection", ["salom", "assalomu alaykum"]],
            ["noun", ["salomlashish"]],
        ],
        "en",
    ]
    primary, alts, translit, detected = parse_gtx_response(payload)
    assert primary == "Salom dunyo"
    assert detected == "en"
    assert any("salom" in a.lower() for a in alts)
    assert "Hello world" in translit


def test_parse_mymemory_response():
    payload = {
        "responseStatus": 200,
        "responseData": {"translatedText": "Kitob"},
        "matches": [
            {"translation": "Kitob"},
            {"translation": "Asar"},
            {"translation": "Jild"},
        ],
    }
    primary, alts = parse_mymemory_response(payload)
    assert primary == "Kitob"
    assert alts == ["Asar", "Jild"]


def test_fallback_to_mymemory_when_gtx_fails(tmp_path: Path):
    cache = CacheDB(tmp_path / "cache.db")
    try:
        session = MagicMock()
        gtx_resp = MagicMock(status_code=429)
        mm_resp = MagicMock(status_code=200)
        mm_resp.json.return_value = {
            "responseStatus": 200,
            "responseData": {"translatedText": "Tez"},
            "matches": [{"translation": "Chaqqon"}],
        }
        session.get.side_effect = [gtx_resp, mm_resp]

        svc = TranslatorService(cache, session=session)
        res = svc.translate("fast", "en_uz", request_id=7)
        assert res.ok
        assert res.request_id == 7
        assert res.translation == "Tez"
        assert res.provider == "MyMemory"
        assert res.from_cache is False

        # Second lookup hits local cache instantly without network calls
        res_cached = svc.translate("fast", "en_uz", request_id=8)
        assert res_cached.ok
        assert res_cached.from_cache is True
        assert res_cached.translation == "Tez"
        assert session.get.call_count == 2
    finally:
        cache.close()


def test_offline_timeout_error_state(tmp_path: Path):
    cache = CacheDB(tmp_path / "cache.db")
    try:
        session = MagicMock()
        session.get.side_effect = requests.Timeout("timed out")
        svc = TranslatorService(cache, session=session)
        res = svc.translate("offlineword", "auto_uz", request_id=3)
        assert not res.ok
        assert res.error == "Internet aloqasi yo'q"
        assert res.request_id == 3
    finally:
        cache.close()


def test_parse_dictionary_response():
    payload = [
        {
            "word": "hello",
            "phonetic": "/həˈloʊ/",
            "phonetics": [
                {"text": "/həˈloʊ/", "audio": "https://example.com/hello.mp3"},
            ],
            "meanings": [
                {
                    "partOfSpeech": "interjection",
                    "definitions": [
                        {"definition": "A greeting.", "example": "Hello, how are you?"}
                    ],
                }
            ],
        }
    ]
    res = parse_dictionary_response(payload, "hello", request_id=9)
    assert res.ipa == "/həˈloʊ/"
    assert res.part_of_speech == "interjection"
    assert res.audio_url == "https://example.com/hello.mp3"
    assert res.example == "Hello, how are you?"
    assert res.request_id == 9
