# Start CuraMind locally in production mode: app + API + background worker on http://localhost:5173
# Uses .env.test (real Supabase test project). Stop with .\stop-local.ps1
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
$log = Join-Path $root 'results\local-server.log'
$err = Join-Path $root 'results\local-server.err.log'

if (Get-NetTCPConnection -LocalPort 5173 -State Listen -ErrorAction SilentlyContinue) {
    Write-Host 'Something is already listening on port 5173 (CuraMind may already be running).'
    exit 1
}
if (-not (Test-Path (Join-Path $root 'web\dist\index.html'))) {
    Write-Host 'Building the web app...'
    Push-Location (Join-Path $root 'web'); npm run build; Pop-Location
}

$env:CURAMIND_WEB_DIST = Join-Path $root 'web\dist'
$env:CURAMIND_APP_ORIGIN = 'http://localhost:5173'
$env:CURAMIND_EMBEDDED_WORKER = '1'
New-Item -ItemType Directory -Force (Split-Path $log) | Out-Null

$process = Start-Process -FilePath $python -WorkingDirectory $root -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput $log -RedirectStandardError $err `
    -ArgumentList 'scripts\serve_local.py', '--port', '5173'
$process.Id | Set-Content (Join-Path $root 'results\local-server.pid')

for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep 1
    try {
        $live = Invoke-RestMethod http://127.0.0.1:5173/api/v1/health/live -TimeoutSec 2
        if ($live.status -eq 'ok') { Write-Host "CuraMind is running: http://localhost:5173  (pid $($process.Id))"; exit 0 }
    } catch { }
}
Write-Host "Server did not answer within 30 s. See $err"
exit 1

