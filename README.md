# jc-mail-mcp

面向本机多 Agent 共用、由 **Magpie 网关统一管理**的极简多账号 Email MCP Server。

## 核心特性

- **单进程按账号代理分流（免 TUN）**：每个账号可独立配置 `proxy`（如 `socks5://127.0.0.1:7890`、`http://...` 或 `null` 直连），底层通过 `PySocks` 独立 socket 实现 `163 直连` + `Gmail 走代理` 互不干扰。
- **云端留存、按需拉取**：列表/检索仅返回轻量信封元数据；读信按 `UID` 实时拉取、清洗 HTML 为纯文本并支持 `max_chars` 截断；附件元信息先看、按需落盘。
- **上下文极度克制**：仅暴露 7 个高内聚工具：
  1. `list_accounts`
  2. `list_emails`
  3. `search_emails`
  4. `read_email`
  5. `download_attachment`
  6. `send_email`（支持 `confirm=True` 二次确认、reply 串线与自动 `Save to Sent`）
  7. `manage_email`（仅支持 `mark_read` / `mark_unread` / `trash` 软删除）
- **安全门控与兼容性**：支持全局或账号级 `read_only` 开关；自动发送 163/网易 IMAP `ID`；支持 RFC 6154 `SPECIAL-USE`（`\Sent`、`\Trash`、`\Drafts`）与中文文件夹兜底映射；断线自动重连。

## 快速开始

### 1. 安装依赖

```bash
uv sync --python 3.13
```

### 2. 配置邮箱账号

复制模板生成本地配置文件（**严禁将 `accounts.json` 提交到 Git**）：

```bash
copy accounts.example.json accounts.json
```

按需修改 `accounts.json`：
- **163 邮箱**：填入邮箱地址与客户端授权码，`proxy` 设为 `null` 直连。
- **Gmail**：填入 Gmail 地址与 App Password，`proxy` 可填本地代理（例如 `"socks5://127.0.0.1:7890"`，端口请按你的代理软件实际端口填写）。

### 3. 运行测试

```bash
uv run --python 3.13 pytest -v
```

## 接入 Magpie 网关

在 Magpie 的 MCP 配置中挂载单个服务即可（所有 Agent 共用同一服务，通过 `account` 参数切换邮箱）：

```json
{
  "mcpServers": {
    "jc-mail": {
      "command": "uv",
      "args": [
        "--directory",
        "E:/Agent/jc-mail-mcp",
        "run",
        "--python",
        "3.13",
        "jc-mail-mcp"
      ],
      "env": {
        "JC_MAIL_CONFIG": "E:/Agent/jc-mail-mcp/accounts.json"
      }
    }
  }
}
```
