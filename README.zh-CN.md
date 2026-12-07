[English](./README.md) | **简体中文**

# jc-mail-mcp

面向本机多 Agent 共用、可由 **Magpie 网关统一管理**的极简多账号 Email MCP Server，主打 **「免 TUN 按账号代理分流」** 与 **「云端留存按需拉取」**。

## 核心特性

- **单进程按账号代理分流（免 TUN）**：每个账号可独立配置 `proxy`（如 `socks5://127.0.0.1:7890`、`http://...` 或 `null` 直连）。底层通过独立 `PySocks` socket 实现 `163/QQ 直连` 与 `Gmail 走代理` 在同一进程内互不干扰。
- **云端留存、按需拉取**：本地不建全量邮件数据库。`list_emails` / `search_emails` 仅拉取轻量信封元数据；`read_email` 按 `UID` 实时拉取、清洗 HTML 为纯文本并支持 `max_chars` 截断；`download_attachment` 按需落盘附件。
- **上下文极度克制（仅 7 个工具）**：高内聚工具集，避免数十个细碎工具挤占各个 Agent 的上下文窗口。
- **安全门控**：支持全局及账号级 `read_only` 只读开关；`send_email` 默认 `confirm=False` 仅返回预览，传 `confirm=True` 才真正发信；删信仅支持软删除（移入回收站 Trash），绝不物理永久删除。
- **开箱兼容性**：自动为网易系邮箱（`163.com` / `126.com` / `yeah.net`）发送 RFC 2971 IMAP `ID`；支持 RFC 6154 `SPECIAL-USE`（`\Sent`、`\Trash`、`\Drafts`）与中英文文件夹兜底映射；回复自动携带 `In-Reply-To` / `References` 串线并同步 `Save to Sent`；空闲断线自动重连。
- **内置本地配置网页**：运行 `jc-mail-mcp ui` 即可在浏览器中填写授权码、设置代理并一键测试 IMAP/SMTP 连通性。

---

## 快速开始

### 1. 让你的 AI Agent 帮你安装

复制下面这段提示词，直接发给你的 AI Agent（Antigravity、Claude Code、Codex、Cursor 等）：

```text
请帮我从 https://github.com/jytowels/jc-mail-mcp.git 安装并配置 jc-mail-mcp：
1. 将仓库克隆到本地合适目录，并执行 `uv sync` 安装依赖。
2. 启动项目内置的本地网页配置工具（`uv run jc-mail-mcp ui`），把网页地址发给我，让我填写邮箱地址、客户端授权码 / App Password 以及各账号的代理配置，测试 IMAP/SMTP 连通性并保存到 `accounts.json`（务必确保 `accounts.json` 处于 `.gitignore` 忽略状态，绝不提交到 Git）。
3. 如果本机安装了 Magpie，请通过 `magpie library mcp add` 将这单个 `jc-mail` MCP 服务直接注册进 Magpie（否则帮我配置到当前 MCP 客户端），并将环境变量 `JC_MAIL_CONFIG` 指向我的 `accounts.json`。
4. 做一次简单的 stdio 冒烟验证，确认全部 7 个 MCP 工具（`list_accounts`、`list_emails`、`search_emails`、`read_email`、`download_attachment`、`send_email`、`manage_email`）可正常加载。
```

### 2. 手动安装

1. **克隆仓库并安装依赖**（需要 Python 3.11+ 与 `uv`）：

   ```bash
   git clone https://github.com/jytowels/jc-mail-mcp.git
   cd jc-mail-mcp
   uv sync
   ```

2. **配置邮箱账号与代理**（二选一）：
   - **方式 A — 本地网页配置（推荐）**：

     ```bash
     uv run jc-mail-mcp ui
     ```

     打开控制台打印的 `http://127.0.0.1:<port>/?token=...` 页面，填写 163 授权码 / Gmail App Password 与可选代理，点击 **「测试连接」** 后保存至 `accounts.json`。
   - **方式 B — 手动编辑 JSON**：

     将 [`accounts.example.json`](./accounts.example.json) 复制为 `accounts.json` 并填入你的邮箱凭据（`accounts.json` 已被 `.gitignore` 忽略）。

3. **运行单元测试**：

   ```bash
   uv run pytest -v
   ```

---

## MCP 接入配置

### Magpie 网关（本机所有 Agent 共享）

```bash
magpie library mcp add jc-mail /path/to/jc-mail-mcp/.venv/bin/jc-mail-mcp env=JC_MAIL_CONFIG=/path/to/jc-mail-mcp/accounts.json timeout=30 call-timeout=60
```

*（Windows 下请将可执行文件路径替换为 `...\jc-mail-mcp\.venv\Scripts\jc-mail-mcp.exe`。）*

### 通用 `mcpServers` JSON 配置（Claude Desktop / Cursor / Magpie 手动配置）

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

## 工具一览（7 个高内聚工具）

| 工具名称 | 功能说明 |
| :--- | :--- |
| `list_accounts()` | 列出已配置邮箱账号及 `read_only` / 代理状态（绝不返回密码） |
| `list_emails(account, folder="INBOX", limit=10, unread_only=False)` | 拉取轻量邮件摘要列表 |
| `search_emails(account, query, folder="INBOX", limit=10)` | 按发件人、主题或关键词检索邮件 |
| `read_email(account, uid, folder="INBOX", max_chars=8000)` | 读取清洗后的纯文本正文与附件元信息 |
| `download_attachment(account, uid, filename, save_dir, folder="INBOX")` | 按需将指定附件保存到本地目录 |
| `send_email(account, to, subject, body, reply_to_uid=None, folder="INBOX", cc=None, confirm=False)` | 预览（`confirm=False`）或发送/回复邮件并写入已发送（`confirm=True`） |
| `manage_email(account, uid, action="mark_read" \| "mark_unread" \| "trash", folder="INBOX")` | 标记已读/未读或移入回收站（软删除） |
