$ErrorActionPreference = "Stop"

$repositoryRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repositoryRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    Write-Error "Virtual-environment Python not found: $python"
    exit 2
}

$exitCode = 1
$previousPythonPath = $env:PYTHONPATH
$previousPythonUtf8 = $env:PYTHONUTF8
Push-Location $repositoryRoot
try {
    $env:PYTHONPATH = Join-Path $repositoryRoot "src"
    $env:PYTHONUTF8 = "1"
    $logDirectory = Join-Path $repositoryRoot "data\runtime_logs"
    New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null
    $logFile = Join-Path $logDirectory ("runtime-" + (Get-Date -Format "yyyyMMdd") + ".log")
    "===== runtime cycle started: $(Get-Date -Format o) =====" | Out-File -FilePath $logFile -Append -Encoding utf8

    # Redirect native stderr into the success stream before Tee-Object.
    # This avoids PowerShell 5 turning Python tracebacks into terminating
    # NativeCommandError records when ErrorActionPreference is Stop.
    & $python -m exleasingcar_archive.runtime_runner @args 2>&1 |
        Tee-Object -FilePath $logFile -Append
    $exitCode = $LASTEXITCODE

    "===== runtime cycle finished: $(Get-Date -Format o); exit=$exitCode =====" |
        Out-File -FilePath $logFile -Append -Encoding utf8
}
finally {
    if ($null -eq $previousPythonPath) {
        Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
    }
    else {
        $env:PYTHONPATH = $previousPythonPath
    }
    if ($null -eq $previousPythonUtf8) {
        Remove-Item Env:PYTHONUTF8 -ErrorAction SilentlyContinue
    }
    else {
        $env:PYTHONUTF8 = $previousPythonUtf8
    }
    Pop-Location
}
exit $exitCode
