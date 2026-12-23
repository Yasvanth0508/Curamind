# Stop the local CuraMind server started by start-local.ps1
$pidFile = Join-Path $PSScriptRoot 'results\local-server.pid'
$stopped = $false
if (Test-Path $pidFile) {
    $serverPid = [int](Get-Content $pidFile)
    if (Get-Process -Id $serverPid -ErrorAction SilentlyContinue) { Stop-Process -Id $serverPid -Force; $stopped = $true }
    Remove-Item $pidFile
}
# Fallback: any uvicorn for this project on port 5173
Get-CimInstance Win32_Process | Where-Object { ($_.CommandLine -match 'src.api.main:app' -or $_.CommandLine -match 'serve_local.py') -and $_.CommandLine -match '5173' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force; $stopped = $true }
if ($stopped) { 'CuraMind stopped.' } else { 'CuraMind was not running.' }

