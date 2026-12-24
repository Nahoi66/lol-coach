@echo off
setlocal
cd /d "%~dp0"

echo ============================================
echo   Compilando EloForge (.exe --onedir)
echo ============================================

REM Opcional: inyectar WORKER_URL publica sin incluir .env ni secretos locales
if not "%ELOFORGE_WORKER_URL%"=="" (
  echo Generando build_config.json con WORKER_URL=%ELOFORGE_WORKER_URL%
  python -c "import json, os; json.dump({'WORKER_URL': os.environ['ELOFORGE_WORKER_URL'], 'GITHUB_REPO': 'Nahoi66/lol-coach', 'GITHUB_BRANCH': 'main'}, open('build_config.json', 'w', encoding='utf-8'), indent=2)"
) else (
  python -c "import json; json.dump({'GITHUB_REPO': 'Nahoi66/lol-coach', 'GITHUB_BRANCH': 'main'}, open('build_config.json', 'w', encoding='utf-8'), indent=2)"
)

if exist "build" rmdir /s /q "build"
if exist "dist\EloForge" rmdir /s /q "dist\EloForge"

pyinstaller --noconfirm EloForge.spec
set BUILD_ERR=%ERRORLEVEL%

if exist "build_config.json" del /f /q "build_config.json"

if not "%BUILD_ERR%"=="0" (
  echo [ERROR] Fallo la compilacion de PyInstaller.
  exit /b %BUILD_ERR%
)

REM Verificacion de seguridad: nunca debe existir .env dentro de dist\EloForge
if exist "dist\EloForge\.env" del /f /q "dist\EloForge\.env"
if exist "dist\EloForge\_internal\.env" del /f /q "dist\EloForge\_internal\.env"

echo.
echo [OK] Compilacion lista en: dist\EloForge\EloForge.exe
echo      (Sin consola negra, System Tray activo, datos en %%APPDATA%%\EloForge)
endlocal
