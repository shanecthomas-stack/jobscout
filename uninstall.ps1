# Removes the JobScout app, shortcuts and scheduled tasks. Keeps your data folder unless you pass -RemoveData.
param([switch]$RemoveData)
$Target = Join-Path $env:LOCALAPPDATA 'Programs\JobScout'
Get-ScheduledTask -TaskName 'JobScout*' -ErrorAction SilentlyContinue | Unregister-ScheduledTask -Confirm:$false
Remove-Item (Join-Path ([Environment]::GetFolderPath('Desktop')) 'JobScout.lnk') -ErrorAction SilentlyContinue
Remove-Item (Join-Path ([Environment]::GetFolderPath('Programs')) 'JobScout.lnk') -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force $Target -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force (Join-Path $env:USERPROFILE '.claude\skills\job-scout') -ErrorAction SilentlyContinue
if ($RemoveData) { Remove-Item -Recurse -Force (Join-Path $env:USERPROFILE 'JobScout') -ErrorAction SilentlyContinue }
Write-Host "JobScout removed." -ForegroundColor Green
if (-not $RemoveData) { Write-Host "Your data is still in $env:USERPROFILE\JobScout" }
