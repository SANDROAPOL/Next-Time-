@echo off
REM Inicia el agente local (el servidor debe estar corriendo: run_demo.bat)
cd /d %~dp0
set PY=python
if exist .venv\Scripts\python.exe set PY=.venv\Scripts\python.exe
if not exist agent\config.json copy agent\config.example.json agent\config.json >nul
%PY% -m agent.agent --config agent\config.json
pause
