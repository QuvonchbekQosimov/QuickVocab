@echo off
setlocal
cd /d "%~dp0"

if not exist "assets\quickvocab.ico" (
    echo [QuickVocab] Ikonka yaratilmoqda...
    python scripts\generate_icon.py
)

echo [QuickVocab] Tezkor --onedir EXE yig'ilmoqda...
python -m PyInstaller --noconfirm --clean --noconsole --onedir --name QuickVocab ^
    --icon=assets\quickvocab.ico ^
    --collect-data=certifi ^
    --hidden-import=certifi ^
    --hidden-import=PyQt6.QtMultimedia ^
    --hidden-import=PyQt6.QtNetwork ^
    --hidden-import=PyQt6.QtSvg ^
    --hidden-import=app.icons ^
    --hidden-import=app.win_effects ^
    --hidden-import=app.ui_vocab ^
    --hidden-import=app.ui_settings ^
    --hidden-import=app.ui_snipper ^
    --hidden-import=app.ui_spotlight ^
    --hidden-import=app.audio ^
    --hidden-import=app.ocr ^
    --hidden-import=PIL.Image ^
    --hidden-import=PIL.ImageOps ^
    --hidden-import=winrt.windows.media.ocr ^
    --hidden-import=winrt.windows.graphics.imaging ^
    --hidden-import=winrt.windows.storage.streams ^
    app\main.py

if errorlevel 1 (
    echo.
    echo [QuickVocab] Build xatolik bilan tugadi!
    exit /b 1
)

echo.
echo [QuickVocab] Tayyor: dist\QuickVocab\QuickVocab.exe
