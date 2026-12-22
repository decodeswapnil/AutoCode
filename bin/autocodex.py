#!/usr/bin/env python3
"""
AutoCodex — Universal Multi-Account Continuity & Auto-Failover Engine for OpenAI Codex CLI.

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
import select
import sqlite3
import threading
import base64
from pathlib import Path
from functools import cmp_to_key
from concurrent.futures import ThreadPoolExecutor

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from autocode_common import (  # noqa: E402
    IS_WINDOWS,
    RESET, BOLD, DIM, RED, BRED, GREEN, BGREEN, YELLOW, BLUE, BBLUE, CYAN, GRAY,
    cross_platform_link,
    resolve_user_dir,
    load_json_safe,
    save_json_atomic,
    compute_usage_info,
    format_relative_time,
    format_clock_time,
    compare_accounts_for_ranking,
    explain_selection_reason,
    sync_shared_skills,
    extract_claude_handoff_context,
    print_unified_history,
)

try:
    import tomllib
except ImportError:  # Python < 3.11 fallback
    tomllib = None

# ── Constants & Path Resolution ──────────────────────────────────────
HOME = Path.home()
CONFIG_PATH = HOME / ".autocodex.json"
METRICS_PATH = HOME / ".codex-account-metrics.json"
MASTER_CODEX_DIR = HOME / ".codex"
MASTER_CLAUDE_DIR = HOME / ".claude"
MASTER_AGENTS_DIR = HOME / ".agents"
CLAUDE_JSON_PATH = HOME / ".claude.json"
LOCAL_BIN_DIR = HOME / ".local" / "bin"

CONTINUATION_PROMPT = (
    "Continue from where you were interrupted by the rate limit. Resume and finish the current task."
)

SHARED_ITEMS = [
    "config.toml",
    "sessions",
    "archived_sessions",
    "session_index.jsonl",
    "history.jsonl",
    "skills",
    "rules",
    "plugins",
    "memories",
    "hooks.json",
    "AGENTS.md",
    "RTK.md",
    "automations",
    "prompts",
]


def find_codex_bin():
    """Find the codex executable across operating systems."""
    codex = shutil.which("codex")
    if codex:
        return codex
    if IS_WINDOWS:
        npm_path = Path(os.environ.get("APPDATA", "")) / "npm" / "codex.cmd"
        if npm_path.exists():
            return str(npm_path)
    local_codex = LOCAL_BIN_DIR / ("codex.exe" if IS_WINDOWS else "codex")
    if local_codex.exists():
        return str(local_codex)
    desktop_cli = Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex")
    if desktop_cli.exists():
        return str(desktop_cli)
    return "codex"


CODEX_BIN = find_codex_bin()


# ── Config Management ────────────────────────────────────────────────

def load_config():
    if CONFIG_PATH.exists():
        data = load_json_safe(CONFIG_PATH, None)
        if isinstance(data, dict) and data.get("accounts"):
            return data
    default_config = {
        "priority": ["personal"],
        "accounts": {
            "personal": {
                "config_dir": "",
                "label": "Personal (Default ~/.codex)"
            }
        }
    }
    save_json_atomic(CONFIG_PATH, default_config)
    return default_config


def save_config(cfg):
    if not save_json_atomic(CONFIG_PATH, cfg):
        print(f"{RED}Error saving {CONFIG_PATH}{RESET}")


def resolve_config_dir(cfg_dir_str):
    return resolve_user_dir(cfg_dir_str, MASTER_CODEX_DIR)


def build_account_env(cfg_dir_str, extra_env=None):
    """Build subprocess environment, unsetting CODEX_HOME for the default ~/.codex profile."""
    env = os.environ.copy()
    cfg_dir = resolve_config_dir(cfg_dir_str)
    try:
        is_master = Path(cfg_dir).resolve() == MASTER_CODEX_DIR.resolve()
    except Exception:
        is_master = not cfg_dir_str
    if cfg_dir and not is_master:
        env["CODEX_HOME"] = cfg_dir
    else:
        env.pop("CODEX_HOME", None)
    if extra_env:
        env.update(extra_env)
    return env


# ── Metrics Persistence ──────────────────────────────────────────────

def load_account_metrics():
    return load_json_safe(METRICS_PATH, {})


def save_account_metrics(metrics):
    save_json_atomic(METRICS_PATH, metrics)


def update_metrics_entry(acct_name, h5_used=None, h5_resets_at=0, d7_used=None, d7_resets_at=0):
    metrics = load_account_metrics()
    info = metrics.get(acct_name, {})
    now = int(time.time())
    if h5_used is not None:
        info["five_hour_used"] = float(h5_used)
    if h5_resets_at:
        info["five_hour_resets_at"] = int(h5_resets_at)
    if d7_used is not None:
        info["seven_day_used"] = float(d7_used)
    if d7_resets_at:
        info["seven_day_resets_at"] = int(d7_resets_at)
    info["updated_at"] = now
    metrics[acct_name] = info
    save_account_metrics(metrics)


def mark_account_exhausted(acct_name, resets_at=0, is_7d=False, d7_resets_at=0):
    now = int(time.time())
    if is_7d:
        update_metrics_entry(
            acct_name,
            d7_used=100.0,
            d7_resets_at=int(d7_resets_at) if d7_resets_at > 0 else (now + 7 * 86400),
        )
    else:
        update_metrics_entry(
            acct_name,
            h5_used=100.0,
            h5_resets_at=int(resets_at) if resets_at > 0 else (now + 18000),
        )


def get_account_usage_info(acct_name, metrics=None):
    if metrics is None:
        metrics = load_account_metrics()
    return compute_usage_info(acct_name, metrics)


# ── Live Codex Auth & Quota Querying (via app-server RPC) ────────────

def _read_auth_json_fallback(cfg_dir: str) -> dict:
    """Inspect auth.json JWT claims locally if app-server is unavailable."""
    auth_file = Path(cfg_dir) / "auth.json"
    if not auth_file.exists():
        return {"loggedIn": False}
    data = load_json_safe(auth_file, {})
    toks = data.get("tokens") or {}
    if not toks.get("access_token") and not data.get("OPENAI_API_KEY"):
        return {"loggedIn": False}

    email = ""
    plan = ""
    id_tok = toks.get("id_token", "")
    if id_tok and "." in id_tok:
        try:
            payload = id_tok.split(".")[1]
            payload += "=" * (-len(payload) % 4)
            claims = json.loads(base64.urlsafe_b64decode(payload))
            email = claims.get("email", "")
            auth_meta = claims.get("https://api.openai.com/auth", {})
            plan = auth_meta.get("chatgpt_plan_type", "")
        except Exception:
            pass
    return {
        "loggedIn": True,
        "email": email,
        "planType": plan or ("api_key" if data.get("OPENAI_API_KEY") else "chatgpt"),
        "authMode": data.get("auth_mode", "chatgpt"),
    }


def query_codex_app_server(env: dict, timeout: float = 6.0) -> dict:
    """
    Query `codex app-server --stdio` for live account identity and 5h/7d rate limits.
    Returns dict with keys: reachable, loggedIn, email, planType, workspaceName,
    h5_used, h5_resets_at, d7_used, d7_resets_at, ordinaryUsageAllowed, rateLimitReachedType.
    """
    result = {"reachable": False, "loggedIn": False}
    proc = None
    try:
        proc = subprocess.Popen(
            [CODEX_BIN, "app-server", "--stdio"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            text=True,
        )
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"clientInfo": {"name": "autocodex", "version": "1.0"}}},
            {"jsonrpc": "2.0", "method": "initialized", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "account/read", "params": {"refreshToken": False}},
            {"jsonrpc": "2.0", "id": 3, "method": "account/rateLimits/read", "params": {}},
        ]
        for msg in requests:
            proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()

        deadline = time.time() + timeout
        responses = {}
        while time.time() < deadline and len(responses) < 2:
            if IS_WINDOWS:
                line = proc.stdout.readline()
                if not line:
                    break
            else:
                ready, _, _ = select.select([proc.stdout], [], [], 0.2)
                if not ready:
                    if proc.poll() is not None:
                        break
                    continue
                line = proc.stdout.readline()
                if not line:
                    break
            try:
                obj = json.loads(line)
            except Exception:
                continue
            rid = obj.get("id")
            if rid in (2, 3):
                responses[rid] = obj

        if 2 in responses:
            result["reachable"] = True
            r2 = responses[2].get("result") or {}
            acct = r2.get("account")
            if isinstance(acct, dict):
                result["loggedIn"] = True
                result["email"] = acct.get("email") or ""
                result["planType"] = acct.get("planType") or acct.get("type") or "chatgpt"
                result["workspaceName"] = acct.get("workspaceName")

        if 3 in responses:
            result["reachable"] = True
            r3 = responses[3].get("result") or {}
            result["ordinaryUsageAllowed"] = r3.get("ordinaryUsageAllowed", True)
            rl = r3.get("rateLimits") or {}
            result["rateLimitReachedType"] = rl.get("rateLimitReachedType")
            primary = rl.get("primary") or {}
            secondary = rl.get("secondary") or {}
            if primary:
                result["h5_used"] = float(primary.get("usedPercent", 0.0))
                result["h5_resets_at"] = int(primary.get("resetsAt", 0) or 0)
            if secondary:
                result["d7_used"] = float(secondary.get("usedPercent", 0.0))
                result["d7_resets_at"] = int(secondary.get("resetsAt", 0) or 0)
            if rl.get("planType") and not result.get("planType"):
                result["planType"] = rl["planType"]
    except Exception:
        pass
    finally:
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
    return result


def get_account_status(name: str, refresh_metrics: bool = True) -> dict:
    """Retrieve live Codex auth and quota status for an account, with local fallback."""
    cfg = load_config()
    acct_info = cfg.get("accounts", {}).get(name, {})
    cfg_dir_str = acct_info.get("config_dir", "")
    cfg_dir = resolve_config_dir(cfg_dir_str)
    env = build_account_env(cfg_dir_str)

    info = query_codex_app_server(env, timeout=5.0)
    if not info.get("reachable"):
        # Fallback to `codex login status` + local auth.json
        fb = _read_auth_json_fallback(cfg_dir)
        try:
            res = subprocess.run([CODEX_BIN, "login", "status"], env=env, capture_output=True, text=True, timeout=5)
            if res.returncode == 0:
                fb["loggedIn"] = True
                fb["reachable"] = True
        except Exception:
            pass
        info = fb

    if refresh_metrics and info.get("loggedIn") and ("h5_used" in info or "d7_used" in info):
        update_metrics_entry(
            name,
            h5_used=info.get("h5_used"),
            h5_resets_at=info.get("h5_resets_at", 0),
            d7_used=info.get("d7_used"),
            d7_resets_at=info.get("d7_resets_at", 0),
        )
        if info.get("ordinaryUsageAllowed") is False:
            rt = info.get("rateLimitReachedType") or ""
            is_7d = ("week" in str(rt).lower()) or (info.get("d7_used", 0) >= 100)
            mark_account_exhausted(
                name,
                resets_at=info.get("h5_resets_at", 0),
                is_7d=is_7d,
                d7_resets_at=info.get("d7_resets_at", 0),
            )
    return info


def is_account_logged_in(name: str) -> bool:
    cfg = load_config()
    acct_info = cfg.get("accounts", {}).get(name, {})
    cfg_dir_str = acct_info.get("config_dir", "")
    env = build_account_env(cfg_dir_str)
    try:
        res = subprocess.run([CODEX_BIN, "login", "status"], env=env, capture_output=True, text=True, timeout=5)
        if res.returncode == 0:
            return True
    except Exception:
        pass
    cfg_dir = resolve_config_dir(cfg_dir_str)
    return bool(_read_auth_json_fallback(cfg_dir).get("loggedIn"))


# ── Unified Config, MCP, & Cross-Tool Sync ───────────────────────────

def _toml_quote(s: str) -> str:
    escaped = s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")
    return f'"{escaped}"'


def _expand_claude_env_value(val: str) -> str:
    """Resolve ${VAR:-default} shell placeholders used in ~/.claude.json MCP configs."""
    if not isinstance(val, str):
        return str(val)

    def repl(match):
        var_name = match.group(1)
        default_val = match.group(2) if match.group(2) is not None else ""
        return os.environ.get(var_name) or default_val

    return re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}", repl, val)


def ensure_codex_config_toml(sync_mcp: bool = True):
    """
    Ensure ~/.codex/config.toml has:
      1. `sqlite_home` pointing to MASTER_CODEX_DIR (so all accounts share SQLite DBs cleanly).
      2. `project_doc_fallback_filenames = ["CLAUDE.md", "CLAUDE.local.md"]` so project
         instructions are automatically shared between Claude Code and Codex CLI.
      3. Any MCP servers configured in ~/.claude.json (`mcpServers`) mirrored into [mcp_servers.*].
    """
    MASTER_CODEX_DIR.mkdir(parents=True, exist_ok=True)
    cfg_toml = MASTER_CODEX_DIR / "config.toml"
    content = cfg_toml.read_text(encoding="utf-8") if cfg_toml.exists() else ""

    sqlite_home_val = _toml_quote(str(MASTER_CODEX_DIR))
    fallback_val = '["CLAUDE.md", "CLAUDE.local.md"]'

    # Split preamble (before first [table]) vs body
    lines = content.splitlines(keepends=True)
    first_section_idx = len(lines)
    for idx, line in enumerate(lines):
        stripped = line.lstrip()
        if stripped.startswith("[") and not stripped.startswith("[["):
            first_section_idx = idx
            break

    preamble = "".join(lines[:first_section_idx])
    body = "".join(lines[first_section_idx:])

    changed = False
    if not re.search(r"(?m)^\s*sqlite_home\s*=", preamble):
        preamble = f"sqlite_home = {sqlite_home_val}\n" + preamble
        changed = True
    if not re.search(r"(?m)^\s*project_doc_fallback_filenames\s*=", preamble):
        preamble = preamble.rstrip("\n") + ("\n" if preamble.strip() else "") + f"project_doc_fallback_filenames = {fallback_val}\n\n"
        changed = True

    new_content = preamble + body

    # Sync MCP servers from ~/.claude.json without overwriting Codex's own servers
    if sync_mcp and CLAUDE_JSON_PATH.exists():
        claude_data = load_json_safe(CLAUDE_JSON_PATH, {})
        claude_mcps = claude_data.get("mcpServers") or {}
        existing_mcps = set()
        if tomllib is not None:
            try:
                parsed = tomllib.loads(new_content) if new_content.strip() else {}
                existing_mcps = set((parsed.get("mcp_servers") or {}).keys())
            except Exception:
                existing_mcps = set(re.findall(r"(?m)^\[mcp_servers\.([A-Za-z0-9_-]+)\]", new_content))
        else:
            existing_mcps = set(re.findall(r"(?m)^\[mcp_servers\.([A-Za-z0-9_-]+)\]", new_content))

        additions = []
        for srv_name, srv_cfg in claude_mcps.items():
            if not isinstance(srv_cfg, dict) or srv_name in existing_mcps:
                continue
            if not re.match(r"^[A-Za-z0-9_-]+$", srv_name):
                continue

            block = [f"\n[mcp_servers.{srv_name}]"]
            if srv_cfg.get("url"):
                block.append(f"url = {_toml_quote(str(srv_cfg['url']))}")
            elif srv_cfg.get("command"):
                block.append(f"command = {_toml_quote(str(srv_cfg['command']))}")
                args_list = [_toml_quote(str(a)) for a in (srv_cfg.get("args") or [])]
                block.append(f"args = [{', '.join(args_list)}]")
            else:
                continue

            env_map = srv_cfg.get("env") or {}
            if isinstance(env_map, dict) and env_map:
                block.append(f"\n[mcp_servers.{srv_name}.env]")
                for ek, ev in env_map.items():
                    if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", str(ek)):
                        resolved_ev = _expand_claude_env_value(str(ev))
                        block.append(f"{ek} = {_toml_quote(resolved_ev)}")

            additions.append("\n".join(block) + "\n")

        if additions:
            if new_content and not new_content.endswith("\n"):
                new_content += "\n"
            new_content += "".join(additions)
            changed = True

    if changed or not cfg_toml.exists():
        try:
            tmp = cfg_toml.with_suffix(".toml.tmp")
            tmp.write_text(new_content, encoding="utf-8")
            tmp.replace(cfg_toml)
        except Exception:
            pass


def verify_and_heal_links(acct_name: str, cdir_str: str):
    """Ensure all shared Codex directories and config files are linked back to ~/.codex."""
    cdir = resolve_config_dir(cdir_str)
    if not cdir or not Path(cdir).exists():
        return
    target_dir = Path(cdir)
    if target_dir.resolve() == MASTER_CODEX_DIR.resolve():
        return
    for item in SHARED_ITEMS:
        src = MASTER_CODEX_DIR / item
        dst = target_dir / item
        if src.exists():
            if not dst.exists() or not (dst.is_symlink() or (IS_WINDOWS and dst.is_dir())):
                cross_platform_link(src, dst)


def sync_codex_state(refresh_identities: bool = False):
    """
    Pre-flight unified sync:
    1. Ensures ~/.codex/config.toml has shared sqlite_home, CLAUDE.md fallback, and MCP servers.
    2. Bidirectionally shares custom skills between Claude Code, Codex CLI, and ~/.agents/skills.
    3. Heals links for every registered ~/.codex-* account and discovers new profiles.
    """
    ensure_codex_config_toml(sync_mcp=True)
    sync_shared_skills(MASTER_CLAUDE_DIR, MASTER_CODEX_DIR, MASTER_AGENTS_DIR)

    # Share RTK.md if present in Claude dir and missing in Codex dir (or vice versa)
    claude_rtk = MASTER_CLAUDE_DIR / "RTK.md"
    codex_rtk = MASTER_CODEX_DIR / "RTK.md"
    if claude_rtk.exists() and not codex_rtk.exists():
        cross_platform_link(claude_rtk, codex_rtk)
    elif codex_rtk.exists() and not claude_rtk.exists():
        cross_platform_link(codex_rtk, claude_rtk)

    cfg = load_config()
    for acct, info in cfg.get("accounts", {}).items():
        cdir_str = info.get("config_dir", "")
        if cdir_str:
            verify_and_heal_links(acct, cdir_str)
        if not (LOCAL_BIN_DIR / f"codex-{acct}").exists():
            is_master = (not cdir_str) or (Path(resolve_config_dir(cdir_str)).resolve() == MASTER_CODEX_DIR.resolve())
            _create_account_wrappers(acct, info.get("label", acct), is_master=is_master)

    # Discover any ~/.codex-* account directories on disk
    cfg_modified = False
    try:
        for entry in HOME.iterdir():
            if entry.is_dir() and entry.name.startswith(".codex-") and not entry.name.endswith((".json", ".bak", ".tmp")):
                if any(x in entry.name.lower() for x in ["backup", "history", "old", "archive", "temp", "tmp"]):
                    continue
                name = entry.name[len(".codex-"):]
                verify_and_heal_links(name, str(entry))
                if name not in cfg.get("accounts", {}):
                    cfg.setdefault("accounts", {})[name] = {
                        "config_dir": f"$HOME/{entry.name}",
                        "label": name.capitalize(),
                    }
                    cfg_modified = True
    except Exception:
        pass

    priority = cfg.setdefault("priority", [])
    for acct in list(cfg.get("accounts", {}).keys()):
        if acct not in priority:
            priority.append(acct)
            cfg_modified = True

    if refresh_identities:
        for acct, info in list(cfg.get("accounts", {}).items()):
            cfg_dir = resolve_config_dir(info.get("config_dir", ""))
            fb = _read_auth_json_fallback(cfg_dir)
            email = fb.get("email", "")
            if email:
                cur_lbl = info.get("label", "")
                if not cur_lbl or "not logged in" in cur_lbl.lower() or email not in cur_lbl:
                    info["label"] = f"{acct.capitalize()} ({email})"
                    cfg_modified = True

    if cfg_modified:
        save_config(cfg)


# ── Account Ordering ─────────────────────────────────────────────────

def get_ordered_accounts(priority_list, exclude=None, refresh_live=False):
    """Rank logged-in Codex accounts by weekly safety, priority order, and 5h burn."""
    if exclude is None:
        exclude = set()
    elif isinstance(exclude, (list, tuple)):
        exclude = set(exclude)

    cfg = load_config()
    active_accts = [a for a in priority_list if a not in exclude]

    status_map = {}
    if refresh_live and active_accts:
        with ThreadPoolExecutor(max_workers=min(4, len(active_accts))) as pool:
            futs = {a: pool.submit(get_account_status, a, True) for a in active_accts}
            for a, fut in futs.items():
                try:
                    status_map[a] = fut.result(timeout=8)
                except Exception:
                    status_map[a] = {"loggedIn": is_account_logged_in(a)}
    else:
        for a in active_accts:
            status_map[a] = {"loggedIn": is_account_logged_in(a)}

    # Update labels if emails discovered
    cfg_changed = False
    for a, st in status_map.items():
        email = (st or {}).get("email", "")
        if email and a in cfg.get("accounts", {}):
            cur_lbl = cfg["accounts"][a].get("label", "")
            if not cur_lbl or email not in cur_lbl:
                cfg["accounts"][a]["label"] = f"{a.capitalize()} ({email})"
                cfg_changed = True
    if cfg_changed:
        save_config(cfg)

    metrics = load_account_metrics()
    base_order = {name: idx for idx, name in enumerate(priority_list)}

    candidates = []
    for acct in active_accts:
        st = status_map.get(acct) or {}
        if not st.get("loggedIn"):
            continue
        uinfo = get_account_usage_info(acct, metrics)
        candidates.append((acct, uinfo))

    sorted_candidates = sorted(
        candidates,
        key=cmp_to_key(lambda a, b: compare_accounts_for_ranking(a, b, base_order))
    )
    ordered = [item[0] for item in sorted_candidates]
    usage_map = {item[0]: item[1] for item in sorted_candidates}
    return ordered, usage_map, status_map


# ── Account Operations: Add, Login, Logout, Remove ───────────────────

def _create_account_wrappers(name: str, label: str, is_master: bool = False):
    """Create cross-platform `codex-<name>` shortcut launchers in ~/.local/bin."""
    LOCAL_BIN_DIR.mkdir(parents=True, exist_ok=True)
    cmd_name = f"codex-{name}"

    if is_master:
        sh_export = "unset CODEX_HOME"
        cmd_export = 'set "CODEX_HOME="'
        ps_export = "Remove-Item Env:CODEX_HOME -ErrorAction SilentlyContinue"
    else:
        sh_export = f'export CODEX_HOME="$HOME/.codex-{name}"'
        cmd_export = f'set "CODEX_HOME=%USERPROFILE%\\.codex-{name}"'
        ps_export = f'$env:CODEX_HOME = "$env:USERPROFILE\\.codex-{name}"'

    sh_wrapper = LOCAL_BIN_DIR / cmd_name
    sh_content = f"""#!/usr/bin/env bash
# Codex CLI: {label}
"$HOME/.local/bin/autocodex" sync --quiet 2>/dev/null || true
{sh_export}
exec codex "$@"
"""
    try:
        sh_wrapper.write_text(sh_content, encoding="utf-8")
        sh_wrapper.chmod(0o755)
    except Exception:
        pass

    cmd_wrapper = LOCAL_BIN_DIR / f"{cmd_name}.cmd"
    cmd_content = f"""@echo off
{cmd_export}
codex %*
"""
    try:
        cmd_wrapper.write_text(cmd_content, encoding="utf-8")
    except Exception:
        pass

    ps_wrapper = LOCAL_BIN_DIR / f"{cmd_name}.ps1"
    ps_content = f"""{ps_export}
& codex @args
"""
    try:
        ps_wrapper.write_text(ps_content, encoding="utf-8")
    except Exception:
        pass


def cmd_add(name=None):
    cfg = load_config()
    print(f"\n{BOLD}╔══════════════════════════════════════════════════════════════╗{RESET}")
    print(f"{BOLD}║            Add Account to AutoCodex Failover Engine          ║{RESET}")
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

    label = input(f"{BOLD}Enter description (e.g. 'Work - Plus', 'Backup'): {RESET}").strip()
    label = re.sub(r"[\r\n]+", " ", label) or name

    is_master = (name == "personal")
    target_dir = MASTER_CODEX_DIR if is_master else (HOME / f".codex-{name}")
    print(f"\n{CYAN}▶ Setting up Codex profile directory:{RESET} {target_dir}")
    target_dir.mkdir(parents=True, exist_ok=True)

    ensure_codex_config_toml(sync_mcp=True)
    if not is_master:
        verify_and_heal_links(name, str(target_dir))

    cfg.setdefault("accounts", {})[name] = {
        "config_dir": "" if is_master else f"$HOME/.codex-{name}",
        "label": label,
    }
    if name not in cfg.get("priority", []):
        cfg.setdefault("priority", []).append(name)
    save_config(cfg)

    _create_account_wrappers(name, label, is_master=is_master)
    sync_codex_state()

    print(f"{GREEN}✓{RESET} Codex account {BOLD}{name}{RESET} registered and linked!")
    print(f"  Command shortcut: {CYAN}codex-{name}{RESET}")
    print(f"  Directory:        {DIM}{target_dir}{RESET}\n")

    ans = input(f"{BOLD}Log in to '{name}' now? [Y/n]: {RESET}").strip().lower()
    if ans in ("", "y", "yes"):
        cmd_login(name)
    else:
        print(f"\n{YELLOW}Tip:{RESET} Log in anytime with: {CYAN}autocodex login {name}{RESET}")


def cmd_login(name=None, extra_args=None):
    cfg = load_config()
    accounts = list(cfg.get("accounts", {}).keys())
    if not accounts:
        print(f"{RED}No accounts found.{RESET} Run {CYAN}autocodex add{RESET} first.")
        return

    if not name:
        print(f"{BOLD}Select a Codex account to log in:{RESET}")
        for idx, acct in enumerate(accounts, 1):
            lbl = cfg["accounts"][acct].get("label", acct)
            print(f"  {BOLD}{idx}){RESET} {acct} {DIM}({lbl}){RESET}")
        choice = input(f"Enter number [1-{len(accounts)}]: ").strip()
        try:
            name = accounts[int(choice) - 1]
        except Exception:
            print("Invalid choice.")
            return

    if name not in cfg.get("accounts", {}):
        print(f"{YELLOW}Account '{name}' not found.{RESET} Register it first with {CYAN}autocodex add {name}{RESET}")
        return

    acct_info = cfg["accounts"][name]
    label = acct_info.get("label", name)
    print(f"\n{BOLD}╔══════════════════════════════════════════════════════════════╗{RESET}")
    print(f"{BOLD}║  Authenticating Codex: {name:<37} ║{RESET}")
    print(f"{BOLD}╚══════════════════════════════════════════════════════════════╝{RESET}")
    print(f"  Account: {CYAN}{name}{RESET} {DIM}({label}){RESET}\n")

    env = build_account_env(acct_info.get("config_dir", ""))
    login_cmd = [CODEX_BIN, "login"] + list(extra_args or [])
    subprocess.run(login_cmd, env=env)
    sync_codex_state()

    st = get_account_status(name, refresh_metrics=True)
    if st and st.get("loggedIn"):
        email = st.get("email", "")
        cfg = load_config()
        if name not in cfg.setdefault("priority", []):
            cfg["priority"].append(name)
        if email:
            cfg.setdefault("accounts", {}).setdefault(name, {})["label"] = f"{name.capitalize()} ({email})"
        save_config(cfg)
        print(f"\n{BGREEN}✓ Logged in successfully!{RESET} '{name}' ({email}) is active in AutoCodex failover.")
    else:
        print(f"\n{YELLOW}Login incomplete for '{name}'.{RESET} Run {CYAN}autocodex login {name}{RESET} when ready.")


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
    subprocess.run([CODEX_BIN, "logout"], env=env)
    print(f"{GREEN}✓{RESET} Logged out from Codex account '{name}'")


def cmd_remove(name=None):
    cfg = load_config()
    if not name:
        name = input("Codex account to remove: ").strip()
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
            p = LOCAL_BIN_DIR / f"codex-{name}{ext}"
            if p.exists():
                try:
                    p.unlink()
                except Exception:
                    pass

        if cfg_dir and Path(cfg_dir).exists() and Path(cfg_dir).resolve() != MASTER_CODEX_DIR.resolve():
            ans = input(f"Delete directory {cfg_dir}? [y/N]: ").strip().lower()
            if ans in ("y", "yes"):
                shutil.rmtree(cfg_dir, ignore_errors=True)
                print(f"{GREEN}✓{RESET} Deleted {cfg_dir}")
        print(f"{GREEN}✓{RESET} Removed Codex account '{name}' from AutoCodex pool.")
    else:
        print(f"{RED}Account '{name}' not found.{RESET}")


def cmd_status():
    sync_codex_state()
    cfg = load_config()
    priority = cfg.get("priority", [])
    all_accounts = list(cfg.get("accounts", {}).keys())
    display_accounts = priority + [a for a in all_accounts if a not in priority]

    ordered, usage_map, status_map = get_ordered_accounts(display_accounts, refresh_live=True)
    metrics = load_account_metrics()

    print(f"\n{BOLD}╔═════════════════════════════════════════════════════════════════════════════════════════════════╗{RESET}")
    print(f"{BOLD}║                      AutoCodex Accounts & Quota Dashboard (5h & Weekly)                         ║{RESET}")
    print(f"{BOLD}╚═════════════════════════════════════════════════════════════════════════════════════════════════╝{RESET}\n")

    print(f"{BOLD}Registered Accounts:{RESET}\n")
    for acct in display_accounts:
        info = cfg.get("accounts", {}).get(acct, {})
        label = info.get("label", acct)
        st = status_map.get(acct) or {}
        uinfo = get_account_usage_info(acct, metrics)

        if st.get("loggedIn"):
            email = st.get("email") or "chatgpt-user"
            plan = st.get("planType") or "plus"

            if uinfo["is_5h_exhausted"]:
                h5_str = f"{BRED}5h: 100% EXHAUSTED{RESET} {DIM}(resets {format_clock_time(uinfo['resets_at'])}, {format_relative_time(uinfo['resets_at'])}){RESET}"
            elif uinfo["used"] > 0:
                clock = format_clock_time(uinfo["resets_at"])
                rel = format_relative_time(uinfo["resets_at"])
                reset_detail = f" (resets {clock}, {rel})" if clock else ""
                h5_str = f"{YELLOW}5h: {int(uinfo['used'])}%{RESET}{DIM}{reset_detail}{RESET}"
            else:
                h5_str = f"{GREEN}5h: 0%{RESET}"

            w_left = int(uinfo["weekly_left"])
            d7_used = int(uinfo["d7_used"])
            if uinfo["is_7d_exhausted"]:
                d7_str = f"{BRED}7d: 100% EXHAUSTED{RESET} {DIM}(resets {format_clock_time(uinfo['d7_resets_at'])}, {format_relative_time(uinfo['d7_resets_at'])}){RESET}"
            elif d7_used >= 75:
                d7_str = f"{BRED}7d: {d7_used}% ({w_left}% left!){RESET} {YELLOW}[HIGH CONSUMPTION]{RESET}"
            elif d7_used > 0:
                clock = format_clock_time(uinfo["d7_resets_at"])
                rel = format_relative_time(uinfo["d7_resets_at"])
                reset_detail = f" (resets {clock}, {rel})" if clock else ""
                d7_str = f"{CYAN}7d: {d7_used}% ({w_left}% left){RESET}{DIM}{reset_detail}{RESET}"
            else:
                d7_str = f"{GREEN}7d: 0% (100% left){RESET}"

            print(f"  {GREEN}✓{RESET} {BOLD}{acct:<12}{RESET} {CYAN}{email:<28}{RESET} {BGREEN}{plan:<6}{RESET} {h5_str}  |  {d7_str}")
        else:
            print(f"  {RED}✗{RESET} {acct:<12} {DIM}{label:<28}{RESET}  {YELLOW}not logged in{RESET} {DIM}(autocodex login {acct}){RESET}")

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

    print(f"\n{BOLD}Shared Workspace Integration:{RESET}")
    print(f"  {GREEN}✓{RESET} Project instructions fallback: {CYAN}AGENTS.md -> CLAUDE.md{RESET}")
    print(f"  {GREEN}✓{RESET} Skills & MCP servers synced across Claude Code & Codex CLI")
    print()


def cmd_config(subcmd=None, *args):
    cfg = load_config()
    if not subcmd or subcmd == "show":
        print(f"\n{BOLD}╔══════════════════════════════════════════════╗{RESET}")
        print(f"{BOLD}║            AutoCodex Configuration           ║{RESET}")
        print(f"{BOLD}╚══════════════════════════════════════════════╝{RESET}\n")
        print(f"{BOLD}Priority Order:{RESET}")
        for idx, a in enumerate(cfg.get("priority", []), 1):
            lbl = cfg.get("accounts", {}).get(a, {}).get("label", a)
            print(f"  {BOLD}{idx}.{RESET} {a} {DIM}({lbl}){RESET}")
        print(f"\n{BOLD}Registered Accounts:{RESET}")
        for a, info in cfg.get("accounts", {}).items():
            cdir = info.get("config_dir", "") or "~/.codex (default)"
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
            print(f"{DIM}To update: autocodex config priority <acct1> <acct2> ...{RESET}")


def cmd_help():
    print(f"""
{BOLD}AutoCodex{RESET} — Universal Multi-Account Failover & Unified Sync Engine for OpenAI Codex CLI

{BOLD}LAUNCH COMMANDS{RESET}
  {CYAN}autocodex{RESET}                              Launch Codex with highest-headroom healthy account
  {CYAN}autocodex -c{RESET} / {CYAN}autocodex resume{RESET}        Continue latest session in this directory with failover
  {CYAN}autocodex exec "prompt"{RESET}                Run non-interactive task with failover protection
  {CYAN}autocodex [any codex flags]{RESET}            Pass-through to Codex CLI (e.g. -m gpt-6.2-sol)

{BOLD}ACCOUNT MANAGEMENT{RESET}
  {CYAN}autocodex add [name]{RESET}                   Add account (~/.codex-<name>) with shared state & shortcuts
  {CYAN}autocodex login [name]{RESET}                 Log in via ChatGPT browser OAuth (--device-auth supported)
  {CYAN}autocodex logout [name]{RESET}                Log out of an account
  {CYAN}autocodex remove [name]{RESET}                Remove an account from the failover pool
  {CYAN}autocodex status{RESET}                       Live dashboard of accounts, plans, 5h & 7d quotas
  {CYAN}autocodex sync{RESET}                         Sync Codex profiles + share skills, MCPs & CLAUDE.md with Claude
  {CYAN}autocodex history [--all]{RESET}              View unified Claude Code + Codex CLI chat history
  {CYAN}autocodex from-claude [id] [flags]{RESET}     Continue latest Claude Code session in Codex CLI

{BOLD}SETTINGS{RESET}
  {CYAN}autocodex config{RESET}                       View priority order and registered accounts
  {CYAN}autocodex config priority A B C{RESET}        Set failover sequence (e.g. personal work backup)
""")


# ── Session Lookup & Failover Loop ───────────────────────────────────

def find_latest_codex_thread_id(cwd_str: str) -> str:
    """Look up the most recent non-archived Codex thread UUID for cwd in state_5.sqlite."""
    db_path = MASTER_CODEX_DIR / "state_5.sqlite"
    if not db_path.exists():
        return ""
    candidates = [cwd_str]
    try:
        resolved = str(Path(cwd_str).resolve())
        if resolved not in candidates:
            candidates.append(resolved)
    except Exception:
        pass

    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
        cur = conn.cursor()
        for c in candidates:
            cur.execute(
                "SELECT id FROM threads WHERE archived = 0 AND cwd = ? ORDER BY updated_at_ms DESC, updated_at DESC LIMIT 1",
                (c,),
            )
            row = cur.fetchone()
            if row and row[0]:
                conn.close()
                return str(row[0])
        conn.close()
    except Exception:
        pass
    return ""


def _extract_codex_flags(args):
    """Separate interactive options from subcommands/prompts for clean resume construction."""
    FLAGS_WITH_VALUE = {
        "-c", "--config", "--enable", "--disable", "--remote", "--remote-auth-token-env",
        "--env", "-i", "--image", "-m", "--model", "--local-provider", "-p", "--profile",
        "-s", "--sandbox", "-C", "--cd", "--add-dir", "-a", "--ask-for-approval",
    }
    flags = []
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
        i += 1
    return flags


def run_failover_loop(codex_args):
    sync_codex_state()

    cfg = load_config()
    priority = cfg.get("priority", [])
    if not priority:
        print(f"{RED}No accounts in priority list.{RESET} Run: {CYAN}autocodex add <name>{RESET}")
        return 1

    # Convenience alias: `autocodex -c` -> `codex resume --last`
    normalized_args = list(codex_args)
    user_asked_continue = False
    if "-c" in normalized_args or "--continue" in normalized_args:
        user_asked_continue = True
        normalized_args = [a for a in normalized_args if a not in ("-c", "--continue")]
        if not normalized_args or normalized_args[0] != "resume":
            normalized_args = ["resume", "--last"] + normalized_args

    resume_flags = _extract_codex_flags(normalized_args)
    all_candidates = priority + [a for a in cfg.get("accounts", {}).keys() if a not in priority]
    ordered_accounts, usage_map, status_map = get_ordered_accounts(all_candidates, refresh_live=True)

    if not ordered_accounts:
        print(f"\n{RED}✗ No logged-in Codex accounts available.{RESET}")
        print(f"  Log in with: {CYAN}autocodex login personal{RESET}\n")
        return 1

    if all(usage_map.get(a, {}).get("is_exhausted") for a in ordered_accounts):
        first = ordered_accounts[0]
        u = usage_map.get(first, {})
        res_type = "weekly 7-day" if u.get("is_7d_exhausted") else "5-hour"
        print(f"\n{BRED}╔════════════════════════════════════════════════════════════════════════╗{RESET}")
        print(f"{BRED}║         All registered Codex accounts are currently rate-limited       ║{RESET}")
        print(f"{BRED}╚════════════════════════════════════════════════════════════════════════╝{RESET}\n")
        print(f"  Earliest account to recover: {BOLD}{first}{RESET} ({res_type} limit) at {format_clock_time(u.get('exhaust_reset'))} ({format_relative_time(u.get('exhaust_reset'))})\n")
        return 1

    current_account = ordered_accounts[0]
    exhausted_in_session = set()
    iteration = 0
    user_quit = False
    cwd_at_launch = os.getcwd()

    while not user_quit:
        sync_codex_state()
        acct_info = cfg.get("accounts", {}).get(current_account, {})
        label = acct_info.get("label", current_account)
        uinfo = get_account_usage_info(current_account)
        env = build_account_env(acct_info.get("config_dir", ""))

        if iteration == 0:
            cmd = [CODEX_BIN] + normalized_args
        else:
            tid = find_latest_codex_thread_id(cwd_at_launch)
            cmd = [CODEX_BIN, "resume"] + resume_flags
            if tid:
                cmd.extend([tid, CONTINUATION_PROMPT])
            else:
                cmd.append("--last")

        print()
        if iteration == 0:
            print(f"{BOLD}╔════════════════════════════════════════════════╗{RESET}")
            print(f"{BOLD}║{RESET}   {BBLUE}⚡ AutoCodex Failover Engine{RESET}                 {BOLD}║{RESET}")
            print(f"{BOLD}╚════════════════════════════════════════════════╝{RESET}")
        else:
            print(f"{BOLD}════════════════════════════════════════════════{RESET}")
            print(f"{BGREEN}⚡ AUTO-FAILOVER ACTIVATED{RESET}")
            print(f"{BOLD}════════════════════════════════════════════════{RESET}")

        used_display = f"{int(uinfo['used'])}% 5h used"
        weekly_display = f"{int(uinfo['weekly_left'])}% weekly left"
        routing_reason = explain_selection_reason(current_account, uinfo, ordered_accounts, usage_map)
        print(f"  {BOLD}Account:{RESET}      {CYAN}{current_account}{RESET} {DIM}({label} — {used_display}, {weekly_display}){RESET}")
        print(f"  {BOLD}Routing:{RESET}      {GREEN}{routing_reason}{RESET}")
        print(f"  {BOLD}Shared State:{RESET} {GREEN}✓ Unified skills, MCPs, sessions & CLAUDE.md/AGENTS.md{RESET}")
        if iteration > 0:
            print(f"  {BOLD}Continuity:{RESET}   {BGREEN}Auto-resumed Codex thread{RESET}")
        elif user_asked_continue:
            print(f"  {BOLD}Continuity:{RESET}   {GREEN}Resuming latest session{RESET}")
        print(f"{BOLD}────────────────────────────────────────────────{RESET}\n")

        rate_limit_hit = threading.Event()
        stop_watcher = threading.Event()
        limit_details = {}
        proc = None
        prev_sigint = None

        def quota_watcher():
            # Poll live 5h/7d rate limits via codex app-server every 15s
            while not stop_watcher.wait(15.0):
                live = query_codex_app_server(env, timeout=4.5)
                if not live.get("reachable"):
                    continue
                if "h5_used" in live or "d7_used" in live:
                    update_metrics_entry(
                        current_account,
                        h5_used=live.get("h5_used"),
                        h5_resets_at=live.get("h5_resets_at", 0),
                        d7_used=live.get("d7_used"),
                        d7_resets_at=live.get("d7_resets_at", 0),
                    )
                if (
                    live.get("ordinaryUsageAllowed") is False
                    or live.get("rateLimitReachedType")
                    or live.get("h5_used", 0) >= 100
                    or live.get("d7_used", 0) >= 100
                ):
                    limit_details.update(live)
                    rate_limit_hit.set()
                    break

        watcher = threading.Thread(target=quota_watcher, daemon=True)
        watcher.start()

        try:
            try:
                prev_sigint = signal.signal(signal.SIGINT, signal.SIG_IGN)
            except Exception:
                pass

            proc = subprocess.Popen(cmd, env=env)
            while proc.poll() is None:
                if rate_limit_hit.wait(timeout=1.0):
                    break

            if rate_limit_hit.is_set() and proc.poll() is None:
                time.sleep(1.2)
                try:
                    if IS_WINDOWS:
                        proc.terminate()
                    else:
                        proc.send_signal(signal.SIGINT)
                        time.sleep(1.2)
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
            print(f"{RED}Error running Codex CLI: {e}{RESET}")
            user_quit = True
            break
        finally:
            stop_watcher.set()
            watcher.join(timeout=1.0)
            if prev_sigint is not None:
                try:
                    signal.signal(signal.SIGINT, prev_sigint)
                except Exception:
                    pass

        # Post-exit check in case rate limit or logout happened between poll intervals
        if not rate_limit_hit.is_set() and proc and proc.returncode != 0:
            post = get_account_status(current_account, refresh_metrics=True)
            if post and not post.get("loggedIn"):
                exhausted_in_session.add(current_account)
                print(f"\n{YELLOW}⚡ Session expired / logged out on {BOLD}{current_account}{RESET}{YELLOW} (re-login: autocodex login {current_account}).{RESET}")
                rem, _, _ = get_ordered_accounts(all_candidates, exclude=exhausted_in_session, refresh_live=False)
                if rem:
                    current_account = rem[0]
                    iteration += 1
                    continue
                user_quit = True
                break
            if post and (
                post.get("ordinaryUsageAllowed") is False
                or post.get("rateLimitReachedType")
                or post.get("h5_used", 0) >= 100
                or post.get("d7_used", 0) >= 100
            ):
                limit_details.update(post)
                rate_limit_hit.set()

        if rate_limit_hit.is_set():
            rt = str(limit_details.get("rateLimitReachedType") or "").lower()
            is_7d = ("week" in rt) or (limit_details.get("d7_used", 0) >= 100)
            mark_account_exhausted(
                current_account,
                resets_at=limit_details.get("h5_resets_at", 0),
                is_7d=is_7d,
                d7_resets_at=limit_details.get("d7_resets_at", 0),
            )
            exhausted_in_session.add(current_account)
            u_ex = get_account_usage_info(current_account)
            r_ts = u_ex["d7_resets_at"] if is_7d else u_ex["resets_at"]
            lim_type = "Weekly 7-day" if is_7d else "5-hour"
            print(f"\n{YELLOW}⚡ Rate limit detected on {BOLD}{current_account}{RESET}{YELLOW} ({lim_type} — resets {format_clock_time(r_ts)}, {format_relative_time(r_ts)}).{RESET}")

            rem, _, _ = get_ordered_accounts(all_candidates, exclude=exhausted_in_session, refresh_live=True)
            if rem:
                current_account = rem[0]
                next_lbl = cfg.get("accounts", {}).get(current_account, {}).get("label", current_account)
                next_u = get_account_usage_info(current_account)
                print(f"{BGREEN}→ Switching to {BOLD}{current_account}{RESET}{BGREEN} ({next_lbl} — {int(next_u['weekly_left'])}% weekly remaining)...{RESET}")
                time.sleep(1.0)
                iteration += 1
                continue

            print(f"\n{BRED}╔════════════════════════════════════════════════════════════════╗{RESET}")
            print(f"{BRED}║        All accounts in AutoCodex pool are now exhausted        ║{RESET}")
            print(f"{BRED}╚════════════════════════════════════════════════════════════════╝{RESET}\n")
            user_quit = True
        else:
            user_quit = True

    print(f"{DIM}AutoCodex session closed.{RESET}")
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
        cmd_add(args[1] if len(args) > 1 else None)
    elif first in ("login", "auth"):
        extra = [a for a in args[1:] if a.startswith("-")]
        pos = [a for a in args[1:] if not a.startswith("-")]
        cmd_login(pos[0] if pos else None, extra_args=extra)
    elif first == "logout":
        cmd_logout(args[1] if len(args) > 1 else None)
    elif first in ("remove", "rm"):
        cmd_remove(args[1] if len(args) > 1 else None)
    elif first in ("status", "list", "ls"):
        cmd_status()
    elif first == "config":
        sub = args[1] if len(args) > 1 else "show"
        cmd_config(sub, *args[2:])
    elif first == "sync":
        quiet = "--quiet" in args[1:]
        sync_codex_state(refresh_identities=not quiet)
        if not quiet:
            print(f"{GREEN}✓{RESET} Codex & Claude Code shared skills, MCPs, instructions, and profile links synchronized.")
    elif first == "history":
        show_all = "--all" in args[1:]
        print_unified_history(MASTER_CLAUDE_DIR, MASTER_CODEX_DIR, os.getcwd(), show_all=show_all)
    elif first == "from-claude":
        rest = args[1:]
        sid = rest[0] if rest and not rest[0].startswith("-") else None
        extra_flags = rest[1:] if sid else rest
        sinfo, prompt_or_err = extract_claude_handoff_context(MASTER_CLAUDE_DIR, os.getcwd(), session_id=sid)
        if not sinfo:
            print(f"{RED}✗ {prompt_or_err}{RESET}")
            sys.exit(1)
        print(f"{BGREEN}→ Handing off Claude session {sinfo['id'][:8]} ('{sinfo['title'][:50]}') to Codex CLI...{RESET}")
        sys.exit(run_failover_loop(extra_flags + [prompt_or_err]))
    else:
        sys.exit(run_failover_loop(args))


if __name__ == "__main__":
    main()
