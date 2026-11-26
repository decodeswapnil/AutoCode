# AutoCode

Multi-account failover, quota routing, and shared-state launcher for [Claude Code](https://docs.anthropic.com/en/docs/claude-code).

AutoCode lets you pool multiple Claude Code subscriptions behind a single `autocode` command. When the active account hits a 5-hour or 7-day rate limit, AutoCode marks its cooldown window, switches to the next eligible account, keeps your projects, MCP servers, plugins, and conversation transcripts in sync, and resumes the session automatically with `-c`.

Runs natively on macOS (`zsh`, `bash`, `fish`), Linux, and Windows 10/11 (PowerShell, Command Prompt, Windows Terminal, WSL, Git Bash) using Python 3 standard library only—no third-party packages required.

---

## How It Works

```text
  autocode [claude args]
     │
     ├─► sync_claude_state()   Links shared dirs & merges MCPs/projects across profiles
     ├─► quota ranking         Picks highest-priority healthy account (protects <=25% 7d headroom)
     │
     ▼
  claude [--autocompact auto] [--channels=...] [args]
     │
     ├─► statusline.py writes live 5h/7d usage to ~/.claude-account-metrics.json
     │
     ▼ Rate limit reached (5h >= 100% or 7d >= 100%)?
     ├─ No  ──► normal exit
     └─ Yes ──► records reset timestamp -> picks next account -> resumes via `claude -c`
```

### Key Capabilities

- **Dual-Horizon Quota Routing** — Tracks both 5-hour session usage and 7-day weekly limits via the included statusline hook. Accounts at or below 25% weekly headroom are protected behind healthier accounts, and exhausted accounts are skipped until their reset timestamp passes.
- **Automatic Failover & Resumption** — Watches for rate-limit flags in real time, terminates the throttled session cleanly so transcripts flush to disk, switches `CLAUDE_CONFIG_DIR` to the next account, and resumes the interrupted task with `-c` and a continuation prompt.
- **Unified State, Isolated Auth** — Keeps OAuth credentials completely separate per profile (`~/.claude-<name>`) while sharing conversation history, project memories, skills, plugins, channels, and `settings.json` via Unix symlinks or Windows NTFS directory junctions (`mklink /J`, no admin rights needed).
- **MCP Channel Continuity** — Automatically discovers installed channel plugins (such as Telegram) and injects `--channels=...` on startup and across failovers so inbound channel events stay attached.
- **Context Auto-Compaction** — Applies `--autocompact auto` (or a custom token threshold) by default to keep long-running multi-account sessions responsive.

---

## Installation

### Prerequisites

- [Claude Code CLI](https://docs.anthropic.com/en/docs/claude-code) (`claude` available in `PATH`)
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

### Launching Claude Code

| Command | Behavior |
| :--- | :--- |
| `autocode` | Launch Claude Code on the best available account with failover active |
| `autocode -c` | Continue the most recent conversation in the current directory |
| `autocode -p "task"` | Run a single non-interactive prompt with failover protection |
| `autocode [flags]` | Forward any standard Claude Code flags (e.g., `autocode --model opus`) |

`failover` is also installed as an alias for backwards compatibility.

### Managing Accounts

| Command | Behavior |
| :--- | :--- |
| `autocode add [name]` | Interactive wizard to create `~/.claude-<name>`, link shared state, generate a direct `<name>` shortcut, and log in |
| `autocode login [name]` | Run OAuth login for an account |
| `autocode logout [name]` | Log out of an account |
| `autocode status` | Show all registered accounts, plans, 5h/7d usage, reset timers, and the live execution queue |
| `autocode remove [name]` | Remove an account from the pool (with optional directory cleanup) |
| `autocode sync` | Manually synchronize symlinks and `.claude.json` metadata across profiles |

### Configuration

| Command | Behavior |
| :--- | :--- |
| `autocode config` | Print current priority order, auto-compact setting, and registered accounts |
| `autocode config priority A B C` | Set preferred account order (e.g., `autocode config priority work backup personal`) |
| `autocode config compact <mode>` | Set `--autocompact` mode: `auto`, `off`, or a token threshold (`150k`, `200k`, `400k`) |

Configuration is stored locally in `~/.autocode.json` (excluded from Git via `.gitignore`). See [`config/autocode.example.json`](config/autocode.example.json) for the starter schema.

---

## Adding a Second Account

```bash
autocode add backup
```

This will:
1. Create `~/.claude-backup` with its own isolated authentication directory.
2. Link `projects/`, `history.jsonl`, `file-history/`, `skills/`, `plugins/`, `channels/`, `settings.json`, `todos/`, and statusline scripts back to `~/.claude`.
3. Merge existing `projects`, `mcpServers`, `skillUsage`, and `githubRepoPaths` entries into `~/.claude-backup/.claude.json`.
4. Create direct launcher wrappers (`backup`, `backup.cmd`, `backup.ps1`) in `~/.local/bin` and add `backup` to `~/.autocode.json`.
5. Launch `claude auth login` for the new profile.

### Remote Browser Login

If you are authenticating an account on a headless machine or from another device:
1. Copy the OAuth URL printed by `claude auth login` and complete login in a browser.
2. Copy the final `http://localhost:<port>/callback?...` redirect URL from the browser address bar.
3. Run `curl "http://localhost:<port>/callback?..."` on the machine running `autocode login`.

---

## Shared vs. Isolated State

| Resource | Scope | Notes |
| :--- | :--- | :--- |
| `projects/` | Shared | Conversation transcripts and project directories |
| `history.jsonl` | Shared | Prompt/command history |
| `skills/`, `plugins/`, `channels/` | Shared | Custom tools, slash commands, and MCP channel plugins |
| `settings.json` | Shared | Theme, permissions, and statusline configuration |
| `mcpServers` & repo metadata | Merged | Synced across each profile's `.claude.json` |
| Auth credentials | Isolated | Stored separately per `CLAUDE_CONFIG_DIR` |

---

## Repository Layout

```text
AutoCode/
├── bin/
│   ├── autocode.py             # Core routing, state sync, and failover engine
│   ├── autocode                # macOS / Linux shell entrypoint
│   ├── autocode.cmd            # Windows CMD entrypoint
│   ├── autocode.ps1            # Windows PowerShell entrypoint
│   ├── failover*               # Compatibility wrappers
│   ├── claude-channels         # MCP channel plugin discovery helper
│   └── sync-claude-state       # Standalone profile state synchronizer
├── statusline/
│   ├── statusline.py           # Cross-platform statusline & quota tracker
│   └── statusline.sh           # Shell wrapper with jq fallback
├── config/
│   └── autocode.example.json   # Starter configuration template
├── install.sh                  # macOS / Linux installer
├── install.ps1                 # Windows PowerShell installer
├── uninstall.sh                # Uninstaller for macOS / Linux
├── LICENSE                     # MIT License
└── README.md
```

---

## Uninstalling

On macOS / Linux:

```bash
./uninstall.sh
```

This removes the installed scripts from `~/.local/bin` and optionally deletes `~/.autocode.json`, leaving your `~/.claude` transcripts and account directories intact.

---

## License

[MIT](LICENSE)
