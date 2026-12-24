"""Lazy native Windows 11 WinRT OCR engine with smart image preprocessing."""

from __future__ import annotations

import asyncio
import io
import logging
import re
from dataclasses import dataclass
from typing import Tuple

logger = logging.getLogger(__name__)

MIN_UPSCALE_HEIGHT = 120
MIN_UPSCALE_WIDTH = 300
BORDER_PADDING = 16


@dataclass
class OcrResult:
    request_id: int
    text: str = ""
    error: str = ""

    @property
    def ok(self) -> bool:
        return bool(self.text) and not self.error


def preprocess_image(img):
    """Upscale small screenshots 2x (LANCZOS) and add 16px border padding."""
    from PIL import Image, ImageOps

    if img.mode not in ("RGB", "RGBA", "L"):
        img = img.convert("RGB")
    elif img.mode == "RGBA":
        bg = Image.new("RGB", img.size, (255, 255, 255))
        bg.paste(img, mask=img.split()[3])
        img = bg
    elif img.mode == "L":
        img = img.convert("RGB")

    w, h = img.size
    if h < MIN_UPSCALE_HEIGHT or w < MIN_UPSCALE_WIDTH:
        img = img.resize((w * 2, h * 2), Image.Resampling.LANCZOS)

    # Sample top-left corner pixel so dark and light UI crops both get matching padding
    try:
        pad_color = img.getpixel((0, 0))
    except Exception:
        pad_color = (255, 255, 255)

    img = ImageOps.expand(img, border=BORDER_PADDING, fill=pad_color)
    return img


def clean_ocr_text(raw: str) -> str:
    """Join broken OCR line breaks inside sentences while preserving paragraph breaks."""
    if not raw:
        return ""
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    # Split on real paragraph breaks (blank lines)
    paragraphs = re.split(r"\n\s*\n+", text)
    cleaned_paragraphs: list[str] = []

    for para in paragraphs:
        lines = [line.strip() for line in para.split("\n") if line.strip()]
        if not lines:
            continue
        merged = lines[0]
        for nxt in lines[1:]:
            if merged.endswith("-") and len(merged) >= 2 and merged[-2].isalpha() and nxt[:1].islower():
                merged = merged[:-1] + nxt
            else:
                merged = f"{merged} {nxt}"
        merged = re.sub(r"[ \t]+", " ", merged).strip()
        if merged:
            cleaned_paragraphs.append(merged)

    return "\n\n".join(cleaned_paragraphs).strip()


def _create_winrt_ocr_engine():
    """Prefer en-US recognizer if globalization package is available, else user profile."""
    from winrt.windows.media.ocr import OcrEngine

    try:
        from winrt.windows.globalization import Language

        en_engine = OcrEngine.try_create_from_language(Language("en-US"))
        if en_engine is not None:
            return en_engine
    except Exception:
        pass

    return OcrEngine.try_create_from_user_profile_languages()


async def _run_winrt_ocr_bytes(png_bytes: bytes) -> Tuple[str, str]:
    """Run WinRT OCR on PNG bytes. Returns (extracted_text, error_message_uz)."""
    try:
        from winrt.windows.graphics.imaging import BitmapDecoder
        from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream
    except Exception as exc:
        logger.warning("WinRT OCR modules unavailable: %s", exc)
        return "", "Windows OCR til paketi topilmadi"

    engine = _create_winrt_ocr_engine()
    if engine is None:
        return "", "Windows OCR til paketi topilmadi"

    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream.get_output_stream_at(0))
    writer.write_bytes(png_bytes)
    await writer.store_async()
    await writer.flush_async()
    writer.detach_stream()

    decoder = await BitmapDecoder.create_async(stream)
    software_bitmap = await decoder.get_software_bitmap_async()
    result = await engine.recognize_async(software_bitmap)

    lines = [line.text for line in (result.lines or []) if getattr(line, "text", "").strip()]
    return "\n".join(lines).strip(), ""


def extract_text_from_image_bytes(image_bytes: bytes, request_id: int = 0) -> OcrResult:
    """Preprocess screenshot bytes and extract cleaned text via native Windows OCR."""
    if not image_bytes:
        return OcrResult(request_id=request_id, error="Rasmda matn topilmadi")

    try:
        from PIL import Image

        prepared = None
        buf = io.BytesIO()
        try:
            with Image.open(io.BytesIO(image_bytes)) as raw_img:
                prepared = preprocess_image(raw_img)
                prepared.save(buf, format="PNG")
                png_bytes = buf.getvalue()
        finally:
            if prepared is not None:
                prepared.close()
            buf.close()
    except Exception as exc:
        logger.warning("OCR image preprocessing failed: %s", exc)
        return OcrResult(request_id=request_id, error="Rasmda matn topilmadi")

    try:
        raw_text, err = asyncio.run(_run_winrt_ocr_bytes(png_bytes))
    except ImportError:
        return OcrResult(request_id=request_id, error="Windows OCR til paketi topilmadi")
    except Exception as exc:
        logger.warning("WinRT OCR execution failed: %s", exc)
        return OcrResult(request_id=request_id, error="Windows OCR til paketi topilmadi")

    if err:
        return OcrResult(request_id=request_id, error=err)

    cleaned = clean_ocr_text(raw_text)
    if not cleaned:
        return OcrResult(request_id=request_id, error="Rasmda matn topilmadi")
    return OcrResult(request_id=request_id, text=cleaned)
