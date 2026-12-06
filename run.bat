@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title MailBrain

if not exist ".venv\Scripts\python.exe" (
    echo No se encontro el entorno virtual. Ejecutando install.bat ...
    call "%~dp0install.bat"
    if errorlevel 1 exit /b 1
)

echo.
echo MailBrain se inicia en http://127.0.0.1:8000/dashboard
echo Pulsa CTRL+C para detener el servidor.
echo.

".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000
exit /b %ERRORLEVEL%
