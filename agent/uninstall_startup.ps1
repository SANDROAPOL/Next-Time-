$ErrorActionPreference = "Stop"

$taskName = "TimeTrackerAgent"
$task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($task) {
    Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    Write-Output "Se quitó el inicio automático de Time Tracker."
} else {
    Write-Output "No existe la tarea de inicio automático de Time Tracker."
}
