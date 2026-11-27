# Start Januzz and open it in your browser (http://127.0.0.1:8766).
# Options are passed through, e.g.:  .\start.ps1 --no-browser
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$appHome = if ($env:JANUZZ_HOME) { $env:JANUZZ_HOME } else { Join-Path $env:USERPROFILE 'Januzz' }
$py = Join-Path $appHome 'venv\Scripts\python.exe'

if (-not (Test-Path $py)) {
    Write-Host "First run - setting things up first..." -ForegroundColor Cyan
    & (Join-Path $here 'setup.ps1')
    if (-not (Test-Path $py)) { Write-Host "Setup did not finish. Fix the error above and run start.bat again." -ForegroundColor Red; exit 1 }
}

Set-Location $here
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONDONTWRITEBYTECODE = '1'   # keep __pycache__ folders out of OneDrive
& $py -m app @args
