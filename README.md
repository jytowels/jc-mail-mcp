**English** | [简体中文](./README.zh-CN.md)

# jc-mail-mcp

A lightweight, multi-account Email MCP Server designed for shared local use across multiple AI Agents (via **Magpie** or any MCP client), featuring **per-account proxy routing without global TUN** and **on-demand cloud fetching**.

## Key Features

- **Per-Account Proxy Routing (No TUN Required)**: Configure an optional `proxy` per account (e.g. `socks5://127.0.0.1:7890`, `http://...`, or `null` for direct connection). Isolated `PySocks` sockets allow direct accounts (like 163/QQ) and proxied accounts (like Gmail) to coexist cleanly in a single process.
- **Cloud-Only & On-Demand**: No local email database. `list_emails` and `search_emails` fetch lightweight envelope metadata only; `read_email` cleans HTML into readable text with `max_chars` truncation; `download_attachment` saves files on demand.
- **Context-Friendly (7 Tools Only)**: Exposes just 7 cohesive tools so it never bloats your Agent's context window.
- **Safety Gates**: Supports global and per-account `read_only` mode, requires `confirm=True` for `send_email` (default `confirm=False` returns a preview), and soft-deletes to Trash only (never permanent `EXPUNGE` deletion).
- **Compatibility Built-In**: Auto-sends RFC 2971 IMAP `ID` for NetEase (`163.com` / `126.com` / `yeah.net`), resolves RFC 6154 `SPECIAL-USE` (`\Sent`, `\Trash`, `\Drafts`) with Chinese/Gmail folder fallbacks, threads replies (`In-Reply-To` / `References`) with automatic `Save to Sent`, and reconnects automatically on idle drops.
- **Built-In Local Config UI**: Run `jc-mail-mcp ui` to fill auth codes / App Passwords, set per-account proxies, and test IMAP/SMTP connectivity in your browser.

---

## Quick Start

### 1. Let Your AI Agent Install It for You

Copy and send the prompt below to your AI Agent (Antigravity, Claude Code, Codex, Cursor, etc.):

```text
Please help me install and configure jc-mail-mcp from https://github.com/jytowels/jc-mail-mcp.git:
1. Clone the repository into a local directory (e.g., ~/jc-mail-mcp or E:\Agent\jc-mail-mcp) and run `uv sync`.
2. Start the built-in local configuration web UI (`uv run jc-mail-mcp ui`) and give me the browser link so I can fill in my email addresses, auth codes / App Passwords, and per-account proxy settings, test IMAP/SMTP connectivity, and save to `accounts.json`. Make sure `accounts.json` stays git-ignored and is never committed.
3. Register this single `jc-mail` MCP server into Magpie (using `magpie library mcp add`) if Magpie is installed, or into my MCP client configuration, with `JC_MAIL_CONFIG` pointing to my `accounts.json`.
4. Run a quick stdio smoke test to verify that all 7 MCP tools (`list_accounts`, `list_emails`, `search_emails`, `read_email`, `download_attachment`, `send_email`, `manage_email`) load cleanly.
```

### 2. Manual Installation

1. **Clone & install dependencies** (Python 3.11+ and `uv`):

   ```bash
   git clone https://github.com/jytowels/jc-mail-mcp.git
   cd jc-mail-mcp
   uv sync
   ```

2. **Configure accounts & proxies** (choose either option):
   - **Option A — Local Web UI (Recommended)**:

     ```bash
     uv run jc-mail-mcp ui
     ```

     Open the printed `http://127.0.0.1:<port>/?token=...` URL, enter your 163 auth code / Gmail App Password and optional proxy, click **Test Connection**, and save to `accounts.json`.
   - **Option B — Edit JSON directly**:

     Copy [`accounts.example.json`](./accounts.example.json) to `accounts.json` and fill in your credentials (`accounts.json` is ignored by `.gitignore`).

3. **Run unit tests**:

   ```bash
   uv run pytest -v
   ```

---

## MCP Integration

### Magpie (Shared Across All Local Agents)

```bash
magpie library mcp add jc-mail /path/to/jc-mail-mcp/.venv/bin/jc-mail-mcp env=JC_MAIL_CONFIG=/path/to/jc-mail-mcp/accounts.json timeout=30 call-timeout=60
```

*(On Windows, point to `...\jc-mail-mcp\.venv\Scripts\jc-mail-mcp.exe`.)*

### Standard `mcpServers` JSON (Claude Desktop / Cursor / Magpie Manual Config)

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
