$ErrorActionPreference = "Stop"

$repositoryRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repositoryRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    Write-Error "Virtual-environment Python not found: $python"
    exit 2
}

$exitCode = 1
$previousPythonPath = $env:PYTHONPATH
Push-Location $repositoryRoot
try {
    $env:PYTHONPATH = Join-Path $repositoryRoot "src"
    $logDirectory = Join-Path $repositoryRoot "data\runtime_logs"
    New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null
    $logFile = Join-Path $logDirectory ("runtime-" + (Get-Date -Format "yyyyMMdd") + ".log")
    "===== runtime cycle started: $(Get-Date -Format o) =====" | Out-File -FilePath $logFile -Append -Encoding utf8
    & $python -m exleasingcar_archive.runtime_runner @args *>&1 | Tee-Object -FilePath $logFile -Append
    $exitCode = $LASTEXITCODE
    "===== runtime cycle finished: $(Get-Date -Format o); exit=$exitCode =====" | Out-File -FilePath $logFile -Append -Encoding utf8
}
finally {
    if ($null -eq $previousPythonPath) {
        Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
    }
    else {
        $env:PYTHONPATH = $previousPythonPath
    }
    Pop-Location
}
exit $exitCode