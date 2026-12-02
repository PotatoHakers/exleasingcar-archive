param(
    [string]$DatabasePath = "data\exleasingcar_archive.sqlite3",
    [ValidateRange(0, 8760)]
    [double]$RunHours = 24
)

$ErrorActionPreference = "Stop"

$taskName = "ExleasingcarArchive-24hRuntime"
$repositoryRoot = Split-Path -Parent $PSScriptRoot
$runner = Join-Path $repositoryRoot "scripts\run_runtime.ps1"
if (-not (Test-Path -LiteralPath $runner -PathType Leaf)) {
    throw "Runtime wrapper not found: $runner"
}

if (-not [System.IO.Path]::IsPathRooted($DatabasePath)) {
    $DatabasePath = Join-Path $repositoryRoot $DatabasePath
}
$DatabasePath = [System.IO.Path]::GetFullPath($DatabasePath)
if (-not (Test-Path -LiteralPath $DatabasePath -PathType Leaf)) {
    throw "Archive database does not exist: $DatabasePath. The installer will not create an empty database."
}

$existingTask = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($existingTask -and $existingTask.State -eq "Running") {
    throw "Task $taskName is running. Stop the current task before changing its database target."
}

$currentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$taskArguments = '-NoProfile -ExecutionPolicy Bypass -File "' + $runner + '" --database "' + $DatabasePath + '" --run-hours ' + $RunHours
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $taskArguments -WorkingDirectory $repositoryRoot
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddSeconds(15)
$principal = New-ScheduledTaskPrincipal -UserId $currentUser -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description "Runs one long-lived Exleasingcar Archive browser session against $DatabasePath." -Force | Out-Null

Write-Host "Registered $taskName for user $currentUser."
Write-Host "Archive database: $DatabasePath"
if ($RunHours -eq 0) {
    Write-Host "The task starts once, opens Chromium once, and runs until manually stopped."
}
else {
    Write-Host "The task starts once, opens Chromium once, and keeps that browser session for $RunHours hour(s)."
}
Write-Host "Bootstrap, live-watch, and routine schedules run inside one process and browser context."
Write-Host "Keep this user session signed in and the computer awake and connected."
Write-Host "RunHours = 0 keeps the browser session alive until you stop the task manually."
Write-Host "Stop/remove it with scripts\uninstall_24h_runtime_task.ps1."
