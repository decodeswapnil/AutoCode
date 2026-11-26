#!/usr/bin/env bash
# ╔══════════════════════════════════════════════════════════════════════╗
# ║  AutoCode — Uninstaller                                              ║
# ╚══════════════════════════════════════════════════════════════════════╝
set -uo pipefail

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BOLD='\033[1m'; NC='\033[0m'

echo "${BOLD}Uninstalling AutoCode...${NC}"

rm -f "$HOME/.local/bin/autocode" "$HOME/.local/bin/autocode.py" "$HOME/.local/bin/failover" "$HOME/.local/bin/sync-claude-state"
echo "${GREEN}✓${NC} Removed CLI binaries from ~/.local/bin"

echo -n "Do you want to delete your AutoCode configuration (~/.autocode.json)? [y/N]: "
read -r ans
if [[ "${ans:-n}" =~ ^[Yy] ]]; then
  rm -f "$HOME/.autocode.json" "$HOME/.claude-failover.json"
  echo "${GREEN}✓${NC} Deleted configuration files"
else
  echo "${YELLOW}–${NC} Kept configuration files"
fi

echo ""
echo "${GREEN}Uninstall completed.${NC} You can remove the 'autocode' / 'failover' alias in your shell rc file if desired."
