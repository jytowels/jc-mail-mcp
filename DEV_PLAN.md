# jc-mail-mcp 开发规划与架构文档

> **项目定位**：面向本机多 Agent 共用、由 **Magpie 网关统一管理**的极简多账号 Email MCP Server。主打「免 TUN 按账号代理分流」「上下文克制」「云端留存按需拉取」「纯正轻量」。

---

## 一、核心设计原则

1. **Magpie 单一收口**：只暴露 **1 个 MCP 服务**给 Magpie，本机所有 Agent（Antigravity、Claude Code、Codex、DSH 等）共用同一组工具，通过 `account` 参数切换邮箱（如 `163`、`gmail`、`icloud`）。
2. **免 TUN 按账号代理分流（核心差异化能力）**：
   * 不要求用户开启全局 TUN 代理。
   * 配置文件中为每个账号提供独立的 `proxy` 可选字段（如 `"socks5://127.0.0.1:7890"`、`http://...` 或 `null`）。
   * 模板中可给出大众常见默认端口（如 `7890`）作示例，**绝不写死在代码里**，支持用户随时留空直连或自由修改。
   * 通过底层 socket 代理（`PySocks`）实现单进程内 `163 直连` + `Gmail 走代理` 互不干扰。
3. **云端留存、按需拉取**：
   * 所有邮件原件和附件全部保留在邮箱服务器，本地不建全量邮件数据库。
   * 列表/检索仅拉取轻量信封元数据（`UID`、发件人、主题、时间、未读标记、是否有附件）。
   * 只有明确指定 `UID` 时才实时拉取正文并清洗为纯文本；只有明确要求下载附件时才落盘到指定路径。
4. **上下文极度克制**：
   * 仅暴露 **6–7 个高内聚 MCP 工具**，避免 40+ 细碎工具撑爆各个 Agent 的上下文窗口。
5. **架构解耦，为后续迭代留空间**：
   * 核心邮箱引擎（`mail_core`）与 MCP 协议层（`mcp_server`）完全分离。
   * 抽象 `BaseMailProvider` 接口，方便未来扩展非标准 IMAP 邮箱。

---

## 二、v1.0 范围与功能拆解

### 1. 技术栈选型
* **语言与包管理**：Python 3.11+（`uv` 管理依赖与运行环境）
* **MCP SDK**：`mcp`（`FastMCP`）
* **协议与网络**：标准库 `imaplib` / `smtplib` / `email` + `PySocks`（支持 SOCKS5 / HTTP 代理）
* **正文清洗**：`beautifulsoup4` / `html2text`（将 HTML 邮件转为干净纯文本/Markdown）

### 2. v1.0 核心特性（吸收社区 P1 精华）
1. **软删除与写操作安全门控**：
   * 绝不提供物理永久删除（`EXPUNGE`），删除操作一律转为「移入回收站（Trash）」。
   * 支持全局或账号级 `read_only` 开关；发信工具支持安全确认约束。
2. **文件夹 `SPECIAL-USE` 自动映射**：
   * 连接后通过 IMAP `LIST` 自动识别 `\Sent`、`\Trash`、`\Drafts` 标记，并内置 163 / Gmail 常见文件夹兜底映射，避免“已发送/回收站不存在”报错。
3. **会话串联（Threading）+ `Save to Sent`**：
   * 回复邮件时自动携带原邮件的 `Message-ID`、`In-Reply-To` 与 `References` 头，确保网页端自动归入同一对话串。
   * SMTP 发信成功后自动通过 IMAP `APPEND` 同步写入“已发送”文件夹。
4. **列表/正文分离 + 长度截断保护**：
   * 列表接口绝不返回正文；读信接口自动清洗 HTML 噪音并支持 `max_chars` 截断，防止单封长邮件打爆上下文。
5. **附件“元信息先看、按需落盘”**：
   * 读信只返回附件名、大小、MIME 类型；通过独立工具按需保存到指定本地路径。
6. **凭据隔离 + 断线自动重连**：
   * 账号与代理配置独立存放在 `accounts.json`（或 `config.toml`），与源码彻底隔离。
   * 每次工具调用自动处理超时与断线重连（IMAP 授权码/App Password 无登录态过期问题，只需处理 TCP 空闲断开）。

### 3. v1.0 MCP 工具清单（7 个高内聚工具）
1. `list_accounts()`：列出已配置邮箱账号及只读/代理状态（不返回密码）。
2. `list_emails(account, folder="INBOX", limit=10, unread_only=False)`：拉取轻量邮件摘要列表。
3. `search_emails(account, query, folder="INBOX", limit=10)`：按发件人/主题/关键词检索。
4. `read_email(account, uid, folder="INBOX", max_chars=8000)`：读取清洗后的正文与附件元信息。
5. `download_attachment(account, uid, filename, save_dir, folder="INBOX")`：按需保存指定附件到本地。
6. `send_email(account, to, subject, body, reply_to_uid=None, folder="INBOX")`：发送或回复邮件（自动串线并写入已发送）。
7. `manage_email(account, uid, action="mark_read" | "mark_unread" | "trash", folder="INBOX")`：标记已读/未读或移入回收站。

### 4. v1.0 明确**不做**的内容
* 不做 OAuth 2.0 鉴权流程（v1.0 仅通过 IMAP/SMTP + 163 授权码 / Gmail App Password 接入，保持轻量）。
* 不做图形 Web UI（先跑通 v1.0 核心功能）。
* 不做后台常驻监听（`IMAP IDLE`）与定时巡检。

---

## 三、建议目录结构

```text
e:\Agent\jc-mail-mcp\
├── DEV_PLAN.md              # 本开发规划文档
├── README.md                # 使用说明与 Magpie 接入配置示例
├── pyproject.toml           # uv 项目配置与依赖
├── accounts.example.json    # 配置模板（含 163 直连 + Gmail 代理示例，不含真实密码）
├── .gitignore               # 必须忽略 accounts.json / .env / __pycache__ / .venv
└── src/
    └── jc_mail_mcp/
        ├── __init__.py
        ├── config.py        # 配置加载与校验（预留 UI/加密扩展）
        ├── providers/
        │   ├── base.py      # BaseMailProvider 抽象接口（为未来 OAuth2/特殊邮箱留空间）
        │   └── imap_smtp.py # ImapSmtpProvider（含 PySocks 分流、SPECIAL-USE 映射、MIME 清洗）
        ├── mail_core.py     # 核心业务调度层（与 MCP 解耦，供未来后台/UI复用）
        └── server.py        # FastMCP 入口（仅暴露精简工具并挂载到 Magpie）
```

---

## 四、TODO 演进路线（v1.0 之后）

1. **TODO 1：本地 Web 配置 UI（v1.x）**
   * 目标：面向大众用户，无需手动编辑 JSON，也不用记 `127.0.0.1` 地址。
   * 交互：提供 `jc-mail-mcp ui` 命令与可选 MCP 引导工具 `open_config_ui()`，动态分配空闲端口并自动唤起系统默认浏览器完成配置、连接测试与代理端口设置。
   * 远期：仅在有大量小白用户刚需时，再考虑用 `PyWebView` / `Tauri` 打包带系统托盘的桌面版（以及可选的 Magpie/Antigravity 侧边栏 UI）。
2. **TODO 2：OAuth 2.0 与特殊邮箱适配（v1.x / v2.0）**
   * 基于 `BaseMailProvider` 扩展需要 OAuth 2.0 或专用 REST API 的邮箱（如 Outlook / Microsoft 365 Graph API 等）。
3. **TODO 3：后台监听 / 定时分拣（按需开启）**
   * 复用 `mail_core.py`，外挂轻量 `IMAP IDLE` 监听或定时摘要推送模块，不侵入核心 MCP 服务。

---

## 五、下一个对话交接事项（Git & GitHub + v1.0 开发）

> [!IMPORTANT]
> **Git / GitHub 状态提醒**：
> 目前 **GitHub 在 Antigravity 中尚未接入**，本项目文件夹也**尚未初始化 Git 仓库**。
> 请在**下一个对话**中按以下顺序处理：
> 1. **初始化 Git 与接入 GitHub**：在 `e:\Agent\jc-mail-mcp` 执行 `git init`、创建 `.gitignore`（严禁提交真实 `accounts.json` 凭据），并完成 Antigravity 的 GitHub 接入与远程仓库创建/同步。
> 2. **完成 v1.0 编码与单元测试**：按本文档第二、三节实现 `jc-mail-mcp` 核心代码。
> 3. **接入 Magpie 网关实测**：在 Magpie 中挂载 `jc-mail-mcp`，分别验证 **163 直连** 与 **Gmail 走本地代理** 的收、搜、读、发、删全链路。
