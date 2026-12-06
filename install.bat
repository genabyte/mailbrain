@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title MailBrain - instalacion

echo [1/4] Creando entorno virtual .venv ...
where py >nul 2>nul
if %errorlevel%==0 (
    py -3.13 -m venv .venv
) else (
    python -m venv .venv
)
if errorlevel 1 goto :error

if not exist ".venv\Scripts\python.exe" goto :error

if not exist ".env" (
    echo [2/4] Copiando .env.example a .env ...
    copy /Y ".env.example" ".env" >nul
    if errorlevel 1 goto :error
) else (
    echo [2/4] .env ya existe; se conserva la configuracion actual.
)

echo [3/4] Instalando dependencias ...
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto :error
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto :error

echo [4/4] Instalando Chromium para la revision visual ...
".venv\Scripts\python.exe" -m playwright install chromium
if errorlevel 1 goto :warn_browser

echo.
echo Instalacion completada.
echo Ejecuta run.bat y abre http://127.0.0.1:8000/dashboard
exit /b 0

:warn_browser
echo.
echo Aviso: no se pudieron descargar los navegadores de Playwright.
echo La aplicacion funciona igual; la revision visual necesita Chromium.
echo Puedes reintentar mas tarde con: .venv\Scripts\python.exe -m playwright install chromium
exit /b 0

:error
echo.
echo Fallo en la instalacion. Revisa los mensajes anteriores.
exit /b 1
