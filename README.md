# AutoCode

Multi-account failover, quota routing, and shared-state launcher for **Claude Code** (`autocode`) and **OpenAI Codex CLI** (`autocodex`).

AutoCode lets you pool multiple Claude Code and ChatGPT Codex subscriptions behind unified `autocode` and `autocodex` commands. When the active account hits a 5-hour or 7-day rate limit, it marks the cooldown timestamp, switches to the next healthy account, keeps your projects, MCP servers, skills, and transcripts synced, and resumes your work automatically in the same directory.

Runs natively on macOS (`zsh`, `bash`, `fish`), Linux, and Windows 10/11 (PowerShell, Command Prompt, Windows Terminal, WSL, Git Bash) using Python 3 standard library only.

---

## How It Works

```text
  autocode / autocodex [cli args]
     │
     ├─► state sync      Shares skills, MCP servers, CLAUDE.md/AGENTS.md & profiles
     ├─► quota ranking   Picks highest-priority healthy account (protects <=25% 7d headroom)
     │
     ▼
  claude / codex
     │
     ├─► live watcher    Claude statusline hook / Codex app-server RPC (5h & 7d quotas)
     │
     ▼ Rate limit reached (5h >= 100% or 7d >= 100%)?
     ├─ No  ──► normal exit
     └─ Yes ──► saves reset timer -> switches account -> resumes thread in same folder
```

### Core Features

- **Claude Code + Codex CLI Together** — Run both tools in the same project directory while sharing skills (`~/.claude/skills`, `~/.codex/skills`, `~/.agents/skills`), MCP servers (synced from `~/.claude.json` into `~/.codex/config.toml`), and project instructions (`project_doc_fallback_filenames = ["CLAUDE.md", "CLAUDE.local.md"]`).
- **Dual-Horizon Quota Routing** — Evaluates both 5-hour burst limits and 7-day weekly caps. Accounts at or below 25% weekly headroom are protected behind healthier accounts, and exhausted accounts are held out until their reset timestamp passes.
- **Zero-Touch Failover & Resume** — Watches rate limits in real time, gracefully ends the throttled process so session state flushes cleanly, switches `CLAUDE_CONFIG_DIR` / `CODEX_HOME`, and resumes the interrupted conversation automatically (`claude -c` / `codex resume`).
- **Isolated Auth, Unified History** — Each account keeps isolated credentials (`Keychain` / `auth.json`), while conversation history, sessions, skills, rules, and configs stay linked via Unix symlinks, Windows NTFS junctions (`mklink /J`), and shared Codex `sqlite_home`.
- **MCP Channel Continuity** — For Claude Code, auto-discovers installed channel plugins (such as Telegram) and injects `--channels=...` across startup and failover runs.

---

## Installation

### Prerequisites

- At least one of:
  - [Claude Code CLI](https://docs.anthropic.com/en/docs/claude-code) (`npm install -g @anthropic-ai/claude-code`)
  - [OpenAI Codex CLI](https://github.com/openai/codex) (`npm install -g @openai/codex`)
- Python 3.8+

### macOS & Linux

```bash
git clone https://github.com/decodeswapnil/AutoCode.git
cd AutoCode
./install.sh
source ~/.zshrc   # or source ~/.bashrc
```

### Windows (PowerShell)

```powershell
git clone https://github.com/decodeswapnil/AutoCode.git
cd AutoCode
.\install.ps1
```

If script execution is restricted for your user, allow local/signed scripts first:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

---

## Usage

### Launching

| Tool | Command | Behavior |
| :--- | :--- | :--- |
| Claude Code | `autocode` | Launch Claude Code on the best available account with failover |
| Claude Code | `autocode -c` | Continue the latest conversation in this folder |
| Claude Code | `autocode -p "task"` | Run a non-interactive prompt with failover |
| Codex CLI | `autocodex` | Launch Codex CLI on the best available account with failover |
| Codex CLI | `autocodex -c` / `autocodex resume` | Resume the latest Codex session in this folder |
| Codex CLI | `autocodex exec "task"` | Run a non-interactive Codex task with failover |

`failover` (for `autocode`) and `codex-failover` (for `autocodex`) are also installed as aliases.

### Managing Accounts

Replace `autocode` with `autocodex` to manage ChatGPT Codex accounts:

| Command | Behavior |
| :--- | :--- |
| `autocode add [name]` / `autocodex add [name]` | Interactive wizard to create an isolated profile (`~/.claude-<name>` or `~/.codex-<name>`), link shared state, generate direct shortcuts, and log in |
| `autocode login [name]` / `autocodex login [name]` | Authenticate via browser OAuth (`autocodex login --device-auth` supported) |
| `autocode logout [name]` / `autocodex logout [name]` | Log out of an account |
| `autocode status` / `autocodex status` | Live dashboard of accounts, plans, 5h/7d usage, reset timers, and the execution queue |
| `autocode remove [name]` / `autocodex remove [name]` | Remove an account from the failover pool |
| `autocode sync` / `autocodex sync` | Sync account links, skills, MCP servers, and `CLAUDE.md`/`AGENTS.md` integration |
| `autocode history [--all]` / `autocodex history [--all]` | View combined Claude Code & Codex CLI chat history for the current folder |
| `autocodex from-claude [id]` / `autocode from-codex [id]` | Continue a Claude session in Codex (or a Codex session in Claude) in the same folder |

### Configuring Preferences

```bash
autocode config priority work backup personal
autocode config compact auto    # auto | off | 150k | 200k | 400k

autocodex config priority personal work backup
```

Configurations live locally in `~/.autocode.json` and `~/.autocodex.json` (both excluded from Git via `.gitignore`). See [`config/autocode.example.json`](config/autocode.example.json) and [`config/autocodex.example.json`](config/autocodex.example.json) for starter templates.

---

## Adding Multiple Codex Accounts

```bash
autocodex add work
```

This will:
1. Create `~/.codex-work` with its own isolated `auth.json`.
2. Link `config.toml`, `sessions/`, `archived_sessions/`, `session_index.jsonl`, `skills/`, `rules/`, `plugins/`, `memories/`, `hooks.json`, `AGENTS.md`, and `RTK.md` back to `~/.codex`.
3. Ensure `~/.codex/config.toml` points `sqlite_home` to `~/.codex` so every profile shares one thread/memory database without SQLite lock/WAL conflicts.
4. Generate `codex-work` (`codex-work.cmd`, `codex-work.ps1`) in `~/.local/bin`.
5. Launch `codex login` for that account.

---

## Shared vs. Isolated State

| Resource | Claude Code (`~/.claude-*`) | Codex CLI (`~/.codex-*`) | Scope |
| :--- | :--- | :--- | :--- |
| Conversation history | `projects/`, `history.jsonl` | `sessions/`, `session_index.jsonl`, `sqlite_home` | Shared per tool |
| Custom skills | `skills/` | `skills/` & `~/.agents/skills/` | Shared across both tools |
| Project instructions | `CLAUDE.md` | `AGENTS.md` + `CLAUDE.md` fallback | Shared across both tools |
| MCP servers | `.claude.json` (`mcpServers`) | `config.toml` (`[mcp_servers.*]`) | Mirrored from Claude to Codex |
| Settings & hooks | `settings.json`, `RTK.md` | `config.toml`, `hooks.json`, `RTK.md` | Shared across accounts |
| Auth tokens | Keychain / OAuth per `CLAUDE_CONFIG_DIR` | `auth.json` per `CODEX_HOME` | Isolated per account |

---

## Repository Layout

```text
AutoCode/
├── bin/
│   ├── autocode_common.py        # Shared cross-platform link, ranking & skill-sync helpers
│   ├── autocode.py               # Claude Code failover, routing & state sync engine
│   ├── autocodex.py              # Codex CLI failover, live RPC quota & cross-tool sync engine
│   ├── autocode / autocodex      # macOS & Linux entrypoints (+ .cmd / .ps1 for Windows)
│   ├── failover*                 # Compatibility wrappers for autocode
│   ├── claude-channels           # MCP channel plugin discovery helper
│   ├── sync-claude-state         # Claude state synchronizer
│   ├── sync-codex-state          # Codex & cross-tool state synchronizer
│   └── codex-accounts            # Codex status dashboard shortcut
├── statusline/
│   ├── statusline.py             # Claude Code statusline & quota hook
│   └── statusline.sh             # Shell wrapper
├── config/
│   ├── autocode.example.json     # Claude starter config template
│   └── autocodex.example.json    # Codex starter config template
├── install.sh                    # One-step installer for macOS & Linux
├── install.ps1                   # One-step installer for Windows PowerShell
├── uninstall.sh                  # Uninstaller for macOS & Linux
├── LICENSE                       # MIT License
└── README.md
```

---

## Uninstalling

On macOS / Linux:

```bash
./uninstall.sh
```

Removes installed binaries from `~/.local/bin` and optionally deletes `~/.autocode.json` and `~/.autocodex.json`, leaving `~/.claude` and `~/.codex` sessions intact.

---

## License

[MIT](LICENSE)
