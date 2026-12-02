$ErrorActionPreference = "Stop"

$repositoryRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repositoryRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    Write-Error "Virtual-environment Python not found: $python"
    exit 2
}

$exitCode = 1
$logFile = $null
$cycleStarted = $false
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
    $cycleStarted = $true

    try {
        # -u makes parent and child Python progress visible in the log immediately.
        # Redirect native stderr before Tee-Object so tracebacks stay in the log
        # without PowerShell 5 escalating NativeCommandError.
        # Windows PowerShell 5 can promote native stderr records to terminating
        # NativeCommandError values when ErrorActionPreference is Stop. Continue
        # here so Tee-Object captures the complete Python traceback.
        $nativeErrorActionPreference = $ErrorActionPreference
        try {
            $ErrorActionPreference = "Continue"
            & $python -u -m exleasingcar_archive.runtime_runner @args 2>&1 |
                Tee-Object -FilePath $logFile -Append
            $exitCode = $LASTEXITCODE
        }
        finally {
            $ErrorActionPreference = $nativeErrorActionPreference
        }
    }
    catch {
        $exitCode = 1
        ($_ | Out-String) | Out-File -FilePath $logFile -Append -Encoding utf8
    }
    finally {
        if ($cycleStarted) {
            "===== runtime cycle finished: $(Get-Date -Format o); exit=$exitCode =====" |
                Out-File -FilePath $logFile -Append -Encoding utf8
        }
    }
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
