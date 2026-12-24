"""Bulletproof Win32 clipboard backup/restore, modifier guard, and Ctrl+C capture."""

from __future__ import annotations

import ctypes
import logging
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import List, Optional, Tuple

logger = logging.getLogger(__name__)

# Clipboard formats
CF_TEXT = 1
CF_BITMAP = 2
CF_METAFILEPICT = 3
CF_SYLK = 4
CF_DIF = 5
CF_TIFF = 6
CF_OEMTEXT = 7
CF_DIB = 8
CF_PALETTE = 9
CF_PENDATA = 10
CF_RIFF = 11
CF_WAVE = 12
CF_UNICODETEXT = 13
CF_ENHMETAFILE = 14
CF_HDROP = 15
CF_LOCALE = 16
CF_DIBV5 = 17

# GDI handle formats that cannot be backed up safely via GlobalSize/memcpy
_SKIP_FORMATS = frozenset({CF_BITMAP, CF_METAFILEPICT, CF_PALETTE, CF_ENHMETAFILE})

# Memory / Input constants
GMEM_MOVEABLE = 0x0002
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002

VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12  # Alt
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_C = 0x43
VK_V = 0x56


@dataclass
class CaptureResult:
    text: str = ""
    status: str = "empty"  # "ok" | "image" | "empty" | "error"
    image_bytes: Optional[bytes] = None


if sys.platform == "win32":
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    ULONG_PTR = ctypes.c_size_t

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [
            ("ki", KEYBDINPUT),
            ("mi", MOUSEINPUT),
            ("hi", HARDWAREINPUT),
        ]

    class INPUT(ctypes.Structure):
        _fields_ = [
            ("type", wintypes.DWORD),
            ("union", _INPUT_UNION),
        ]

    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.EnumClipboardFormats.argtypes = [wintypes.UINT]
    user32.EnumClipboardFormats.restype = wintypes.UINT
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterClipboardFormatW.restype = wintypes.UINT
    user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    user32.GetClipboardSequenceNumber.argtypes = []
    user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = wintypes.SHORT
    user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
    user32.MapVirtualKeyW.restype = wintypes.UINT
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT

    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalSize.restype = ctypes.c_size_t
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL


def _open_clipboard_retry(retries: int = 6, delay_s: float = 0.015) -> bool:
    for _ in range(retries):
        if user32.OpenClipboard(None):
            return True
        time.sleep(delay_s)
    return False


def _backup_clipboard() -> Tuple[int, List[Tuple[int, bytes]]]:
    """Snapshot all copyable clipboard formats and sequence number."""
    seq = int(user32.GetClipboardSequenceNumber())
    items: List[Tuple[int, bytes]] = []
    if not _open_clipboard_retry():
        return seq, items
    try:
        fmt = 0
        while True:
            fmt = int(user32.EnumClipboardFormats(fmt))
            if fmt == 0:
                break
            if fmt in _SKIP_FORMATS:
                continue
            handle = user32.GetClipboardData(fmt)
            if not handle:
                continue
            size = int(kernel32.GlobalSize(handle))
            if size <= 0 or size > 64 * 1024 * 1024:  # cap backup at 64 MB
                continue
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                continue
            try:
                raw = ctypes.string_at(ptr, size)
                items.append((fmt, raw))
            finally:
                kernel32.GlobalUnlock(handle)
    except Exception as exc:
        logger.debug("Clipboard backup error: %s", exc)
    finally:
        user32.CloseClipboard()
    return seq, items


def _set_history_exclusion_flags() -> None:
    """Set Win+V clipboard history exclusion DWORD=0 flags inside an open clipboard."""
    if sys.platform != "win32":
        return
    zero_dword = b"\x00\x00\x00\x00"
    for fmt_name in (
        "ExcludeClipboardContentFromMonitorProcessing",
        "CanIncludeInClipboardHistory",
    ):
        fmt_id = int(user32.RegisterClipboardFormatW(fmt_name))
        if not fmt_id:
            continue
        hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(zero_dword))
        if not hmem:
            continue
        ptr = kernel32.GlobalLock(hmem)
        if not ptr:
            kernel32.GlobalFree(hmem)
            continue
        try:
            ctypes.memmove(ptr, zero_dword, len(zero_dword))
        finally:
            kernel32.GlobalUnlock(hmem)
        if not user32.SetClipboardData(fmt_id, hmem):
            kernel32.GlobalFree(hmem)


def _restore_clipboard(expected_seq: int, items: List[Tuple[int, bytes]]) -> None:
    """Restore clipboard formats only if no external app modified it meanwhile."""
    current_seq = int(user32.GetClipboardSequenceNumber())
    if current_seq != expected_seq:
        return
    if not _open_clipboard_retry():
        return
    try:
        user32.EmptyClipboard()
        for fmt, raw in items:
            if not raw:
                continue
            hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(raw))
            if not hmem:
                continue
            ptr = kernel32.GlobalLock(hmem)
            if not ptr:
                kernel32.GlobalFree(hmem)
                continue
            try:
                ctypes.memmove(ptr, raw, len(raw))
            finally:
                kernel32.GlobalUnlock(hmem)
            res = user32.SetClipboardData(fmt, hmem)
            if not res:
                kernel32.GlobalFree(hmem)
        _set_history_exclusion_flags()
    except Exception as exc:
        logger.debug("Clipboard restore error: %s", exc)
    finally:
        user32.CloseClipboard()


def _read_clipboard_text() -> str:
    if not _open_clipboard_retry():
        return ""
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            text = ctypes.wstring_at(ptr)
            return text or ""
        finally:
            kernel32.GlobalUnlock(handle)
    except Exception as exc:
        logger.debug("Clipboard read error: %s", exc)
        return ""
    finally:
        user32.CloseClipboard()


def set_clipboard_text(text: str) -> bool:
    """Set Unicode text on the Windows clipboard safely."""
    if sys.platform != "win32":
        return False
    encoded = (text + "\0").encode("utf-16-le")
    if not _open_clipboard_retry():
        return False
    try:
        user32.EmptyClipboard()
        hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
        if not hmem:
            return False
        ptr = kernel32.GlobalLock(hmem)
        if not ptr:
            kernel32.GlobalFree(hmem)
            return False
        try:
            ctypes.memmove(ptr, encoded, len(encoded))
        finally:
            kernel32.GlobalUnlock(hmem)
        if not user32.SetClipboardData(CF_UNICODETEXT, hmem):
            kernel32.GlobalFree(hmem)
            return False
        _set_history_exclusion_flags()
        return True
    except Exception as exc:
        logger.warning("set_clipboard_text failed: %s", exc)
        return False
    finally:
        user32.CloseClipboard()


def _make_key_input(vk: int, keyup: bool = False) -> "INPUT":
    flags = KEYEVENTF_KEYUP if keyup else 0
    scan = 0
    if sys.platform == "win32":
        try:
            scan = int(user32.MapVirtualKeyW(vk, 0))
        except Exception:
            scan = 0
    return INPUT(
        type=INPUT_KEYBOARD,
        union=_INPUT_UNION(ki=KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)),
    )


def _send_inputs(events: list["INPUT"]) -> None:
    arr = (INPUT * len(events))(*events)
    user32.SendInput(len(events), arr, ctypes.sizeof(INPUT))


def _wait_modifiers_released(timeout_s: float = 0.35) -> None:
    """Wait up to 350ms for Alt/Shift/Win release and suppress Chromium Alt-menu focus theft."""
    guarded = (VK_MENU, VK_SHIFT, VK_LWIN, VK_RWIN)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        any_down = any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in guarded)
        if not any_down:
            return
        time.sleep(0.01)

    still_down = [vk for vk in guarded if user32.GetAsyncKeyState(vk) & 0x8000]
    if not still_down:
        return

    # If Alt is still held, tap Ctrl down before releasing Alt so Chromium/Helium never focuses its menu bar
    events: list["INPUT"] = []
    suppress_alt_menu = VK_MENU in still_down
    if suppress_alt_menu:
        events.append(_make_key_input(VK_CONTROL, keyup=False))
    for vk in still_down:
        events.append(_make_key_input(vk, keyup=True))
    if suppress_alt_menu:
        events.append(_make_key_input(VK_CONTROL, keyup=True))
    _send_inputs(events)
    time.sleep(0.015)


def _send_ctrl_c() -> None:
    _send_inputs([
        _make_key_input(VK_CONTROL, keyup=False),
        _make_key_input(VK_C, keyup=False),
        _make_key_input(VK_C, keyup=True),
        _make_key_input(VK_CONTROL, keyup=True),
    ])


def _send_ctrl_v() -> None:
    _send_inputs([
        _make_key_input(VK_CONTROL, keyup=False),
        _make_key_input(VK_V, keyup=False),
        _make_key_input(VK_V, keyup=True),
        _make_key_input(VK_CONTROL, keyup=True),
    ])


def replace_selection_with_text(text: str, paste_wait_s: float = 0.12) -> bool:
    """Safely paste translated text via Ctrl+V and restore the original clipboard."""
    if sys.platform != "win32" or not text:
        return False
    try:
        seq_before, backup = _backup_clipboard()
        _wait_modifiers_released(0.30)
        if not set_clipboard_text(text):
            return False
        seq_after_write = int(user32.GetClipboardSequenceNumber())
        _send_ctrl_v()
        time.sleep(paste_wait_s)
        _restore_clipboard(seq_after_write, backup)
        return True
    except Exception as exc:
        logger.exception("replace_selection_with_text failed: %s", exc)
        return False


def _dib_to_bmp_bytes(dib: bytes) -> bytes:
    """Wrap raw CF_DIB / CF_DIBV5 bytes with a 14-byte BITMAPFILEHEADER for Pillow."""
    import struct

    if len(dib) < 40:
        return dib
    header_size = struct.unpack_from("<I", dib, 0)[0]
    bit_count = struct.unpack_from("<H", dib, 14)[0]
    compression = struct.unpack_from("<I", dib, 16)[0]
    clr_used = struct.unpack_from("<I", dib, 32)[0]

    palette_entries = clr_used
    if palette_entries == 0 and bit_count <= 8:
        palette_entries = 1 << bit_count
    extra_masks = 12 if compression == 3 and header_size == 40 else 0
    pixel_offset = 14 + header_size + extra_masks + palette_entries * 4
    file_size = 14 + len(dib)
    bmp_header = struct.pack("<2sIHHI", b"BM", file_size, 0, 0, pixel_offset)
    return bmp_header + dib


def read_clipboard_image() -> Optional[bytes]:
    """Read PNG, CF_DIBV5, or CF_DIB image bytes from clipboard without clearing it."""
    if sys.platform != "win32":
        return None
    if not _open_clipboard_retry():
        return None
    try:
        png_fmt = int(user32.RegisterClipboardFormatW("PNG"))
        candidates = []
        if png_fmt:
            candidates.append((png_fmt, False))
        candidates.extend([(CF_DIBV5, True), (CF_DIB, True)])

        for fmt, is_dib in candidates:
            if not user32.IsClipboardFormatAvailable(fmt):
                continue
            handle = user32.GetClipboardData(fmt)
            if not handle:
                continue
            size = int(kernel32.GlobalSize(handle))
            if size <= 0 or size > 32 * 1024 * 1024:
                continue
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                continue
            try:
                raw = ctypes.string_at(ptr, size)
            finally:
                kernel32.GlobalUnlock(handle)
            return _dib_to_bmp_bytes(raw) if is_dib else raw
        return None
    except Exception as exc:
        logger.debug("read_clipboard_image error: %s", exc)
        return None
    finally:
        user32.CloseClipboard()


def _poll_sequence_change(seq_before: int, wait_s: float) -> int:
    """Poll GetClipboardSequenceNumber every 10ms until it changes or wait_s elapses."""
    deadline = time.monotonic() + wait_s
    cur_seq = seq_before
    while time.monotonic() < deadline:
        cur_seq = int(user32.GetClipboardSequenceNumber())
        if cur_seq != seq_before:
            return cur_seq
        time.sleep(0.01)
    return cur_seq


def capture_selection(allow_image_fallback: bool = False) -> CaptureResult:
    """Capture currently selected text system-wide without clobbering the clipboard.

    Uses hardware scan codes for Chromium/Helium compatibility, retries Ctrl+C once
    if sequence number doesn't increment within 180ms, and NEVER returns stale text.
    """
    if sys.platform != "win32":
        return CaptureResult(status="error")

    try:
        seq_before_backup, backup = _backup_clipboard()
        _wait_modifiers_released(0.35)

        # Re-read sequence number right before sending Ctrl+C
        seq_before = int(user32.GetClipboardSequenceNumber())
        _send_ctrl_c()
        new_seq = _poll_sequence_change(seq_before, 0.22)

        retried = False
        if new_seq == seq_before:
            retried = True
            _send_ctrl_c()
            new_seq = _poll_sequence_change(seq_before, 0.25)

        if new_seq == seq_before:
            # STRICT sequence check: NEVER return stale clipboard text!
            if allow_image_fallback:
                img_bytes = read_clipboard_image()
                if img_bytes:
                    logger.info(
                        "trigger seq=%s->%s retried=%s status=image len=%d",
                        seq_before, new_seq, retried, len(img_bytes),
                    )
                    return CaptureResult(status="image", image_bytes=img_bytes)
            logger.info(
                "trigger seq=%s->%s retried=%s status=empty len=0",
                seq_before, new_seq, retried,
            )
            return CaptureResult(status="empty")

        text = _read_clipboard_text()
        # Restore original clipboard ONLY if no external app modified it meanwhile
        if seq_before_backup == seq_before:
            _restore_clipboard(new_seq, backup)

        if not text or not text.strip():
            logger.info(
                "trigger seq=%s->%s retried=%s status=empty len=0",
                seq_before, new_seq, retried,
            )
            return CaptureResult(status="empty")

        logger.info(
            "trigger seq=%s->%s retried=%s status=ok len=%d",
            seq_before, new_seq, retried, len(text),
        )
        return CaptureResult(text=text, status="ok")
    except Exception as exc:
        logger.exception("capture_selection failed: %s", exc)
        return CaptureResult(status="error")
