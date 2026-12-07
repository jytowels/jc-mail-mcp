**English** | [简体中文](./README.zh-CN.md)

<p align="center">
  <img src="./assets/readme/hero.svg" width="100%" alt="jc-mail-mcp — Multi-account Email MCP Server with per-account proxy routing without global TUN, 7 cohesive tools, and read-only safety gates">
</p>

## Built-In Local Config Console (`jc-mail-mcp ui`)

<p align="center">
  <img src="./assets/readme/config-ui.png" width="100%" alt="jc-mail-mcp local web configuration UI showing global read-only protection, detected local proxy port 7890, per-account direct vs SOCKS5 routing, and IMAP/SMTP connectivity testing">
</p>

Run `uv run jc-mail-mcp ui` to manage multiple mailboxes in your browser on `127.0.0.1` without hand-editing JSON: it probes common local proxy ports (`7890`, `7897`, `10808`, etc.) as one-click suggestions, guides client authorization code / App Password setup, and tests live IMAP + SMTP connectivity per account.

---

## Why `jc-mail-mcp`

Most email MCP servers either assume a global TUN VPN or expose dozens of granular tools that bloat your agent's context window. `jc-mail-mcp` keeps one lightweight process shared across all local AI agents (via **Magpie** or standard `mcpServers`):

- **Per-Account Proxy Routing Without Global TUN**: Each account sets its own optional `proxy` (`socks5://127.0.0.1:7890`, `http://...`, or `null` for direct). Isolated `PySocks` sockets let domestic accounts (`163` / `QQ`) connect directly while overseas accounts (`Gmail`) tunnel through a local proxy in the same process.
- **Cloud-Only & On-Demand Fetching**: No local mail database. `list_emails` and `search_emails` pull lightweight envelope metadata only; `read_email` cleans HTML into plain text with `max_chars` truncation; `download_attachment` saves files only when requested.
- **Safety Gates by Default**: Supports global and per-account `read_only` mode; `send_email` defaults to `confirm=False` (preview only) until explicitly sent with `confirm=True`; deletions only move messages to Trash (never permanent `EXPUNGE`).
- **Real-World IMAP Compatibility**: Auto-sends RFC 2971 IMAP `ID` for NetEase (`163.com` / `126.com` / `yeah.net`) with local fallback when server-side search returns empty, resolves RFC 6154 `SPECIAL-USE` (`\Sent`, `\Trash`, `\Drafts`) with Chinese/Gmail folder fallbacks, threads replies (`In-Reply-To` / `References`) with automatic `Save to Sent`, and reconnects on idle drops.

---

## How It Works

<p align="center">
  <img src="./assets/readme/architecture.svg" width="100%" alt="Architecture diagram: Local AI Agents via Magpie call 7 cohesive tools in jc-mail-mcp Core, routing accounts independently over Direct TCP Sockets or Isolated PySocks Tunnels">
</p>

---

## Quick Start

### 1. One-Prompt AI Agent Setup

Copy and send the prompt below to your AI Agent (Antigravity, Claude Code, Codex, Cursor, etc.):

```text
Please help me install and configure jc-mail-mcp from https://github.com/jytowels/jc-mail-mcp.git:
1. Clone the repository into a local directory (e.g., ~/jc-mail-mcp) and run `uv sync`.
2. Start the built-in local configuration web UI (`uv run jc-mail-mcp ui`) and give me the browser link so I can fill in my email addresses, client authorization codes / App Passwords, and per-account proxy settings, test IMAP/SMTP connectivity, and save to `accounts.json`.
3. Register this single `jc-mail` MCP server in my MCP client configuration, setting `JC_MAIL_CONFIG` to my `accounts.json` path.
4. Run a quick stdio smoke test to verify that all 7 MCP tools (`list_accounts`, `list_emails`, `search_emails`, `read_email`, `download_attachment`, `send_email`, `manage_email`) load cleanly.
```

### 2. Manual Setup

1. **Clone & install dependencies** (Python 3.11+ and `uv`):

   ```bash
   git clone https://github.com/jytowels/jc-mail-mcp.git
   cd jc-mail-mcp
   uv sync
   ```

2. **Configure accounts & per-account proxies**:

   ```bash
   uv run jc-mail-mcp ui
   ```

   Open the printed `http://127.0.0.1:<port>/?token=...` link, enter your client auth code / App Password and optional proxy, click **测试连接 (IMAP + SMTP)**, and save to `accounts.json` (or copy [`accounts.example.json`](./accounts.example.json) to `accounts.json` and edit manually).

3. **Run unit tests**:

   ```bash
   uv run --no-sync pytest -v
   ```

### 3. Connect Your MCP Client

**Magpie (Shared Across All Local Agents):**

```bash
magpie library mcp add jc-mail /path/to/jc-mail-mcp/.venv/bin/jc-mail-mcp env=JC_MAIL_CONFIG=/path/to/jc-mail-mcp/accounts.json timeout=30 call-timeout=60
```

*(On Windows, point to `...\jc-mail-mcp\.venv\Scripts\jc-mail-mcp.exe`.)*

**Standard `mcpServers` JSON (Claude Desktop / Cursor / Manual Config):**

```json
{
  "mcpServers": {
    "jc-mail": {
      "command": "uv",
      "args": [
        "--directory",
        "/path/to/jc-mail-mcp",
        "run",
        "jc-mail-mcp"
      ],
      "env": {
        "JC_MAIL_CONFIG": "/path/to/jc-mail-mcp/accounts.json"
      }
    }
  }
}
```

---

## Tools Overview (7 Tools)

| Tool | Purpose |
| :--- | :--- |
| `list_accounts()` | List configured accounts with `read_only` and proxy status (never returns secrets) |
| `list_emails(account, folder="INBOX", limit=10, unread_only=False)` | Fetch lightweight email envelope summaries |
| `search_emails(account, query, folder="INBOX", limit=10)` | Search by sender, subject, or keyword |
| `read_email(account, uid, folder="INBOX", max_chars=8000)` | Fetch cleaned plain-text body and attachment metadata |
| `download_attachment(account, uid, filename, save_dir, folder="INBOX")` | Save a specific attachment to disk on demand |
| `send_email(account, to, subject, body, reply_to_uid=None, folder="INBOX", cc=None, confirm=False)` | Preview (`confirm=False`) or send/reply via SMTP with `Save to Sent` (`confirm=True`) |
| `manage_email(account, uid, action="mark_read" \| "mark_unread" \| "trash", folder="INBOX")` | Mark read/unread or soft-delete to Trash |

---

## Scope & Security Notes

- **Authentication scope**: Targets standard IMAP/SMTP mailboxes using client authorization codes or App Passwords (does not include OAuth 2.0 browser flows or a background `IMAP IDLE` daemon).
- **Local UI isolation**: `jc-mail-mcp ui` binds exclusively to `127.0.0.1` on an ephemeral port and enforces a per-session random `?token=` and `X-Token` API header.
- **Credential isolation**: Keep secrets inside `accounts.json`, which is ignored by `.gitignore` and hot-reloaded by the MCP server without exposing passwords to AI agents.
