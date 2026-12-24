"""QuickVocab entry point: single instance, crash shield, and event-driven controller."""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
from collections import deque
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Deque, Optional

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, pyqtSignal
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import QApplication

from app.audio import AudioPlayer, audio_cache_path, prune_audio_cache
from app.clipboard_win32 import (
    capture_selection,
    replace_selection_with_text,
    set_clipboard_text,
)
from app.db import CacheDB, VocabDB
from app.dictionary import DictionaryResult, DictionaryService
from app.hotkey import HotkeyManager
from app.settings import (
    AppSettings,
    SettingsManager,
    get_app_data_dir,
    set_autostart,
    sync_frozen_autostart,
)
from app.theme import ThemePalette, get_palette
from app.tray import TrayController
from app.translator import (
    MAX_TEXT_LEN,
    REQUEST_TIMEOUT,
    TranslationResult,
    TranslatorService,
    create_http_session,
    is_likely_uzbek,
    is_single_word,
    strip_surrounding_punct,
)
from app.ui_popup import PopupWindow, StatusPill

logger = logging.getLogger("quickvocab")

SINGLE_INSTANCE_MUTEX = "Local\\QuickVocab_SingleInstance_Mutex_v1"
IPC_SERVER_NAME = "QuickVocab_IPC_v1"


def normalize_vocab_pair(
    source_text: str, translation: str, resolved_direction: str
) -> tuple[str, str]:
    """Ensure Vocab stores English word in `word` and Uzbek meaning in `translation`."""
    if resolved_direction == "uz_en":
        return translation.strip(), source_text.strip()
    return source_text.strip(), translation.strip()


def resource_path(relative_path: str) -> Path:
    """Resolve resource path cleanly for both source and PyInstaller --onefile builds."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / relative_path


def install_crash_shield(log_path: Path | None = None) -> Path:
    """Install rotating file logger and global sys/threading excepthooks."""
    target = Path(log_path) if log_path is not None else get_app_data_dir() / "app.log"
    target.parent.mkdir(parents=True, exist_ok=True)

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    if not any(isinstance(h, RotatingFileHandler) for h in root_logger.handlers):
        handler = RotatingFileHandler(
            str(target),
            maxBytes=1_000_000,
            backupCount=2,
            encoding="utf-8",
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )
        root_logger.addHandler(handler)

    def _sys_hook(exc_type, exc_value, exc_tb):
        logger.critical("Unhandled exception", exc_info=(exc_type, exc_value, exc_tb))

    def _thread_hook(args: threading.ExceptHookArgs):
        logger.critical(
            "Unhandled thread exception (%s)",
            args.thread.name if args.thread else "unknown",
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    sys.excepthook = _sys_hook
    threading.excepthook = _thread_hook
    return target


class SingleInstanceGuard:
    """Enforce single instance using Win32 CreateMutexW + QLocalServer."""

    def __init__(self) -> None:
        self._mutex_handle = None
        self._server: Optional[QLocalServer] = None

    def acquire(self) -> bool:
        if sys.platform == "win32":
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
            kernel32.CreateMutexW.restype = ctypes.c_void_p
            handle = kernel32.CreateMutexW(None, False, SINGLE_INSTANCE_MUTEX)
            err = ctypes.get_last_error()
            self._mutex_handle = handle
            if err == 183:  # ERROR_ALREADY_EXISTS
                return False
            return bool(handle)
        return True

    def notify_existing(self) -> None:
        sock = QLocalSocket()
        sock.connectToServer(IPC_SERVER_NAME)
        if sock.waitForConnected(400):
            sock.write(b"FOCUS_VOCAB\n")
            sock.flush()
            sock.waitForBytesWritten(300)
            sock.disconnectFromServer()

    def start_server(self, on_focus_vocab) -> None:
        QLocalServer.removeServer(IPC_SERVER_NAME)
        self._server = QLocalServer()
        self._server.listen(IPC_SERVER_NAME)

        def _on_new_conn():
            conn = self._server.nextPendingConnection() if self._server else None
            if conn is None:
                return
            conn.readyRead.connect(lambda: (conn.readAll(), on_focus_vocab(), conn.close()))

        self._server.newConnection.connect(_on_new_conn)

    def release(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
        if sys.platform == "win32" and self._mutex_handle:
            try:
                k32 = ctypes.WinDLL("kernel32")
                k32.CloseHandle.argtypes = [ctypes.c_void_p]
                k32.CloseHandle.restype = ctypes.c_bool
                k32.CloseHandle(self._mutex_handle)
            except Exception:
                pass
            self._mutex_handle = None


class HistoryBuffer:
    """Lightweight in-memory ring buffer of last N completed translations."""

    def __init__(self, maxlen: int = 20) -> None:
        self._items: Deque[TranslationResult] = deque(maxlen=maxlen)

    def push(self, result: TranslationResult) -> None:
        if not result.ok:
            return
        if self._items:
            top = self._items[0]
            if (
                top.source_text == result.source_text
                and top.translation == result.translation
                and top.resolved_direction == result.resolved_direction
            ):
                return
        self._items.appendleft(result)

    def snapshot(self) -> list[TranslationResult]:
        return list(self._items)


class _WorkerSignals(QObject):
    captured = pyqtSignal(int, object)
    replace_done = pyqtSignal(int, bool, str)
    history_record = pyqtSignal(object)
    ocr_done = pyqtSignal(object)
    translated = pyqtSignal(object)
    spotlight_translated = pyqtSignal(object)
    enriched = pyqtSignal(object)
    audio_ready = pyqtSignal(str)


class _FuncWorker(QRunnable):
    def __init__(self, fn) -> None:
        super().__init__()
        self._fn = fn
        self.setAutoDelete(True)

    def run(self) -> None:
        try:
            self._fn()
        except Exception as exc:
            logger.exception("Worker error: %s", exc)


class AppController(QObject):
    """Main event-driven coordinator keeping idle RAM <65 MB and idle CPU at 0.0%."""

    def __init__(self, app: QApplication) -> None:
        super().__init__()
        self._app = app
        self._pool = QThreadPool.globalInstance()
        self._request_id = 0

        # Persistent core services
        self._settings_mgr = SettingsManager()
        self._palette: ThemePalette = get_palette(self._settings_mgr.settings.theme)
        self._history = HistoryBuffer(maxlen=20)
        self._cache_db = CacheDB()
        self._vocab_db = VocabDB()
        self._http_session = create_http_session()
        self._translator = TranslatorService(self._cache_db, session=self._http_session)
        self._dictionary = DictionaryService(session=self._http_session)

        # Signals bridge for QThreadPool workers (explicit QueuedConnection for thread safety)
        self._signals = _WorkerSignals()
        qconn = Qt.ConnectionType.QueuedConnection
        self._signals.captured.connect(self._on_captured, qconn)
        self._signals.replace_done.connect(self._on_replace_done, qconn)
        self._signals.history_record.connect(self._history.push, qconn)
        self._signals.ocr_done.connect(self._on_ocr_done, qconn)
        self._signals.translated.connect(self._on_translated, qconn)
        self._signals.spotlight_translated.connect(self._on_spotlight_translated, qconn)
        self._signals.enriched.connect(self._on_enriched, qconn)
        self._signals.audio_ready.connect(self._on_audio_ready, qconn)

        # Single reused popup + status pill
        self._popup = PopupWindow(palette=self._palette)
        self._popup.retryRequested.connect(self._start_translation)
        self._popup.copyRequested.connect(set_clipboard_text)
        self._popup.saveToggled.connect(self._on_save_toggled)
        self._popup.audioRequested.connect(self._on_audio_requested)
        self._status_pill = StatusPill(palette=self._palette)

        # Lazy-instantiated heavy windows & media player
        self._vocab_window = None
        self._settings_window = None
        self._snipper = None
        self._spotlight = None
        self._spotlight_req_id = 0
        self._audio_player: Optional[AudioPlayer] = None

        # Hotkey + Tray
        self._hotkeys = HotkeyManager(self)
        self._hotkeys.install_filter(self._app)
        self._hotkeys.triggered.connect(self._on_hotkey_triggered)

        self._tray = TrayController(palette=self._palette, parent=self)
        self._tray.openVocabRequested.connect(self.show_vocab)
        self._tray.openSettingsRequested.connect(self.show_settings)
        self._tray.pauseToggled.connect(self._hotkeys.set_paused)
        self._tray.quitRequested.connect(self.shutdown)
        self._hotkeys.taskbarCreated.connect(self._tray.reshow)
        self._tray.show()

        self._apply_startup_settings()

        # Lightweight 5-minute watchdog keeps hotkeys, LL hook, and autostart resilient (0% idle CPU)
        self._watchdog_timer = QTimer(self)
        self._watchdog_timer.setInterval(5 * 60 * 1000)
        self._watchdog_timer.timeout.connect(self._on_watchdog_tick)
        self._watchdog_timer.start()

    def _on_watchdog_tick(self) -> None:
        try:
            self._hotkeys.ensure_alive()
            sync_frozen_autostart(self._settings_mgr.settings.start_with_windows)
        except Exception as exc:
            logger.warning("Watchdog tick error: %s", exc)

    def _apply_startup_settings(self) -> None:
        cfg = self._settings_mgr.settings
        pairs = (
            ("translate", cfg.hotkey),
            ("snip", cfg.snip_hotkey),
            ("replace", cfg.replace_hotkey),
            ("spotlight", cfg.spotlight_hotkey),
        )
        errors: list[str] = []
        for action, combo in pairs:
            ok, err = self._hotkeys.register(combo, action=action)
            if ok:
                logger.info("Hotkey registered: %s=%s", action, combo)
            else:
                logger.warning("Hotkey failed: %s=%s -> %s", action, combo, err)
                errors.append(err)
        if errors:
            self._tray.notify("QuickVocab — Tugma band", errors[0], warning=True)
        self._hotkeys.set_double_ctrl_c(cfg.double_ctrl_c)
        sync_frozen_autostart(cfg.start_with_windows)

    def _on_hotkey_triggered(self, source: str) -> None:
        if source == "snip":
            self._open_snipper()
            return
        if source == "spotlight":
            self._open_spotlight()
            return
        if source == "replace":
            self._start_replace_in_place()
            return

        self._request_id += 1
        req_id = self._request_id
        allow_ocr = self._settings_mgr.settings.screenshot_ocr

        def _capture_task():
            res = capture_selection(allow_image_fallback=allow_ocr)
            self._signals.captured.emit(req_id, res)

        self._pool.start(_FuncWorker(_capture_task))

    def _open_snipper(self) -> None:
        if self._snipper is None:
            from app.ui_snipper import SnipOverlay

            self._snipper = SnipOverlay()
            self._snipper.regionCaptured.connect(self._on_snip_captured)
        self._snipper.start()

    def _on_snip_captured(self, png_bytes: bytes) -> None:
        self._request_id += 1
        req_id = self._request_id
        self._popup.show_ocr_loading()

        def _ocr_task():
            from app.ocr import extract_text_from_image_bytes

            ocr_res = extract_text_from_image_bytes(png_bytes, request_id=req_id)
            self._signals.ocr_done.emit(ocr_res)

        self._pool.start(_FuncWorker(_ocr_task))

    def _apply_theme(self, theme_mode: str) -> None:
        self._palette = get_palette(theme_mode)
        self._popup.apply_theme(self._palette)
        self._status_pill.apply_theme(self._palette)
        self._tray.apply_theme(self._palette)
        if self._spotlight is not None:
            self._spotlight.apply_theme(self._palette)
        if self._vocab_window is not None:
            self._vocab_window.apply_theme(self._palette)
        if self._settings_window is not None:
            self._settings_window.apply_theme(self._palette)

    def _open_spotlight(self) -> None:
        if self._spotlight is None:
            from app.ui_spotlight import SpotlightBar

            self._spotlight = SpotlightBar(palette=self._palette)
            self._spotlight.translateRequested.connect(self._on_spotlight_translate)
            self._spotlight.copyRequested.connect(set_clipboard_text)
            self._spotlight.saveToggled.connect(self._on_spotlight_save_toggled)
            self._spotlight.savedStateCheckRequested.connect(self._on_spotlight_check_saved)
        self._spotlight.set_history(self._history.snapshot())
        self._spotlight.open_bar()

    def _on_spotlight_check_saved(self, source_text: str) -> None:
        if self._spotlight is None:
            return
        self._spotlight.set_saved_state(self._vocab_db.exists(source_text))

    def _on_spotlight_translate(self, text: str) -> None:
        self._spotlight_req_id += 1
        req_id = self._spotlight_req_id
        direction = self._settings_mgr.settings.direction

        def _task():
            res = self._translator.translate(text, direction, req_id)
            self._signals.spotlight_translated.emit(res)

        self._pool.start(_FuncWorker(_task))

    def _on_spotlight_translated(self, result: TranslationResult) -> None:
        if result.ok:
            self._history.push(result)
        if self._spotlight is None or not self._spotlight.isVisible():
            return
        if result.request_id != self._spotlight_req_id:
            return
        norm_src, _ = normalize_vocab_pair(
            result.source_text, result.translation, result.resolved_direction
        )
        is_saved = self._vocab_db.exists(norm_src) if result.ok else False
        self._spotlight.apply_translation(result, is_saved=is_saved)

    def _on_spotlight_save_toggled(self, payload: dict) -> None:
        raw_src = str(payload.get("source_text") or "")
        raw_tr = str(payload.get("translation") or "")
        resolved_dir = str(payload.get("resolved_direction") or payload.get("direction") or "en_uz")
        if not raw_src:
            return
        src, tr = normalize_vocab_pair(raw_src, raw_tr, resolved_dir)
        if payload.get("currently_saved"):
            self._vocab_db.delete_by_source(src)
            if self._spotlight is not None:
                self._spotlight.set_saved_state(False)
        else:
            self._vocab_db.add_entry(
                source_text=src,
                translation=tr,
                direction="en_uz" if resolved_dir == "uz_en" else resolved_dir,
            )
            if self._spotlight is not None:
                self._spotlight.set_saved_state(True)
        if self._vocab_window is not None and self._vocab_window.isVisible():
            self._vocab_window.refresh()

    def _start_replace_in_place(self) -> None:
        self._request_id += 1
        req_id = self._request_id
        direction = self._settings_mgr.settings.direction

        def _replace_task():
            cap = capture_selection(allow_image_fallback=False)
            if cap.status != "ok" or not cap.text.strip():
                self._signals.replace_done.emit(req_id, False, "Matn belgilanmadi")
                return
            if len(cap.text) > MAX_TEXT_LEN:
                self._signals.replace_done.emit(
                    req_id, False, "Matn juda uzun (>1500 belgi)"
                )
                return
            res = self._translator.translate(cap.text, direction, req_id)
            if not res.ok:
                self._signals.replace_done.emit(
                    req_id, False, res.error or "Tarjima xatosi"
                )
                return
            self._signals.history_record.emit(res)
            paste_text = res.translation
            if not cap.text.endswith(("\n", "\r")):
                paste_text = paste_text.rstrip("\r\n")
            pasted = replace_selection_with_text(paste_text)
            if not pasted:
                self._signals.replace_done.emit(req_id, False, "Almashtirib bo'lmadi")
                return
            self._signals.replace_done.emit(req_id, True, "")

        self._pool.start(_FuncWorker(_replace_task))

    def _on_replace_done(self, req_id: int, ok: bool, msg: str) -> None:
        if req_id != self._request_id:
            return
        if not ok and msg:
            self._status_pill.show_message(msg, 1500)

    def _on_captured(self, req_id: int, capture_result) -> None:
        # Discard stale captures
        if req_id != self._request_id:
            return
        if capture_result.status == "image" and capture_result.image_bytes:
            self._popup.show_ocr_loading()
            img_bytes = capture_result.image_bytes

            def _ocr_task():
                from app.ocr import extract_text_from_image_bytes

                ocr_res = extract_text_from_image_bytes(img_bytes, request_id=req_id)
                self._signals.ocr_done.emit(ocr_res)

            self._pool.start(_FuncWorker(_ocr_task))
            return

        if capture_result.status != "ok" or not capture_result.text.strip():
            if self._settings_mgr.settings.show_empty_notice:
                self._status_pill.show_message("Matn belgilanmadi", 1200)
            return
        self._start_translation(capture_result.text, req_id=req_id, is_ocr=False)

    def _on_ocr_done(self, ocr_result) -> None:
        # Discard stale OCR results or results after user dismissed popup
        if ocr_result.request_id != self._request_id or not self._popup.isVisible():
            return
        if not ocr_result.ok:
            self._popup.show_ocr_error(ocr_result.error or "Rasmda matn topilmadi")
            return
        self._start_translation(ocr_result.text, req_id=ocr_result.request_id, is_ocr=True)

    def _start_translation(
        self, text: str, req_id: Optional[int] = None, is_ocr: bool = False
    ) -> None:
        if req_id is None:
            self._request_id += 1
            req_id = self._request_id
        direction = self._settings_mgr.settings.direction

        # Show popup IMMEDIATELY (<30ms) with shimmer
        self._popup.show_loading(text, direction, is_ocr=is_ocr)

        # Primary translation worker
        def _translate_task():
            res = self._translator.translate(text, direction, req_id)
            self._signals.translated.emit(res)

        self._pool.start(_FuncWorker(_translate_task))

        # Parallel dictionary enrichment for single English words (never blocks main translation)
        skip_src_dict = direction == "uz_en" or (
            direction == "smart_en_uz" and is_likely_uzbek(text)
        )
        if is_single_word(text) and not skip_src_dict:
            word = strip_surrounding_punct(text)

            def _dict_task():
                dres = self._dictionary.lookup(word, req_id)
                self._signals.enriched.emit(dres)

            self._pool.start(_FuncWorker(_dict_task))

    def _on_translated(self, result: TranslationResult) -> None:
        # Concise 1-line diagnostic log for every completed trigger
        logger.info(
            "translate req=%d len=%d %s provider=%s cache=%s ok=%s",
            result.request_id,
            len(result.source_text or ""),
            result.resolved_direction or "none",
            result.provider or "none",
            result.from_cache,
            result.ok,
        )
        # Record completed popup & OCR translations in Spotlight history ring buffer
        if result.ok:
            self._history.push(result)
        # Strict stale request guard + ignore late callbacks after popup close
        if result.request_id != self._request_id or not self._popup.isVisible():
            return
        resolved_dir = result.resolved_direction or self._settings_mgr.settings.direction
        norm_src, _norm_tr = normalize_vocab_pair(
            result.source_text, result.translation, resolved_dir
        )
        is_saved = self._vocab_db.exists(norm_src) if result.ok else False
        self._popup.apply_translation(result, is_saved=is_saved)

        # When direction flipped to UZ -> EN, enrich the translated English word with IPA/audio/example
        if (
            result.ok
            and resolved_dir == "uz_en"
            and is_single_word(result.translation)
        ):
            en_word = strip_surrounding_punct(result.translation)
            req_id = result.request_id

            def _en_dict_task():
                dres = self._dictionary.lookup(en_word, req_id)
                self._signals.enriched.emit(dres)

            self._pool.start(_FuncWorker(_en_dict_task))

    def _on_enriched(self, result: DictionaryResult) -> None:
        if result.request_id != self._request_id or not self._popup.isVisible():
            return
        audio_ok = self._audio_player.is_available if self._audio_player is not None else True
        if result.has_data:
            self._popup.apply_dictionary(result, audio_available=audio_ok)

    def _on_save_toggled(self, payload: dict) -> None:
        raw_src = str(payload.get("source_text") or "")
        raw_tr = str(payload.get("translation") or "")
        resolved_dir = str(payload.get("resolved_direction") or payload.get("direction") or "en_uz")
        if not raw_src:
            return
        src, tr = normalize_vocab_pair(raw_src, raw_tr, resolved_dir)
        if payload.get("currently_saved"):
            self._vocab_db.delete_by_source(src)
            self._popup.set_saved_state(False)
        else:
            self._vocab_db.add_entry(
                source_text=src,
                translation=tr,
                ipa=str(payload.get("ipa") or ""),
                example=str(payload.get("example") or ""),
                direction="en_uz" if resolved_dir == "uz_en" else resolved_dir,
            )
            self._popup.set_saved_state(True)

        if self._vocab_window is not None and self._vocab_window.isVisible():
            self._vocab_window.refresh()

    def _on_audio_requested(self, url: str) -> None:
        if not url or not url.startswith(("http://", "https://")):
            return
        target = audio_cache_path(url)
        if target.exists() and target.stat().st_size > 0:
            self._on_audio_ready(str(target))
            return

        def _download_audio():
            tmp_target = target.with_suffix(".mp3.tmp")
            try:
                resp = self._http_session.get(url, timeout=REQUEST_TIMEOUT)
                if resp.status_code == 200 and resp.content:
                    tmp_target.write_bytes(resp.content)
                    tmp_target.replace(target)
                    prune_audio_cache()
                    self._signals.audio_ready.emit(str(target))
            except Exception as exc:
                logger.warning("Audio download failed: %s", exc)
                try:
                    tmp_target.unlink(missing_ok=True)
                except OSError:
                    pass

        self._pool.start(_FuncWorker(_download_audio))

    def _on_audio_ready(self, file_path: str) -> None:
        if self._audio_player is None:
            self._audio_player = AudioPlayer()
        self._audio_player.play_file(file_path)

    def _on_flashcard_audio_word(self, word: str) -> None:
        def _lookup():
            dres = self._dictionary.lookup(word, self._request_id)
            if dres.audio_url:
                self._on_audio_requested(dres.audio_url)

        self._pool.start(_FuncWorker(_lookup))

    def show_vocab(self) -> None:
        if self._vocab_window is None:
            from app.ui_vocab import VocabWindow

            self._vocab_window = VocabWindow(self._vocab_db, palette=self._palette)
            self._vocab_window.audioRequested.connect(self._on_flashcard_audio_word)
        self._vocab_window.refresh()
        self._vocab_window.show()
        self._vocab_window.raise_()
        self._vocab_window.activateWindow()

    def show_settings(self) -> None:
        if self._settings_window is None:
            from app.ui_settings import SettingsWindow

            self._settings_window = SettingsWindow(
                self._settings_mgr.settings, self._cache_db, palette=self._palette
            )
            self._settings_window.settingsApplied.connect(self._on_settings_applied)
            self._settings_window.themePreviewChanged.connect(self._apply_theme)
        self._settings_window.refresh_cache_count()
        self._settings_window.show()
        self._settings_window.raise_()
        self._settings_window.activateWindow()

    def _on_settings_applied(self, new_settings: AppSettings) -> None:
        pairs = (
            ("translate", new_settings.hotkey),
            ("snip", new_settings.snip_hotkey),
            ("replace", new_settings.replace_hotkey),
            ("spotlight", new_settings.spotlight_hotkey),
        )
        for action, combo in pairs:
            ok, err = self._hotkeys.register(combo, action=action)
            if not ok:
                self._tray.notify("QuickVocab — Tugma band", err, warning=True)
                if self._settings_window is not None:
                    self._settings_window.set_hotkey_feedback(False, err)
                return

        self._hotkeys.set_double_ctrl_c(new_settings.double_ctrl_c)
        if new_settings.start_with_windows != self._settings_mgr.settings.start_with_windows:
            set_autostart(new_settings.start_with_windows)
        self._settings_mgr.save(new_settings)
        self._apply_theme(new_settings.theme)
        if self._settings_window is not None:
            self._settings_window.set_hotkey_feedback(
                True,
                f"Saqlandi! ({new_settings.hotkey} · {new_settings.snip_hotkey} · "
                f"{new_settings.replace_hotkey} · {new_settings.spotlight_hotkey})",
            )

    def shutdown(self) -> None:
        logger.info("QuickVocab shutting down (pid=%s)", os.getpid())
        self._watchdog_timer.stop()
        self._hotkeys.cleanup()
        self._hotkeys.uninstall_filter(self._app)
        self._tray.hide()
        if self._audio_player is not None:
            self._audio_player.stop()
        self._translator.close()
        self._cache_db.close()
        self._vocab_db.close()
        self._app.quit()


def main() -> int:
    install_crash_shield()
    logger.info(
        "QuickVocab starting (pid=%s frozen=%s exe=%s)",
        os.getpid(),
        bool(getattr(sys, "frozen", False)),
        sys.executable,
    )
    guard = SingleInstanceGuard()
    if not guard.acquire():
        logger.info("Another QuickVocab instance is already running — focusing existing window.")
        guard.notify_existing()
        return 0

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("QuickVocab")

    controller = AppController(app)
    guard.start_server(controller.show_vocab)

    try:
        return app.exec()
    finally:
        guard.release()


if __name__ == "__main__":
    raise SystemExit(main())
