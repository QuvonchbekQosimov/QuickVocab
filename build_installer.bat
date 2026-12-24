@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"

echo === [1/3] Ikonka va QuickVocab.exe tayyorlanmoqda ===
if not exist "assets\quickvocab.ico" (
    python scripts\generate_icon.py
    if errorlevel 1 (
        echo [QuickVocab] Xato: ikonka yaratilmadi!
        exit /b 1
    )
)

call build_exe.bat
if errorlevel 1 (
    echo [QuickVocab] Xato: build_exe.bat muvaffaqiyatsiz tugadi!
    exit /b 1
)

echo.
echo === [2/3] Inno Setup 6 ISCC.exe qidirilmoqda ===
set "ISCC="
call :find_iscc

if not defined ISCC (
    echo [QuickVocab] Inno Setup 6 topilmadi. winget orqali o'rnatilmoqda...
    winget install -e --id JRSoftware.InnoSetup --silent --accept-package-agreements --accept-source-agreements
    call :find_iscc
)

if not defined ISCC (
    echo.
    echo [QuickVocab] XATO: Inno Setup 6 ISCC.exe topilmadi va avtomatik o'rnatilmadi.
    echo Yuklab olish manzili: https://jrsoftware.org/isdl.php
    echo ERROR: Inno Setup 6 not found. Download from https://jrsoftware.org/isdl.php
    exit /b 1
)

echo Topildi: "!ISCC!"
echo.
echo === [3/3] Installer yig'ilmoqda: dist\QuickVocab_Setup.exe ===
"!ISCC!" "installer\quickvocab.iss"
if errorlevel 1 (
    echo [QuickVocab] Xato: ISCC kompilyatsiyasi muvaffaqiyatsiz tugadi!
    exit /b 1
)

if exist "dist\QuickVocab_Setup.exe" (
    powershell -NoProfile -Command "$mb = [math]::Round((Get-Item 'dist\QuickVocab_Setup.exe').Length / 1MB, 2); Write-Host ('[QuickVocab] TAYYOR: ' + (Resolve-Path 'dist\QuickVocab_Setup.exe').Path + ' (' + $mb + ' MB)')"
) else (
    echo [QuickVocab] Xato: dist\QuickVocab_Setup.exe yaratilmadi!
    exit /b 1
)
exit /b 0

:find_iscc
for %%P in (
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
    "C:\Program Files\Inno Setup 6\ISCC.exe"
    "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
) do (
    if not defined ISCC if exist "%%~P" set "ISCC=%%~P"
)
if not defined ISCC (
    where ISCC.exe >nul 2>nul
    if not errorlevel 1 (
        for /f "delims=" %%I in ('where ISCC.exe') do (
            if not defined ISCC set "ISCC=%%I"
        )
    )
)
exit /b 0
