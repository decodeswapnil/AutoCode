#!/usr/bin/env python3
"""
Claude Code Universal Statusline with Context Memory Monitor & Failover Hook.
Cross-platform: works on Windows, macOS, and Linux across all shells.
"""
import sys
import os
import json
import time
from pathlib import Path
from datetime import datetime

# ANSI colors
BLUE = "\033[94m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
RED = "\033[91m"
WHITE = "\033[97m"
CYAN = "\033[96m"
GRAY = "\033[90m"
OFF = "\033[0m"
SEP = f"{GRAY} | {OFF}"

def pct_color(val):
    if val >= 80:
        return RED
    if val >= 50:
        return YELLOW
    return GREEN

def format_time(ts):
    if not ts or ts <= 0:
        return ""
    try:
        dt = datetime.fromtimestamp(ts)
        now = datetime.now()
        if dt.date() == now.date():
            return dt.strftime("%H:%M")
        return dt.strftime("%a %H:%M")
    except Exception:
        return ""

def main():
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            return
        data = json.loads(raw)
    except Exception:
        data = {}

    try:
        # 1. Parse model safely (can be dict, string, or None)
        m = data.get("model")
        if isinstance(m, dict):
            model = m.get("display_name") or m.get("id") or "claude"
        elif isinstance(m, str) and m.strip():
            model = m.strip()
        else:
            model = "claude"

        # 2. Parse session/directory name safely
        session_name = data.get("session_name") or ""
        if not session_name:
            ws = data.get("workspace")
            cwd = ""
            if isinstance(ws, dict):
                cwd = ws.get("project_dir") or ""
            elif isinstance(ws, str):
                cwd = ws
            if not cwd:
                cwd = data.get("cwd") or ""
            if cwd:
                session_name = os.path.basename(str(cwd).rstrip("/\\"))

        # 3. Parse context window safely
        ctx = -1
        cw = data.get("context_window")
        if isinstance(cw, dict):
            ctx = cw.get("used_percentage", -1)
        elif isinstance(cw, (int, float)):
            ctx = cw

        # 4. Parse rate limits safely
        h5 = -1
        h5_reset = 0
        d7 = -1
        d7_reset = 0
        rl = data.get("rate_limits")
        if isinstance(rl, dict):
            h5_info = rl.get("five_hour")
            if isinstance(h5_info, dict):
                h5 = h5_info.get("used_percentage", -1)
                h5_reset = h5_info.get("resets_at", 0)
            d7_info = rl.get("seven_day")
            if isinstance(d7_info, dict):
                d7 = d7_info.get("used_percentage", -1)
                d7_reset = d7_info.get("resets_at", 0)

        # 5. Account Profile detection
        config_dir = os.environ.get("CLAUDE_CONFIG_DIR", "")
        profile_color = GREEN
        profile_name = "personal"
        if "claude-" in config_dir:
            profile_name = config_dir.split("claude-")[-1].replace("\\", "/").split("/")[0]
            COLORS = [BLUE, YELLOW, CYAN, WHITE]
            profile_color = COLORS[hash(profile_name) % len(COLORS)]

        metrics_file = Path.home() / ".claude-account-metrics.json"

        # Update persistent account metrics file if fresh values received
        if h5 >= 0 or d7 >= 0:
            try:
                metrics = {}
                if metrics_file.exists():
                    try:
                        with open(metrics_file, "r", encoding="utf-8") as f:
                            metrics = json.load(f)
                    except Exception:
                        metrics = {}

                metrics[profile_name] = {
                    "five_hour_used": float(h5) if h5 >= 0 else 0.0,
                    "five_hour_resets_at": int(h5_reset) if h5_reset else 0,
                    "seven_day_used": float(d7) if d7 >= 0 else 0.0,
                    "seven_day_resets_at": int(d7_reset) if d7_reset else 0,
                    "updated_at": int(time.time()),
                }

                tmp_file = metrics_file.with_suffix(".tmp")
                with open(tmp_file, "w", encoding="utf-8") as f:
                    json.dump(metrics, f, indent=2)
                tmp_file.replace(metrics_file)
            except Exception:
                pass
        else:
            # Fallback to cached metrics if current turn has no rate limits (e.g. startup)
            if metrics_file.exists():
                try:
                    with open(metrics_file, "r", encoding="utf-8") as f:
                        cached = json.load(f)
                    acct_c = cached.get(profile_name, {})
                    if h5 < 0 and acct_c.get("five_hour_used") is not None:
                        c_h5_reset = acct_c.get("five_hour_resets_at", 0)
                        if c_h5_reset == 0 or time.time() < c_h5_reset:
                            h5 = acct_c.get("five_hour_used", -1)
                            h5_reset = c_h5_reset
                        else:
                            h5 = 0.0
                    if d7 < 0 and acct_c.get("seven_day_used") is not None:
                        c_d7_reset = acct_c.get("seven_day_resets_at", 0)
                        if c_d7_reset == 0 or time.time() < c_d7_reset:
                            d7 = acct_c.get("seven_day_used", -1)
                            d7_reset = c_d7_reset
                        else:
                            d7 = 0.0
                except Exception:
                    pass

        # Failover trigger hook for active running AutoCode session
        flag_dir = os.environ.get("CLAUDE_FAILOVER_FLAG_DIR")
        if flag_dir and os.path.isdir(flag_dir):
            try:
                latest_file = os.path.join(flag_dir, "latest_metrics.json")
                with open(latest_file, "w", encoding="utf-8") as f:
                    json.dump({
                        "profile": profile_name,
                        "h5": float(h5) if h5 >= 0 else 0.0,
                        "h5_reset": int(h5_reset) if h5_reset else 0,
                        "d7": float(d7) if d7 >= 0 else 0.0,
                        "d7_reset": int(d7_reset) if d7_reset else 0,
                        "timestamp": time.time()
                    }, f)
            except Exception:
                pass

            if h5 >= 100 or d7 >= 100:
                try:
                    flag_file = os.path.join(flag_dir, "rate-limited")
                    with open(flag_file, "w") as f:
                        f.write("rate_limited_7d\n" if d7 >= 100 else "rate_limited_5h\n")
                except Exception:
                    pass

        out = f"{profile_color}{profile_name}{OFF}{SEP}{BLUE}{model}{OFF}"
        if session_name:
            out += f"{SEP}{BLUE}{session_name}{OFF}"

        # Context window badge with memory compaction alert
        if ctx >= 0:
            c_int = int(ctx)
            if c_int >= 80:
                out += f"{SEP}{RED}ctx {c_int}% (compacting){OFF}"
            else:
                col = pct_color(c_int)
                out += f"{SEP}{WHITE}ctx {col}{c_int}%{OFF}"

        # Rate limits
        if h5 >= 0:
            h_int = int(h5)
            h_col = pct_color(h_int)
            h_reset_str = format_time(h5_reset)
            reset_txt = f"{GRAY} (resets {h_reset_str}){OFF}" if h_reset_str else ""
            out += f"{SEP}{YELLOW}5h {h_col}{h_int}%{OFF}{reset_txt}"

        if d7 >= 0:
            d_int = int(d7)
            d_col = pct_color(d_int)
            d_reset_str = format_time(d7_reset)
            reset_txt = f"{GRAY} (resets {d_reset_str}){OFF}" if d_reset_str else ""
            out += f"{SEP}{YELLOW}7d {d_col}{d_int}%{OFF}{reset_txt}"

        print(out)

    except Exception:
        # Guaranteed fallback: never let an unexpected exception hide the statusline
        try:
            print(f"{GREEN}claude{OFF}")
        except Exception:
            pass

if __name__ == "__main__":
    main()
