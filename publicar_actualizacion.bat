@echo off
title Publicar actualizacion de LoL Coach a GitHub
cd /d "%~dp0"

if not exist ".git" (
  echo [INFO] Esta carpeta aun no esta conectada a un repositorio de GitHub.
  echo Conecta primero tu repo con: git init ^&^& git remote add origin https://github.com/TU_USUARIO/lol-coach.git
  pause
  exit /b 1
)

set /p MSG="Describe el cambio (o Enter para 'Actualizacion LoL Coach'): "
if "%MSG%"=="" set MSG=Actualizacion LoL Coach

git add .
git commit -m "%MSG%"
git push -u origin main

echo.
echo Listo! Cuando tu hermano abra iniciar_coach.bat recibira esta actualizacion automaticamente.
pause
