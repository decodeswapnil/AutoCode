#!/bin/bash
# Claude Code Statusline Wrapper
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if command -v python3 >/dev/null 2>&1 && [[ -f "${SCRIPT_DIR}/statusline.py" ]]; then
  exec python3 "${SCRIPT_DIR}/statusline.py" "$@"
fi

# Fallback basic statusline if python3 is unavailable
RAW=$(cat)
[[ -z "$RAW" ]] && exit 0
MODEL=$(echo "$RAW" | jq -r '(.model.display_name // .model // "claude")' 2>/dev/null || echo "claude")
echo "$MODEL"
