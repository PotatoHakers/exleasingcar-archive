$ErrorActionPreference = "Stop"

$taskName = "ExleasingcarArchive-24hRuntime"
$repositoryRoot = Split-Path -Parent $PSScriptRoot
$runner = Join-Path $repositoryRoot "scripts\run_runtime.ps1"
if (-not (Test-Path -LiteralPath $runner -PathType Leaf)) {
    Write-Error "Runtime wrapper not found: $runner"
    exit 2
}

$currentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument ("-NoProfile -ExecutionPolicy Bypass -File `"{0}`"" -f $runner) -WorkingDirectory $repositoryRoot
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddSeconds(15) -RepetitionInterval (New-TimeSpan -Minutes 1) -RepetitionDuration (New-TimeSpan -Days 1)
$principal = New-ScheduledTaskPrincipal -UserId $currentUser -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 5) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description "Runs bounded Exleasingcar Archive workers every minute for a 24-hour supervised test." -Force | Out-Null

Write-Host "Registered $taskName for user $currentUser."
Write-Host "The first run starts in approximately 15 seconds; triggers repeat every minute for 24 hours."
Write-Host "Keep this user session signed in and the computer awake and connected."
Write-Host "Remove it after the test with scripts\uninstall_24h_runtime_task.ps1."