"""Tests for settings defaults, atomic fsync persistence, hotkeys & frozen startup self-healing."""

from pathlib import Path
from unittest.mock import patch

from app import settings as settings_mod
from app.settings import (
    MOD_ALT,
    MOD_CONTROL,
    AppSettings,
    SettingsManager,
    is_common_shortcut,
    normalize_hotkey,
    parse_hotkey,
    sync_frozen_autostart,
    validate_hotkey,
)


def test_optimal_out_of_the_box_defaults():
    cfg = AppSettings()
    assert cfg.hotkey == "Alt+T"
    assert cfg.snip_hotkey == "Alt+S"
    assert cfg.replace_hotkey == "Alt+R"
    assert cfg.spotlight_hotkey == "Alt+Shift+Q"
    assert cfg.direction == "smart_en_uz"
    assert cfg.screenshot_ocr is True
    assert cfg.double_ctrl_c is False
    assert cfg.theme == "auto"
    assert cfg.start_with_windows is True
    assert cfg.autostart is True


def test_hotkey_normalize_and_parse():
    assert normalize_hotkey("alt + t") == "Alt+T"
    assert normalize_hotkey("shift+ctrl+q") == "Ctrl+Shift+Q"

    mods, vk = parse_hotkey("Ctrl+Alt+T")
    assert mods == (MOD_CONTROL | MOD_ALT)
    assert vk == ord("T")


def test_hotkey_validation_and_common_warning():
    valid, norm, msg = validate_hotkey("Alt+T")
    assert valid is True
    assert norm == "Alt+T"
    assert msg == ""

    valid_c, norm_c, warn = validate_hotkey("Ctrl+T")
    assert valid_c is True
    assert norm_c == "Ctrl+T"
    assert "brauzer" in warn.lower() or "keng" in warn.lower()
    assert is_common_shortcut("ctrl+t") is True

    valid_bad, _, err = validate_hotkey("T")
    assert valid_bad is False
    assert err != ""


def test_atomic_fsync_persistence_and_legacy_migration(tmp_path: Path):
    cfg_path = tmp_path / "settings.json"
    mgr = SettingsManager(cfg_path)
    assert mgr.settings.hotkey == "Alt+T"

    updated = AppSettings(
        hotkey="Ctrl+Shift+Q",
        double_ctrl_c=True,
        show_empty_notice=False,
        start_with_windows=False,
        direction="en_uz",
        theme="light",
    )
    with (
        patch.object(settings_mod.os, "fsync", wraps=settings_mod.os.fsync) as mock_fsync,
        patch.object(settings_mod.os, "replace", wraps=settings_mod.os.replace) as mock_replace,
    ):
        mgr.save(updated)
        mock_fsync.assert_called_once()
        mock_replace.assert_called_once()
        src_arg, dst_arg = mock_replace.call_args[0]
        assert str(src_arg).endswith("settings.json.tmp")
        assert Path(dst_arg) == cfg_path

    # No leftover .tmp file
    assert not (tmp_path / "settings.json.tmp").exists()

    reloaded = SettingsManager(cfg_path).settings
    assert reloaded.hotkey == "Ctrl+Shift+Q"
    assert reloaded.double_ctrl_c is True
    assert reloaded.show_empty_notice is False
    assert reloaded.start_with_windows is False
    assert reloaded.direction == "en_uz"
    assert reloaded.theme == "light"

    # Legacy JSON using 'autostart' key migrates seamlessly
    cfg_path.write_text('{"hotkey": "Alt+T", "autostart": false}', encoding="utf-8")
    migrated = SettingsManager(cfg_path).settings
    assert migrated.start_with_windows is False

    # Corrupt JSON falls back safely to defaults
    cfg_path.write_text("{bad json", encoding="utf-8")
    recovered = SettingsManager(cfg_path).settings
    assert recovered.hotkey == "Alt+T"
    assert recovered.start_with_windows is True


def test_frozen_autostart_self_healing_and_dev_guard():
    # Non-frozen dev mode MUST NEVER touch Windows Registry
    with (
        patch.object(settings_mod.sys, "frozen", False, create=True),
        patch.object(settings_mod, "set_autostart") as mock_set,
    ):
        assert sync_frozen_autostart(True) is False
        mock_set.assert_not_called()

    # Frozen mode with missing registry entry -> auto-enables
    with (
        patch.object(settings_mod.sys, "frozen", True, create=True),
        patch.object(settings_mod.sys, "executable", r"C:\Apps\QuickVocab\QuickVocab.exe"),
        patch.object(settings_mod, "get_autostart_command_value", return_value=None),
        patch.object(settings_mod, "set_autostart", return_value=True) as mock_set,
    ):
        assert sync_frozen_autostart(True) is True
        mock_set.assert_called_once_with(True)

    # Frozen mode moved to a NEW folder -> auto-heals stale path
    with (
        patch.object(settings_mod.sys, "frozen", True, create=True),
        patch.object(settings_mod.sys, "executable", r"D:\Moved\QuickVocab\QuickVocab.exe"),
        patch.object(
            settings_mod,
            "get_autostart_command_value",
            return_value=r'"C:\Old\QuickVocab\QuickVocab.exe"',
        ),
        patch.object(settings_mod, "set_autostart", return_value=True) as mock_set,
    ):
        assert sync_frozen_autostart(True) is True
        mock_set.assert_called_once_with(True)

    # Frozen mode already matching -> no redundant write
    with (
        patch.object(settings_mod.sys, "frozen", True, create=True),
        patch.object(settings_mod.sys, "executable", r"D:\Moved\QuickVocab\QuickVocab.exe"),
        patch.object(
            settings_mod,
            "get_autostart_command_value",
            return_value=r'"D:\Moved\QuickVocab\QuickVocab.exe"',
        ),
        patch.object(settings_mod, "set_autostart") as mock_set,
    ):
        assert sync_frozen_autostart(True) is False
        mock_set.assert_not_called()

    # Frozen mode disabled while registry entry exists -> removes entry
    with (
        patch.object(settings_mod.sys, "frozen", True, create=True),
        patch.object(
            settings_mod,
            "get_autostart_command_value",
            return_value=r'"D:\Moved\QuickVocab\QuickVocab.exe"',
        ),
        patch.object(settings_mod, "set_autostart", return_value=True) as mock_set,
    ):
        assert sync_frozen_autostart(False) is True
        mock_set.assert_called_once_with(False)
