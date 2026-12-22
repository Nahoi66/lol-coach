@echo off
title LoL Coach - Auto-Update & Panel Local
cd /d "%~dp0"

echo ==================================================
echo   LoL Coach - Buscando actualizaciones...
echo ==================================================
python updater.py

echo.
echo ==================================================
echo   Iniciando panel local: http://127.0.0.1:5000
echo ==================================================
echo.

start "" cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:5000"
python app.py

if errorlevel 1 (
  echo.
  echo [ERROR] No se pudo iniciar app.py. Verifica Python y dependencias.
  pause
)
