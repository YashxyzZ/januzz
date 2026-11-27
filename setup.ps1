# Januzz one-time setup.
#  1. Installs FFmpeg and Deno with winget (per-user, no admin needed) if they're missing.
#  2. Creates a Python environment in %USERPROFILE%\Januzz\venv (outside OneDrive on purpose).
#  3. Installs the Python packages.
# Safe to run again any time (it skips what's already there and upgrades packages).

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$appHome = if ($env:JANUZZ_HOME) { $env:JANUZZ_HOME } else { Join-Path $env:USERPROFILE 'Januzz' }
$venv = Join-Path $appHome 'venv'
$py = Join-Path $venv 'Scripts\python.exe'

function Write-Step($text) { Write-Host "`n==> $text" -ForegroundColor Magenta }

function Find-Tool($name) {
    $cmd = Get-Command $name -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $dirs = @()
    foreach ($scope in 'User', 'Machine') {
        $p = [Environment]::GetEnvironmentVariable('Path', $scope)
        if ($p) { $dirs += $p -split ';' }
    }
    foreach ($d in $dirs) {
        if ($d -and (Test-Path (Join-Path $d "$name.exe"))) { return (Join-Path $d "$name.exe") }
    }
    $pk = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages'
    if (Test-Path $pk) {
        $hit = Get-ChildItem $pk -Recurse -Filter "$name.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($hit) { return $hit.FullName }
    }
    return $null
}

function Install-WithWinget($id, $label) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "winget is not available. Install '$label' manually, then run setup again."
    }
    Write-Host "Installing $label with winget..."
    winget install --id $id -e --accept-source-agreements --accept-package-agreements --disable-interactivity
}

Write-Host "Januzz setup" -ForegroundColor Cyan
Write-Host "App data and Python environment: $appHome"
New-Item -ItemType Directory -Force $appHome | Out-Null

Write-Step "Checking FFmpeg (cuts and renders video)"
if (Find-Tool 'ffmpeg') { Write-Host "FFmpeg found: $(Find-Tool 'ffmpeg')" } else { Install-WithWinget 'Gyan.FFmpeg' 'FFmpeg' }

Write-Step "Checking Deno (yt-dlp needs it for YouTube)"
if (Find-Tool 'deno') { Write-Host "Deno found: $(Find-Tool 'deno')" } else { Install-WithWinget 'DenoLand.Deno' 'Deno' }

Write-Step "Checking Python"
if (-not (Test-Path $py)) {
    $base = $null
    foreach ($v in '3.14', '3.13', '3.12', '3.11') {
        try {
            $out = & py "-$v" -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $out) { $base = @('py', "-$v"); break }
        } catch {}
    }
    if (-not $base) {
        $pyCmd = Get-Command python -ErrorAction SilentlyContinue
        if ($pyCmd -and $pyCmd.Source -notlike '*WindowsApps*') { $base = @('python') }
    }
    if (-not $base) {
        Install-WithWinget 'Python.Python.3.13' 'Python 3.13'
        $base = @('py', '-3.13')
    }
    Write-Host "Creating the Python environment with: $($base -join ' ')"
    if ($base.Count -gt 1) { & $base[0] $base[1] -m venv $venv } else { & $base[0] -m venv $venv }
    if (-not (Test-Path $py)) { throw "Could not create the Python environment in $venv" }
} else {
    Write-Host "Python environment found: $venv"
}

Write-Step "Installing Python packages (first time takes a few minutes)"
& $py -m pip install --upgrade pip --disable-pip-version-check --quiet
& $py -m pip install --disable-pip-version-check -r (Join-Path $here 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw "Installing the core packages failed (see the messages above)." }

Write-Step "Installing optional extras (Whisper captions, facecam detection)"
& $py -m pip install --disable-pip-version-check -r (Join-Path $here 'requirements-optional.txt')
if ($LASTEXITCODE -ne 0) {
    Write-Host "Some optional extras didn't install. Januzz still works (captions will use YouTube's)." -ForegroundColor Yellow
}

Write-Host "`nAll set! Start Januzz by double-clicking start.bat (or run .\start.ps1)." -ForegroundColor Green
