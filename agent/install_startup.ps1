$ErrorActionPreference = "Stop"

$taskName = "TimeTrackerAgent"
$agentDir = $PSScriptRoot
$projectDir = Split-Path $agentDir -Parent
$configPath = Join-Path $agentDir "config.json"

if (-not (Test-Path $configPath)) {
    Copy-Item (Join-Path $agentDir "config.example.json") $configPath
    Write-Output "Se creó agent\config.json; revisa server_url y token antes de usarlo."
}

$venvPython = Join-Path $projectDir ".venv\Scripts\python.exe"
if (Test-Path $venvPython) {
    $pythonPath = $venvPython
} else {
    $pythonPath = (& python -c "import sys; print(sys.executable)").Trim()
    if ($LASTEXITCODE -ne 0 -or -not $pythonPath) {
        throw "No se pudo localizar Python. Instala Python para Windows y vuelve a intentarlo."
    }
}
$pythonwPath = Join-Path (Split-Path $pythonPath -Parent) "pythonw.exe"
if (-not (Test-Path $pythonwPath)) {
    throw "No se encontró pythonw.exe junto a $pythonPath. Instala Python para Windows."
}
& $pythonPath -c "import pystray, webview; from PIL import Image"
if ($LASTEXITCODE -ne 0) {
    throw "Faltan dependencias. Ejecuta: `"$pythonPath`" -m pip install -r agent\requirements-windows.txt"
}

$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$arguments = '-m agent.agent --tray --config "{0}"' -f $configPath
$action = New-ScheduledTaskAction -Execute $pythonwPath -Argument $arguments -WorkingDirectory $projectDir
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $identity
$principal = New-ScheduledTaskPrincipal -UserId $identity -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit ([TimeSpan]::Zero)

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger `
    -Principal $principal -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName $taskName
Write-Output "Time Tracker iniciará al iniciar sesión y seguirá activo en la bandeja. Cierra la ventana para ocultarla; usa Salir en el icono para detenerlo."
