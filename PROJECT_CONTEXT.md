# QuickVocab — Project Context (Compact Reference)

Windows 11 v2.1 popup translator, Smart EN↔UZ, 1-Step Snip OCR, Replace-in-Place, Spotlight & SRS Vocab (Python 3.14, PyQt6, Win32 ctypes).

## File Map
- `app/main.py` — Entry, `SingleInstance`, crash shield, `HistoryBuffer` (20-item ring buffer), `AppController` (4 hotkeys, live theme, lazy UI).
- `app/settings.py` — `AppSettings` (`start_with_windows=True`, `theme="auto"`, `Alt+T`/`Alt+S`/`Alt+R`/`Alt+Shift+Q`, `smart_en_uz`, `screenshot_ocr=True`), fsync atomic save, `sync_frozen_autostart()`, `check_hotkey_conflicts()`.
- `app/icons.py` — Lucide-style monochrome inline SVG icons (`QSvgRenderer`, HiDPI, dynamic theme recoloring, `hex_to_colorref()`).
- `app/win_effects.py` — Safe 64-bit `dwmapi.DwmSetWindowAttribute` helper (Win11 rounded corners, dark/light titlebar, Mica backdrop, fallback).
- `app/theme.py` — Dual `DARK_PALETTE`/`LIGHT_PALETTE`, Windows registry auto-detect, QSS builders, multi-res vector `create_app_icon(paused)`.
- `app/db.py` — `CacheDB` (SQLite WAL, LRU max 5000), `VocabDB` (non-destructive SRS migration: `review_count`, `interval_days`, `next_review_at`).
- `app/clipboard_win32.py` — Win32 backup/restore, `read_clipboard_image()`, `replace_selection_with_text()`, seq-num polling.
- `app/ocr.py` — Lazy native WinRT OCR (`en-US`/user-profile), 2× LANCZOS upscale + 16px pad, sentence line-join cleanup.
- `app/hotkey.py` — 4-hotkey `RegisterHotKey`, `WM_POWERBROADCAST` sleep/wake recovery (1s timer), optional double `Ctrl+C`.
- `app/translator.py` — Text hygiene, `is_likely_uzbek()`, Smart EN↔UZ, GTX HTTP 429 60s circuit-breaker + MyMemory fallback.
- `app/dictionary.py` — `DictionaryService` (`api.dictionaryapi.dev`; enriches translated English word on `uz_en`).
- `app/audio.py` — Lazy `QMediaPlayer`/`QAudioOutput`, `%TEMP%\QuickVocab\audio` cache (auto-prune >20 MB).
- `app/ui_popup.py` — Single reused `PopupWindow` (SVG icons, 78%/52% `SkeletonLoader`, direction+OCR badge), `StatusPill`, `clamp_popup_position()`.
- `app/ui_snipper.py` — Lazy `SnipOverlay` (pre-captured clean HiDPI multi-monitor desktop crop, never touches clipboard).
- `app/ui_spotlight.py` — Lazy `SpotlightBar` (480px frameless, 400ms debounce, `Up`/`Down` 20-item history, SVG icons, Copy/Save).
- `app/ui_vocab.py` — Lazy `VocabWindow` (2 tabs: **Ro'yxat** + **Takrorlash/Flashcards** SRS `1d→3d→7d→14d→30d`, SVG icons, DWM titlebar).
- `app/ui_settings.py` — Lazy `SettingsWindow` (4 `HotkeyRecorder`s, live `auto`/`dark`/`light` theme switcher, self-conflict check, DWM titlebar).
- `app/tray.py` — `TrayController` (vector HiDPI icon + paused badge, theme-aware SVG Uzbek menu).
- `tests/` — 59 `pytest` tests (incl. `test_settings.py`, `test_qa_40_scenarios.py`, `test_v2_features.py`, `test_v21_polish.py`).
- `run.bat` / `build_exe.bat` (`--onedir` + `--icon`) / `build_installer.bat` / `installer/quickvocab.iss` / `scripts/generate_icon.py` / `assets/quickvocab.ico`.

## Hotkeys (Default, Customizable)
- `Alt+T`: Popup translate / Screenshot OCR fallback
- `Alt+S`: 1-Step Snip & Translate (pre-capture clean desktop)
- `Alt+R`: Replace In-Place (strict safety guards; restores clipboard)
- `Alt+Shift+Q`: Spotlight Quick-Translate Bar (`↑`/`↓` recalls last 20 translations)

## Win32 & PyQt6 Invariants
- 0.0% idle CPU: `RegisterHotKey` + `WM_HOTKEY` + `WM_POWERBROADCAST` + `TaskbarCreated` tray recovery; `SkeletonLoader` stops on result/error/hide.
- Lazy-loaded `VocabWindow`, `SettingsWindow`, `SnipOverlay`, `SpotlightBar`, `QMediaPlayer`, `PIL`, `winrt`.
- Single instance via `CreateMutexW` + `QLocalServer`; 64-bit safe `ctypes` `argtypes`/`restype` on all Win32 & DWM calls.
- Clipboard: `MapVirtualKeyW` scan codes, Alt-menu suppression, 220ms+250ms retry polling, `Win+V` history exclusion flags.
- Popup 180ms anti-self-dismiss guard; Spotlight `SetForegroundWindow` focus; `HTTPAdapter` 1 fast connect retry; identity guard.
- All HTTP/audio/OCR runs on `QThreadPool` (`Qt.ConnectionType.QueuedConnection`), `timeout=(1.5, 3.0)`.
- GTX HTTP 429 triggers 60s cooldown circuit-breaker -> routes directly to MyMemory (never sends `auto`).
- `dist\QuickVocab\QuickVocab.exe` (`--onedir`) bundles `PyQt6.QtSvg` + `certifi` + `PIL` + `winrt`; auto-heals `HKCU\...\Run\QuickVocab` only when frozen & `start_with_windows=True`.

## Data Paths
- `%APPDATA%\QuickVocab\{settings.json, cache.db, vocab.db, app.log}`
- `%TEMP%\QuickVocab\audio\` (auto-pruned >20 MB)

## Commands
- Run: `run.bat` or `python -m app.main`
- Test: `python -m pytest -v`
- Build EXE: `build_exe.bat` -> `dist\QuickVocab\QuickVocab.exe`
- Build Installer: `build_installer.bat` -> `dist\QuickVocab_Setup.exe` (Inno Setup 6, no admin, `lzma2/ultra64`)
