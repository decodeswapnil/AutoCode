#!/usr/bin/env bash
# ╔══════════════════════════════════════════════════════════════════════╗
# ║  AutoCode & AutoCodex — One-Step Installer (macOS & Linux)           ║
# ║  Installs multi-account auto-failover, context memory management,    ║
# ║  and unified state synchronization for Claude Code & Codex CLI.      ║
# ╚══════════════════════════════════════════════════════════════════════╝
set -euo pipefail

# ANSI Colors
GREEN=$'\033[0;32m'
BGREEN=$'\033[1;32m'
CYAN=$'\033[0;36m'
YELLOW=$'\033[1;33m'
RED=$'\033[0;31m'
BOLD=$'\033[1m'
DIM=$'\033[2m'
NC=$'\033[0m'

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET_BIN="$HOME/.local/bin"
TARGET_CLAUDE="$HOME/.claude"
TARGET_CODEX="$HOME/.codex"
CONFIG_FILE="$HOME/.autocode.json"
CODEX_CONFIG_FILE="$HOME/.autocodex.json"

echo ""
echo "${BOLD}╔══════════════════════════════════════════════════════════════╗${NC}"
echo "${BOLD}║       Installing AutoCode & AutoCodex Multi-Account Suite    ║${NC}"
echo "${BOLD}╚══════════════════════════════════════════════════════════════╝${NC}"
echo ""

# 1. Dependency checks
echo "${CYAN}▶ Checking prerequisites...${NC}"

has_error=false

if ! command -v claude >/dev/null 2>&1; then
  echo "  ${YELLOW}⚠ claude CLI not found in PATH.${NC}"
  echo "    Make sure Claude Code is installed: npm install -g @anthropic-ai/claude-code"
fi

if ! command -v codex >/dev/null 2>&1; then
  echo "  ${YELLOW}⚠ codex CLI not found in PATH.${NC}"
  echo "    Install Codex CLI anytime with: npm install -g @openai/codex"
fi

if ! command -v python3 >/dev/null 2>&1 && ! command -v python >/dev/null 2>&1; then
  echo "  ${RED}✗ Python is required but not installed.${NC}"
  has_error=true
fi

if $has_error; then
  echo ""
  echo "${RED}Installation stopped due to missing prerequisites.${NC}"
  exit 1
fi

echo "  ${GREEN}✓ All prerequisites satisfied.${NC}"

# 2. Directory setup
echo ""
echo "${CYAN}▶ Setting up directories...${NC}"
mkdir -p "$TARGET_BIN"
mkdir -p "$TARGET_CLAUDE/projects" "$TARGET_CLAUDE/skills" "$TARGET_CLAUDE/plugins" "$TARGET_CLAUDE/channels"
mkdir -p "$TARGET_CODEX/skills" "$TARGET_CODEX/sessions"

# 3. Copy binaries
echo ""
echo "${CYAN}▶ Installing CLI tools to $TARGET_BIN...${NC}"
cp -f "$SCRIPT_DIR/bin/autocode_common.py" "$TARGET_BIN/autocode_common.py"
cp -f "$SCRIPT_DIR/bin/autocode" "$TARGET_BIN/autocode"
cp -f "$SCRIPT_DIR/bin/autocode.py" "$TARGET_BIN/autocode.py"
cp -f "$SCRIPT_DIR/bin/autocodex" "$TARGET_BIN/autocodex"
cp -f "$SCRIPT_DIR/bin/autocodex.py" "$TARGET_BIN/autocodex.py"
cp -f "$SCRIPT_DIR/bin/claude-channels" "$TARGET_BIN/claude-channels"
cp -f "$SCRIPT_DIR/bin/failover" "$TARGET_BIN/failover"
cp -f "$SCRIPT_DIR/bin/sync-claude-state" "$TARGET_BIN/sync-claude-state"
cp -f "$SCRIPT_DIR/bin/sync-codex-state" "$TARGET_BIN/sync-codex-state"
cp -f "$SCRIPT_DIR/bin/codex-accounts" "$TARGET_BIN/codex-accounts"
chmod +x "$TARGET_BIN/autocode_common.py" "$TARGET_BIN/autocode" "$TARGET_BIN/autocode.py" \
  "$TARGET_BIN/autocodex" "$TARGET_BIN/autocodex.py" "$TARGET_BIN/claude-channels" \
  "$TARGET_BIN/failover" "$TARGET_BIN/sync-claude-state" "$TARGET_BIN/sync-codex-state" "$TARGET_BIN/codex-accounts"
echo "  ${GREEN}✓ Installed 'autocode', 'autocodex', 'codex-accounts', and sync helpers${NC}"

# 4. Install Statusline
echo ""
echo "${CYAN}▶ Installing statusline & context memory monitor...${NC}"
if [[ -f "$SCRIPT_DIR/statusline/statusline.py" ]]; then
  cp -f "$SCRIPT_DIR/statusline/statusline.py" "$TARGET_CLAUDE/statusline.py"
  chmod +x "$TARGET_CLAUDE/statusline.py"
  echo "  ${GREEN}✓ Installed statusline to $TARGET_CLAUDE/statusline.py${NC}"

  # Update settings.json if needed to point to statusline
  SETTINGS_JSON="$TARGET_CLAUDE/settings.json"
  if [[ -f "$SETTINGS_JSON" ]]; then
    python3 -c '
import json, sys
p, sl_path = sys.argv[1], sys.argv[2]
try:
    with open(p, "r", encoding="utf-8") as f:
        data = json.load(f)
    cmd = "python3 " + sl_path
    if "statusLine" not in data or data["statusLine"].get("command") != cmd:
        data["statusLine"] = {"type": "command", "command": cmd, "padding": 0}
        with open(p, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
except Exception:
    pass
' "$SETTINGS_JSON" "$TARGET_CLAUDE/statusline.py" 2>/dev/null || true
  fi
fi

# 5. Initialize configs if missing
echo ""
echo "${CYAN}▶ Configuring AutoCode & AutoCodex preferences...${NC}"
if [[ ! -f "$CONFIG_FILE" && ! -f "$HOME/.claude-failover.json" ]]; then
  if [[ -f "$SCRIPT_DIR/config/autocode.example.json" ]]; then
    cp "$SCRIPT_DIR/config/autocode.example.json" "$CONFIG_FILE"
  fi
  echo "  ${GREEN}✓ Created initial Claude config: $CONFIG_FILE${NC}"
else
  echo "  ${DIM}Existing AutoCode configuration preserved.${NC}"
fi

if [[ ! -f "$CODEX_CONFIG_FILE" ]]; then
  if [[ -f "$SCRIPT_DIR/config/autocodex.example.json" ]]; then
    cp "$SCRIPT_DIR/config/autocodex.example.json" "$CODEX_CONFIG_FILE"
  fi
  echo "  ${GREEN}✓ Created initial Codex config: $CODEX_CONFIG_FILE${NC}"
else
  echo "  ${DIM}Existing AutoCodex configuration preserved.${NC}"
fi

# 6. Shell Integration
echo ""
echo "${CYAN}▶ Setting up shell integration...${NC}"

SHELL_NAME="$(basename "${SHELL:-bash}")"
RC_FILE="$HOME/.zshrc"
if [[ "$SHELL_NAME" == "bash" || ! -f "$RC_FILE" ]]; then
  RC_FILE="$HOME/.bashrc"
fi

# Ensure ~/.local/bin is on PATH
if ! echo "$PATH" | tr ':' '\n' | grep -qx "$TARGET_BIN"; then
  if [[ -f "$RC_FILE" ]] && ! grep -q 'export PATH="\$HOME/.local/bin:\$PATH"' "$RC_FILE" 2>/dev/null; then
    echo 'export PATH="$HOME/.local/bin:$PATH"' >> "$RC_FILE"
    echo "  ${GREEN}✓ Added ~/.local/bin to PATH in $RC_FILE${NC}"
  fi
fi

# Add alias / function to rc file
if [[ -f "$RC_FILE" ]] && ! grep -q "autocode()" "$RC_FILE" 2>/dev/null; then
  cat >> "$RC_FILE" <<'EORC'

# AutoCode Multi-Account Engine (Claude Code)
autocode() {
  "$HOME/.local/bin/autocode" "$@"
}
alias failover='autocode'
EORC
  echo "  ${GREEN}✓ Added 'autocode' and 'failover' to $RC_FILE${NC}"
fi

if [[ -f "$RC_FILE" ]] && ! grep -q "autocodex()" "$RC_FILE" 2>/dev/null; then
  cat >> "$RC_FILE" <<'EORC'

# AutoCodex Multi-Account Engine (OpenAI Codex CLI)
autocodex() {
  "$HOME/.local/bin/autocodex" "$@"
}
alias codex-failover='autocodex'
alias codex-status='codex-accounts'
EORC
  echo "  ${GREEN}✓ Added 'autocodex' and 'codex-status' to $RC_FILE${NC}"
fi

# 7. Initial sync
echo ""
echo "${CYAN}▶ Running initial cross-tool metadata sync...${NC}"
"$TARGET_BIN/sync-claude-state" 2>/dev/null || true
"$TARGET_BIN/sync-codex-state" --quiet 2>/dev/null || true
echo "  ${GREEN}✓ Claude Code & Codex CLI state synchronized${NC}"

echo ""
echo "${BGREEN}╔══════════════════════════════════════════════════════════════╗${NC}"
echo "${BGREEN}║           Installation Completed Successfully!               ║${NC}"
echo "${BGREEN}╚══════════════════════════════════════════════════════════════╝${NC}"
echo ""
echo "${BOLD}GETTING STARTED:${NC}"
echo "  1. Reload your shell:           ${CYAN}source $RC_FILE${NC}"
echo "  2. Claude accounts & launch:    ${CYAN}autocode status${NC}  |  ${CYAN}autocode${NC}"
echo "  3. Codex accounts & launch:     ${CYAN}autocodex status${NC} |  ${CYAN}autocodex${NC}"
echo "  4. Add another Codex account:   ${CYAN}autocodex add [name]${NC}"
echo ""
echo "${DIM}Claude Code and Codex CLI automatically share skills, MCPs, and CLAUDE.md/AGENTS.md!${NC}"
echo ""
