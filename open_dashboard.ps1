$repoDir = "C:\Users\DELL\projects\nifty_option_advisor"
$port = 8888
Set-Location $repoDir

# Pull latest ledger before serving
git pull origin main 2>$null

# Serve the repo over HTTP so the browser can fetch data/paper180_ledger.json
# (file:// fetches are blocked by browsers; http:// works)
$serverCmd = "python -m http.server $port"
$existing = Get-Process python -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*http.server*" }
if (-not $existing) {
    Start-Process powershell -ArgumentList "-NoProfile -Command `"$serverCmd`"" -WindowStyle Hidden
}

Start-Sleep -Seconds 2
Write-Host "Dashboard: http://localhost:$port/dashboard.html"
Start-Process "http://localhost:$port/dashboard.html"
Write-Host "Server running on port $port. To stop: Stop-Process -Name python (the http.server one)"