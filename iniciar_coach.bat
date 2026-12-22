@echo off
title LoL Coach - Panel Local
cd /d "%~dp0"

set "PY="

REM 1. Probar lanzador oficial de Windows (py)
py -c "import sys" >nul 2>&1
if not errorlevel 1 set "PY=py"

REM 2. Si no existe py, probar python (verificando que no sea el alias vacio de Microsoft Store)
if "%PY%"=="" (
  python -c "import sys" >nul 2>&1
  if not errorlevel 1 set "PY=python"
)

REM 3. Respaldo: buscar Python instalado en AppData\Local (Python Install Manager / python.org)
if "%PY%"=="" (
  for /d %%D in ("%LOCALAPPDATA%\Python\pythoncore-*") do (
    if exist "%%D\python.exe" set "PY=%%D\python.exe"
  )
)
if "%PY%"=="" (
  for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python*") do (
    if exist "%%D\python.exe" set "PY=%%D\python.exe"
  )
)

if "%PY%"=="" (
  echo [ERROR] No se encontro Python instalado. Instalalo desde https://www.python.org/downloads/
  pause
  exit /b 1
)

echo ==================================================
echo   LoL Coach - Usando: %PY%
echo   Buscando actualizaciones...
echo ==================================================
"%PY%" updater.py

REM Auto-instalar librerias si faltan
"%PY%" -c "import flask, requests, dotenv, edge_tts" >nul 2>&1
if errorlevel 1 (
  echo Instalando librerias necesarias por primera vez...
  "%PY%" -m pip install flask requests python-dotenv edge-tts urllib3 --quiet
)

echo.
echo ==================================================
echo   Iniciando panel local: http://127.0.0.1:5000
echo ==================================================
echo.

start "" cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:5000"
"%PY%" app.py

if errorlevel 1 (
  echo.
  echo [ERROR] No se pudo iniciar app.py.
  pause
)
