# Registra (o elimina) una tarea diaria de Windows para MailBrain.
#
# Uso habitual, desde PowerShell:
#   powershell -ExecutionPolicy Bypass -File scripts\schedule_task.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\schedule_task.ps1 -Time 08:30 -Limit 10
#   powershell -ExecutionPolicy Bypass -File scripts\schedule_task.ps1 -Remove
#
# La tarea ejecuta `python -m app.cli run`, que sincroniza las cuentas reales y
# analiza los pendientes con el proveedor LOCAL. El CLI rechaza OpenAI/cloud:
# el análisis cloud solo se inicia desde la interfaz con confirmación explícita.

[CmdletBinding()]
param(
    [string]$TaskName = "MailBrain - sincronizacion y analisis",
    [string]$Time = "09:00",
    [ValidateRange(1, 50)]
    [int]$Limit = 25,
    [switch]$Force,
    [switch]$Remove
)

$ErrorActionPreference = "Stop"

if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Tarea eliminada (si existia): $TaskName"
    exit 0
}

$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "No se encontro .venv. Ejecuta install.bat antes de programar la tarea."
}

$arguments = "-m app.cli run --limit $Limit"
if ($Force) {
    $arguments += " --force"
}

$action = New-ScheduledTaskAction -Execute $python -Argument $arguments -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Description "MailBrain: sync local y analisis de pendientes (sin cloud)." `
    -Force | Out-Null

Write-Host "Tarea registrada: $TaskName"
Write-Host "  Ejecutable: $python"
Write-Host "  Argumentos: $arguments"
Write-Host "  Horario:    todos los dias a las $Time"
Write-Host "  Directorio: $root"
Write-Host ""
Write-Host "Comprueba el resultado en el Programador de tareas o con:"
Write-Host "  Get-ScheduledTaskInfo -TaskName `"$TaskName`""
