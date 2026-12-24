"""Safe Windows 11 native DWM window attributes helper (rounded corners, titlebar, backdrop)."""

from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes

from PyQt6.QtWidgets import QWidget

from app.icons import hex_to_colorref

logger = logging.getLogger(__name__)

# DWMWA constants
DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 19  # Windows 10 1809–1903
DWMWA_USE_IMMERSIVE_DARK_MODE = 20      # Windows 10 2004+ / Windows 11
DWMWA_WINDOW_CORNER_PREFERENCE = 33     # Windows 11
DWMWA_BORDER_COLOR = 34                 # Windows 11
DWMWA_SYSTEMBACKDROP_TYPE = 38          # Windows 11 22H2+

# Corner preferences
DWMWCP_ROUND = 2

# Backdrop types
DWMSBT_AUTO = 0
DWMSBT_NONE = 1
DWMSBT_MAINWINDOW = 2       # Mica
DWMSBT_TRANSIENTWINDOW = 3  # Acrylic
DWMSBT_TABBEDWINDOW = 4     # Tabbed

_BACKDROP_MAP = {
    "none": DWMSBT_NONE,
    "mica": DWMSBT_MAINWINDOW,
    "acrylic": DWMSBT_TRANSIENTWINDOW,
    "tabbed": DWMSBT_TABBEDWINDOW,
}

_dwmapi = None
if sys.platform == "win32":
    try:
        _dwmapi = ctypes.WinDLL("dwmapi")
        _dwmapi.DwmSetWindowAttribute.argtypes = [
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        _dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long  # HRESULT
    except Exception as exc:
        logger.debug("dwmapi unavailable: %s", exc)
        _dwmapi = None


def _set_dwm_dword(hwnd: int, attr: int, value: int) -> bool:
    """Safely invoke DwmSetWindowAttribute with a 32-bit DWORD value."""
    if _dwmapi is None or not hwnd:
        return False
    try:
        cval = ctypes.c_int(int(value))
        hr = int(_dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(attr),
            ctypes.byref(cval),
            wintypes.DWORD(ctypes.sizeof(cval)),
        ))
        return hr == 0
    except Exception as exc:
        logger.debug("DwmSetWindowAttribute(attr=%s) failed: %s", attr, exc)
        return False


def apply_window_effects(
    widget: QWidget,
    is_dark: bool,
    rounded: bool = True,
    backdrop: str | None = None,
    border_hex: str | None = None,
) -> dict[str, bool]:
    """Apply Windows 11 DWM polish safely with graceful fallback on older builds."""
    result = {
        "dark_mode": False,
        "rounded": False,
        "backdrop": False,
        "border": False,
    }
    if sys.platform != "win32" or _dwmapi is None or widget is None:
        return result

    try:
        hwnd = int(widget.winId())
    except Exception:
        return result
    if not hwnd:
        return result

    dark_val = 1 if is_dark else 0
    ok_dark = _set_dwm_dword(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, dark_val)
    if not ok_dark:
        ok_dark = _set_dwm_dword(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE_OLD, dark_val)
    result["dark_mode"] = ok_dark

    if rounded:
        result["rounded"] = _set_dwm_dword(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND)

    if backdrop and backdrop.lower() in _BACKDROP_MAP:
        result["backdrop"] = _set_dwm_dword(
            hwnd, DWMWA_SYSTEMBACKDROP_TYPE, _BACKDROP_MAP[backdrop.lower()]
        )

    if border_hex:
        result["border"] = _set_dwm_dword(hwnd, DWMWA_BORDER_COLOR, hex_to_colorref(border_hex))

    return result


def apply_titlebar_theme(widget: QWidget, is_dark: bool, border_hex: str | None = None) -> dict[str, bool]:
    """Sync Windows 11 titlebar & rounded corners on standard titled windows."""
    return apply_window_effects(
        widget,
        is_dark=is_dark,
        rounded=True,
        backdrop=None,
        border_hex=border_hex,
    )


def force_foreground_window(widget: QWidget) -> bool:
    """Best-effort Win32 SetForegroundWindow so Spotlight reliably receives keyboard focus."""
    if sys.platform != "win32" or widget is None:
        return False
    try:
        hwnd = int(widget.winId())
        if not hwnd:
            return False
        user32 = ctypes.WinDLL("user32")
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        return bool(user32.SetForegroundWindow(wintypes.HWND(hwnd)))
    except Exception as exc:
        logger.debug("SetForegroundWindow failed: %s", exc)
        return False


def apply_popup_effects(widget: QWidget, is_dark: bool) -> dict[str, bool]:
    """Apply safe dark/light DWM flag & rounded corners for translucent frameless popups.

    Note: The translucent Acrylic-feel surface tint + 1px border are rendered inside the
    rounded card itself so Qt's drop-shadow margin never exhibits a rectangular backdrop box.
    """
    return apply_window_effects(
        widget,
        is_dark=is_dark,
        rounded=True,
        backdrop=None,
        border_hex=None,
    )
