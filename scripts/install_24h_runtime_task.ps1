param(
    [string]$DatabasePath = "data\exleasingcar_archive.sqlite3",
    [ValidateRange(5, 60)]
    [int]$IntervalMinutes = 15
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
$taskArguments = '-NoProfile -ExecutionPolicy Bypass -File "' + $runner + '" --database "' + $DatabasePath + '"'
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $taskArguments -WorkingDirectory $repositoryRoot
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddSeconds(15) -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes) -RepetitionDuration (New-TimeSpan -Days 1)
$principal = New-ScheduledTaskPrincipal -UserId $currentUser -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 5) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description "Runs bounded Exleasingcar Archive workers against $DatabasePath for a supervised 24-hour test." -Force | Out-Null

Write-Host "Registered $taskName for user $currentUser."
Write-Host "Archive database: $DatabasePath"
Write-Host "The first run starts in approximately 15 seconds; triggers repeat every $IntervalMinutes minute(s) for 24 hours."
Write-Host "Task Scheduler ignores a new trigger while a previous cycle is still running."
Write-Host "Keep this user session signed in and the computer awake and connected."
Write-Host "Remove it after the test with scripts\uninstall_24h_runtime_task.ps1."
