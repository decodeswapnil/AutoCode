<#
.SYNOPSIS
    AutoCode — One-Step Installer for Windows (PowerShell)
.DESCRIPTION
    Installs multi-account auto-failover, context memory management,
    and unified state synchronization for Claude Code on Windows 10/11.
#>

$ErrorActionPreference = "Stop"

Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "          Installing AutoCode Engine (Windows)              " -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ""

# 1. Prerequisites check
Write-Host "▶ Checking prerequisites..." -ForegroundColor Yellow

# Check Python
$PythonCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $PythonCmd) {
    $PythonCmd = Get-Command python3 -ErrorAction SilentlyContinue
}
if (-not $PythonCmd) {
    Write-Host "✗ Python is required but not found in PATH." -ForegroundColor Red
    Write-Host "  Please install Python from https://www.python.org or the Microsoft Store." -ForegroundColor Red
    exit 1
}
Write-Host "  ✓ Found Python: $($PythonCmd.Source)" -ForegroundColor Green

# Check Claude CLI
$ClaudeCmd = Get-Command claude -ErrorAction SilentlyContinue
if (-not $ClaudeCmd) {
    Write-Host "  ! Warning: 'claude' CLI not found in PATH." -ForegroundColor Yellow
    Write-Host "    Ensure Claude Code is installed: npm install -g @anthropic-ai/claude-code" -ForegroundColor Yellow
} else {
    Write-Host "  ✓ Found Claude Code CLI" -ForegroundColor Green
}

# 2. Target Directories
$UserHome = $env:USERPROFILE
$InstallDir = Join-Path $UserHome ".local\bin"
$ClaudeMasterDir = Join-Path $UserHome ".claude"
$ScriptDir = $PSScriptRoot

if (-not (Test-Path $InstallDir)) {
    New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
}
if (-not (Test-Path $ClaudeMasterDir)) {
    New-Item -ItemType Directory -Path $ClaudeMasterDir -Force | Out-Null
}
foreach ($sub in @("projects", "skills", "plugins", "channels")) {
    $p = Join-Path $ClaudeMasterDir $sub
    if (-not (Test-Path $p)) {
        New-Item -ItemType Directory -Path $p -Force | Out-Null
    }
}

# 3. Copy Binaries
Write-Host ""
Write-Host "▶ Installing CLI tools to $InstallDir..." -ForegroundColor Yellow
Copy-Item (Join-Path $ScriptDir "bin\autocode.py") (Join-Path $InstallDir "autocode.py") -Force
Copy-Item (Join-Path $ScriptDir "bin\autocode.cmd") (Join-Path $InstallDir "autocode.cmd") -Force
Copy-Item (Join-Path $ScriptDir "bin\autocode.ps1") (Join-Path $InstallDir "autocode.ps1") -Force
Copy-Item (Join-Path $ScriptDir "bin\claude-channels") (Join-Path $InstallDir "claude-channels") -Force
Copy-Item (Join-Path $ScriptDir "bin\failover.cmd") (Join-Path $InstallDir "failover.cmd") -Force
Copy-Item (Join-Path $ScriptDir "bin\failover.ps1") (Join-Path $InstallDir "failover.ps1") -Force
Copy-Item (Join-Path $ScriptDir "bin\sync-claude-state") (Join-Path $InstallDir "sync-claude-state") -Force
Write-Host "  ✓ Installed autocode, failover, and sync-claude-state" -ForegroundColor Green

# 4. Statusline Installation
Write-Host ""
Write-Host "▶ Installing universal statusline..." -ForegroundColor Yellow
$StatuslinePy = Join-Path $ClaudeMasterDir "statusline.py"
Copy-Item (Join-Path $ScriptDir "statusline\statusline.py") $StatuslinePy -Force
Write-Host "  ✓ Statusline installed to $StatuslinePy" -ForegroundColor Green

# Configure statusLine in ~/.claude/settings.json
$SettingsJson = Join-Path $ClaudeMasterDir "settings.json"
if (Test-Path $SettingsJson) {
    try {
        $settings = Get-Content $SettingsJson -Raw | ConvertFrom-Json
        $slCmd = "python `"$StatuslinePy`""
        $settings | Add-Member -Name "statusLine" -Value @{ type = "command"; command = $slCmd; padding = 0 } -Force
        $settings | ConvertTo-Json -Depth 10 | Set-Content $SettingsJson -Encoding utf8
    } catch {}
}

# 5. Default Configuration
$ConfigFile = Join-Path $UserHome ".autocode.json"
$LegacyConfigFile = Join-Path $UserHome ".claude-failover.json"
if (-not (Test-Path $ConfigFile) -and -not (Test-Path $LegacyConfigFile)) {
    $TemplateConfig = Join-Path $ScriptDir "config\autocode.example.json"
    if (Test-Path $TemplateConfig) {
        Copy-Item $TemplateConfig $ConfigFile -Force
    }
    Write-Host "  ✓ Created default config at $ConfigFile" -ForegroundColor Green
} else {
    Write-Host "  ✓ Existing configuration preserved." -ForegroundColor Green
}

# 6. Add ~/.local/bin to User PATH
Write-Host ""
Write-Host "▶ Configuring PATH environment variable..." -ForegroundColor Yellow
$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
if ($UserPath -notlike "*$InstallDir*") {
    $NewUserPath = "$UserPath;$InstallDir"
    [Environment]::SetEnvironmentVariable("Path", $NewUserPath, "User")
    $env:Path = "$env:Path;$InstallDir"
    Write-Host "  ✓ Added $InstallDir to User PATH" -ForegroundColor Green
} else {
    Write-Host "  ✓ $InstallDir is already in User PATH" -ForegroundColor Green
}

# 7. Add PowerShell alias to $PROFILE if present
try {
    $ProfilePath = $PROFILE.CurrentUserCurrentHost
    if (-not (Test-Path $ProfilePath)) {
        New-Item -ItemType File -Path $ProfilePath -Force | Out-Null
    }
    $ProfileContent = Get-Content $ProfilePath -Raw -ErrorAction SilentlyContinue
    if ($ProfileContent -notlike "*function autocode*") {
        Add-Content -Path $ProfilePath -Value @"

# AutoCode Multi-Account Engine
function autocode { & python "$InstallDir\autocode.py" @args }
function failover { & python "$InstallDir\autocode.py" @args }
"@
        Write-Host "  ✓ Added 'autocode' and 'failover' to PowerShell profile" -ForegroundColor Green
    }
} catch {}

# 8. Run initial metadata sync
Write-Host ""
Write-Host "▶ Running initial metadata sync..." -ForegroundColor Yellow
& python (Join-Path $InstallDir "autocode.py") sync

Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host "      Installation Completed Successfully!                  " -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green
Write-Host ""
Write-Host "GETTING STARTED:" -ForegroundColor Cyan
Write-Host "  1. Open a new PowerShell or Command Prompt terminal"
Write-Host "  2. Check status:       autocode status"
Write-Host "  3. Add second account: autocode add <name>"
Write-Host "  4. Launch Claude:      autocode"
Write-Host ""
