# FormSynth — quick start (PowerShell)
# Запускает backend и frontend в двух параллельных окнах консоли

$root = $PSScriptRoot

function Check-Command($name) {
    return $null -ne (Get-Command $name -ErrorAction SilentlyContinue)
}

# ── Python ────────────────────────────────────────────────────────────────────
$pythonCmd = if (Check-Command "py") { "py" } `
             elseif (Check-Command "python") { "python" } `
             elseif (Check-Command "python3") { "python3" } `
             else { $null }

# ── Node / npm ────────────────────────────────────────────────────────────────
if (-not (Check-Command "npm")) {
    Write-Error "npm not found. Install Node.js 18+ and try again."
    exit 1
}

# ── Backend venv ──────────────────────────────────────────────────────────────
$venv      = Join-Path $root "backend\.venv"
$venvPython = Join-Path $venv "Scripts\python.exe"
$reqFile   = Join-Path $root "backend\requirements.txt"
$stampFile = Join-Path $venv ".req_hash"

if (-not (Test-Path $venvPython)) {
    if (-not $pythonCmd) { throw 'Установите Python 3.11 или 3.12.' }
    Write-Host "Creating Python venv..." -ForegroundColor Cyan
    & $pythonCmd -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось создать виртуальное окружение.' }
}

# pip install только если requirements.txt изменился
$currentHash = (Get-FileHash $reqFile -Algorithm MD5).Hash
$savedHash   = if (Test-Path $stampFile) { Get-Content $stampFile -Raw } else { "" }

if ($currentHash.Trim() -ne $savedHash.Trim()) {
    Write-Host "Installing backend dependencies..." -ForegroundColor Cyan
    & $venvPython -m pip install -q -r $reqFile
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось установить зависимости Python.' }
    & $venvPython -m playwright install --only-shell chromium
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось установить Chromium для Яндекс Форм.' }
    $currentHash | Set-Content $stampFile
} else {
    Write-Host "Backend dependencies up to date." -ForegroundColor DarkGray
}

# ── Frontend deps ─────────────────────────────────────────────────────────────
$nodeModules   = Join-Path $root "frontend\node_modules"
$pkgFile       = Join-Path $root "frontend\package-lock.json"
$pkgStampFile  = Join-Path $root "frontend\npm-install.stamp"

$pkgHash       = (Get-FileHash $pkgFile -Algorithm MD5).Hash
$pkgSavedHash  = if (Test-Path $pkgStampFile) { Get-Content $pkgStampFile -Raw } else { "" }

if (-not (Test-Path $nodeModules) -or ($pkgHash.Trim() -ne $pkgSavedHash.Trim())) {
    Write-Host "Installing frontend dependencies..." -ForegroundColor Cyan
    Push-Location (Join-Path $root "frontend")
    try {
        npm ci --silent
        if ($LASTEXITCODE -ne 0) { throw 'Не удалось установить зависимости npm.' }
    } finally {
        Pop-Location
    }
    $pkgHash | Set-Content $pkgStampFile
} else {
    Write-Host "Frontend dependencies up to date." -ForegroundColor DarkGray
}

# ── Launch ────────────────────────────────────────────────────────────────────
Write-Host ""
Write-Host "  Starting FormSynth..." -ForegroundColor Green
Write-Host "  Frontend →  http://localhost:5173" -ForegroundColor Cyan
Write-Host "  API docs →  http://localhost:8000/docs" -ForegroundColor DarkGray
Write-Host ""

$backendArgs  = "-NoExit -Command `"& '$venvPython' -m uvicorn app.main:app --reload --port 8000`""
$frontendArgs = "-NoExit -Command `"npm run dev -- --strictPort`""

Start-Process powershell -ArgumentList $backendArgs  -WorkingDirectory (Join-Path $root "backend")
Start-Process powershell -ArgumentList $frontendArgs -WorkingDirectory (Join-Path $root "frontend")

Write-Host "Two console windows opened. Close them to stop the servers." -ForegroundColor Yellow

# Подождать пока Vite поднимется и открыть браузер
Start-Sleep -Seconds 3
Start-Process "http://127.0.0.1:5173"
