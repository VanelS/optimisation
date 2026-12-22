# start.ps1 - Lance le serveur Hermes Back (src/ - pipeline de controle)
# Usage :
#   .\start.ps1                 # Dev (reload auto, port 8000)
#   .\start.ps1 -Prod           # Production (4 workers, sans reload)
#   .\start.ps1 -Port 8080      # Port personnalise
#   .\start.ps1 -Prod -HostAddr 0.0.0.0  # Accessible sur le reseau (SSO requis : en mode dev, seuls les clients locaux sont servis)
#
# Le backend actif est src/api/app.py (pipeline JSON).
# L'ancien backend app/ (SQLite) n'est plus expose.

param(
    [switch]$Prod,
    [int]$Port = 8000,
    [string]$HostAddr = "127.0.0.1"
)

$uvicorn = ".venv\Scripts\uvicorn.exe"
$addr = "${HostAddr}:${Port}"

if ($Prod) {
    Write-Host "Demarrage en mode PRODUCTION ($addr, 4 workers)..." -ForegroundColor Yellow
    & $uvicorn "app.api.app:create_app" --factory --host $HostAddr --port $Port --workers 4
} else {
    Write-Host "Demarrage en mode DEVELOPPEMENT ($addr, reload auto)..." -ForegroundColor Green
    $env:IS_DEV_MODE = "true"
    & $uvicorn "app.api.app:create_app" --factory --reload --host $HostAddr --port $Port
}
