[English](./README.md) | **简体中文**

<p align="center">
  <img src="./assets/readme/hero.zh-CN.svg" width="100%" alt="jc-mail-mcp — 支持单进程按账号代理分流与按需拉取的多账号邮箱 MCP 服务">
</p>

## 内置本地配置工作台（`jc-mail-mcp ui`）

<p align="center">
  <img src="./assets/readme/config-ui.png" width="100%" alt="jc-mail-mcp 本地网页配置界面实拍：展示全局只读开关、本机 7890 代理端口自动探测、163 直连与 Gmail SOCKS5 分流配置及 IMAP/SMTP 测试">
</p>

运行 `uv run jc-mail-mcp ui` 即可在本地浏览器打开配置台，无需手改 JSON：自动探测本机常见代理监听端口（`7890` / `7897` / `10808` 等）提供一键候选、内置常见邮箱授权码填写指引，并支持单账号实时测试 IMAP 与 SMTP 连通性。

---

## 为什么做 `jc-mail-mcp`

很多邮件 MCP 服务要么要求开启全局 TUN 代理，要么暴露三四十个细碎工具挤占智能体上下文。`jc-mail-mcp` 把多个邮箱收口到一个轻量进程中，供本机所有 AI Agent（通过 **Magpie** 或标准 `mcpServers`）共同调用：

- **免全局 TUN，单进程按账号分流**：每个账号独立配置 `proxy`（如 `socks5://127.0.0.1:7890`、`http://...` 或留空直连）。底层通过隔离的 `PySocks` socket 实现 `163 / QQ 直连` 与 `Gmail 走代理` 同进程共存、互不干扰。
- **云端留存、按需拉取**：本地不建全量邮件数据库。`list_emails` / `search_emails` 只取轻量信封摘要；`read_email` 按需清洗 HTML 正文并支持 `max_chars` 截断；`download_attachment` 仅在指定时落盘附件。
- **默认带安全护栏**：支持全局与单账号 `read_only` 只读锁；`send_email` 默认 `confirm=False` 仅返回预览，传 `confirm=True` 才真正发信；删除操作一律移入回收站（Trash），绝不物理 `EXPUNGE`。
- **真实邮箱兼容开箱即用**：自动为网易系邮箱（`163.com` / `126.com` / `yeah.net`）发送 RFC 2971 IMAP `ID` 并在搜索返回空结果时自动本地兜底匹配；支持 RFC 6154 `SPECIAL-USE`（`\Sent`、`\Trash`、`\Drafts`）与中英文文件夹映射；回复自动串联 `In-Reply-To` / `References` 并同步 `Save to Sent`；断线自动重连。

---

## 工作原理

<p align="center">
  <img src="./assets/readme/architecture.zh-CN.svg" width="100%" alt="jc-mail-mcp 架构图：本机 AI Agent 通过 Magpie 共用 7 个核心工具，底层按账号分流至直连 TCP Socket 或隔离 PySocks 隧道">
</p>

---

## 快速开始

### 1. 一句话让你的 AI Agent 帮你装好

复制下面这段提示词，直接发给你的 AI Agent（Antigravity、Claude Code、Codex、Cursor 等）：

```text
请帮我从 https://github.com/jytowels/jc-mail-mcp.git 安装并配置 jc-mail-mcp：
1. 将仓库克隆到本地合适目录（如 ~/jc-mail-mcp），并执行 `uv sync` 安装依赖。
2. 启动项目内置的本地网页配置工具（`uv run jc-mail-mcp ui`），把网页地址发给我，让我填写邮箱地址、客户端授权码 / App Password 以及各账号的代理配置，测试 IMAP/SMTP 连通性并保存到 `accounts.json`。
3. 将这个 `jc-mail` MCP 服务配置到我当前的 MCP 客户端中，并将环境变量 `JC_MAIL_CONFIG` 指向我的 `accounts.json` 路径。
4. 做一次简单的 stdio 冒烟验证，确认全部 7 个 MCP 工具（`list_accounts`、`list_emails`、`search_emails`、`read_email`、`download_attachment`、`send_email`、`manage_email`）可正常加载。
```

### 2. 手动安装与配置

1. **克隆仓库并安装依赖**（需要 Python 3.11+ 与 `uv`）：

   ```bash
   git clone https://github.com/jytowels/jc-mail-mcp.git
   cd jc-mail-mcp
   uv sync
   ```

2. **配置邮箱账号与按账号代理**：

   ```bash
   uv run jc-mail-mcp ui
   ```

   打开终端打印的 `http://127.0.0.1:<port>/?token=...` 地址，填写邮箱授权码 / App Password 与可选代理，点击 **「测试连接（IMAP + SMTP）」** 验证通过后保存至 `accounts.json`（也可将 [`accounts.example.json`](./accounts.example.json) 复制为 `accounts.json` 手动编辑）。

3. **运行单元测试**：

   ```bash
   uv run --no-sync pytest -v
   ```

### 3. 接入 MCP 客户端

**Magpie 网关（本机所有 Agent 共享一个配置）：**

```bash
magpie library mcp add jc-mail /path/to/jc-mail-mcp/.venv/bin/jc-mail-mcp env=JC_MAIL_CONFIG=/path/to/jc-mail-mcp/accounts.json timeout=30 call-timeout=60
```

*（Windows 下请将可执行文件路径替换为 `...\jc-mail-mcp\.venv\Scripts\jc-mail-mcp.exe`。）*

**通用 `mcpServers` JSON 配置（Claude Desktop / Cursor / 手动配置）：**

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

---

## 适用边界与安全说明

- **认证方式边界**：当前面向支持 IMAP/SMTP 与客户端授权码 / App Password 的邮箱（不包含 OAuth 2.0 网页授权流与后台常驻 `IMAP IDLE` 监听）。
- **本地配置页鉴权**：`jc-mail-mcp ui` 仅监听 `127.0.0.1` 随机空闲端口，并校验每次启动生成的 `?token=` 与 `X-Token` 请求头。
- **凭据隔离**：邮箱授权码仅保存在 `.gitignore` 忽略的 `accounts.json` 中，服务端支持热重载且绝不向 AI Agent 返回明文密码。
