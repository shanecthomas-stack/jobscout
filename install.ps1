# JobScout installer for Windows.
# Run it by double-clicking "Install JobScout.cmd". It is safe to run again: that is also how you update.
#
# What it does:
#   1. Installs uv (a small tool that installs Python and the app's libraries) if it's missing.
#   2. Installs Git for Windows and Claude Code if they're missing (Claude Code needs Git on Windows).
#   3. Copies JobScout to %LOCALAPPDATA%\Programs\JobScout and installs its libraries.
#   4. Installs the job-scout skill into Claude Code and creates your data folder.
#   5. Adds JobScout to the Start menu and the desktop.
# Your data (jobs, notes, settings) lives in %USERPROFILE%\JobScout and is never touched by updates.

param([switch]$NoPrompt)   # -NoPrompt: skip the questions at the end (for automated installs)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Source = $PSScriptRoot
$Target = Join-Path $env:LOCALAPPDATA 'Programs\JobScout'

function Step($text) { Write-Host ""; Write-Host "==> $text" -ForegroundColor Cyan }
function Ok($text) { Write-Host "    $text" -ForegroundColor Green }
function Note($text) { Write-Host "    $text" -ForegroundColor Yellow }

function Refresh-Path {
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user = [Environment]::GetEnvironmentVariable('Path', 'User')
    $extra = @("$env:USERPROFILE\.local\bin", "$env:LOCALAPPDATA\Microsoft\WinGet\Links", "$env:ProgramFiles\Git\cmd")
    $env:Path = (@($machine, $user) + $extra) -join ';'
}

function Has($cmd) { [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }

function Find-Uv {
    if (Has 'uv') { return (Get-Command uv).Source }
    $found = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Recurse -Filter uv.exe -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($found) { return $found.FullName }
    if (Test-Path "$env:USERPROFILE\.local\bin\uv.exe") { return "$env:USERPROFILE\.local\bin\uv.exe" }
    return $null
}

Write-Host ""
Write-Host "  JobScout installer" -ForegroundColor Magenta
Write-Host "  ------------------"
Refresh-Path

# 1. uv --------------------------------------------------------------------------------------------
Step "Checking for uv (installs Python for JobScout)"
$uv = Find-Uv
if (-not $uv) {
    if (Has 'winget') {
        winget install --id astral-sh.uv -e --silent --accept-source-agreements --accept-package-agreements | Out-Null
    } else {
        Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    }
    Refresh-Path
    $uv = Find-Uv
    if (-not $uv) { throw "uv could not be installed. Check your internet connection and run the installer again." }
}
Ok "uv: $uv"

# 2. Git + Claude Code ---------------------------------------------------------------------------------
Step "Checking for Git for Windows (Claude Code needs it)"
if (-not (Has 'git')) {
    if (Has 'winget') {
        winget install --id Git.Git -e --silent --accept-source-agreements --accept-package-agreements | Out-Null
        Refresh-Path
    }
    if (Has 'git') { Ok "Git installed" } else { Note "Couldn't install Git automatically. Get it from https://git-scm.com/download/win and run this again." }
} else { Ok "Git is installed" }

Step "Checking for Claude Code"
$claude = Get-Command claude -ErrorAction SilentlyContinue
if (-not $claude) {
    Note "Installing Claude Code (official installer from claude.ai)..."
    Invoke-RestMethod https://claude.ai/install.ps1 | Invoke-Expression
    Refresh-Path
    $claude = Get-Command claude -ErrorAction SilentlyContinue
}
if ($claude) { Ok "Claude Code: $($claude.Source)" } else { Note "Claude Code isn't on the PATH yet. Restart your computer, then run this installer again." }

# 3. App files --------------------------------------------------------------------------------------
Step "Installing JobScout to $Target"
if ((Resolve-Path $Source).Path -ne $Target) {
    New-Item -ItemType Directory -Force $Target | Out-Null
    robocopy $Source $Target /MIR /XD .venv .git __pycache__ .nicegui /XF *.pyc /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Copying files failed (robocopy code $LASTEXITCODE)." }
}
Push-Location $Target
# Native tools write progress to stderr; Windows PowerShell 5.1 would treat that as a fatal error under 'Stop'.
$ErrorActionPreference = 'Continue'
try {
    & $uv sync --frozen --no-dev 2>&1 | Out-Host
    if ($LASTEXITCODE -ne 0) { & $uv sync --no-dev 2>&1 | Out-Host }
    if ($LASTEXITCODE -ne 0) { throw "Installing JobScout's libraries failed." }
    Ok "Libraries installed"

    # 4. Skill + data folder
    Step "Installing the job-scout skill into Claude Code"
    & "$Target\.venv\Scripts\python.exe" -m jobscout setup
    if ($LASTEXITCODE -ne 0) { throw "Installing the skill failed." }
} finally { Pop-Location; $ErrorActionPreference = 'Stop' }

# 5. Shortcuts -------------------------------------------------------------------------------------
Step "Adding shortcuts"
$shell = New-Object -ComObject WScript.Shell
$pythonw = "$Target\.venv\Scripts\pythonw.exe"
foreach ($dir in @([Environment]::GetFolderPath('Desktop'), (Join-Path ([Environment]::GetFolderPath('Programs')) ''))) {
    $lnk = $shell.CreateShortcut((Join-Path $dir 'JobScout.lnk'))
    $lnk.TargetPath = $pythonw
    $lnk.Arguments = '-m jobscout'
    $lnk.WorkingDirectory = $Target
    $lnk.IconLocation = "$Target\assets\jobscout.ico"
    $lnk.Description = 'JobScout: AI job search cockpit'
    $lnk.Save()
}
Ok "Desktop and Start menu shortcuts created"

# Sign-in check -----------------------------------------------------------------------------------
Write-Host ""
Write-Host "  All set!" -ForegroundColor Green
Write-Host ""
Write-Host "  Before your first search:"
Write-Host "   1. Sign in to Claude Code once: a window will open now. Type /login if it asks, follow the browser"
Write-Host "      sign-in, then close that window."
Write-Host "   2. On claude.ai > Settings > Connectors, turn on Gmail and Google Drive (and Upwork if you use it)."
Write-Host "   3. Open JobScout from your desktop. It walks you through the rest."
Write-Host ""
if ($NoPrompt) { return }
if ($claude) {
    $answer = Read-Host "  Open Claude Code now to sign in? (Y/n)"
    if ($answer -notmatch '^[Nn]') { Start-Process -FilePath 'cmd.exe' -ArgumentList '/k', 'claude' }
}
$open = Read-Host "  Open JobScout now? (Y/n)"
if ($open -notmatch '^[Nn]') { Start-Process -FilePath $pythonw -ArgumentList '-m', 'jobscout' -WorkingDirectory $Target }
