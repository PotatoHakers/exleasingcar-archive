$ErrorActionPreference = "Stop"

$taskName = "ExleasingcarArchive-24hRuntime"
$task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($null -eq $task) {
    Write-Host "Task $taskName is not registered."
    exit 0
}

if ($task.State -eq "Running") {
    Stop-ScheduledTask -TaskName $taskName
}
Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
Write-Host "Removed $taskName. Archive data and schedule sidecars were not changed."