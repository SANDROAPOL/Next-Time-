@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ============================================================
echo  Compilando Time Tracker Desktop Agent para Windows RDP
echo ============================================================

python -m pip install --upgrade pip
if errorlevel 1 exit /b 1

python -m pip install -r requirements.txt -r agent\requirements-windows.txt pyinstaller
if errorlevel 1 exit /b 1

pyinstaller --clean --noconfirm TimeTracker.spec
if errorlevel 1 exit /b 1

if not exist "dist\TimeTracker\config.example.json" (
    copy /Y "agent\config.example.json" "dist\TimeTracker\config.example.json" >nul
)

echo.
echo [OK] Binario compilado en: dist\TimeTracker\TimeTracker.exe
echo.
echo Despliegue en Servidor Windows RDP:
echo   1. Copiar carpeta dist\TimeTracker\ a "C:\Program Files\TimeTracker\"
echo   2. Crear "C:\Program Files\TimeTracker\config.json" o archivo ".env" con SUPABASE_DB_URL
echo   3. Registrar arranque por sesion RDP en:
echo      HKLM\Software\Microsoft\Windows\CurrentVersion\Run -> "C:\Program Files\TimeTracker\TimeTracker.exe"
echo   4. Acceso directo opcional en Escritorio para abrir Mi Track y Corte de Dia:
echo      "C:\Program Files\TimeTracker\TimeTracker.exe" --ui
endlocal
