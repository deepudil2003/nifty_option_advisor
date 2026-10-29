$repoDir = "C:\Users\DELL\projects\nifty_option_advisor"
Set-Location $repoDir
git pull origin main
Start-Process "chrome.html" "file:///$repoDir/dashboard.html" -ErrorAction SilentlyContinue
if (-not $?) {
    Start-Process "microsoft-edge:file:///$repoDir/dashboard.html"
}
Write-Host "Dashboard opened in your browser!"
