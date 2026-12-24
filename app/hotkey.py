"""Native Win32 multi-hotkey RegisterHotKey + sleep/wake recovery + double Ctrl+C."""

from __future__ import annotations

import ctypes
import logging
import sys
import time
from ctypes import wintypes
from typing import Callable, Dict, Tuple

from PyQt6.QtCore import QAbstractNativeEventFilter, QObject, QTimer, pyqtSignal

from app.settings import MOD_NOREPEAT, parse_hotkey

logger = logging.getLogger(__name__)

WM_HOTKEY = 0x0312
WM_POWERBROADCAST = 0x0218
PBT_APMRESUMESUSPEND = 0x0007
PBT_APMRESUMEAUTOMATIC = 0x0012
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
WH_KEYBOARD_LL = 13
VK_C = 0x43
VK_CONTROL = 0x11

HOTKEY_IDS: Dict[str, int] = {
    "translate": 0x4B56,   # "KV"
    "snip": 0x4B57,        # "KW"
    "replace": 0x4B58,     # "KX"
    "spotlight": 0x4B59,   # "KY"
}
ID_TO_ACTION: Dict[int, str] = {v: k for k, v in HOTKEY_IDS.items()}
HOTKEY_ID = HOTKEY_IDS["translate"]

DEBOUNCE_SECONDS = 0.250
DOUBLE_CTRL_C_WINDOW = 0.380

if sys.platform == "win32":
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    LRESULT = ctypes.c_ssize_t
    ULONG_PTR = ctypes.c_size_t

    class KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [
            ("vkCode", wintypes.DWORD),
            ("scanCode", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

    user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    user32.RegisterHotKey.restype = wintypes.BOOL
    user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = wintypes.BOOL
    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    user32.SetWindowsHookExW.restype = wintypes.HHOOK
    user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
    user32.UnhookWindowsHookEx.restype = wintypes.BOOL
    user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    user32.CallNextHookEx.restype = LRESULT
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = wintypes.SHORT
    user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterWindowMessageW.restype = wintypes.UINT
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    WM_TASKBARCREATED = int(user32.RegisterWindowMessageW("TaskbarCreated"))
else:
    WM_TASKBARCREATED = 0


class _HotkeyNativeFilter(QAbstractNativeEventFilter):
    """Receives WM_HOTKEY and WM_POWERBROADCAST directly from Qt event loop (0.0% idle CPU)."""

    def __init__(
        self,
        on_hotkey: Callable[[int], None],
        on_power_resume: Callable[[], None],
        on_taskbar_created: Callable[[], None],
    ) -> None:
        super().__init__()
        self._on_hotkey = on_hotkey
        self._on_power_resume = on_power_resume
        self._on_taskbar_created = on_taskbar_created

    def nativeEventFilter(self, event_type, message):  # type: ignore[override]
        if sys.platform != "win32":
            return False, 0
        if event_type == b"windows_generic_MSG" or event_type == "windows_generic_MSG":
            try:
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_HOTKEY:
                    hk_id = int(msg.wParam)
                    if hk_id in ID_TO_ACTION:
                        self._on_hotkey(hk_id)
                        return True, 0
                elif msg.message == WM_POWERBROADCAST and int(msg.wParam) in (
                    PBT_APMRESUMESUSPEND,
                    PBT_APMRESUMEAUTOMATIC,
                ):
                    self._on_power_resume()
                elif WM_TASKBARCREATED and msg.message == WM_TASKBARCREATED:
                    self._on_taskbar_created()
            except Exception as exc:
                logger.debug("nativeEventFilter error: %s", exc)
        return False, 0


class HotkeyManager(QObject):
    """Manages 4 global RegisterHotKey shortcuts, sleep/wake recovery & double Ctrl+C."""

    triggered = pyqtSignal(str)  # "hotkey" | "double_ctrl_c" | "snip" | "replace" | "spotlight"
    taskbarCreated = pyqtSignal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._registered_combos: Dict[str, str] = {}
        self._desired_combos: Dict[str, str] = {}
        self._paused = False
        self._double_ctrl_c_enabled = False
        self._resume_attempt = 0
        self._last_trigger = 0.0
        self._last_ctrl_c = 0.0
        self._hook_handle = None
        self._hook_proc = None
        self._filter = _HotkeyNativeFilter(
            self._on_wm_hotkey,
            self._on_power_resume,
            self.taskbarCreated.emit,
        )
        self._filter_installed = False

        # Single-shot timer to re-register hotkeys 1s after Windows Sleep/Hibernate resume
        self._resume_timer = QTimer(self)
        self._resume_timer.setSingleShot(True)
        self._resume_timer.setInterval(1000)
        self._resume_timer.timeout.connect(self.reregister_all)

    def install_filter(self, app) -> None:
        if not self._filter_installed:
            app.installNativeEventFilter(self._filter)
            self._filter_installed = True

    def uninstall_filter(self, app) -> None:
        if self._filter_installed:
            try:
                app.removeNativeEventFilter(self._filter)
            except Exception:
                pass
            self._filter_installed = False

    def set_paused(self, paused: bool) -> None:
        self._paused = bool(paused)

    @property
    def current_combo(self) -> str:
        return self._registered_combos.get("translate", "")

    def register(self, combo: str, action: str = "translate") -> Tuple[bool, str]:
        """Register or live-re-register a named global hotkey."""
        if action not in HOTKEY_IDS:
            return False, f"Noma'lum amal: {action}"
        hk_id = HOTKEY_IDS[action]

        if sys.platform != "win32":
            self._registered_combos[action] = combo
            self._desired_combos[action] = combo
            return True, ""

        try:
            mods, vk = parse_hotkey(combo)
        except ValueError as exc:
            return False, str(exc)

        prev_combo = self._registered_combos.get(action, "")
        self.unregister(action)

        ok = bool(user32.RegisterHotKey(None, hk_id, mods | MOD_NOREPEAT, vk))
        if ok:
            self._registered_combos[action] = combo
            self._desired_combos[action] = combo
            return True, ""

        err = ctypes.get_last_error()
        if prev_combo and prev_combo != combo:
            try:
                p_mods, p_vk = parse_hotkey(prev_combo)
                if user32.RegisterHotKey(None, hk_id, p_mods | MOD_NOREPEAT, p_vk):
                    self._registered_combos[action] = prev_combo
            except Exception:
                pass

        return (
            False,
            f"'{combo}' boshqa dastur tomonidan band qilingan (WinError {err}). "
            "Sozlamalardan boshqa tugma tanlang.",
        )

    def unregister(self, action: str | None = None) -> None:
        if sys.platform != "win32":
            if action is None:
                self._registered_combos.clear()
            else:
                self._registered_combos.pop(action, None)
            return

        targets = [action] if action is not None else list(self._registered_combos.keys())
        for name in targets:
            hk_id = HOTKEY_IDS.get(name)
            if hk_id is not None and name in self._registered_combos:
                try:
                    user32.UnregisterHotKey(None, hk_id)
                except Exception:
                    pass
                self._registered_combos.pop(name, None)

    def reregister_all(self) -> Dict[str, Tuple[bool, str]]:
        """Unregister and re-register all desired hotkeys + refresh LL hook (Sleep/Hibernate recovery)."""
        saved = dict(self._desired_combos)
        self.unregister()
        results: Dict[str, Tuple[bool, str]] = {}
        failed: list[str] = []
        for action, combo in saved.items():
            if combo:
                ok, err = self.register(combo, action=action)
                results[action] = (ok, err)
                if not ok:
                    failed.append(f"{action}={combo}: {err}")
        if self._double_ctrl_c_enabled:
            self.refresh_ll_hook()
        if failed:
            logger.warning("Hotkey recovery partial failure (attempt=%d): %s", self._resume_attempt, "; ".join(failed))
            if self._resume_attempt < 3:
                delay_ms = (3000, 7000, 12000)[self._resume_attempt]
                self._resume_attempt += 1
                self._resume_timer.start(delay_ms)
        else:
            self._resume_attempt = 0
            logger.info("Hotkeys re-registered after power resume: %s", list(results.keys()))
        return results

    def _on_power_resume(self) -> None:
        logger.info("WM_POWERBROADCAST resume detected — scheduling hotkey recovery.")
        self._resume_attempt = 0
        self._resume_timer.start(1000)

    def ensure_alive(self) -> None:
        """Periodic lightweight watchdog: re-register missing hotkeys and refresh LL hook."""
        missing = [
            (action, combo)
            for action, combo in self._desired_combos.items()
            if combo and action not in self._registered_combos
        ]
        for action, combo in missing:
            ok, err = self.register(combo, action=action)
            if ok:
                logger.info("Watchdog recovered hotkey %s=%s", action, combo)
            else:
                logger.warning("Watchdog failed hotkey %s=%s: %s", action, combo, err)
        if self._double_ctrl_c_enabled:
            self.refresh_ll_hook()

    def set_double_ctrl_c(self, enabled: bool) -> None:
        self._double_ctrl_c_enabled = bool(enabled)
        if sys.platform != "win32":
            return
        if enabled:
            self._install_ll_hook()
        else:
            self._remove_ll_hook()

    def refresh_ll_hook(self) -> None:
        """Reinstall WH_KEYBOARD_LL hook so Windows cannot silently drop it after timeout."""
        if sys.platform != "win32" or not self._double_ctrl_c_enabled:
            return
        self._remove_ll_hook()
        self._install_ll_hook()

    def _install_ll_hook(self) -> None:
        if self._hook_handle is not None:
            return
        try:
            def _ll_callback(n_code: int, w_param: int, l_param: int) -> int:
                if n_code >= 0 and w_param in (WM_KEYDOWN, WM_SYSKEYDOWN) and not self._paused:
                    try:
                        kb = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                        injected = bool(kb.flags & 0x10)
                        if not injected and kb.vkCode == VK_C:
                            ctrl_down = bool(user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
                            if ctrl_down:
                                now = time.monotonic()
                                if 0.04 < (now - self._last_ctrl_c) <= DOUBLE_CTRL_C_WINDOW:
                                    self._last_ctrl_c = 0.0
                                    self._emit_debounced("double_ctrl_c")
                                else:
                                    self._last_ctrl_c = now
                    except Exception:
                        pass
                return int(user32.CallNextHookEx(self._hook_handle, n_code, w_param, l_param))

            self._hook_proc = HOOKPROC(_ll_callback)
            hmod = kernel32.GetModuleHandleW(None)
            handle = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._hook_proc, hmod, 0)
            if handle:
                self._hook_handle = handle
            else:
                self._hook_proc = None
                logger.warning("Failed to install WH_KEYBOARD_LL hook (err=%s)", ctypes.get_last_error())
        except Exception as exc:
            self._hook_proc = None
            logger.warning("WH_KEYBOARD_LL install error: %s", exc)

    def _remove_ll_hook(self) -> None:
        if self._hook_handle is not None:
            try:
                user32.UnhookWindowsHookEx(self._hook_handle)
            except Exception:
                pass
            self._hook_handle = None
            self._hook_proc = None

    def _on_wm_hotkey(self, hotkey_id: int) -> None:
        if self._paused:
            return
        action = ID_TO_ACTION.get(hotkey_id, "translate")
        source = "hotkey" if action == "translate" else action
        self._emit_debounced(source)

    def _emit_debounced(self, source: str) -> None:
        now = time.monotonic()
        if (now - self._last_trigger) < DEBOUNCE_SECONDS:
            return
        self._last_trigger = now
        self.triggered.emit(source)

    def cleanup(self) -> None:
        self._resume_timer.stop()
        self.unregister()
        self._remove_ll_hook()
