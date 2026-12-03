@echo off
REM Levanta el servidor con datos de demostracion en http://localhost:8000
cd /d %~dp0
set PY=python
if exist .venv\Scripts\python.exe set PY=.venv\Scripts\python.exe
del /q timetracker.db timetracker.db-wal timetracker.db-shm 2>nul
start "Time Tracker - Servidor" %PY% -m uvicorn server.main:app --port 8000
timeout /t 4 >nul
%PY% demo\simulate_day.py
start http://localhost:8000
