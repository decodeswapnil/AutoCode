<#
.SYNOPSIS
    AutoCode & AutoCodex — One-Step Installer for Windows (PowerShell)
.DESCRIPTION
    Installs multi-account auto-failover, context memory management,
    and unified state synchronization for Claude Code and OpenAI Codex CLI on Windows 10/11.
#>

$ErrorActionPreference = "Stop"

Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "     Installing AutoCode & AutoCodex Suite (Windows)        " -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ""

# 1. Prerequisites check
Write-Host "▶ Checking prerequisites..." -ForegroundColor Yellow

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

$ClaudeCmd = Get-Command claude -ErrorAction SilentlyContinue
if (-not $ClaudeCmd) {
    Write-Host "  ! Warning: 'claude' CLI not found in PATH (npm install -g @anthropic-ai/claude-code)" -ForegroundColor Yellow
} else {
    Write-Host "  ✓ Found Claude Code CLI" -ForegroundColor Green
}

$CodexCmd = Get-Command codex -ErrorAction SilentlyContinue
if (-not $CodexCmd) {
    Write-Host "  ! Warning: 'codex' CLI not found in PATH (npm install -g @openai/codex)" -ForegroundColor Yellow
} else {
    Write-Host "  ✓ Found Codex CLI" -ForegroundColor Green
}

# 2. Target Directories
$UserHome = $env:USERPROFILE
$InstallDir = Join-Path $UserHome ".local\bin"
$ClaudeMasterDir = Join-Path $UserHome ".claude"
$CodexMasterDir = Join-Path $UserHome ".codex"
$ScriptDir = $PSScriptRoot

New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
foreach ($sub in @("projects", "skills", "plugins", "channels")) {
    New-Item -ItemType Directory -Path (Join-Path $ClaudeMasterDir $sub) -Force | Out-Null
}
foreach ($sub in @("skills", "sessions")) {
    New-Item -ItemType Directory -Path (Join-Path $CodexMasterDir $sub) -Force | Out-Null
}

# 3. Copy Binaries
Write-Host ""
Write-Host "▶ Installing CLI tools to $InstallDir..." -ForegroundColor Yellow
foreach ($f in @(
    "bin\autocode_common.py",
    "bin\autocode.py", "bin\autocode.cmd", "bin\autocode.ps1",
    "bin\autocodex.py", "bin\autocodex.cmd", "bin\autocodex.ps1",
    "bin\claude-channels",
    "bin\failover.cmd", "bin\failover.ps1",
    "bin\sync-claude-state", "bin\sync-codex-state", "bin\codex-accounts"
)) {
    $src = Join-Path $ScriptDir $f
    if (Test-Path $src) {
        Copy-Item $src (Join-Path $InstallDir (Split-Path $f -Leaf)) -Force
    }
}
Write-Host "  ✓ Installed autocode, autocodex, failover, and sync helpers" -ForegroundColor Green

# 4. Statusline Installation
Write-Host ""
Write-Host "▶ Installing universal statusline..." -ForegroundColor Yellow
$StatuslinePy = Join-Path $ClaudeMasterDir "statusline.py"
Copy-Item (Join-Path $ScriptDir "statusline\statusline.py") $StatuslinePy -Force
Write-Host "  ✓ Statusline installed to $StatuslinePy" -ForegroundColor Green

$SettingsJson = Join-Path $ClaudeMasterDir "settings.json"
if (Test-Path $SettingsJson) {
    try {
        $settings = Get-Content $SettingsJson -Raw | ConvertFrom-Json
        $slCmd = "python `"$StatuslinePy`""
        $settings | Add-Member -Name "statusLine" -Value @{ type = "command"; command = $slCmd; padding = 0 } -Force
        $settings | ConvertTo-Json -Depth 10 | Set-Content $SettingsJson -Encoding utf8
    } catch {}
}

# 5. Default Configurations
$ConfigFile = Join-Path $UserHome ".autocode.json"
$LegacyConfigFile = Join-Path $UserHome ".claude-failover.json"
if (-not (Test-Path $ConfigFile) -and -not (Test-Path $LegacyConfigFile)) {
    $TemplateConfig = Join-Path $ScriptDir "config\autocode.example.json"
    if (Test-Path $TemplateConfig) { Copy-Item $TemplateConfig $ConfigFile -Force }
    Write-Host "  ✓ Created default Claude config at $ConfigFile" -ForegroundColor Green
} else {
    Write-Host "  ✓ Existing AutoCode configuration preserved." -ForegroundColor Green
}

$CodexConfigFile = Join-Path $UserHome ".autocodex.json"
if (-not (Test-Path $CodexConfigFile)) {
    $CodexTemplate = Join-Path $ScriptDir "config\autocodex.example.json"
    if (Test-Path $CodexTemplate) { Copy-Item $CodexTemplate $CodexConfigFile -Force }
    Write-Host "  ✓ Created default Codex config at $CodexConfigFile" -ForegroundColor Green
} else {
    Write-Host "  ✓ Existing AutoCodex configuration preserved." -ForegroundColor Green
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

# 7. Add PowerShell aliases to $PROFILE if present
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
    if ($ProfileContent -notlike "*function autocodex*") {
        Add-Content -Path $ProfilePath -Value @"

# AutoCodex Multi-Account Engine
function autocodex { & python "$InstallDir\autocodex.py" @args }
function codex-failover { & python "$InstallDir\autocodex.py" @args }
"@
        Write-Host "  ✓ Added 'autocodex' and 'codex-failover' to PowerShell profile" -ForegroundColor Green
    }
} catch {}

# 8. Run initial metadata sync
Write-Host ""
Write-Host "▶ Running initial cross-tool metadata sync..." -ForegroundColor Yellow
& python (Join-Path $InstallDir "autocode.py") sync
& python (Join-Path $InstallDir "autocodex.py") sync --quiet

Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host "      Installation Completed Successfully!                  " -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green
Write-Host ""
Write-Host "GETTING STARTED:" -ForegroundColor Cyan
Write-Host "  1. Open a new PowerShell or Command Prompt terminal"
Write-Host "  2. Claude CLI:   autocode status   |  autocode"
Write-Host "  3. Codex CLI:    autocodex status  |  autocodex"
Write-Host "  4. Add account:  autocode add <name>  or  autocodex add <name>"
Write-Host ""
