#!/usr/bin/env python3
"""
Shared cross-platform utilities for AutoCode (Claude Code) and AutoCodex (Codex CLI).
"""

import os
import json
import subprocess
import time
from pathlib import Path
from datetime import datetime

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


def cross_platform_link(source_path: Path, target_path: Path) -> bool:
    """
    Create a symlink (macOS/Linux) or NTFS directory junction/symlink (Windows).
    Never links a path to itself.
    """
    if not source_path.exists():
        return False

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
            # Non-empty local directory already exists at target; leave intact
            return False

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


def resolve_user_dir(dir_str: str, default_dir: Path) -> str:
    """Expand $HOME / %USERPROFILE% placeholders, falling back to default_dir."""
    if not dir_str:
        return str(default_dir)
    home_str = str(Path.home())
    expanded = dir_str.replace("$HOME", home_str).replace("%USERPROFILE%", home_str)
    return str(Path(expanded).resolve())


def load_json_safe(path: Path, default=None):
    """Load JSON from path safely, returning default on missing or malformed files."""
    if default is None:
        default = {}
    if path.exists():
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return default


def save_json_atomic(path: Path, data) -> bool:
    """Write JSON atomically via a temporary sibling file."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_file = path.with_suffix(path.suffix + ".tmp")
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        tmp_file.replace(path)
        return True
    except Exception:
        return False


def compute_usage_info(acct_name: str, metrics: dict) -> dict:
    """Evaluate 5-hour and 7-day usage metrics, auto-clearing expired windows."""
    info = metrics.get(acct_name, {})
    used = float(info.get("five_hour_used", 0.0))
    resets_at = int(info.get("five_hour_resets_at", 0))
    d7_used = float(info.get("seven_day_used", 0.0))
    d7_resets_at = int(info.get("seven_day_resets_at", 0))

    now = time.time()
    if resets_at > 0 and now >= resets_at:
        effective_used = 0.0
        is_5h_exhausted = False
    else:
        effective_used = used
        is_5h_exhausted = (used >= 100.0)

    if d7_resets_at > 0 and now >= d7_resets_at:
        effective_d7 = 0.0
        is_7d_exhausted = False
    else:
        effective_d7 = d7_used
        is_7d_exhausted = (d7_used >= 100.0)

    is_exhausted = is_5h_exhausted or is_7d_exhausted
    weekly_left = max(0.0, 100.0 - effective_d7)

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
        "updated_at": info.get("updated_at", 0),
    }


def format_relative_time(ts) -> str:
    """Format a future Unix timestamp as a relative duration like 'in 2h 15m'."""
    if not ts or ts <= 0:
        return ""
    diff = int(ts - time.time())
    if diff <= 0:
        return "now"
    hrs = diff // 3600
    mins = (diff % 3600) // 60
    days = hrs // 24
    if days > 0:
        return f"in {days}d {hrs % 24}h"
    if hrs > 0:
        return f"in {hrs}h {mins}m"
    return f"in {mins}m"


def format_clock_time(ts) -> str:
    """Format a Unix timestamp as local clock time (e.g. '15:20' or 'Wed 04:30')."""
    if not ts or ts <= 0:
        return ""
    try:
        dt = datetime.fromtimestamp(ts)
        if dt.date() == datetime.now().date():
            return dt.strftime("%H:%M")
        return dt.strftime("%a %H:%M")
    except Exception:
        return ""


def format_login_expiry(iso_str) -> tuple:
    """Format ISO-8601 expiry timestamp into (label, expires_within_24h)."""
    if not iso_str:
        return "", False
    try:
        dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00")).astimezone()
        remaining = dt.timestamp() - time.time()
        if remaining <= 0:
            return "expired", True
        return dt.strftime("%b %d %H:%M"), remaining < 86400
    except Exception:
        return "", False


def compare_accounts_for_ranking(a_item, b_item, base_order: dict) -> int:
    """
    Rank two accounts dynamically considering 5h & 7d quotas and explicit preference:
    1. Non-exhausted accounts always beat exhausted ones (earliest reset wins if both exhausted).
    2. Weekly danger zone (<=25% weekly remaining) is protected behind healthier accounts.
    3. User's explicit priority order.
    4. Active 5h session burn tie-breaker.
    """
    a_name, a_info = a_item
    b_name, b_info = b_item

    if a_info["is_exhausted"] != b_info["is_exhausted"]:
        return -1 if not a_info["is_exhausted"] else 1
    if a_info["is_exhausted"] and b_info["is_exhausted"]:
        a_r = a_info["exhaust_reset"] if a_info["exhaust_reset"] > 0 else (time.time() + 18000)
        b_r = b_info["exhaust_reset"] if b_info["exhaust_reset"] > 0 else (time.time() + 18000)
        if a_r != b_r:
            return -1 if a_r < b_r else 1
        return -1 if base_order.get(a_name, 999) < base_order.get(b_name, 999) else 1

    a_in_danger = a_info["weekly_left"] <= 25.0
    b_in_danger = b_info["weekly_left"] <= 25.0
    if a_in_danger != b_in_danger:
        return -1 if not a_in_danger else 1

    order_a = base_order.get(a_name, 999)
    order_b = base_order.get(b_name, 999)
    if order_a != order_b:
        return -1 if order_a < order_b else 1

    h5_a = a_info["used"]
    h5_b = b_info["used"]
    if abs(h5_a - h5_b) >= 5.0:
        return -1 if h5_a > h5_b else 1

    return 0


def explain_selection_reason(acct: str, uinfo: dict, other_accounts: list, usage_map: dict) -> str:
    """Return a concise explanation for an account's rank in the execution queue."""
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
    if h5 > 0:
        return f"preference #{rank} — {h5}% 5h active, {w_left}% weekly left"
    return f"preference #{rank} — {w_left}% weekly left (reserve)"


def sync_shared_skills(claude_dir: Path, codex_dir: Path, agents_dir: Path):
    """
    Bidirectionally link custom skills across Claude Code (~/.claude/skills),
    Codex CLI (~/.codex/skills), and universal ~/.agents/skills.
    Skips internal directories (.trash, synced, .system, hidden dirs).
    """
    claude_skills = claude_dir / "skills"
    codex_skills = codex_dir / "skills"
    agents_skills = agents_dir / "skills"

    ignored = {".trash", "synced", ".system", "__pycache__"}
    roots = [d for d in (claude_skills, codex_skills, agents_skills) if d.exists()]
    if not roots:
        return

    for d in (claude_skills, codex_skills, agents_skills):
        if d.parent.exists():
            d.mkdir(parents=True, exist_ok=True)

    discovered = {}
    for root in (claude_skills, codex_skills, agents_skills):
        if not root.exists():
            continue
        try:
            for entry in root.iterdir():
                if entry.name.startswith(".") or entry.name in ignored:
                    continue
                if entry.is_dir() and not entry.is_symlink():
                    discovered.setdefault(entry.name, entry)
        except Exception:
            pass

    for skill_name, src_path in discovered.items():
        for target_root in (claude_skills, codex_skills, agents_skills):
            if not target_root.exists():
                continue
            dst = target_root / skill_name
            if dst == src_path:
                continue
            if not dst.exists() and not dst.is_symlink():
                cross_platform_link(src_path, dst)
