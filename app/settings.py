"""Settings persistence, hotkey parsing/validation, and Windows autostart."""

from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

# Win32 modifier flags
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

AUTOSTART_REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_APPROVED_REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
AUTOSTART_VALUE_NAME = "QuickVocab"
_STARTUP_APPROVED_ENABLED = bytes([0x02] + [0x00] * 11)

VALID_DIRECTIONS = ("smart_en_uz", "auto_uz", "en_uz", "uz_en")
DIRECTION_LABELS = {
    "smart_en_uz": "Avto (EN ↔ UZ)",
    "auto_uz": "Auto -> UZ",
    "en_uz": "EN -> UZ",
    "uz_en": "UZ -> EN",
}

VALID_THEMES = ("auto", "dark", "light")
THEME_LABELS = {
    "auto": "Tizimga mos",
    "dark": "Qora",
    "light": "Yorug'",
}

COMMON_SHORTCUTS = frozenset({
    "Ctrl+T", "Ctrl+W", "Ctrl+N", "Ctrl+C", "Ctrl+V", "Ctrl+X",
    "Ctrl+Z", "Ctrl+Y", "Ctrl+A", "Ctrl+F", "Ctrl+S", "Ctrl+P",
    "Ctrl+R", "Ctrl+L", "Ctrl+H", "Ctrl+Tab", "Alt+F4", "Alt+Tab",
})

_VK_MAP: dict[str, int] = {
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{str(d): ord(str(d)) for d in range(10)},
    **{f"F{i}": 0x6F + i for i in range(1, 13)},
    "Space": 0x20,
    "Tab": 0x09,
    "Enter": 0x0D,
    "Esc": 0x1B,
    "Up": 0x26,
    "Down": 0x28,
    "Left": 0x25,
    "Right": 0x27,
    "Home": 0x24,
    "End": 0x23,
    "PgUp": 0x21,
    "PgDown": 0x22,
    "Insert": 0x2D,
    "Delete": 0x2E,
    "`": 0xC0,
    "-": 0xBD,
    "=": 0xBB,
    "[": 0xDB,
    "]": 0xDD,
    "\\": 0xDC,
    ";": 0xBA,
    "'": 0xDE,
    ",": 0xBC,
    ".": 0xBE,
    "/": 0xBF,
}

_MOD_ALIASES = {
    "ctrl": ("Ctrl", MOD_CONTROL),
    "control": ("Ctrl", MOD_CONTROL),
    "alt": ("Alt", MOD_ALT),
    "shift": ("Shift", MOD_SHIFT),
    "win": ("Win", MOD_WIN),
    "meta": ("Win", MOD_WIN),
    "super": ("Win", MOD_WIN),
}


def get_app_data_dir() -> Path:
    base = os.environ.get("APPDATA")
    if base:
        path = Path(base) / "QuickVocab"
    else:
        path = Path.home() / ".quickvocab"
    path.mkdir(parents=True, exist_ok=True)
    return path


def normalize_hotkey(combo: str) -> str:
    """Normalize a hotkey string like 'alt + t' -> 'Alt+T'."""
    if not combo or not isinstance(combo, str):
        return ""
    parts = [p.strip() for p in combo.split("+") if p.strip()]
    if not parts:
        return ""

    mods_seen: list[str] = []
    key_part = ""
    for part in parts:
        low = part.lower()
        if low in _MOD_ALIASES:
            canonical = _MOD_ALIASES[low][0]
            if canonical not in mods_seen:
                mods_seen.append(canonical)
        else:
            if len(part) == 1 and part.isalpha():
                key_part = part.upper()
            elif low.startswith("f") and low[1:].isdigit():
                key_part = f"F{int(low[1:])}"
            else:
                # Match case-insensitive against known keys
                matched = next((k for k in _VK_MAP if k.lower() == low), part)
                key_part = matched

    order = {"Ctrl": 0, "Alt": 1, "Shift": 2, "Win": 3}
    mods_seen.sort(key=lambda m: order.get(m, 9))
    if key_part:
        return "+".join(mods_seen + [key_part])
    return "+".join(mods_seen)


def parse_hotkey(combo: str) -> Tuple[int, int]:
    """Parse hotkey string into (win32_modifiers, virtual_key_code).

    Raises ValueError if the combo is invalid or has no modifier/key.
    """
    norm = normalize_hotkey(combo)
    if not norm:
        raise ValueError("Tezkor tugma bo'sh bo'lishi mumkin emas.")

    parts = norm.split("+")
    mods = 0
    vk = 0
    for part in parts:
        low = part.lower()
        if low in _MOD_ALIASES:
            mods |= _MOD_ALIASES[low][1]
        elif part in _VK_MAP:
            if vk != 0:
                raise ValueError(f"Faqat bitta asosiy tugma ruxsat etiladi: {combo}")
            vk = _VK_MAP[part]
        else:
            raise ValueError(f"Noma'lum tugma: {part}")

    if mods == 0:
        raise ValueError("Kamida bitta modifikator (Ctrl, Alt, Shift yoki Win) tanlang.")
    if vk == 0:
        raise ValueError("Asosiy tugma tanlanmagan (masalan: T, Q, Space).")
    return mods, vk


def validate_hotkey(combo: str) -> Tuple[bool, str, str]:
    """Validate a hotkey string.

    Returns (is_valid, normalized_combo, message_or_warning).
    """
    norm = normalize_hotkey(combo)
    try:
        parse_hotkey(norm)
    except ValueError as exc:
        return False, norm, str(exc)

    if norm in COMMON_SHORTCUTS:
        return (
            True,
            norm,
            f"Diqqat: '{norm}' brauzer yoki tizimda keng ishlatiladi, lekin ishlatish mumkin.",
        )
    return True, norm, ""


def is_common_shortcut(combo: str) -> bool:
    return normalize_hotkey(combo) in COMMON_SHORTCUTS


def check_hotkey_conflicts(hotkeys: dict[str, str]) -> list[tuple[str, str, str]]:
    """Return list of (name_a, name_b, normalized_combo) for duplicate app shortcuts."""
    seen: dict[str, str] = {}
    conflicts: list[tuple[str, str, str]] = []
    for name, raw in hotkeys.items():
        norm = normalize_hotkey(raw)
        if not norm:
            continue
        if norm in seen:
            conflicts.append((seen[norm], name, norm))
        else:
            seen[norm] = name
    return conflicts


@dataclass
class AppSettings:
    hotkey: str = "Alt+T"
    snip_hotkey: str = "Alt+S"
    replace_hotkey: str = "Alt+R"
    spotlight_hotkey: str = "Alt+Shift+Q"
    double_ctrl_c: bool = False
    show_empty_notice: bool = True
    start_with_windows: bool = True
    screenshot_ocr: bool = True
    direction: str = "smart_en_uz"
    theme: str = "auto"

    @property
    def autostart(self) -> bool:
        """Backwards-compatible alias for start_with_windows."""
        return self.start_with_windows

    def sanitized(self) -> "AppSettings":
        def _clean_hk(val: str, default: str) -> str:
            valid, norm, _ = validate_hotkey(val)
            return norm if valid else default

        direction = self.direction if self.direction in VALID_DIRECTIONS else "smart_en_uz"
        theme = self.theme if self.theme in VALID_THEMES else "auto"
        return AppSettings(
            hotkey=_clean_hk(self.hotkey, "Alt+T"),
            snip_hotkey=_clean_hk(self.snip_hotkey, "Alt+S"),
            replace_hotkey=_clean_hk(self.replace_hotkey, "Alt+R"),
            spotlight_hotkey=_clean_hk(self.spotlight_hotkey, "Alt+Shift+Q"),
            double_ctrl_c=bool(self.double_ctrl_c),
            show_empty_notice=bool(self.show_empty_notice),
            start_with_windows=bool(self.start_with_windows),
            screenshot_ocr=bool(self.screenshot_ocr),
            direction=direction,
            theme=theme,
        )


def get_autostart_command() -> str:
    """Return command string for HKCU Run key."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    script = Path(__file__).resolve().parent / "main.py"
    return f'"{sys.executable}" "{script}"'


def _set_startup_approved(enabled: bool) -> None:
    """Ensure Windows 11 StartupApproved\\Run marks QuickVocab enabled (or removes it)."""
    if sys.platform != "win32":
        return
    try:
        import winreg

        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER,
            STARTUP_APPROVED_REG_KEY,
            0,
            winreg.KEY_SET_VALUE,
        ) as key:
            if enabled:
                winreg.SetValueEx(
                    key, AUTOSTART_VALUE_NAME, 0, winreg.REG_BINARY, _STARTUP_APPROVED_ENABLED
                )
            else:
                try:
                    winreg.DeleteValue(key, AUTOSTART_VALUE_NAME)
                except FileNotFoundError:
                    pass
    except OSError as exc:
        logger.debug("Failed to update StartupApproved registry key: %s", exc)


def is_autostart_approved() -> bool:
    """Return True if Windows StartupApproved\\Run exists and starts with an enabled byte."""
    if sys.platform != "win32":
        return True
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            STARTUP_APPROVED_REG_KEY,
            0,
            winreg.KEY_READ,
        ) as key:
            val, _ = winreg.QueryValueEx(key, AUTOSTART_VALUE_NAME)
            if isinstance(val, (bytes, bytearray)) and len(val) >= 1:
                # 0x02 / 0x06 = enabled in Windows 10/11; 0x03 = disabled
                return val[0] in (0x02, 0x06)
            return False
    except OSError:
        return False


def set_autostart(enabled: bool) -> bool:
    """Enable or disable launch on Windows startup (no admin required)."""
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            AUTOSTART_REG_KEY,
            0,
            winreg.KEY_SET_VALUE,
        ) as key:
            if enabled:
                winreg.SetValueEx(
                    key, AUTOSTART_VALUE_NAME, 0, winreg.REG_SZ, get_autostart_command()
                )
            else:
                try:
                    winreg.DeleteValue(key, AUTOSTART_VALUE_NAME)
                except FileNotFoundError:
                    pass
        _set_startup_approved(enabled)
        return True
    except OSError as exc:
        logger.warning("Failed to update autostart registry key: %s", exc)
        return False


def get_autostart_command_value() -> Optional[str]:
    """Read the exact stored command string from HKCU Run key, or None."""
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            AUTOSTART_REG_KEY,
            0,
            winreg.KEY_READ,
        ) as key:
            val, _ = winreg.QueryValueEx(key, AUTOSTART_VALUE_NAME)
            return str(val) if val else None
    except OSError:
        return None


def get_autostart() -> bool:
    return bool(get_autostart_command_value())


def sync_frozen_autostart(enabled: bool) -> bool:
    """Self-heal HKCU Run + StartupApproved keys when running as frozen QuickVocab.exe.

    Never writes dev python.exe paths during pytest or non-frozen dev runs.
    Returns True if the registry key was written/removed, False if skipped/already synced.
    """
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return False

    desired = get_autostart_command()
    current = get_autostart_command_value()
    if enabled:
        if current == desired and is_autostart_approved():
            return False
        ok = set_autostart(True)
        if ok:
            logger.info("Auto-healed Windows startup registry entry -> %s", desired)
        return ok
    if current is not None:
        return set_autostart(False)
    return False


class SettingsManager:
    """JSON settings manager with crash-safe atomic writes (tmp + fsync + os.replace)."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else get_app_data_dir() / "settings.json"
        self.settings = self.load()

    def load(self) -> AppSettings:
        if not self.path.exists():
            return AppSettings()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return AppSettings()
            # Migrate legacy 'autostart' key transparently
            if "start_with_windows" not in raw and "autostart" in raw:
                raw["start_with_windows"] = raw["autostart"]
            allowed = {f for f in AppSettings.__dataclass_fields__}
            filtered = {k: v for k, v in raw.items() if k in allowed}
            return AppSettings(**filtered).sanitized()
        except Exception as exc:
            logger.warning("Failed to load settings from %s: %s", self.path, exc)
            return AppSettings()

    def save(self, settings: AppSettings | None = None) -> AppSettings:
        if settings is not None:
            self.settings = settings.sanitized()
        else:
            self.settings = self.settings.sanitized()

        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(asdict(self.settings), ensure_ascii=False, indent=2)
        tmp_path = self.path.with_name(f"{self.path.name}.tmp")
        try:
            with tmp_path.open("w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self.path)
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        return self.settings
