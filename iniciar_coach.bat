@echo off
title LoL Coach - Iniciando...
cd /d "%~dp0"

set "PY="
set "PYW="

REM 1. Probar lanzador oficial de Windows (py / pyw)
py -c "import sys" >nul 2>&1
if not errorlevel 1 (
  set "PY=py"
  pyw -c "import sys" >nul 2>&1
  if not errorlevel 1 set "PYW=pyw"
)

REM 2. Si no existe py, probar python / pythonw
if "%PY%"=="" (
  python -c "import sys" >nul 2>&1
  if not errorlevel 1 (
    set "PY=python"
    where pythonw >nul 2>&1
    if not errorlevel 1 set "PYW=pythonw"
  )
)

REM 3. Respaldo: buscar Python instalado en AppData\Local
if "%PY%"=="" (
  for /d %%D in ("%LOCALAPPDATA%\Python\pythoncore-*") do (
    if exist "%%D\python.exe" (
      set "PY=%%D\python.exe"
      if exist "%%D\pythonw.exe" set "PYW=%%D\pythonw.exe"
    )
  )
)
if "%PY%"=="" (
  for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python*") do (
    if exist "%%D\python.exe" (
      set "PY=%%D\python.exe"
      if exist "%%D\pythonw.exe" set "PYW=%%D\pythonw.exe"
    )
  )
)

if "%PY%"=="" (
  echo [ERROR] No se encontro Python instalado. Instalalo desde https://www.python.org/downloads/
  pause
  exit /b 1
)

echo Buscando actualizaciones de LoL Coach...
"%PY%" updater.py

REM Auto-instalar librerias si faltan
"%PY%" -c "import flask, requests, dotenv, edge_tts" >nul 2>&1
if errorlevel 1 (
  echo Instalando librerias necesarias...
  "%PY%" -m pip install flask requests python-dotenv edge-tts urllib3 --quiet
)

REM Si ya esta corriendo en puerto 5000, solo abrir el navegador
netstat -ano | findstr ":5000 " | findstr "LISTENING" >nul 2>&1
if not errorlevel 1 (
  start "" http://127.0.0.1:5000
  exit /b 0
)

REM Arrancar servidor en segundo plano SIN ventana negra (usando pythonw / pyw)
if not "%PYW%"=="" (
  start "" "%PYW%" app.py
  timeout /t 2 /nobreak >nul
  start "" http://127.0.0.1:5000
  exit /b 0
)

REM Respaldo si no existiera pythonw
start "" cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:5000"
"%PY%" app.py
