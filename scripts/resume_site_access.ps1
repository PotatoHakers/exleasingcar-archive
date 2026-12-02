param(
    [string]$DatabasePath = "data\exleasingcar_archive.sqlite3"
)

$ErrorActionPreference = "Stop"
$repositoryRoot = Split-Path -Parent $PSScriptRoot
$taskName = "ExleasingcarArchive-24hRuntime"

if (-not [System.IO.Path]::IsPathRooted($DatabasePath)) {
    $DatabasePath = Join-Path $repositoryRoot $DatabasePath
}
$DatabasePath = [System.IO.Path]::GetFullPath($DatabasePath)
$markerPath = Join-Path (Split-Path -Parent $DatabasePath) "site-access-paused.json"

$task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($task -and $task.State -eq "Running") {
    throw "Stop the scheduled task before clearing the site-access pause marker."
}

if (-not (Test-Path -LiteralPath $markerPath -PathType Leaf)) {
    Write-Host "No site-access pause marker exists: $markerPath"
    exit 0
}

Remove-Item -LiteralPath $markerPath -Force
Write-Host "Removed the site-access pause marker for $DatabasePath."
Write-Host "Only do this after manually confirming the website permits normal access."

if ($task) {
    Start-ScheduledTask -TaskName $taskName
    Write-Host "Started the registered long-lived runtime task."
}
else {
    Write-Host "No runtime task is registered. Register it before starting collection."
}
