@echo off
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" (
    set "PYEXE=.venv\Scripts\python.exe"
) else if exist "venv\Scripts\python.exe" (
    set "PYEXE=venv\Scripts\python.exe"
) else (
    set "PYEXE=python"
)

"%PYEXE%" -m app.main
if errorlevel 1 (
    echo.
    echo [QuickVocab] Ishga tushirishda xatolik yuz berdi. Log: %%APPDATA%%\QuickVocab\app.log
    pause
)
