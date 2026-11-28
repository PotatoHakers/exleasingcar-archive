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
    & $python -m exleasingcar_archive.routine_runner @args
    $exitCode = $LASTEXITCODE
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
