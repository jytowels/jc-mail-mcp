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
* **MCP SDK**：`mcp>=2.0.0`（`MCPServer`）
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

## 三、实际目录结构

```text
e:\Agent\jc-mail-mcp\
├── DEV_PLAN.md              # 本开发规划与交接文档
├── README.md                # 英文自述（含 SVG 首屏/架构图、实拍 UI 截图与 AI Agent 安装提示词）
├── README.zh-CN.md          # 简体中文自述（含 SVG 首屏/架构图、实拍 UI 截图与 AI Agent 安装提示词）
├── assets/
│   └── readme/              # README 视觉素材（hero / hero.zh-CN / architecture / architecture.zh-CN / config-ui.png）
├── pyproject.toml           # uv 项目配置与依赖（v1.0.0）
├── uv.lock                  # 锁定依赖版本
├── accounts.example.json    # 配置模板（含 163 直连 + Gmail 代理示例，不含真实密码）
├── .gitignore               # 忽略 accounts.json / .env / __pycache__ / .venv
├── src/
│   └── jc_mail_mcp/
│       ├── __init__.py
│       ├── models.py        # Pydantic v2 数据模型
│       ├── config.py        # 配置加载、校验与代理 URL 解析
│       ├── config_ui.py     # 零依赖 oil-ui 正式版配置工作台，含本地代理端口自动探测与实时 IMAP/SMTP 耗时诊断
│       ├── providers/
│       │   ├── __init__.py
│       │   ├── base.py      # BaseMailProvider 抽象接口
│       │   ├── proxy.py     # 隔离式 PySocks Socket 与 IMAP/SMTP 子类
│       │   ├── mime_utils.py# MIME 解码、MUTF-7、HTML 清洗与附件净化
│       │   └── imap_smtp.py # ImapSmtpProvider（RFC 2971 ID、SPECIAL-USE、163 检索兜底）
│       ├── mail_core.py     # 核心业务调度层（配置热重载 + read_only 拦截）
│       └── server.py        # MCPServer 入口（7 个工具 + `ui` 子命令）
└── tests/                   # 单元测试套件（29 项全部通过）
```

---

## 四、TODO 演进路线（v1.0 之后）

1. **TODO 1：本地 Web 配置 UI（已完成 · 2026-12-07）**
   * 状态：`jc-mail-mcp ui` 正式版已落地并合入 `main`（基于 `oil-ui` 轻路径打造的零外部依赖单文件工作台），支持 `7890` / `7897` / `10808` 等本机代理端口并发自动探测、6 类邮箱预设与授权码指引、`elapsed_ms` 连通性耗时诊断及全局/单账号 `read_only` 安全锁。
   * 远期：后续仅在有大量非命令行用户需求时，再考虑桌面托盘壳（`PyWebView` / `Tauri`）或可选 `open_config_ui()` MCP 引导工具。
2. **TODO 2：OAuth 2.0 与特殊邮箱适配（v1.x / v2.0）**
   * 基于 `BaseMailProvider` 扩展需要 OAuth 2.0 或专用 REST API 的邮箱（如 Outlook / Microsoft 365 Graph API 等）。
3. **TODO 3：后台监听 / 定时分拣（按需开启）**
   * 复用 `mail_core.py`，外挂轻量 `IMAP IDLE` 监听或定时摘要推送模块，不侵入核心 MCP 服务。

---

## 五、当前验收状态与后续交接

> [!IMPORTANT]
> **当前进度**：v1.0 核心引擎 + 正式版 Web 配置 UI（`oil-ui` 零依赖版）+ 中英双语 README 视觉美化（`beautify-github-readme`）均已完成、实测通过并推送至 GitHub `main` 分支（`https://github.com/jytowels/jc-mail-mcp`）。

### 1. 已完成与实测通过项
- **公开仓库**：https://github.com/jytowels/jc-mail-mcp （`main` 分支，Public，全提交历史已核查不含 `accounts.json`）
- **单元测试**：`.venv\Scripts\pytest.exe -v` 共 **29 项全部通过**（含 `test_config_ui_proxy_detection_and_api_proxies` 本地端口探测与 API 测试）
- **正式版 Web 配置 UI（`jc-mail-mcp ui`）**：[`config_ui.py`](src/jc_mail_mcp/config_ui.py) 已升级为零前端构建依赖的单文件控制台，仅绑定 `127.0.0.1:0`、校验 `?token=` 与 `X-Token`，支持 `GET /api/proxies` 端口探测、6 种预设与 `elapsed_ms` 测试耗时反馈；`shoot.mjs` 桌面端（`1440×900`）与移动端（`390×844`）零控制台错误、零溢出、零 Lint 警告。
- **双语 README 视觉美化**：已完成 [`README.md`](README.md) 与 [`README.zh-CN.md`](README.zh-CN.md) 全文重构，配套项目原生矢量图（`assets/readme/hero*.svg`、`architecture*.svg`）及脱敏实拍截图（`assets/readme/config-ui.png`），均已通过 `audit_readme.py` 与 `900px` 浅/深色、`360px` 窄屏视觉检查。
- **Magpie 已接入**：`jc-mail` 已通过 `magpie library mcp add` 注册并完成重载分发至本机多 Agent。
- **双邮箱真机互测**：`163`（直连）↔ `Gmail`（`socks5://127.0.0.1:7890`）收信、检索、HTML 清洗读信、互发与回复串线（`In-Reply-To`）、`Save to Sent`、已读/未读/软删除全链路实测通过。
- **真实服务端兼容加固**：
  - 网易系邮箱自动发送 RFC 2971 IMAP `ID`；
  - `163` 对关键词 `UID SEARCH` 静默返回 `('OK', [b''])` 时自动降级本地头匹配；
  - 兼容部分 IMAP 服务器将 `FLAGS` 放在 `BODY` literal 之后返回的响应格式；
  - `display_name` 空白与占位符归一化，避免发件人出现 `"Your Name"`。

### 2. Windows 开发与调试注意事项
- 当 Magpie 后台正在运行 `jc-mail` 时，`.venv\Scripts\jc-mail-mcp.exe` 会被进程占用，直接跑 `uv run pytest` 可能在重建可执行文件时报错；请使用 `.venv\Scripts\pytest.exe -v`（或 `uv run --no-sync pytest -v`）运行测试。
- 修改源码后如需让 Magpie 中的 `jc-mail` 立即加载最新代码，可执行：`magpie library mcp off jc-mail; magpie library mcp on jc-mail`。
- 严禁提交本地 `accounts.json`（已由 `.gitignore` 忽略）。
