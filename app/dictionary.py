"""Parallel dictionary enrichment worker client (dictionaryapi.dev)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Tuple
from urllib.parse import quote

import requests

from app.translator import REQUEST_TIMEOUT, create_http_session, strip_surrounding_punct

logger = logging.getLogger(__name__)

DICT_URL = "https://api.dictionaryapi.dev/api/v2/entries/en/{word}"


@dataclass
class DictionaryResult:
    request_id: int
    word: str
    ipa: str = ""
    part_of_speech: str = ""
    audio_url: str = ""
    example: str = ""

    @property
    def has_data(self) -> bool:
        return bool(self.ipa or self.audio_url or self.example)


def parse_dictionary_response(payload: object, word: str, request_id: int) -> DictionaryResult:
    """Parse dictionaryapi.dev JSON list into a concise DictionaryResult."""
    if not isinstance(payload, list) or not payload or not isinstance(payload[0], dict):
        return DictionaryResult(request_id=request_id, word=word)

    entry = payload[0]
    ipa = str(entry.get("phonetic") or "").strip()
    audio_url = ""
    phonetics = entry.get("phonetics")
    if isinstance(phonetics, list):
        for ph in phonetics:
            if not isinstance(ph, dict):
                continue
            if not ipa and ph.get("text"):
                ipa = str(ph["text"]).strip()
            aud = str(ph.get("audio") or "").strip()
            if aud and not audio_url:
                audio_url = aud

    part_of_speech = ""
    example = ""
    meanings = entry.get("meanings")
    if isinstance(meanings, list):
        for meaning in meanings:
            if not isinstance(meaning, dict):
                continue
            if not part_of_speech and meaning.get("partOfSpeech"):
                part_of_speech = str(meaning["partOfSpeech"]).strip()
            defs = meaning.get("definitions")
            if isinstance(defs, list):
                for definition in defs:
                    if isinstance(definition, dict) and definition.get("example"):
                        example = str(definition["example"]).strip()
                        break
            if example:
                break

    return DictionaryResult(
        request_id=request_id,
        word=word,
        ipa=ipa,
        part_of_speech=part_of_speech,
        audio_url=audio_url,
        example=example,
    )


class DictionaryService:
    """Fetches IPA, audio URL, part of speech, and one example sentence."""

    def __init__(
        self,
        session: requests.Session | None = None,
        timeout: Tuple[float, float] = REQUEST_TIMEOUT,
    ) -> None:
        self.session = session or create_http_session()
        self.timeout = timeout

    def lookup(self, word: str, request_id: int) -> DictionaryResult:
        clean = strip_surrounding_punct(word).lower()
        if not clean:
            return DictionaryResult(request_id=request_id, word=word)
        try:
            url = DICT_URL.format(word=quote(clean, safe=""))
            resp = self.session.get(url, timeout=self.timeout)
            if resp.status_code != 200:
                return DictionaryResult(request_id=request_id, word=clean)
            return parse_dictionary_response(resp.json(), clean, request_id)
        except Exception as exc:
            logger.debug("Dictionary lookup failed for %r: %s", clean, exc)
            return DictionaryResult(request_id=request_id, word=clean)

    def close(self) -> None:
        try:
            self.session.close()
        except Exception:
            pass
