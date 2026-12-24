"""Text hygiene helpers and ultra-fast Google GTX + MyMemory translation engine."""

from __future__ import annotations

import html
import logging
import re
import time
from dataclasses import dataclass, field
from typing import List, Tuple

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from app.db import CacheDB

logger = logging.getLogger(__name__)

MAX_TEXT_LEN = 1500
REQUEST_TIMEOUT: Tuple[float, float] = (1.5, 3.0)
GTX_COOLDOWN_SECONDS = 60.0


class GtxRateLimitError(RuntimeError):
    """Raised when Google GTX returns HTTP 429 Too Many Requests."""

GTX_URL = "https://translate.googleapis.com/translate_a/single"
MYMEMORY_URL = "https://api.mymemory.translated.net/get"

_SURROUNDING_PUNCT = " \t\r\n\"'“”‘’«».,!?;:()[]{}<>…—–-•|/\\`~*_"
_SINGLE_WORD_RE = re.compile(r"^[A-Za-z][A-Za-z'\-]{0,48}$")

# Strict local Uzbek language markers (<1ms, zero network)
_UZ_CYRILLIC_RE = re.compile(r"[ўқғҳ]", re.IGNORECASE)

# Strip common English contractions & possessive 's before checking Uzbek o'/g'
_EN_CONTRACTIONS_RE = re.compile(
    r"(?i)\b(?:"
    r"o['‘ʻ’`]clock|o['‘ʻ’`]neill|o['‘ʻ’`]er|"
    r"don['‘ʻ’`]t|won['‘ʻ’`]t|can['‘ʻ’`]t|didn['‘ʻ’`]t|doesn['‘ʻ’`]t|"
    r"isn['‘ʻ’`]t|aren['‘ʻ’`]t|wasn['‘ʻ’`]t|weren['‘ʻ’`]t|hasn['‘ʻ’`]t|"
    r"haven['‘ʻ’`]t|hadn['‘ʻ’`]t|wouldn['‘ʻ’`]t|couldn['‘ʻ’`]t|shouldn['‘ʻ’`]t|"
    r"mustn['‘ʻ’`]t|needn['‘ʻ’`]t|ain['‘ʻ’`]t|shan['‘ʻ’`]t|"
    r"it['‘ʻ’`]s|who['‘ʻ’`]s|that['‘ʻ’`]s|what['‘ʻ’`]s|there['‘ʻ’`]s|here['‘ʻ’`]s|"
    r"he['‘ʻ’`]s|she['‘ʻ’`]s|where['‘ʻ’`]s|when['‘ʻ’`]s|how['‘ʻ’`]s|why['‘ʻ’`]s|"
    r"let['‘ʻ’`]s|i['‘ʻ’`]m|i['‘ʻ’`]ve|i['‘ʻ’`]ll|i['‘ʻ’`]d|"
    r"you['‘ʻ’`]re|you['‘ʻ’`]ve|you['‘ʻ’`]ll|you['‘ʻ’`]d|"
    r"we['‘ʻ’`]re|we['‘ʻ’`]ve|we['‘ʻ’`]ll|we['‘ʻ’`]d|"
    r"they['‘ʻ’`]re|they['‘ʻ’`]ve|they['‘ʻ’`]ll|they['‘ʻ’`]d"
    r")\b"
)
_EN_POSSESSIVE_RE = re.compile(r"(?i)\b[a-z]+['‘ʻ’`]s\b")
# Word-internal Uzbek o'/g' followed by a Latin letter (never trailing possessive)
_UZ_APOS_WORD_RE = re.compile(r"(?i)(?:^|(?<=\s)|(?<=[^a-z]))(?:[a-z]*?(?:o|g)['‘ʻ’`][a-z]+)")
_UZ_UNAMBIGUOUS_WORDS_RE = re.compile(
    r"(?i)\b(?:"
    r"uchun|bilan|qanday|kerak|yoki|lekin|chunki|haqida|"
    r"menga|sizga|bizga|ularga|uning|bizning|sizning|"
    r"nima|emas|boshqa|hamma|juda|qilish|qilib|qildi|qildim|shunday|beradi|mumkin|"
    r"bo['‘ʻ’`]ladi|bo['‘ʻ’`]lsa|bo['‘ʻ’`]lish|bo['‘ʻ’`]lgan|yo['‘ʻ’`]q|"
    r"yaxshi|yomon|hozir|bugun|ertaga|kecha|barcha|"
    r"qachon|qayerda|nega|ekan|salom|qalay|ishlar|"
    r"tili|tilidan|tiliga|inglizcha|inglizchaga|o['‘ʻ’`]zbek|o['‘ʻ’`]zbekcha"
    r")\b"
)
_LATIN_LETTER_RE = re.compile(r"[A-Za-z]")


def is_likely_uzbek(text: str) -> bool:
    """Strict local Uzbek detector (<1ms, zero English false positives).

    Classifies as Uzbek ONLY when:
      (a) text contains Uzbek Cyrillic characters (ў, қ, ғ, ҳ), OR
      (b) text contains at least TWO distinct unambiguous Uzbek words, OR
      (c) a single word explicitly contains Uzbek o'/g' (excluding English
          contractions like o'clock, who's, don't, dog's, blog's, etc.).
    """
    if not text:
        return False
    # (a) Uzbek Cyrillic is definitive
    if _UZ_CYRILLIC_RE.search(text):
        return True

    # Strip English contractions and possessive 's first
    scrubbed = _EN_CONTRACTIONS_RE.sub(" ", text)
    scrubbed = _EN_POSSESSIVE_RE.sub(" ", scrubbed)

    # (b) At least TWO distinct strict whole-word unambiguous Uzbek tokens
    matches = {m.group(0).lower() for m in _UZ_UNAMBIGUOUS_WORDS_RE.finditer(scrubbed)}
    if len(matches) >= 2:
        return True

    # (c) Single word explicitly containing Uzbek o'/g' (e.g. "o'zbek", "g'oya", "to'g'ri")
    tokens = [tok for tok in strip_surrounding_punct(scrubbed).split() if tok]
    if len(tokens) == 1 and _UZ_APOS_WORD_RE.search(tokens[0]):
        return True

    return False


def format_direction_badge(resolved_direction: str, detected_lang: str = "") -> str:
    """Format compact popup direction badge, e.g. 'EN → UZ', 'UZ → EN', 'RU → UZ'."""
    if resolved_direction == "uz_en":
        return "UZ → EN"
    if resolved_direction and "_" in resolved_direction:
        src, dst = resolved_direction.split("_", 1)
        if src == "auto":
            src = (detected_lang or "auto").lower()
        return f"{src.upper()} → {dst.upper()}"
    if detected_lang:
        return f"{detected_lang.upper()} → UZ"
    return "EN → UZ"


def normalize_text(text: str) -> str:
    """Collapse internal horizontal whitespace while preserving intentional newlines."""
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [" ".join(line.split()) for line in text.split("\n")]
    return "\n".join(line for line in lines if line).strip()


def strip_surrounding_punct(text: str) -> str:
    """Strip surrounding punctuation/quotes/brackets from a word or short phrase."""
    if not text:
        return ""
    return text.strip(_SURROUNDING_PUNCT).strip()


def escape_html(text: str) -> str:
    """Safely escape HTML characters so code snippets never break Qt rich-text labels."""
    if not text:
        return ""
    return html.escape(text, quote=True)


def truncate_text(text: str, max_len: int = MAX_TEXT_LEN) -> Tuple[str, bool]:
    """Truncate text cleanly to max_len characters. Returns (text, was_truncated)."""
    if len(text) <= max_len:
        return text, False
    cut = text[:max_len]
    # Prefer cutting at a word boundary if reasonably close to the end
    last_space = cut.rfind(" ")
    if last_space > int(max_len * 0.8):
        cut = cut[:last_space]
    return cut.rstrip(), True


def is_single_word(text: str) -> bool:
    """Return True if text (after stripping surrounding punctuation) is a single English word."""
    cleaned = strip_surrounding_punct(text)
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return False
    return bool(_SINGLE_WORD_RE.match(cleaned))


def direction_to_langs(direction: str) -> Tuple[str, str]:
    if direction == "en_uz":
        return "en", "uz"
    if direction == "uz_en":
        return "uz", "en"
    return "auto", "uz"


def create_http_session() -> requests.Session:
    """Create a persistent requests.Session with pooling & 1 fast connect retry."""
    session = requests.Session()
    retry = Retry(
        total=1,
        connect=1,
        read=0,
        status=0,
        backoff_factor=0.1,
        raise_on_status=False,
    )
    adapter = HTTPAdapter(pool_connections=4, pool_maxsize=8, max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update({"User-Agent": "QuickVocab/1.0 (Windows NT 10.0)"})
    return session


@dataclass
class TranslationResult:
    request_id: int
    source_text: str
    translation: str = ""
    alternatives: List[str] = field(default_factory=list)
    transliteration: str = ""
    detected_lang: str = ""
    resolved_direction: str = ""
    provider: str = ""
    from_cache: bool = False
    truncated: bool = False
    error: str = ""

    @property
    def ok(self) -> bool:
        return bool(self.translation) and not self.error


def parse_gtx_response(payload: object) -> Tuple[str, List[str], str, str]:
    """Parse Google Translate GTX JSON response.

    Returns (primary_translation, alternatives, transliteration, detected_lang).
    Raises ValueError on unexpected payload structure.
    """
    if not isinstance(payload, list) or not payload or not isinstance(payload[0], list):
        raise ValueError("Invalid GTX JSON structure")

    segments: list[str] = []
    translit_parts: list[str] = []
    for item in payload[0]:
        if not isinstance(item, list) or not item:
            continue
        if isinstance(item[0], str):
            segments.append(item[0])
        elif len(item) >= 4 and isinstance(item[3], str) and not segments:
            translit_parts.append(item[3])
        # Google often puts transliteration on the trailing entry [None, None, src_rm, dst_rm]
        if len(item) >= 4 and item[0] is None and isinstance(item[2], str) and item[2]:
            translit_parts.append(item[2])
        elif len(item) >= 4 and item[0] is None and isinstance(item[3], str) and item[3]:
            translit_parts.append(item[3])

    primary = "".join(segments).strip()
    if not primary:
        raise ValueError("Empty GTX translation")

    alternatives: list[str] = []
    seen = {primary.lower()}
    if len(payload) > 1 and isinstance(payload[1], list):
        for group in payload[1]:
            if not isinstance(group, list) or len(group) < 2:
                continue
            pos = group[0] if isinstance(group[0], str) else ""
            terms = group[1] if isinstance(group[1], list) else []
            for term in terms[:4]:
                if isinstance(term, str):
                    t_clean = term.strip()
                    if t_clean and t_clean.lower() not in seen:
                        seen.add(t_clean.lower())
                        label = f"{pos}: {t_clean}" if pos else t_clean
                        alternatives.append(label)
                        if len(alternatives) >= 8:
                            break
            if len(alternatives) >= 8:
                break

    detected_lang = ""
    if len(payload) > 2 and isinstance(payload[2], str):
        detected_lang = payload[2]

    transliteration = " ".join(p.strip() for p in translit_parts if p.strip()).strip()
    return primary, alternatives, transliteration, detected_lang


def parse_mymemory_response(payload: object) -> Tuple[str, List[str]]:
    """Parse MyMemory JSON response. Returns (translation, alternatives)."""
    if not isinstance(payload, dict):
        raise ValueError("Invalid MyMemory JSON structure")
    status = payload.get("responseStatus")
    if status not in (200, "200", None):
        raise ValueError(f"MyMemory non-200 status: {status}")
    resp_data = payload.get("responseData")
    if not isinstance(resp_data, dict):
        raise ValueError("Missing responseData")
    primary = str(resp_data.get("translatedText") or "").strip()
    if not primary:
        raise ValueError("Empty MyMemory translation")

    alternatives: list[str] = []
    seen = {primary.lower()}
    matches = payload.get("matches")
    if isinstance(matches, list):
        for match in matches[:6]:
            if not isinstance(match, dict):
                continue
            cand = str(match.get("translation") or "").strip()
            if cand and cand.lower() not in seen:
                seen.add(cand.lower())
                alternatives.append(cand)
                if len(alternatives) >= 5:
                    break
    return primary, alternatives


class TranslatorService:
    """Translation coordinator: SQLite LRU cache -> Google GTX -> MyMemory fallback."""

    def __init__(
        self,
        cache: CacheDB,
        session: requests.Session | None = None,
        timeout: Tuple[float, float] = REQUEST_TIMEOUT,
    ) -> None:
        self.cache = cache
        self.session = session or create_http_session()
        self.timeout = timeout
        self._gtx_cooldown_until: float = 0.0

    def _translate_pair(
        self,
        query_text: str,
        src_lang: str,
        dst_lang: str,
        cache_dir: str,
        request_id: int,
        was_truncated: bool,
        allow_cache_write: bool = True,
        bypass_cache: bool = False,
    ) -> TranslationResult:
        # 1. Instant local SQLite LRU cache lookup keyed by resolved direction
        if not bypass_cache:
            cached = self.cache.get(query_text, cache_dir)
            if cached is not None:
                resolved = f"{cached.detected_lang}_{dst_lang}" if cached.detected_lang else cache_dir
                if cache_dir == "uz_en":
                    resolved = "uz_en"
                return TranslationResult(
                    request_id=request_id,
                    source_text=query_text,
                    translation=cached.translation,
                    alternatives=cached.alternatives,
                    transliteration=cached.transliteration,
                    detected_lang=cached.detected_lang,
                    resolved_direction=resolved,
                    provider=cached.provider,
                    from_cache=True,
                    truncated=was_truncated,
                )

        # 2. Primary: Google Translate GTX (skipped during HTTP 429 cooldown)
        if time.monotonic() >= self._gtx_cooldown_until:
            try:
                primary, alts, translit, detected = self._call_gtx(query_text, src_lang, dst_lang)
                resolved_src = (detected or ("en" if src_lang == "auto" else src_lang)).lower()
                resolved_dir = f"{resolved_src}_{dst_lang}"
                store_dir = cache_dir if cache_dir in ("en_uz", "uz_en") else resolved_dir
                # Never cache poisoned en_uz(uz) or suspiciously unchanged Latin->en rows
                unchanged_latin = (
                    dst_lang == "en"
                    and normalize_text(primary).lower() == normalize_text(query_text).lower()
                    and bool(_LATIN_LETTER_RE.search(query_text))
                    and not bool(_UZ_CYRILLIC_RE.search(query_text))
                )
                if allow_cache_write and not (dst_lang == "uz" and resolved_src == "uz") and not unchanged_latin:
                    self.cache.put(
                        source_text=query_text,
                        direction=store_dir,
                        translation=primary,
                        alternatives=alts,
                        transliteration=translit,
                        detected_lang=resolved_src,
                        provider="Google",
                    )
                return TranslationResult(
                    request_id=request_id,
                    source_text=query_text,
                    translation=primary,
                    alternatives=alts,
                    transliteration=translit,
                    detected_lang=resolved_src,
                    resolved_direction=resolved_dir,
                    provider="Google",
                    from_cache=False,
                    truncated=was_truncated,
                )
            except GtxRateLimitError:
                self._gtx_cooldown_until = time.monotonic() + GTX_COOLDOWN_SECONDS
                logger.warning(
                    "Google GTX HTTP 429 — entering %.0fs cooldown, routing to MyMemory.",
                    GTX_COOLDOWN_SECONDS,
                )
            except Exception as gtx_exc:
                logger.warning("Google GTX failed, falling back to MyMemory: %s", gtx_exc)

        # 3. Fallback: MyMemory API (never pass 'auto')
        try:
            mm_src = "en" if src_lang == "auto" or len(src_lang) != 2 else src_lang
            mm_dst = "uz" if dst_lang == "auto" or len(dst_lang) != 2 else dst_lang
            primary, alts = self._call_mymemory(query_text, mm_src, mm_dst)
            resolved_dir = f"{mm_src}_{mm_dst}"
            store_dir = cache_dir if cache_dir in ("en_uz", "uz_en") else resolved_dir
            if allow_cache_write:
                self.cache.put(
                    source_text=query_text,
                    direction=store_dir,
                    translation=primary,
                    alternatives=alts,
                    transliteration="",
                    detected_lang=mm_src,
                    provider="MyMemory",
                )
            return TranslationResult(
                request_id=request_id,
                source_text=query_text,
                translation=primary,
                alternatives=alts,
                detected_lang=mm_src,
                resolved_direction=resolved_dir,
                provider="MyMemory",
                from_cache=False,
                truncated=was_truncated,
            )
        except Exception as mm_exc:
            logger.warning("MyMemory fallback failed: %s", mm_exc)
            return TranslationResult(
                request_id=request_id,
                source_text=query_text,
                truncated=was_truncated,
                error="Internet aloqasi yo'q",
            )

    def _guard_english_identity(
        self,
        res: TranslationResult,
        query_text: str,
        request_id: int,
        was_truncated: bool,
    ) -> TranslationResult:
        """HARD SAFETY GUARD: if dst=='en' returned unchanged Latin text, retry as en->uz."""
        if not res.ok:
            return res
        dst = res.resolved_direction.split("_", 1)[1] if "_" in res.resolved_direction else ""
        if dst != "en":
            return res
        same_text = normalize_text(res.translation).lower() == normalize_text(query_text).lower()
        has_uz_cyr = bool(_UZ_CYRILLIC_RE.search(query_text))
        has_latin = bool(_LATIN_LETTER_RE.search(query_text))
        if same_text and has_latin and not has_uz_cyr:
            logger.info("Identity guard triggered (en==en) -> retrying as en->uz")
            return self._translate_pair(
                query_text,
                "en",
                "uz",
                "en_uz",
                request_id,
                was_truncated,
                allow_cache_write=True,
                bypass_cache=True,
            )
        return res

    def translate(self, raw_text: str, direction: str, request_id: int) -> TranslationResult:
        cleaned = normalize_text(raw_text)
        if not cleaned:
            return TranslationResult(
                request_id=request_id,
                source_text="",
                error="Matn belgilanmadi",
            )

        cleaned, was_truncated = truncate_text(cleaned, MAX_TEXT_LEN)
        query_text = strip_surrounding_punct(cleaned) if is_single_word(cleaned) else cleaned

        # Smart Bidirectional Auto-Translation (EN <-> UZ)
        if direction == "smart_en_uz":
            if is_likely_uzbek(query_text):
                res = self._translate_pair(
                    query_text, "uz", "en", "uz_en", request_id, was_truncated
                )
                return self._guard_english_identity(res, query_text, request_id, was_truncated)

            # Query auto->uz FIRST; never poison en_uz cache if GTX detects 'uz'
            res = self._translate_pair(
                query_text, "auto", "uz", "en_uz", request_id, was_truncated
            )
            if res.ok and res.detected_lang.lower() == "uz":
                uz_res = self._translate_pair(
                    query_text, "uz", "en", "uz_en", request_id, was_truncated
                )
                return self._guard_english_identity(uz_res, query_text, request_id, was_truncated)
            return res

        src_lang, dst_lang = direction_to_langs(direction)
        res = self._translate_pair(
            query_text, src_lang, dst_lang, direction, request_id, was_truncated
        )
        return self._guard_english_identity(res, query_text, request_id, was_truncated)

    def _call_gtx(self, text: str, src: str, dst: str) -> Tuple[str, List[str], str, str]:
        params = [
            ("client", "gtx"),
            ("sl", src),
            ("tl", dst),
            ("dt", "t"),
            ("dt", "bd"),
            ("dt", "rm"),
            ("q", text),
        ]
        resp = self.session.get(GTX_URL, params=params, timeout=self.timeout)
        if resp.status_code == 429:
            raise GtxRateLimitError("GTX HTTP 429")
        if resp.status_code != 200:
            raise RuntimeError(f"GTX HTTP {resp.status_code}")
        data = resp.json()
        return parse_gtx_response(data)

    def _call_mymemory(self, text: str, src: str, dst: str) -> Tuple[str, List[str]]:
        safe_src = "en" if not src or src == "auto" or len(src) != 2 else src.lower()
        safe_dst = "uz" if not dst or dst == "auto" or len(dst) != 2 else dst.lower()
        params = {"q": text, "langpair": f"{safe_src}|{safe_dst}"}
        resp = self.session.get(MYMEMORY_URL, params=params, timeout=self.timeout)
        if resp.status_code != 200:
            raise RuntimeError(f"MyMemory HTTP {resp.status_code}")
        data = resp.json()
        return parse_mymemory_response(data)

    def close(self) -> None:
        try:
            self.session.close()
        except Exception:
            pass
