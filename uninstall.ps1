# Removes the JobScout app, shortcuts and scheduled task. Keeps your data folder unless you pass -RemoveData.
param([switch]$RemoveData)
$Target = Join-Path $env:LOCALAPPDATA 'Programs\JobScout'
schtasks /Delete /F /TN "JobScout daily run" 2>$null | Out-Null
Remove-Item (Join-Path ([Environment]::GetFolderPath('Desktop')) 'JobScout.lnk') -ErrorAction SilentlyContinue
Remove-Item (Join-Path ([Environment]::GetFolderPath('Programs')) 'JobScout.lnk') -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force $Target -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force (Join-Path $env:USERPROFILE '.claude\skills\job-scout') -ErrorAction SilentlyContinue
if ($RemoveData) { Remove-Item -Recurse -Force (Join-Path $env:USERPROFILE '.claude\job-scout') -ErrorAction SilentlyContinue }
Write-Host "JobScout removed." -ForegroundColor Green
if (-not $RemoveData) { Write-Host "Your data is still in $env:USERPROFILE\.claude\job-scout" }
