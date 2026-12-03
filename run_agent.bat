@echo off
REM Inicia el agente local en segundo plano con un icono en la bandeja.
cd /d "%~dp0"
set "PY=python"
set "PYW=pythonw"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if exist ".venv\Scripts\pythonw.exe" (
    set "PYW=.venv\Scripts\pythonw.exe"
)
if not exist agent\config.json copy agent\config.example.json agent\config.json >nul
"%PY%" -c "import pystray, webview; from PIL import Image" >nul 2>nul
if errorlevel 1 (
    echo Instala las dependencias con: "%PY%" -m pip install -r agent\requirements-windows.txt
    pause
    exit /b 1
)
if /i "%PYW%"=="pythonw" (
    where.exe pythonw >nul 2>nul
    if errorlevel 1 (
        echo No se encontro pythonw.exe en PATH. Instala Python para Windows.
        exit /b 1
    )
) else if not exist "%PYW%" (
    echo No se encontro pythonw.exe junto a Python. Instala Python para Windows.
    exit /b 1
)
start "" "%PYW%" -m agent.agent --tray --config agent\config.json
