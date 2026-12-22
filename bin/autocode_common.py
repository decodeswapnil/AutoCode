#!/usr/bin/env python3
"""
Shared cross-platform utilities for AutoCode (Claude Code) and AutoCodex (Codex CLI).
"""

import os
import json
import re
import sqlite3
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


# ── Cross-Tool Chat History & Handoff (Claude Code <-> Codex CLI) ────

def _read_jsonl_lines(path: Path):
    """Read lines from .jsonl or .jsonl.zst safely without modifying files."""
    if not path.exists():
        return []
    if path.suffix == ".zst":
        try:
            from compression import zstd  # Python 3.14+
            raw = zstd.decompress(path.read_bytes()).decode("utf-8", errors="replace")
            return raw.splitlines()
        except Exception:
            pass
        try:
            res = subprocess.run(["zstd", "-dc", str(path)], capture_output=True, text=True, timeout=15)
            if res.returncode == 0:
                return res.stdout.splitlines()
        except Exception:
            return []
        return []
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return []


def _encode_claude_project_name(cwd_str: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", cwd_str)


def _find_claude_project_dirs(claude_dir: Path, cwd_str: str = None) -> list:
    projects_root = claude_dir / "projects"
    if not projects_root.exists():
        return []
    if not cwd_str:
        return [d for d in projects_root.iterdir() if d.is_dir()]

    candidates = []
    seen = set()
    for raw_c in (cwd_str, str(Path(cwd_str).resolve())):
        enc = _encode_claude_project_name(raw_c)
        d = projects_root / enc
        if d.exists() and d.is_dir() and str(d) not in seen:
            candidates.append(d)
            seen.add(str(d))
    return candidates


def _clean_claude_text(text: str) -> str:
    t = text.strip()
    if not t:
        return ""
    skip_markers = (
        "<command-name>",
        "<local-command-stdout>",
        "<local-command-caveat>",
        "<task-notification>",
        "Login reached its time limit",
        "Not logged in · Please run /login",
    )
    if any(m in t for m in skip_markers):
        return ""
    return t


def _extract_claude_turns(path: Path) -> tuple:
    """Return (cwd, [(role, text), ...]) from a Claude Code session .jsonl file."""
    turns = []
    detected_cwd = ""
    for line in _read_jsonl_lines(path):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if not detected_cwd and isinstance(obj.get("cwd"), str):
            detected_cwd = obj["cwd"]
        rtype = obj.get("type")
        if rtype not in ("user", "assistant"):
            continue
        msg = obj.get("message") or {}
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        text = ""
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            parts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
            text = "\n".join(p for p in parts if p)
        cleaned = _clean_claude_text(text)
        if cleaned:
            turns.append((rtype, cleaned))
    return detected_cwd, turns


def _clean_codex_text(text: str) -> str:
    t = text.strip()
    if not t:
        return ""
    skip_prefixes = (
        "<environment_context>",
        "<user_instructions>",
        "<permissions instructions>",
        "# AGENTS.md instructions",
        "<TURN_ABORTED>",
    )
    if any(t.startswith(p) for p in skip_prefixes):
        return ""
    return t


def _extract_codex_turns(path: Path) -> list:
    """Return [(role, text), ...] from a Codex rollout .jsonl or .jsonl.zst file."""
    turns = []
    for line in _read_jsonl_lines(path):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        otype = obj.get("type")
        if otype == "response_item":
            pl = obj.get("payload") or {}
            if pl.get("type") == "message" and pl.get("role") in ("user", "assistant"):
                parts = []
                for c in (pl.get("content") or []):
                    if isinstance(c, dict) and c.get("type") in ("input_text", "output_text", "text"):
                        parts.append(c.get("text", ""))
                cleaned = _clean_codex_text("\n".join(p for p in parts if p))
                if cleaned:
                    turns.append((pl["role"], cleaned))
        elif otype == "event_msg":
            pl = obj.get("payload") or {}
            et = pl.get("type")
            if et in ("user_message", "agent_message"):
                role = "user" if et == "user_message" else "assistant"
                cleaned = _clean_codex_text(str(pl.get("message") or ""))
                if cleaned and (not turns or turns[-1] != (role, cleaned)):
                    turns.append((role, cleaned))
    return turns


def list_claude_sessions(claude_dir: Path, cwd_filter: str = None, limit: int = 15) -> list:
    """List recent Claude Code sessions, optionally scoped to cwd_filter."""
    dirs = _find_claude_project_dirs(claude_dir, cwd_filter)
    files = []
    for d in dirs:
        try:
            for f in d.iterdir():
                if f.is_file() and f.suffix == ".jsonl" and not f.name.startswith("agent-"):
                    files.append(f)
        except Exception:
            pass
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)

    sessions = []
    for f in files[: max(limit * 2, 20)]:
        cwd_val, turns = _extract_claude_turns(f)
        if not turns:
            continue
        title = next((txt for role, txt in turns if role == "user"), turns[0][1])
        title = re.sub(r"\s+", " ", title)[:80]
        sessions.append({
            "tool": "claude",
            "id": f.stem,
            "cwd": cwd_val or str(cwd_filter or ""),
            "title": title,
            "mtime": f.stat().st_mtime,
            "path": f,
            "turns": len(turns),
        })
        if len(sessions) >= limit:
            break
    return sessions


def list_codex_sessions(codex_dir: Path, cwd_filter: str = None, limit: int = 15) -> list:
    """List recent Codex CLI sessions from state_5.sqlite (non-destructive read-only)."""
    db_path = codex_dir / "state_5.sqlite"
    if not db_path.exists():
        return []
    cwds = []
    if cwd_filter:
        cwds.append(cwd_filter)
        try:
            res = str(Path(cwd_filter).resolve())
            if res not in cwds:
                cwds.append(res)
        except Exception:
            pass

    sessions = []
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
        cur = conn.cursor()
        if cwds:
            placeholders = ",".join("?" for _ in cwds)
            cur.execute(
                f"SELECT id, rollout_path, cwd, title, updated_at FROM threads "
                f"WHERE archived = 0 AND cwd IN ({placeholders}) "
                f"ORDER BY updated_at_ms DESC, updated_at DESC LIMIT ?",
                (*cwds, limit),
            )
        else:
            cur.execute(
                "SELECT id, rollout_path, cwd, title, updated_at FROM threads "
                "WHERE archived = 0 ORDER BY updated_at_ms DESC, updated_at DESC LIMIT ?",
                (limit,),
            )
        for tid, rpath, r_cwd, title, updated_at in cur.fetchall():
            clean_title = re.sub(r"\s+", " ", str(title or tid))[:80]
            sessions.append({
                "tool": "codex",
                "id": str(tid),
                "cwd": str(r_cwd or ""),
                "title": clean_title,
                "mtime": float(updated_at or 0),
                "path": Path(rpath) if rpath else Path(),
            })
        conn.close()
    except Exception:
        pass
    return sessions


def _format_handoff_prompt(source_tool: str, target_tool: str, session_info: dict, turns: list, max_turns: int = 12, max_chars: int = 7000) -> str:
    recent = turns[-max_turns:] if len(turns) > max_turns else turns
    lines = [
        f"You are continuing work from a recent {source_tool} session in this workspace.",
        f"Workspace: {session_info.get('cwd') or os.getcwd()}",
        f"Source Session ID: {session_info.get('id')}",
        f"Transcript Path (read-only if you need full details): {session_info.get('path')}",
        "",
        f"Recent {source_tool} conversation turns:",
    ]
    budget = max_chars
    body_blocks = []
    for role, text in reversed(recent):
        speaker = "USER" if role == "user" else source_tool.upper()
        snippet = text if len(text) <= 1200 else (text[:1197] + "...")
        block = f"[{speaker}]: {snippet}"
        if len(block) > budget and body_blocks:
            break
        body_blocks.append(block)
        budget -= len(block) + 2

    lines.extend(reversed(body_blocks))
    lines.extend([
        "",
        f"Please acknowledge the context briefly and ask what I'd like to do next (or continue the pending task if clear).",
    ])
    return "\n".join(lines)


def extract_claude_handoff_context(claude_dir: Path, cwd_str: str, session_id: str = None) -> tuple:
    """Return (session_info, prompt_text) from Claude Code for Codex handoff, or (None, error_msg)."""
    sessions = list_claude_sessions(claude_dir, cwd_filter=cwd_str, limit=20)
    if not sessions:
        sessions = list_claude_sessions(claude_dir, cwd_filter=None, limit=20)
    if not sessions:
        return None, "No Claude Code sessions found."

    chosen = sessions[0]
    if session_id:
        matches = [s for s in sessions if s["id"].startswith(session_id)]
        if not matches:
            all_s = list_claude_sessions(claude_dir, cwd_filter=None, limit=50)
            matches = [s for s in all_s if s["id"].startswith(session_id)]
        if not matches:
            return None, f"Claude session '{session_id}' not found."
        chosen = matches[0]

    _, turns = _extract_claude_turns(chosen["path"])
    if not turns:
        return None, f"Claude session {chosen['id']} has no readable dialogue turns."
    return chosen, _format_handoff_prompt("Claude Code", "Codex CLI", chosen, turns)


def extract_codex_handoff_context(codex_dir: Path, cwd_str: str, session_id: str = None) -> tuple:
    """Return (session_info, prompt_text) from Codex CLI for Claude handoff, or (None, error_msg)."""
    sessions = list_codex_sessions(codex_dir, cwd_filter=cwd_str, limit=20)
    if not sessions:
        sessions = list_codex_sessions(codex_dir, cwd_filter=None, limit=20)
    if not sessions:
        return None, "No Codex CLI sessions found."

    chosen = sessions[0]
    if session_id:
        matches = [s for s in sessions if s["id"].startswith(session_id)]
        if not matches:
            all_s = list_codex_sessions(codex_dir, cwd_filter=None, limit=50)
            matches = [s for s in all_s if s["id"].startswith(session_id)]
        if not matches:
            return None, f"Codex session '{session_id}' not found."
        chosen = matches[0]

    turns = _extract_codex_turns(chosen["path"])
    if not turns:
        return None, f"Codex session {chosen['id']} has no readable dialogue turns."
    return chosen, _format_handoff_prompt("Codex CLI", "Claude Code", chosen, turns)


def print_unified_history(claude_dir: Path, codex_dir: Path, cwd_str: str, show_all: bool = False, limit: int = 15):
    """Display combined recent chats from both Claude Code and Codex CLI."""
    cwd_arg = None if show_all else cwd_str
    c_sessions = list_claude_sessions(claude_dir, cwd_filter=cwd_arg, limit=limit)
    x_sessions = list_codex_sessions(codex_dir, cwd_filter=cwd_arg, limit=limit)
    combined = sorted(c_sessions + x_sessions, key=lambda s: s.get("mtime", 0), reverse=True)[:limit]

    scope = "All Workspaces" if show_all else Path(cwd_str).name or cwd_str
    print(f"\n{BOLD}╔═════════════════════════════════════════════════════════════════════════════════════════════════╗{RESET}")
    print(f"{BOLD}║                   Unified Chat History (Claude Code + Codex CLI) — {scope:<28} ║{RESET}")
    print(f"{BOLD}╚═════════════════════════════════════════════════════════════════════════════════════════════════╝{RESET}\n")

    if not combined:
        print(f"  {DIM}No sessions found for {cwd_str}. Try `history --all` to see all folders.{RESET}\n")
        return

    for s in combined:
        badge = f"{CYAN}[Claude]{RESET}" if s["tool"] == "claude" else f"{BGREEN}[Codex] {RESET}"
        ts_dt = datetime.fromtimestamp(s["mtime"])
        ts_str = ts_dt.strftime("%b %d %H:%M")
        sid_short = s["id"][:8]
        loc = f" {DIM}({Path(s['cwd']).name}){RESET}" if show_all and s.get("cwd") else ""
        print(f"  {badge} {DIM}{ts_str}{RESET}  {BOLD}{sid_short}{RESET}  {s['title']}{loc}")

    print(f"\n{BOLD}Cross-Tool Handoff Commands:{RESET}")
    print(f"  {CYAN}autocodex from-claude [id]{RESET}   Continue latest Claude chat inside Codex CLI")
    print(f"  {CYAN}autocode from-codex [id]{RESET}     Continue latest Codex chat inside Claude Code")
    print()
