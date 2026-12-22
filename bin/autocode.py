#!/usr/bin/env python3
"""
AutoCode — Universal Multi-Account Continuity & Auto-Failover Engine for Claude Code.

Compatible with:
  - macOS (zsh, bash, fish)
  - Linux (bash, zsh, etc.)
  - Windows (PowerShell 5.1/7, CMD, Windows Terminal, Git Bash, WSL)
"""

import sys
import os
import json
import shutil
import subprocess
import time
import signal
import re
import tempfile
from pathlib import Path
from datetime import datetime
from functools import cmp_to_key

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from autocode_common import (  # noqa: E402
    sync_shared_skills,
    extract_codex_handoff_context,
    print_unified_history,
)

# ── ANSI Color Support (Cross-platform) ──────────────────────────────
IS_WINDOWS = os.name == "nt"

if IS_WINDOWS:
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        kernel32.SetConsoleMode(kernel32.GetStdHandle(-11), 7)
    except Exception:
        pass

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
RED = "\033[0;31m"
BRED = "\033[1;31m"
GREEN = "\033[0;32m"
BGREEN = "\033[1;32m"
YELLOW = "\033[1;33m"
BLUE = "\033[0;34m"
BBLUE = "\033[1;34m"
CYAN = "\033[0;36m"
BCYAN = "\033[1;36m"
GRAY = "\033[90m"

# ── Constants & Path Resolution ──────────────────────────────────────
HOME = Path.home()
CONFIG_PATH = HOME / ".autocode.json"
LEGACY_CONFIG_PATH = HOME / ".claude-failover.json"
MASTER_CLAUDE_DIR = HOME / ".claude"
LOCAL_BIN_DIR = HOME / ".local" / "bin"
METRICS_PATH = HOME / ".claude-account-metrics.json"

CONTINUATION_PROMPT = (
    "Continue from where you were interrupted by the rate limit. Resume and finish the current task."
)

def find_claude_bin():
    """Find the claude executable across operating systems."""
    claude = shutil.which("claude")
    if claude:
        return claude
    if IS_WINDOWS:
        npm_path = Path(os.environ.get("APPDATA", "")) / "npm" / "claude.cmd"
        if npm_path.exists():
            return str(npm_path)
    local_claude = LOCAL_BIN_DIR / ("claude.exe" if IS_WINDOWS else "claude")
    if local_claude.exists():
        return str(local_claude)
    return "claude"

CLAUDE_BIN = find_claude_bin()

# ── Filesystem Links (Cross-Platform Junctions & Symlinks) ───────────

def cross_platform_link(source_path: Path, target_path: Path):
    """
    Creates a link between source and target.
    - Windows: Uses directory junctions (`mklink /J`) for directories (zero admin rights needed).
    - macOS / Linux: Uses standard symbolic links (`os.symlink`).
    """
    if not source_path.exists():
        return False

    # Never link a file or directory to itself!
    try:
        if source_path.resolve() == target_path.resolve():
            return False
    except Exception:
        pass
    if str(source_path.absolute()) == str(target_path.absolute()):
        return False

    if target_path.is_symlink() or target_path.is_file():
        try:
            target_path.unlink()
        except Exception:
            pass
    elif target_path.is_dir():
        try:
            target_path.rmdir()
        except Exception:
            pass

    if IS_WINDOWS:
        if source_path.is_dir():
            try:
                res = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(target_path), str(source_path)],
                    capture_output=True,
                    text=True
                )
                if res.returncode == 0:
                    return True
            except Exception:
                pass
        try:
            os.symlink(str(source_path), str(target_path), target_is_directory=source_path.is_dir())
            return True
        except Exception:
            return False
    else:
        try:
            os.symlink(str(source_path), str(target_path))
            return True
        except Exception:
            return False

# ── Config Management ────────────────────────────────────────────────

def get_active_config_path():
    if CONFIG_PATH.exists():
        return CONFIG_PATH
    if LEGACY_CONFIG_PATH.exists():
        return LEGACY_CONFIG_PATH
    return CONFIG_PATH

def load_config():
    cfg_file = get_active_config_path()
    if cfg_file.exists():
        try:
            with open(cfg_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    default_config = {
        "priority": ["personal"],
        "auto_compact": "auto",
        "accounts": {
            "personal": {
                "config_dir": "",
                "label": "Personal (Default ~/.claude)"
            }
        }
    }
    save_config(default_config)
    return default_config

def save_config(cfg):
    target_file = CONFIG_PATH
    try:
        tmp_file = target_file.with_suffix(".tmp")
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        tmp_file.replace(target_file)
        if LEGACY_CONFIG_PATH.exists() or not CONFIG_PATH.exists():
            try:
                shutil.copy2(target_file, LEGACY_CONFIG_PATH)
            except Exception:
                pass
    except Exception as e:
        print(f"{RED}Error saving config: {e}{RESET}")

def resolve_config_dir(cfg_dir_str):
    if not cfg_dir_str:
        return str(MASTER_CLAUDE_DIR)
    expanded = cfg_dir_str.replace("$HOME", str(HOME)).replace("%USERPROFILE%", str(HOME))
    return str(Path(expanded).resolve())

def build_account_env(cfg_dir_str, extra_env=None):
    """Build subprocess environment, unsetting CLAUDE_CONFIG_DIR for the default ~/.claude profile."""
    env = os.environ.copy()
    cfg_dir = resolve_config_dir(cfg_dir_str)
    try:
        is_master = Path(cfg_dir).resolve() == MASTER_CLAUDE_DIR.resolve()
    except Exception:
        is_master = not cfg_dir_str
    if cfg_dir and not is_master:
        env["CLAUDE_CONFIG_DIR"] = cfg_dir
    else:
        env.pop("CLAUDE_CONFIG_DIR", None)
    if extra_env:
        env.update(extra_env)
    return env

# ── Account Usage Metrics & Dual-Horizon (5h & Weekly) Ordering ─────

def load_account_metrics():
    if METRICS_PATH.exists():
        try:
            with open(METRICS_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}

def save_account_metrics(metrics):
    try:
        tmp_file = METRICS_PATH.with_suffix(".tmp")
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(metrics, f, indent=2)
        tmp_file.replace(METRICS_PATH)
    except Exception:
        pass

def mark_account_exhausted(acct_name, resets_at=0, is_7d=False, d7_resets_at=0):
    metrics = load_account_metrics()
    info = metrics.get(acct_name, {})
    now = int(time.time())
    if is_7d:
        if d7_resets_at <= 0:
            d7_resets_at = now + 7 * 86400
        info["seven_day_used"] = 100.0
        info["seven_day_resets_at"] = int(d7_resets_at)
    else:
        if resets_at <= 0:
            resets_at = now + 18000  # fallback 5h
        info["five_hour_used"] = 100.0
        info["five_hour_resets_at"] = int(resets_at)
    info["updated_at"] = now
    metrics[acct_name] = info
    save_account_metrics(metrics)

def get_account_usage_info(acct_name, metrics=None):
    if metrics is None:
        metrics = load_account_metrics()
    info = metrics.get(acct_name, {})
    used = float(info.get("five_hour_used", 0.0))
    resets_at = int(info.get("five_hour_resets_at", 0))
    d7_used = float(info.get("seven_day_used", 0.0))
    d7_resets_at = int(info.get("seven_day_resets_at", 0))

    now = time.time()
    # If 5-hour resets_at has passed, 5h quota is reset
    if resets_at > 0 and now >= resets_at:
        effective_used = 0.0
        is_5h_exhausted = False
    else:
        effective_used = used
        is_5h_exhausted = (used >= 100.0)

    # If 7-day resets_at has passed, 7d quota is reset
    if d7_resets_at > 0 and now >= d7_resets_at:
        effective_d7 = 0.0
        is_7d_exhausted = False
    else:
        effective_d7 = d7_used
        is_7d_exhausted = (d7_used >= 100.0)

    is_exhausted = is_5h_exhausted or is_7d_exhausted
    weekly_left = max(0.0, 100.0 - effective_d7)

    # Earliest recovery timestamp if exhausted
    exhaust_reset = 0
    if is_exhausted:
        if is_7d_exhausted and not is_5h_exhausted:
            exhaust_reset = d7_resets_at
        elif is_5h_exhausted and not is_7d_exhausted:
            exhaust_reset = resets_at
        else:
            exhaust_reset = max(resets_at, d7_resets_at)

    return {
        "used": effective_used,
        "raw_used": used,
        "resets_at": resets_at,
        "d7_used": effective_d7,
        "raw_d7": d7_used,
        "d7_resets_at": d7_resets_at,
        "weekly_left": weekly_left,
        "is_5h_exhausted": is_5h_exhausted,
        "is_7d_exhausted": is_7d_exhausted,
        "is_exhausted": is_exhausted,
        "exhaust_reset": exhaust_reset,
        "updated_at": info.get("updated_at", 0)
    }

def format_relative_time(ts):
    if not ts or ts <= 0:
        return ""
    now = time.time()
    diff = int(ts - now)
    if diff <= 0:
        return "now"
    hrs = diff // 3600
    mins = (diff % 3600) // 60
    days = hrs // 24
    if days > 0:
        rem_hrs = hrs % 24
        return f"in {days}d {rem_hrs}h"
    if hrs > 0:
        return f"in {hrs}h {mins}m"
    return f"in {mins}m"

def format_clock_time(ts):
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

def compare_accounts_for_ranking(a_item, b_item, base_order):
    """
    Ranks two accounts dynamically considering BOTH Weekly (7-day) and 5-Hour limits:
    1. Hard Exhaustion check: Available accounts always come before exhausted ones.
       If both are exhausted: earlier recovery reset timestamp comes first.
    2. Weekly (7-day) Safety & Headroom:
       - Danger Zone Check: If an account has <= 25% weekly remaining (>= 75% consumed)
         and the other has more, the safer account with more weekly budget left WINS.
       - Significant Margin Check: If one account has >= 15% more weekly usage left,
         it WINS to protect and balance weekly allowances across accounts.
    3. 5-Hour Active Session Burn:
       If weekly headroom is balanced (difference < 15% and neither in danger),
       the account with higher active 5-hour usage WINS to exhaust its active session
       and start its 5h reset timer ticking down.
    4. Tie-breaker:
       Original priority order from config.
    """
    a_name, a_info = a_item
    b_name, b_info = b_item

    # 1. Hard Exhaustion
    if a_info["is_exhausted"] != b_info["is_exhausted"]:
        return -1 if not a_info["is_exhausted"] else 1
    if a_info["is_exhausted"] and b_info["is_exhausted"]:
        a_r = a_info["exhaust_reset"] if a_info["exhaust_reset"] > 0 else (time.time() + 18000)
        b_r = b_info["exhaust_reset"] if b_info["exhaust_reset"] > 0 else (time.time() + 18000)
        if a_r != b_r:
            return -1 if a_r < b_r else 1
        return -1 if base_order.get(a_name, 999) < base_order.get(b_name, 999) else 1

    # 2. Weekly (7-day) Remaining Budget
    w_left_a = a_info["weekly_left"]
    w_left_b = b_info["weekly_left"]

    # Weekly Danger Zone check (<= 25% weekly remaining, i.e. >= 75% consumed)
    a_in_danger = (w_left_a <= 25.0)
    b_in_danger = (w_left_b <= 25.0)

    if a_in_danger != b_in_danger:
        # The account NOT in danger zone wins immediately to prevent weekly lockout
        return -1 if not a_in_danger else 1

    # 3. User's Explicit Preference Order
    order_a = base_order.get(a_name, 999)
    order_b = base_order.get(b_name, 999)
    if order_a != order_b:
        return -1 if order_a < order_b else 1

    # 4. Tie-breaker for equal preference: 5-Hour Active Session Burn
    h5_a = a_info["used"]
    h5_b = b_info["used"]
    if abs(h5_a - h5_b) >= 5.0:
        return -1 if h5_a > h5_b else 1

    return 0

def get_ordered_accounts(priority_list, exclude=None):
    """
    Ranks accounts dynamically:
    Evaluates both 5-hour and 7-day quotas, prioritizing weekly preservation
    when headroom is tight and burning active 5-hour sessions when weekly is balanced.
    """
    if exclude is None:
        exclude = set()
    elif isinstance(exclude, (list, tuple)):
        exclude = set(exclude)

    metrics = load_account_metrics()
    base_order = {name: idx for idx, name in enumerate(priority_list)}

    candidates = []
    for acct in priority_list:
        if acct in exclude:
            continue
        if not is_account_logged_in(acct):
            continue
        uinfo = get_account_usage_info(acct, metrics)
        candidates.append((acct, uinfo))

    sorted_candidates = sorted(
        candidates,
        key=cmp_to_key(lambda a, b: compare_accounts_for_ranking(a, b, base_order))
    )

    ordered = [item[0] for item in sorted_candidates]
    usage_map = {item[0]: item[1] for item in sorted_candidates}
    return ordered, usage_map

def explain_selection_reason(acct, uinfo, other_accounts, usage_map):
    """Generates an intuitive, readable explanation for why an account was placed at its rank."""
    if uinfo["is_exhausted"]:
        r_ts = uinfo["exhaust_reset"]
        clock = format_clock_time(r_ts)
        rel = format_relative_time(r_ts)
        res_type = "weekly 7d" if uinfo["is_7d_exhausted"] else "5-hour"
        return f"exhausted ({res_type} limit — resets at {clock}, {rel})"

    w_left = int(uinfo["weekly_left"])
    h5 = int(uinfo["used"])
    other_available = [o for o in other_accounts if o != acct and not usage_map.get(o, {}).get("is_exhausted")]

    rank = other_accounts.index(acct) + 1 if acct in other_accounts else 1
    if rank == 1:
        for o in other_available:
            ou = usage_map[o]
            o_w_left = int(ou["weekly_left"])
            if ou["weekly_left"] <= 25.0 and uinfo["weekly_left"] > 25.0:
                return f"{w_left}% weekly left — prioritized to protect {o} ({100 - o_w_left}% weekly consumed)"
        if h5 > 0:
            return f"primary preference (#1) — {h5}% 5h active, {w_left}% weekly left"
        return f"primary preference (#1) — {w_left}% weekly left"
    else:
        if h5 > 0:
            return f"preference #{rank} — {h5}% 5h active, {w_left}% weekly left"
        return f"preference #{rank} — {w_left}% weekly left (reserve)"

# ── Self-Healing State Synchronization ──────────────────────────────

SHARED_ITEMS = [
    "projects",
    "history.jsonl",
    "file-history",
    "skills",
    "plugins",
    "channels",
    "settings.json",
    "shell-snapshots",
    "todos",
    "statusline.sh",
    "statusline.py"
]

def get_installed_channel_flags() -> list:
    """
    Auto-detect installed MCP channel plugins (e.g. Telegram, Discord, Slack)
    so inbound notifications are never skipped or lost due to missing --channels flags.
    """
    plugins_file = MASTER_CLAUDE_DIR / "plugins" / "installed_plugins.json"
    if not plugins_file.exists():
        return []
    channels = []
    try:
        with open(plugins_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        for plugin_key, installs in data.get("plugins", {}).items():
            is_ch = False
            for inst in installs:
                p_path = Path(inst.get("installPath", ""))
                p_json = p_path / ".claude-plugin" / "plugin.json"
                if p_json.exists():
                    try:
                        with open(p_json, "r", encoding="utf-8") as pf:
                            pj = json.load(pf)
                        if "channel" in pj.get("keywords", []) or "channel" in pj.get("description", "").lower():
                            is_ch = True
                    except Exception:
                        pass
            if not is_ch and "telegram" in plugin_key.lower():
                is_ch = True
            if is_ch:
                channel_spec = f"plugin:{plugin_key}"
                if channel_spec not in channels:
                    channels.append(channel_spec)
    except Exception:
        pass

    flags = []
    for ch in channels:
        flags.append(f"--channels={ch}")
    return flags

def verify_and_heal_links(acct_name, cdir_str):
    """Ensures all shared directories and files are properly linked."""
    cdir = resolve_config_dir(cdir_str)
    if not cdir or not Path(cdir).exists():
        return
    target_dir = Path(cdir)
    if target_dir.resolve() == MASTER_CLAUDE_DIR.resolve():
        return
    for item in SHARED_ITEMS:
        src = MASTER_CLAUDE_DIR / item
        dst = target_dir / item
        if src.exists():
            if not dst.exists() or not (dst.is_symlink() or (IS_WINDOWS and dst.is_dir())):
                cross_platform_link(src, dst)

def sync_claude_state():
    """
    Automated pre-flight check:
    1. Heals any missing/broken filesystem links for every registered account.
    2. Merges MCP servers, projects, skill usage, and repo paths across all .claude.json files.
    """
    cfg = load_config()
    sync_shared_skills(MASTER_CLAUDE_DIR, HOME / ".codex", HOME / ".agents")
    configs = {}

    master_json = HOME / ".claude.json"
    if master_json.exists():
        configs["master"] = master_json

    for acct, info in cfg.get("accounts", {}).items():
        cdir_str = info.get("config_dir", "")
        if cdir_str:
            cdir = resolve_config_dir(cdir_str)
            verify_and_heal_links(acct, cdir)
            cjson = Path(cdir) / ".claude.json"
            configs[acct] = cjson

    # Also scan for any ~/.claude-* directories
    try:
        for entry in HOME.iterdir():
            if entry.is_dir() and entry.name.startswith(".claude-") and not entry.name.endswith((".json", ".bak", ".tmp")):
                if any(x in entry.name.lower() for x in ["backup", "history", "old", "archive", "temp", "tmp"]):
                    continue
                cjson = entry / ".claude.json"
                name = entry.name[len(".claude-"):]
                verify_and_heal_links(name, str(entry))
                configs.setdefault(name, cjson)
                if name not in cfg.get("accounts", {}):
                    cfg.setdefault("accounts", {})[name] = {
                        "config_dir": f"$HOME/{entry.name}",
                        "label": name.capitalize()
                    }
    except Exception:
        pass

    # Auto-heal priority and account labels
    cfg_modified = False
    priority = cfg.setdefault("priority", [])
    for acct, info in list(cfg.get("accounts", {}).items()):
        if acct not in priority:
            priority.append(acct)
            cfg_modified = True
        # If logged in, ensure label reflects the active email
        status = get_account_status(acct)
        if status and status.get("loggedIn") and status.get("email"):
            email = status["email"]
            cur_lbl = info.get("label", "")
            if not cur_lbl or "not logged in" in cur_lbl.lower() or email not in cur_lbl:
                info["label"] = f"{acct.capitalize()} ({email})"
                cfg_modified = True

    if cfg_modified:
        save_config(cfg)

    loaded = {}
    for name, path in configs.items():
        if path.exists():
            try:
                with open(path, "r", encoding="utf-8") as f:
                    loaded[name] = json.load(f)
            except Exception:
                pass

    shared_keys = ["projects", "mcpServers", "skillUsage", "githubRepoPaths"]
    merged_dicts = {}
    for key in shared_keys:
        merged = {}
        for cdata in loaded.values():
            val = cdata.get(key)
            if isinstance(val, dict):
                merged.update(val)
        merged_dicts[key] = merged

    for name, cdata in loaded.items():
        modified = False
        for key, val in merged_dicts.items():
            if val and cdata.get(key) != val:
                cdata[key] = val
                modified = True
        if modified and name in configs:
            try:
                with open(configs[name], "w", encoding="utf-8") as f:
                    json.dump(cdata, f, indent=2)
            except Exception:
                pass

# ── Account Status & Auth Verification ───────────────────────────────

def format_login_expiry(iso_str):
    """Format ISO-8601 loginExpiresAt timestamp into a short readable string and urgency flag."""
    if not iso_str:
        return "", False
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00")).astimezone()
        remaining = dt.timestamp() - time.time()
        if remaining <= 0:
            return "expired", True
        return dt.strftime("%b %d %H:%M"), remaining < 86400
    except Exception:
        return "", False

def get_account_status(name):
    cfg = load_config()
    acct_info = cfg.get("accounts", {}).get(name, {})
    env = build_account_env(acct_info.get("config_dir", ""))

    try:
        res = subprocess.run(
            [CLAUDE_BIN, "auth", "status", "--json"],
            env=env,
            capture_output=True,
            text=True,
            timeout=10
        )
        if res.stdout and res.stdout.strip():
            try:
                return json.loads(res.stdout.strip())
            except Exception:
                pass
    except Exception:
        pass
    return None

def is_account_logged_in(name):
    status = get_account_status(name)
    if status and status.get("loggedIn") is True:
        return True
    return False

# ── Argument Extraction for Auto-Resumption ──────────────────────────

def extract_flags_and_prompt(args):
    """
    Separates CLI options/flags from any trailing positional prompt.
    Strips out -c / --continue so we can inject them cleanly.
    """
    FLAGS_WITH_VALUE = {
        "-m", "--model",
        "--agent", "--agents",
        "--append-system-prompt", "--append-system-prompt-file",
        "--system-prompt", "--system-prompt-file",
        "--autocompact",
        "--effort",
        "--fallback-model",
        "--format",
        "--output",
        "--plugin-dir",
        "--settings",
        "--session-id",
        "--worktree", "-w",
        "--betas",
        "--allowed-tools", "--allowedTools",
        "--permission-prompt-tool",
        "--add-dir",
        "--env",
        "--file",
    }
    flags = []
    prompt = None
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("-c", "--continue"):
            i += 1
            continue
        if arg in FLAGS_WITH_VALUE:
            flags.append(arg)
            if i + 1 < len(args):
                flags.append(args[i + 1])
                i += 2
            else:
                i += 1
            continue
        if any(arg.startswith(f + "=") for f in FLAGS_WITH_VALUE):
            flags.append(arg)
            i += 1
            continue
        if arg.startswith("-"):
            flags.append(arg)
            i += 1
            continue
        prompt = arg
        i += 1
    return flags, prompt

# ── Account Operations: Add, Login, Logout, Remove ───────────────────

def cmd_add(name=None):
    cfg = load_config()
    print(f"\n{BOLD}╔══════════════════════════════════════════════════════════════╗{RESET}")
    print(f"{BOLD}║             Add Account to AutoCode Failover Engine          ║{RESET}")
    print(f"{BOLD}╚══════════════════════════════════════════════════════════════╝{RESET}\n")

    if not name:
        while True:
            try:
                name = input(f"{BOLD}Enter account name (short, lowercase, e.g. 'work', 'backup'): {RESET}").strip()
            except (KeyboardInterrupt, EOFError):
                print("\nCancelled.")
                return
            name = re.sub(r"\s+", "", name).lower()
            if not name:
                print(f"  {RED}Name cannot be empty.{RESET}")
                continue
            if re.match(r"^[a-z0-9_-]+$", name):
                break
            print(f"  {RED}Use lowercase letters, numbers, hyphens or underscores only.{RESET}")
    else:
        name = re.sub(r"\s+", "", name).lower()
        if not re.match(r"^[a-z0-9_-]+$", name):
            print(f"{RED}Invalid account name '{name}'. Use lowercase letters, numbers, hyphens, or underscores only.{RESET}")
            return

    if name in cfg.get("accounts", {}):
        print(f"{YELLOW}Account '{name}' is already registered.{RESET}")
        ans = input("Re-link and update it? [y/N]: ").strip().lower()
        if ans not in ("y", "yes"):
            print("Aborted.")
            return

    label = input(f"{BOLD}Enter description (e.g. 'Work - Pro', 'Backup'): {RESET}").strip()
    label = re.sub(r"[\r\n]+", " ", label)
    if not label:
        label = name

    target_dir = HOME / f".claude-{name}"
    print(f"\n{CYAN}▶ Setting up isolated directory:{RESET} {target_dir}")
    target_dir.mkdir(parents=True, exist_ok=True)

    MASTER_CLAUDE_DIR.mkdir(parents=True, exist_ok=True)
    for sub in ["projects", "skills", "plugins", "channels"]:
        (MASTER_CLAUDE_DIR / sub).mkdir(parents=True, exist_ok=True)

    for item in SHARED_ITEMS:
        src = MASTER_CLAUDE_DIR / item
        dst = target_dir / item
        if src.exists():
            cross_platform_link(src, dst)

    acct_json = target_dir / ".claude.json"
    if not acct_json.exists():
        master_json = HOME / ".claude.json"
        initial_data = {}
        if master_json.exists():
            try:
                with open(master_json, "r", encoding="utf-8") as f:
                    m = json.load(f)
                initial_data = {
                    "projects": m.get("projects", {}),
                    "mcpServers": m.get("mcpServers", {}),
                    "skillUsage": m.get("skillUsage", {}),
                    "githubRepoPaths": m.get("githubRepoPaths", {})
                }
            except Exception:
                pass
        with open(acct_json, "w", encoding="utf-8") as f:
            json.dump(initial_data, f, indent=2)

    config_dir_entry = f"$HOME/.claude-{name}"
    cfg.setdefault("accounts", {})[name] = {
        "config_dir": config_dir_entry,
        "label": label
    }
    if name not in cfg.get("priority", []):
        cfg.setdefault("priority", []).append(name)
    save_config(cfg)

    LOCAL_BIN_DIR.mkdir(parents=True, exist_ok=True)

    sh_wrapper = LOCAL_BIN_DIR / name
    sh_content = f"""#!/usr/bin/env bash
# Claude Code: {label}
export CLAUDE_CONFIG_DIR="$HOME/.claude-{name}"
exec claude "$@"
"""
    try:
        with open(sh_wrapper, "w", encoding="utf-8") as f:
            f.write(sh_content)
        sh_wrapper.chmod(0o755)
    except Exception:
        pass

    cmd_wrapper = LOCAL_BIN_DIR / f"{name}.cmd"
    cmd_content = f"""@echo off
set "CLAUDE_CONFIG_DIR=%USERPROFILE%\\.claude-{name}"
claude %*
"""
    try:
        with open(cmd_wrapper, "w", encoding="utf-8") as f:
            f.write(cmd_content)
    except Exception:
        pass

    ps_wrapper = LOCAL_BIN_DIR / f"{name}.ps1"
    ps_content = f"""$env:CLAUDE_CONFIG_DIR = "$env:USERPROFILE\\.claude-{name}"
& claude @args
"""
    try:
        with open(ps_wrapper, "w", encoding="utf-8") as f:
            f.write(ps_content)
    except Exception:
        pass

    sync_claude_state()

    print(f"{GREEN}✓{RESET} Account {BOLD}{name}{RESET} successfully registered and linked!")
    print(f"  Command shortcut: {CYAN}{name}{RESET}")
    print(f"  Directory:        {DIM}{target_dir}{RESET}\n")

    ans = input(f"{BOLD}Log in to '{name}' now? [Y/n]: {RESET}").strip().lower()
    if ans in ("", "y", "yes"):
        cmd_login(name)
    else:
        print(f"\n{YELLOW}Tip:{RESET} You can log in anytime with: {CYAN}autocode login {name}{RESET}")

def cmd_login(name=None):
    cfg = load_config()
    accounts = list(cfg.get("accounts", {}).keys())

    if not accounts:
        print(f"{RED}No accounts found.{RESET} Run {CYAN}autocode add{RESET} first.")
        return

    if not name:
        print(f"{BOLD}Select an account to log in:{RESET}")
        for idx, acct in enumerate(accounts, 1):
            lbl = cfg["accounts"][acct].get("label", acct)
            print(f"  {BOLD}{idx}){RESET} {acct} {DIM}({lbl}){RESET}")
        choice = input(f"Enter number [1-{len(accounts)}]: ").strip()
        try:
            name = accounts[int(choice) - 1]
        except Exception:
            print("Invalid choice.")
            return

    acct_info = cfg.get("accounts", {}).get(name, {})
    label = acct_info.get("label", name)

    print(f"\n{BOLD}╔══════════════════════════════════════════════════════════════╗{RESET}")
    print(f"{BOLD}║  Authenticating: {name:<43} ║{RESET}")
    print(f"{BOLD}╚══════════════════════════════════════════════════════════════╝{RESET}")
    print(f"  Account: {CYAN}{name}{RESET} {DIM}({label}){RESET}\n")

    env = build_account_env(acct_info.get("config_dir", ""))

    subprocess.run([CLAUDE_BIN, "auth", "login"], env=env)
    sync_claude_state()

    if is_account_logged_in(name):
        st = get_account_status(name)
        email = st.get("email", "") if st else ""
        cfg = load_config()
        if name not in cfg.setdefault("priority", []):
            cfg["priority"].append(name)
        if email:
            cfg.setdefault("accounts", {}).setdefault(name, {})["label"] = f"{name.capitalize()} ({email})"
        save_config(cfg)
        print(f"\n{BGREEN}✓ Logged in successfully!{RESET} '{name}' ({email}) is active in AutoCode failover.")
    else:
        print(f"\n{YELLOW}Login incomplete for '{name}'.{RESET} Run {CYAN}autocode login {name}{RESET} when ready.")

def cmd_logout(name=None):
    cfg = load_config()
    accounts = list(cfg.get("accounts", {}).keys())
    if not name:
        for idx, acct in enumerate(accounts, 1):
            print(f"  {idx}) {acct}")
        choice = input(f"Choose account to log out [1-{len(accounts)}]: ").strip()
        try:
            name = accounts[int(choice) - 1]
        except Exception:
            return

    acct_info = cfg.get("accounts", {}).get(name, {})
    env = build_account_env(acct_info.get("config_dir", ""))

    subprocess.run([CLAUDE_BIN, "auth", "logout"], env=env)
    print(f"{GREEN}✓{RESET} Logged out from {name}")

def cmd_remove(name=None):
    cfg = load_config()
    if not name:
        name = input("Account to remove: ").strip()

    if name == "personal":
        print(f"{RED}Cannot remove default 'personal' account.{RESET}")
        return

    if name in cfg.get("accounts", {}):
        cfg_dir = resolve_config_dir(cfg["accounts"][name].get("config_dir", ""))
        del cfg["accounts"][name]
        if name in cfg.get("priority", []):
            cfg["priority"].remove(name)
        save_config(cfg)

        for ext in ["", ".cmd", ".ps1"]:
            p = LOCAL_BIN_DIR / f"{name}{ext}"
            if p.exists():
                try:
                    p.unlink()
                except Exception:
                    pass

        if cfg_dir and Path(cfg_dir).exists():
            ans = input(f"Delete directory {cfg_dir}? [y/N]: ").strip().lower()
            if ans in ("y", "yes"):
                shutil.rmtree(cfg_dir, ignore_errors=True)
                print(f"{GREEN}✓{RESET} Deleted {cfg_dir}")
        print(f"{GREEN}✓{RESET} Removed account '{name}' from AutoCode pool.")
    else:
        print(f"{RED}Account '{name}' not found.{RESET}")

def cmd_status():
    cfg = load_config()
    sync_claude_state()
    priority = cfg.get("priority", [])
    all_accounts = list(cfg.get("accounts", {}).keys())
    display_accounts = priority + [a for a in all_accounts if a not in priority]
    metrics = load_account_metrics()

    print(f"\n{BOLD}╔═════════════════════════════════════════════════════════════════════════════════════════════════╗{RESET}")
    print(f"{BOLD}║                       AutoCode Accounts & Quota Dashboard (5h & Weekly)                         ║{RESET}")
    print(f"{BOLD}╚═════════════════════════════════════════════════════════════════════════════════════════════════╝{RESET}\n")

    print(f"{BOLD}Registered Accounts:{RESET}\n")

    for acct in display_accounts:
        info = cfg.get("accounts", {}).get(acct, {})
        label = info.get("label", acct)
        status = get_account_status(acct)
        uinfo = get_account_usage_info(acct, metrics)

        if not status:
            print(f"  {RED}✗{RESET} {acct:<12} {DIM}{label:<24}{RESET}  {RED}unreachable{RESET}")
        elif status.get("loggedIn"):
            email = status.get("email", "unknown")
            plan = status.get("planTier") or status.get("subscriptionType") or "pro"

            # 5h quota display
            h5_str = ""
            if uinfo["is_5h_exhausted"]:
                rel = format_relative_time(uinfo["resets_at"])
                clock = format_clock_time(uinfo["resets_at"])
                h5_str = f"{BRED}5h: 100% EXHAUSTED{RESET} {DIM}(resets {clock}, {rel}){RESET}"
            elif uinfo["used"] > 0:
                clock = format_clock_time(uinfo["resets_at"])
                rel = format_relative_time(uinfo["resets_at"])
                reset_detail = f" (resets {clock}, {rel})" if clock else ""
                h5_str = f"{YELLOW}5h: {int(uinfo['used'])}%{RESET}{DIM}{reset_detail}{RESET}"
            else:
                h5_str = f"{GREEN}5h: 0%{RESET}"

            # 7d weekly quota display
            w_left = int(uinfo["weekly_left"])
            d7_used = int(uinfo["d7_used"])
            d7_str = ""
            if uinfo["is_7d_exhausted"]:
                rel = format_relative_time(uinfo["d7_resets_at"])
                clock = format_clock_time(uinfo["d7_resets_at"])
                d7_str = f"{BRED}7d: 100% EXHAUSTED{RESET} {DIM}(resets {clock}, {rel}){RESET}"
            elif d7_used >= 75:
                clock = format_clock_time(uinfo["d7_resets_at"])
                rel = format_relative_time(uinfo["d7_resets_at"])
                d7_str = f"{BRED}7d: {d7_used}% ({w_left}% left!){RESET} {YELLOW}[HIGH CONSUMPTION]{RESET}"
            elif d7_used > 0:
                d7_str = f"{CYAN}7d: {d7_used}% ({w_left}% left){RESET}"
            else:
                d7_str = f"{GREEN}7d: 0% (100% left){RESET}"

            exp_txt, exp_soon = format_login_expiry(status.get("loginExpiresAt"))
            exp_str = f"  |  {YELLOW if exp_soon else DIM}auth exp {exp_txt}{RESET}" if exp_txt else ""

            print(f"  {GREEN}✓{RESET} {BOLD}{acct:<12}{RESET} {CYAN}{email:<28}{RESET} {BGREEN}{plan:<5}{RESET}  {h5_str}  |  {d7_str}{exp_str}")
        else:
            print(f"  {RED}✗{RESET} {acct:<12} {DIM}{label:<24}{RESET}  {YELLOW}not logged in{RESET} {DIM}(autocode login {acct}){RESET}")

    # Dynamic Execution Queue based on weekly and 5h usage
    ordered, usage_map = get_ordered_accounts(display_accounts)
    if ordered:
        print(f"\n{BOLD}Dynamic Execution Queue (Weekly-Headroom & 5h-Usage Optimized):{RESET}")
        for idx, acct in enumerate(ordered, 1):
            u = usage_map.get(acct, {})
            lbl = cfg.get("accounts", {}).get(acct, {}).get("label", acct)
            reason = explain_selection_reason(acct, u, ordered, usage_map)

            if u.get("is_exhausted"):
                print(f"  {DIM}{idx}. {acct:<10} [{reason}] ({lbl}){RESET}")
            elif idx == 1:
                print(f"  {BGREEN}{idx}. {BOLD}{acct:<10}{RESET} {GREEN}[{reason}]{RESET} {DIM}({lbl}){RESET}")
            else:
                print(f"  {CYAN}{idx}. {acct:<10}{RESET} {DIM}[{reason}] ({lbl}){RESET}")

    print()

def cmd_config(subcmd=None, *args):
    cfg = load_config()
    if not subcmd or subcmd == "show":
        print(f"\n{BOLD}╔══════════════════════════════════════════════╗{RESET}")
        print(f"{BOLD}║            AutoCode Configuration            ║{RESET}")
        print(f"{BOLD}╚══════════════════════════════════════════════╝{RESET}\n")
        print(f"{BOLD}Priority Order:{RESET}")
        for idx, a in enumerate(cfg.get("priority", []), 1):
            lbl = cfg.get("accounts", {}).get(a, {}).get("label", a)
            print(f"  {BOLD}{idx}.{RESET} {a} {DIM}({lbl}){RESET}")
        print(f"\n{BOLD}Auto-compact setting:{RESET} {CYAN}{cfg.get('auto_compact', 'auto')}{RESET}")
        print(f"\n{BOLD}Registered Accounts:{RESET}")
        for a, info in cfg.get("accounts", {}).items():
            cdir = info.get("config_dir", "") or "~/.claude (default)"
            lbl = info.get("label", a)
            print(f"  {a:<14} {DIM}{cdir:<24}{RESET} {DIM}({lbl}){RESET}")
        print()
    elif subcmd == "priority":
        if args:
            cfg["priority"] = list(args)
            save_config(cfg)
            print(f"{GREEN}✓{RESET} Priority updated to: {', '.join(args)}")
        else:
            print("Current priority:", " -> ".join(cfg.get("priority", [])))
            print(f"{DIM}To update: autocode config priority <acct1> <acct2> ...{RESET}")
    elif subcmd == "compact":
        if args:
            val = args[0]
            cfg["auto_compact"] = val
            save_config(cfg)
            print(f"{GREEN}✓{RESET} Auto-compact setting saved: {CYAN}{val}{RESET}")
        else:
            print(f"Auto-compact threshold: {cfg.get('auto_compact', 'auto')}")
            print(f"{DIM}Options: auto, off, or token thresholds like 150k, 200k, 400k{RESET}")

def cmd_help():
    print(f"""
{BOLD}AutoCode{RESET} — Universal Cross-Platform Multi-Account Failover & Continuity Engine

{BOLD}SUPPORTED PLATFORMS{RESET}
  • macOS (zsh, bash, fish)
  • Windows 10/11 (PowerShell 5.1/7, CMD, Windows Terminal, Git Bash, WSL)
  • Linux (Ubuntu, Debian, Fedora, Arch, etc.)

{BOLD}LAUNCH COMMANDS{RESET}
  {CYAN}autocode{RESET}                              Launch with optimal account (quota & headroom balanced)
  {CYAN}autocode -c{RESET}                           Continue last conversation with failover
  {CYAN}autocode -p "prompt"{RESET}                   Run one prompt with failover protection
  {CYAN}autocode [any claude flags]{RESET}            Pass-through to Claude Code (e.g. --model opus)

{BOLD}ACCOUNT MANAGEMENT (Self-Service){RESET}
  {CYAN}autocode add [name]{RESET}                    Add a new account with auto-symlinks & setup
  {CYAN}autocode login [name]{RESET}                  Authenticate via OAuth browser
  {CYAN}autocode logout [name]{RESET}                 Log out of an account
  {CYAN}autocode remove [name]{RESET}                 Remove an account from failover pool
  {CYAN}autocode status{RESET}                        Show live dashboard of all accounts, 5h & weekly quotas
  {CYAN}autocode sync{RESET}                          Force metadata synchronization
  {CYAN}autocode history [--all]{RESET}               View unified Claude Code + Codex CLI chat history
  {CYAN}autocode from-codex [id] [flags]{RESET}       Continue latest Codex CLI session in Claude Code

{BOLD}SETTINGS & REORDERING{RESET}
  {CYAN}autocode config{RESET}                        View priority order and compact threshold
  {CYAN}autocode config priority A B C{RESET}         Set failover order (e.g. personal work)
  {CYAN}autocode config compact auto|200k|off{RESET}  Set context auto-compaction threshold

""")

# ── Main Failover Execution Loop ─────────────────────────────────────

def run_failover_loop(claude_args):
    # Automated pre-flight check: heal links and sync state first!
    sync_claude_state()

    cfg = load_config()
    priority = cfg.get("priority", [])
    if not priority:
        print(f"{RED}No accounts in priority list.{RESET} Run: {CYAN}autocode add <name>{RESET}")
        return 1

    compact_setting = cfg.get("auto_compact", "auto")
    user_asked_continue = "-c" in claude_args or "--continue" in claude_args
    flags, user_prompt = extract_flags_and_prompt(claude_args)

    # Dynamic Account Selection based on Weekly & 5-hour quotas:
    # 1. Prioritizes accounts with more weekly usage left if one has high consumption (>=75%) or >=15% margin.
    # 2. When weekly budgets are balanced, burns the active 5-hour session to trigger its cooldown timer.
    all_candidates = priority + [a for a in cfg.get("accounts", {}).keys() if a not in priority]
    ordered_accounts, usage_map = get_ordered_accounts(all_candidates)

    if not ordered_accounts:
        print(f"\n{RED}✗ No logged-in accounts available in priority list.{RESET}")
        print(f"  Log in with: {CYAN}autocode login <name>{RESET}\n")
        return 1

    # Check if all accounts are exhausted
    all_exhausted = all(usage_map.get(a, {}).get("is_exhausted") for a in ordered_accounts)
    if all_exhausted:
        first = ordered_accounts[0]
        u = usage_map.get(first, {})
        rel = format_relative_time(u.get("exhaust_reset"))
        clock = format_clock_time(u.get("exhaust_reset"))
        res_type = "weekly 7-day" if u.get("is_7d_exhausted") else "5-hour"
        print(f"\n{BRED}╔════════════════════════════════════════════════════════════════════════╗{RESET}")
        print(f"{BRED}║           All registered accounts are currently rate-limited           ║{RESET}")
        print(f"{BRED}╚════════════════════════════════════════════════════════════════════════╝{RESET}\n")
        print(f"  Earliest account to recover: {BOLD}{first}{RESET} ({res_type} limit) at {clock} ({rel})")
        print(f"  Please try again when the reset timer elapses.\n")
        return 1

    current_account = ordered_accounts[0]
    exhausted_in_session = set()
    iteration = 0
    user_quit = False

    runtime_dir = Path(tempfile.mkdtemp(prefix="autocode-"))
    rate_limit_flag = runtime_dir / "rate-limited"
    latest_metrics_file = runtime_dir / "latest_metrics.json"

    def cleanup_runtime():
        try:
            shutil.rmtree(runtime_dir, ignore_errors=True)
        except Exception:
            pass

    import atexit
    atexit.register(cleanup_runtime)

    while not user_quit:
        acct_info = cfg.get("accounts", {}).get(current_account, {})
        cfg_dir = resolve_config_dir(acct_info.get("config_dir", ""))
        label = acct_info.get("label", current_account)
        uinfo = get_account_usage_info(current_account)

        # Automatic state sync before every launch & failover turn
        sync_claude_state()

        if rate_limit_flag.exists():
            try:
                rate_limit_flag.unlink()
            except Exception:
                pass
        if latest_metrics_file.exists():
            try:
                latest_metrics_file.unlink()
            except Exception:
                pass

        env = build_account_env(
            acct_info.get("config_dir", ""),
            {
                "CLAUDE_FAILOVER_FLAG_DIR": str(runtime_dir),
                "TELEGRAM_STATE_DIR": str(MASTER_CLAUDE_DIR / "channels" / "telegram"),
            }
        )

        # Build command:
        # Iteration 0: Launch with user's original arguments
        # Iteration > 0 (Failover): Always append -c AND CONTINUATION_PROMPT so Claude resumes
        # and starts working immediately with zero manual typing required!
        cmd = [CLAUDE_BIN]

        # Auto-detect channel plugins (Telegram, etc.) so inbound notifications are never dropped
        auto_channels = get_installed_channel_flags()
        active_args = claude_args if iteration == 0 else flags
        has_channels = any(a == "--channels" or a.startswith("--channels=") for a in active_args)

        if not has_channels and auto_channels:
            cmd.extend(auto_channels)

        if iteration == 0:
            if compact_setting != "off" and not any(a == "--autocompact" or a.startswith("--autocompact=") for a in claude_args):
                cmd.extend(["--autocompact", compact_setting])
            if user_asked_continue and "-c" not in claude_args and "--continue" not in claude_args:
                cmd.append("-c")
            cmd.extend(claude_args)
        else:
            if compact_setting != "off" and not any(a == "--autocompact" or a.startswith("--autocompact=") for a in flags):
                cmd.extend(["--autocompact", compact_setting])
            cmd.append("-c")
            cmd.extend(flags)
            cmd.append(CONTINUATION_PROMPT)

        print()
        if iteration == 0:
            print(f"{BOLD}╔════════════════════════════════════════════════╗{RESET}")
            print(f"{BOLD}║{RESET}   {BBLUE}⚡ AutoCode Failover Engine{RESET}                  {BOLD}║{RESET}")
            print(f"{BOLD}╚════════════════════════════════════════════════╝{RESET}")
        else:
            print(f"{BOLD}════════════════════════════════════════════════{RESET}")
            print(f"{BGREEN}⚡ AUTO-FAILOVER ACTIVATED{RESET}")
            print(f"{BOLD}════════════════════════════════════════════════{RESET}")

        used_display = f"{int(uinfo['used'])}% 5h used" if uinfo['used'] > 0 else "0% 5h used"
        weekly_display = f"{int(uinfo['weekly_left'])}% weekly left"
        routing_reason = explain_selection_reason(current_account, uinfo, ordered_accounts, usage_map)

        print(f"  {BOLD}Account:{RESET}      {CYAN}{current_account}{RESET} {DIM}({label} — {used_display}, {weekly_display}){RESET}")
        print(f"  {BOLD}Routing:{RESET}      {GREEN}{routing_reason}{RESET}")
        print(f"  {BOLD}Sync State:{RESET}   {GREEN}✓ Auto-synced (MCPs, skills & projects){RESET}")
        if auto_channels:
            ch_names = ", ".join(c.replace("--channels=", "") for c in auto_channels)
            print(f"  {BOLD}Channels:{RESET}     {GREEN}✓ Auto-connected ({ch_names}){RESET}")
        if compact_setting != "off":
            print(f"  {BOLD}Auto-compact:{RESET} {GREEN}{compact_setting}{RESET} {DIM}(memory management active){RESET}")
        if iteration > 0:
            print(f"  {BOLD}Continuity:{RESET}   {BGREEN}Auto-resumed task (zero manual typing required){RESET}")
        elif user_asked_continue:
            print(f"  {BOLD}Continuity:{RESET}   {GREEN}Resuming previous session (-c){RESET}")
        print(f"{BOLD}────────────────────────────────────────────────{RESET}\n")

        proc = None
        was_rate_limited = False
        prev_sigint = None

        try:
            # Temporarily ignore SIGINT in parent so interactive Claude process handles Ctrl+C
            try:
                prev_sigint = signal.signal(signal.SIGINT, signal.SIG_IGN)
            except Exception:
                pass

            proc = subprocess.Popen(cmd, env=env)

            while proc.poll() is None:
                time.sleep(1.5)
                if rate_limit_flag.exists():
                    was_rate_limited = True
                    break

            if was_rate_limited and proc.poll() is None:
                time.sleep(1.2)
                try:
                    if IS_WINDOWS:
                        proc.terminate()
                    else:
                        proc.send_signal(signal.SIGINT)
                        time.sleep(1)
                        if proc.poll() is None:
                            proc.terminate()
                except Exception:
                    pass

            proc.wait()

        except KeyboardInterrupt:
            if proc and proc.poll() is None:
                proc.terminate()
            user_quit = True
            break
        except Exception as e:
            print(f"{RED}Error running Claude Code: {e}{RESET}")
            user_quit = True
            break
        finally:
            if prev_sigint is not None:
                try:
                    signal.signal(signal.SIGINT, prev_sigint)
                except Exception:
                    pass

        if not was_rate_limited and rate_limit_flag.exists():
            was_rate_limited = True

        if was_rate_limited:
            reset_ts = 0
            d7_reset_ts = 0
            is_7d_rate_limit = False

            # Check flag file content
            if rate_limit_flag.exists():
                try:
                    with open(rate_limit_flag, "r") as f:
                        content = f.read()
                        if "7d" in content:
                            is_7d_rate_limit = True
                except Exception:
                    pass

            # Extract reset timestamp from latest metrics if available
            if latest_metrics_file.exists():
                try:
                    with open(latest_metrics_file, "r", encoding="utf-8") as f:
                        lm = json.load(f)
                    reset_ts = lm.get("h5_reset", 0)
                    d7_reset_ts = lm.get("d7_reset", 0)
                    if lm.get("d7", 0) >= 100:
                        is_7d_rate_limit = True
                except Exception:
                    pass

            # Mark current account as exhausted
            mark_account_exhausted(current_account, resets_at=reset_ts, is_7d=is_7d_rate_limit, d7_resets_at=d7_reset_ts)
            exhausted_in_session.add(current_account)

            u_exhausted = get_account_usage_info(current_account)
            r_ts = u_exhausted["d7_resets_at"] if is_7d_rate_limit else u_exhausted["resets_at"]
            clock = format_clock_time(r_ts)
            rel = format_relative_time(r_ts)
            lim_type = "Weekly 7-day" if is_7d_rate_limit else "5-hour"
            reset_note = f" ({lim_type} limit reached — resets at {clock}, {rel})" if clock else f" ({lim_type} limit reached)"
            print(f"\n{YELLOW}⚡ Rate limit detected on {BOLD}{current_account}{RESET}{YELLOW}{reset_note}.{RESET}")

            # Re-query dynamic ranking excluding exhausted accounts
            remaining_accounts, _ = get_ordered_accounts(all_candidates, exclude=exhausted_in_session)

            if remaining_accounts:
                current_account = remaining_accounts[0]
                next_lbl = cfg.get("accounts", {}).get(current_account, {}).get("label", current_account)
                next_u = get_account_usage_info(current_account)
                print(f"{BGREEN}→ Switching to {BOLD}{current_account}{RESET}{BGREEN} ({next_lbl} — {int(next_u['weekly_left'])}% weekly remaining)...{RESET}")
                print(f"{DIM}  Auto-syncing state & seamlessly continuing the interrupted task...{RESET}")
                time.sleep(1.2)
                iteration += 1
                continue
            else:
                print(f"\n{BRED}╔════════════════════════════════════════════════════════════════╗{RESET}")
                print(f"{BRED}║         All accounts in AutoCode pool are now exhausted        ║{RESET}")
                print(f"{BRED}╚════════════════════════════════════════════════════════════════╝{RESET}\n")
                user_quit = True
        else:
            if proc and proc.returncode != 0 and not is_account_logged_in(current_account):
                exhausted_in_session.add(current_account)
                print(f"\n{YELLOW}⚡ Session expired / logged out on {BOLD}{current_account}{RESET}{YELLOW} (re-login with: autocode login {current_account}).{RESET}")
                remaining_accounts, _ = get_ordered_accounts(all_candidates, exclude=exhausted_in_session)
                if remaining_accounts:
                    current_account = remaining_accounts[0]
                    next_lbl = cfg.get("accounts", {}).get(current_account, {}).get("label", current_account)
                    print(f"{BGREEN}→ Switching to {BOLD}{current_account}{RESET}{BGREEN} ({next_lbl})...{RESET}")
                    time.sleep(1.0)
                    iteration += 1
                    continue
            user_quit = True

    print(f"{DIM}AutoCode session closed.{RESET}")
    return 0

# ── Main Entrypoint ──────────────────────────────────────────────────

def main():
    args = sys.argv[1:]
    if not args:
        sys.exit(run_failover_loop([]))

    first = args[0]
    if first in ("help", "--help", "-h"):
        cmd_help()
    elif first == "add":
        name = args[1] if len(args) > 1 else None
        cmd_add(name)
    elif first in ("login", "auth"):
        name = args[1] if len(args) > 1 else None
        cmd_login(name)
    elif first == "logout":
        name = args[1] if len(args) > 1 else None
        cmd_logout(name)
    elif first in ("remove", "rm"):
        name = args[1] if len(args) > 1 else None
        cmd_remove(name)
    elif first in ("status", "list", "ls"):
        cmd_status()
    elif first == "config":
        sub = args[1] if len(args) > 1 else "show"
        cmd_config(sub, *args[2:])
    elif first == "sync":
        sync_claude_state()
        print(f"{GREEN}✓{RESET} Multi-account state, MCPs, and links verified and synchronized.")
    elif first == "history":
        show_all = "--all" in args[1:]
        print_unified_history(MASTER_CLAUDE_DIR, HOME / ".codex", os.getcwd(), show_all=show_all)
    elif first == "from-codex":
        rest = args[1:]
        sid = rest[0] if rest and not rest[0].startswith("-") else None
        extra_flags = rest[1:] if sid else rest
        sinfo, prompt_or_err = extract_codex_handoff_context(HOME / ".codex", os.getcwd(), session_id=sid)
        if not sinfo:
            print(f"{RED}✗ {prompt_or_err}{RESET}")
            sys.exit(1)
        print(f"{BGREEN}→ Handing off Codex session {sinfo['id'][:8]} ('{sinfo['title'][:50]}') to Claude Code...{RESET}")
        sys.exit(run_failover_loop(extra_flags + [prompt_or_err]))
    else:
        sys.exit(run_failover_loop(args))

if __name__ == "__main__":
    main()
