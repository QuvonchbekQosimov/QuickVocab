"""Lazy audio player with %TEMP%\\QuickVocab\\audio cache and 20 MB auto-pruning."""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
from pathlib import Path

from PyQt6.QtCore import QUrl

logger = logging.getLogger(__name__)

MAX_CACHE_BYTES = 20 * 1024 * 1024  # 20 MB


def get_audio_cache_dir() -> Path:
    base = Path(tempfile.gettempdir()) / "QuickVocab" / "audio"
    base.mkdir(parents=True, exist_ok=True)
    return base


def audio_cache_path(url: str) -> Path:
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()
    return get_audio_cache_dir() / f"{digest}.mp3"


def prune_audio_cache(cache_dir: Path | None = None, max_bytes: int = MAX_CACHE_BYTES) -> int:
    """Remove oldest audio files when total size exceeds max_bytes. Returns deleted count."""
    directory = Path(cache_dir) if cache_dir is not None else get_audio_cache_dir()
    if not directory.exists():
        return 0
    files = []
    total = 0
    for p in directory.iterdir():
        if p.is_file():
            try:
                st = p.stat()
                files.append((st.st_mtime, st.st_size, p))
                total += st.st_size
            except OSError:
                pass
    if total <= max_bytes:
        return 0
    files.sort(key=lambda item: item[0])  # oldest first
    removed = 0
    for _, size, path in files:
        if total <= max_bytes:
            break
        try:
            path.unlink()
            total -= size
            removed += 1
        except OSError:
            pass
    return removed


class AudioPlayer:
    """Lazy wrapper around QMediaPlayer + QAudioOutput (zero idle RAM)."""

    def __init__(self) -> None:
        self._player = None
        self._output = None
        self._available = True

    def _ensure_player(self) -> bool:
        if not self._available:
            return False
        if self._player is not None:
            return True
        try:
            from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer

            self._output = QAudioOutput()
            self._output.setVolume(0.9)
            self._player = QMediaPlayer()
            self._player.setAudioOutput(self._output)
            return True
        except Exception as exc:
            logger.warning("QtMultimedia unavailable, disabling audio: %s", exc)
            self._available = False
            return False

    @property
    def is_available(self) -> bool:
        return self._available

    def play_file(self, file_path: Path | str) -> bool:
        path = Path(file_path)
        if not path.exists() or path.stat().st_size == 0:
            return False
        if not self._ensure_player():
            return False
        try:
            os.utime(path, None)  # bump mtime for LRU pruning
        except OSError:
            pass
        try:
            self._player.stop()
            self._player.setSource(QUrl.fromLocalFile(str(path)))
            self._player.play()
            return True
        except Exception as exc:
            logger.warning("Audio playback error: %s", exc)
            return False

    def stop(self) -> None:
        if self._player is not None:
            try:
                self._player.stop()
            except Exception:
                pass
