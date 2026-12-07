"""Simple local web UI for configuring jc-mail-mcp accounts and proxies."""

from __future__ import annotations

import hmac
import json
import os
import secrets
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from pydantic import ValidationError

from jc_mail_mcp.config import AccountConfig, AppConfig
from jc_mail_mcp.providers.imap_smtp import (
    _DEFAULT_IMAP_ID,
    _NETEASE_DOMAINS,
    _format_imap_id_arg,
)
from jc_mail_mcp.providers.proxy import (
    ProxiedIMAP4,
    ProxiedIMAP4_SSL,
    ProxiedSMTP,
    ProxiedSMTP_SSL,
)

_HTML_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>jc-mail-mcp 账号与代理配置</title>
  <style>
    body { font-family: system-ui, -apple-system, sans-serif; max-width: 860px; margin: 24px auto; padding: 0 16px; line-height: 1.5; color: #222; }
    h1 { font-size: 20px; margin-bottom: 6px; }
    .muted { color: #666; font-size: 13px; }
    .box { border: 1px solid #ccc; border-radius: 6px; padding: 14px; margin: 14px 0; background: #fafafa; }
    .card { border: 1px solid #bbb; border-radius: 6px; padding: 14px; margin: 14px 0; background: #fff; }
    .card-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; gap: 8px; flex-wrap: wrap; }
    .row { display: grid; grid-template-columns: 160px 1fr; gap: 8px; align-items: center; margin: 8px 0; }
    .inline { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
    input[type="text"], input[type="password"], input[type="number"], select {
      padding: 6px 8px; border: 1px solid #bbb; border-radius: 4px; font-size: 14px; min-width: 240px; flex: 1;
    }
    button { padding: 6px 12px; border: 1px solid #999; border-radius: 4px; background: #f3f3f3; cursor: pointer; font-size: 13px; }
    button:hover { background: #e6e6e6; }
    button.primary { background: #1f6feb; color: #fff; border-color: #1f6feb; }
    button.primary:hover { background: #1558c0; }
    button.danger { color: #b42318; border-color: #e5a5a0; background: #fff5f5; }
    .status { margin-top: 8px; padding: 8px 10px; border-radius: 4px; font-size: 13px; white-space: pre-wrap; }
    .ok { background: #eaf7ee; border: 1px solid #9bd4ae; color: #145a32; }
    .err { background: #fdecec; border: 1px solid #f2a7a7; color: #8c1d18; }
    .info { background: #eef4ff; border: 1px solid #b3ccf5; color: #1b4388; }
    details { margin-top: 10px; border-top: 1px dashed #ddd; padding-top: 8px; }
    summary { cursor: pointer; font-size: 13px; color: #444; }
    .actions { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin: 18px 0; }
  </style>
</head>
<body>
  <h1>jc-mail-mcp 邮箱授权码 &amp; 代理配置</h1>
  <div class="muted">配置文件：<code id="cfg-path">加载中...</code></div>

  <div class="box">
    <div class="row">
      <label for="global-readonly">全局只读模式</label>
      <label class="inline"><input id="global-readonly" type="checkbox" /> 禁止所有账号发信与删改邮件（read_only）</label>
    </div>
    <div class="row">
      <label for="default-timeout">默认超时（秒）</label>
      <input id="default-timeout" type="number" min="1" max="300" value="30" />
    </div>
    <div class="row">
      <label>新增账号</label>
      <div class="inline">
        <select id="preset-select">
          <option value="163">163 邮箱（直连）</option>
          <option value="gmail">Gmail（代理）</option>
          <option value="qq">QQ 邮箱（直连）</option>
          <option value="icloud">iCloud（按需代理）</option>
          <option value="custom">自定义 IMAP/SMTP</option>
        </select>
        <button type="button" onclick="addPresetAccount()">+ 添加账号</button>
      </div>
    </div>
  </div>

  <div id="accounts-container"></div>

  <div class="actions">
    <button type="button" class="primary" onclick="saveConfig()">保存配置到 accounts.json</button>
    <button type="button" onclick="shutdownServer()">关闭配置服务</button>
  </div>
  <div id="global-status"></div>

  <script>
    const TOKEN = __TOKEN_JSON__;
    const PRESETS = {
      "163": {
        key: "163",
        imap_host: "imap.163.com", imap_port: 993, imap_ssl: true,
        smtp_host: "smtp.163.com", smtp_port: 465, smtp_ssl: true,
        proxy: ""
      },
      "gmail": {
        key: "gmail",
        imap_host: "imap.gmail.com", imap_port: 993, imap_ssl: true,
        smtp_host: "smtp.gmail.com", smtp_port: 465, smtp_ssl: true,
        proxy: "socks5://127.0.0.1:7890"
      },
      "qq": {
        key: "qq",
        imap_host: "imap.qq.com", imap_port: 993, imap_ssl: true,
        smtp_host: "smtp.qq.com", smtp_port: 465, smtp_ssl: true,
        proxy: ""
      },
      "icloud": {
        key: "icloud",
        imap_host: "imap.mail.me.com", imap_port: 993, imap_ssl: true,
        smtp_host: "smtp.mail.me.com", smtp_port: 587, smtp_ssl: false,
        proxy: ""
      },
      "custom": {
        key: "mail",
        imap_host: "", imap_port: 993, imap_ssl: true,
        smtp_host: "", smtp_port: 465, smtp_ssl: true,
        proxy: ""
      }
    };

    let state = { read_only: false, default_timeout: 30, accounts: [] };

    async function apiFetch(path, options = {}) {
      const headers = Object.assign({ "X-Token": TOKEN }, options.headers || {});
      if (options.body && !headers["Content-Type"]) {
        headers["Content-Type"] = "application/json";
      }
      const res = await fetch(path, Object.assign({}, options, { headers }));
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.error || ("HTTP " + res.status));
      }
      return data;
    }

    function setGlobalStatus(msg, cls = "info") {
      const el = document.getElementById("global-status");
      el.className = "status " + cls;
      el.textContent = msg;
    }

    function esc(s) {
      return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
    }

    function render() {
      document.getElementById("global-readonly").checked = !!state.read_only;
      document.getElementById("default-timeout").value = state.default_timeout || 30;
      const box = document.getElementById("accounts-container");
      box.innerHTML = "";

      state.accounts.forEach((acc, idx) => {
        const card = document.createElement("div");
        card.className = "card";
        card.innerHTML = `
          <div class="card-head">
            <div class="inline">
              <strong>账号标识：</strong>
              <input type="text" style="min-width:120px;flex:0" value="${esc(acc.name)}" oninput="state.accounts[${idx}].name=this.value" placeholder="如 163 / gmail" />
            </div>
            <div class="inline">
              <button type="button" onclick="testAccount(${idx})">测试连接</button>
              <button type="button" class="danger" onclick="removeAccount(${idx})">删除</button>
            </div>
          </div>
          <div class="row">
            <label>邮箱地址</label>
            <input type="text" value="${esc(acc.email)}" oninput="state.accounts[${idx}].email=this.value" placeholder="name@example.com" />
          </div>
          <div class="row">
            <label>发件人显示名（留空=按默认）</label>
            <input type="text" value="${esc(acc.display_name)}" oninput="state.accounts[${idx}].display_name=this.value" placeholder="留空则不附加自定义名称（Gmail 自动用账号默认名）" />
          </div>
          <div class="row">
            <label>授权码 / 应用密码</label>
            <div class="inline" style="flex:1">
              <input id="pw-${idx}" type="password" value="${esc(acc.password)}" oninput="state.accounts[${idx}].password=this.value" placeholder="填客户端授权码或 App Password（非网页密码）" />
              <button type="button" onclick="togglePw(${idx})">显示/隐藏</button>
            </div>
          </div>
          <div class="row">
            <label>代理（留空=直连）</label>
            <div style="flex:1">
              <div class="inline">
                <input id="proxy-${idx}" type="text" value="${esc(acc.proxy)}" oninput="state.accounts[${idx}].proxy=this.value" placeholder="留空直连，或 socks5://127.0.0.1:7890" />
              </div>
              <div class="inline" style="margin-top:4px">
                <button type="button" onclick="setProxy(${idx}, '')">留空直连</button>
                <button type="button" onclick="setProxy(${idx}, 'socks5://127.0.0.1:7890')">socks5://127.0.0.1:7890</button>
                <button type="button" onclick="setProxy(${idx}, 'http://127.0.0.1:7890')">http://127.0.0.1:7890</button>
              </div>
            </div>
          </div>
          <div class="row">
            <label>账号只读</label>
            <label class="inline"><input type="checkbox" ${acc.read_only ? "checked" : ""} onchange="state.accounts[${idx}].read_only=this.checked" /> 仅允许读信，禁止发信/删除</label>
          </div>
          <details>
            <summary>IMAP / SMTP 服务器参数（高级）</summary>
            <div class="row"><label>IMAP 主机 / 端口</label><div class="inline"><input type="text" value="${esc(acc.imap_host)}" oninput="state.accounts[${idx}].imap_host=this.value" /><input type="number" style="min-width:80px;flex:0" value="${acc.imap_port}" oninput="state.accounts[${idx}].imap_port=Number(this.value)" /><label class="inline"><input type="checkbox" ${acc.imap_ssl ? "checked" : ""} onchange="state.accounts[${idx}].imap_ssl=this.checked" /> SSL</label></div></div>
            <div class="row"><label>SMTP 主机 / 端口</label><div class="inline"><input type="text" value="${esc(acc.smtp_host)}" oninput="state.accounts[${idx}].smtp_host=this.value" /><input type="number" style="min-width:80px;flex:0" value="${acc.smtp_port}" oninput="state.accounts[${idx}].smtp_port=Number(this.value)" /><label class="inline"><input type="checkbox" ${acc.smtp_ssl ? "checked" : ""} onchange="state.accounts[${idx}].smtp_ssl=this.checked" /> SSL</label></div></div>
            <div class="row"><label>登录用户名（可选）</label><input type="text" value="${esc(acc.username)}" oninput="state.accounts[${idx}].username=this.value" placeholder="默认与邮箱地址相同，一般留空" /></div>
          </details>
          <div id="test-res-${idx}"></div>
        `;
        box.appendChild(card);
      });
    }

    function togglePw(idx) {
      const inp = document.getElementById("pw-" + idx);
      inp.type = inp.type === "password" ? "text" : "password";
    }

    function setProxy(idx, val) {
      state.accounts[idx].proxy = val;
      document.getElementById("proxy-" + idx).value = val;
    }

    function removeAccount(idx) {
      state.accounts.splice(idx, 1);
      render();
    }

    function addPresetAccount() {
      const kind = document.getElementById("preset-select").value;
      const p = PRESETS[kind];
      let name = p.key;
      const existing = new Set(state.accounts.map(a => a.name));
      let n = 2;
      while (existing.has(name)) {
        name = p.key + "_" + n++;
      }
      state.accounts.push({
        name,
        provider: "imap_smtp",
        email: "",
        display_name: "",
        username: "",
        password: "",
        imap_host: p.imap_host,
        imap_port: p.imap_port,
        imap_ssl: p.imap_ssl,
        smtp_host: p.smtp_host,
        smtp_port: p.smtp_port,
        smtp_ssl: p.smtp_ssl,
        proxy: p.proxy,
        read_only: false
      });
      render();
    }

    function buildPayload() {
      state.read_only = document.getElementById("global-readonly").checked;
      state.default_timeout = Number(document.getElementById("default-timeout").value) || 30;
      const accountsObj = {};
      for (const acc of state.accounts) {
        const key = (acc.name || "").trim();
        if (!key) throw new Error("存在空的账号标识，请填写（如 163 / gmail）");
        if (accountsObj[key]) throw new Error("账号标识重复: " + key);
        accountsObj[key] = toAccountPayload(acc);
      }
      return {
        read_only: state.read_only,
        default_timeout: state.default_timeout,
        accounts: accountsObj
      };
    }

    function toAccountPayload(acc) {
      const obj = {
        provider: "imap_smtp",
        email: (acc.email || "").trim(),
        password: acc.password || "",
        imap_host: (acc.imap_host || "").trim(),
        imap_port: Number(acc.imap_port) || 993,
        imap_ssl: !!acc.imap_ssl,
        smtp_host: (acc.smtp_host || "").trim(),
        smtp_port: Number(acc.smtp_port) || 465,
        smtp_ssl: !!acc.smtp_ssl,
        proxy: (acc.proxy || "").trim() || null,
        read_only: !!acc.read_only
      };
      if ((acc.display_name || "").trim()) obj.display_name = acc.display_name.trim();
      if ((acc.username || "").trim()) obj.username = acc.username.trim();
      return obj;
    }

    async function testAccount(idx) {
      const el = document.getElementById("test-res-" + idx);
      el.className = "status info";
      el.textContent = "正在测试 IMAP 与 SMTP 连接，请稍候...";
      try {
        const acc = state.accounts[idx];
        const timeout = Number(document.getElementById("default-timeout").value) || 30;
        const res = await apiFetch("/api/test", {
          method: "POST",
          body: JSON.stringify({
            name: acc.name || "test",
            timeout,
            account: toAccountPayload(acc)
          })
        });
        el.className = "status " + (res.ok ? "ok" : "err");
        el.textContent =
          `IMAP: ${res.imap.ok ? "成功" : "失败"} - ${res.imap.detail}\n` +
          `SMTP: ${res.smtp.ok ? "成功" : "失败"} - ${res.smtp.detail}`;
      } catch (e) {
        el.className = "status err";
        el.textContent = "测试请求失败: " + e.message;
      }
    }

    async function saveConfig() {
      try {
        const payload = buildPayload();
        const res = await apiFetch("/api/save", {
          method: "POST",
          body: JSON.stringify(payload)
        });
        setGlobalStatus(`保存成功！已写入 ${res.path}（共 ${res.account_count} 个账号）`, "ok");
      } catch (e) {
        setGlobalStatus("保存失败: " + e.message, "err");
      }
    }

    async function shutdownServer() {
      try {
        await apiFetch("/api/shutdown", { method: "POST", body: "{}" });
        setGlobalStatus("配置服务已关闭，可以关闭本页面标签页。", "info");
      } catch (e) {
        setGlobalStatus("关闭请求失败: " + e.message, "err");
      }
    }

    async function init() {
      try {
        const data = await apiFetch("/api/config");
        document.getElementById("cfg-path").textContent = data.config_path;
        state.read_only = !!data.read_only;
        state.default_timeout = data.default_timeout || 30;
        state.accounts = Object.entries(data.accounts || {}).map(([name, acc]) => ({
          name,
          provider: acc.provider || "imap_smtp",
          email: acc.email || "",
          display_name: acc.display_name || "",
          username: acc.username || "",
          password: acc.password || "",
          imap_host: acc.imap_host || "",
          imap_port: acc.imap_port ?? 993,
          imap_ssl: acc.imap_ssl ?? true,
          smtp_host: acc.smtp_host || "",
          smtp_port: acc.smtp_port ?? 465,
          smtp_ssl: acc.smtp_ssl ?? true,
          proxy: acc.proxy || "",
          read_only: !!acc.read_only
        }));
        render();
      } catch (e) {
        setGlobalStatus("加载配置失败: " + e.message, "err");
      }
    }

    if (window.history && window.history.replaceState) {
      window.history.replaceState(null, "", "/");
    }
    init();
  </script>
</body>
</html>
"""


def resolve_writable_config_path(explicit_path: str | Path | None = None) -> Path:
    """Resolve the target accounts.json path for reading/writing."""
    if explicit_path is not None:
        return Path(explicit_path).expanduser().resolve()
    env_path = os.environ.get("JC_MAIL_CONFIG")
    if env_path:
        return Path(env_path).expanduser().resolve()
    return (Path.cwd() / "accounts.json").resolve()


def _load_raw_for_ui(target_path: Path) -> dict[str, Any]:
    source = target_path
    if not source.is_file():
        example = target_path.parent / "accounts.example.json"
        if example.is_file():
            source = example

    if not source.is_file():
        return {"read_only": False, "default_timeout": 30, "accounts": {}}

    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"read_only": False, "default_timeout": 30, "accounts": {}}
    if not isinstance(data, dict):
        return {"read_only": False, "default_timeout": 30, "accounts": {}}
    accounts = data.get("accounts") or {}
    for acc in accounts.values():
        if isinstance(acc, dict):
            email_val = str(acc.get("email") or "")
            pw_val = str(acc.get("password") or "")
            dn_val = str(acc.get("display_name") or "").strip()
            if email_val.startswith("your_"):
                acc["email"] = ""
            if pw_val.startswith("YOUR_"):
                acc["password"] = ""
            if dn_val.lower() == "your name":
                acc["display_name"] = ""
    return {
        "read_only": bool(data.get("read_only", False)),
        "default_timeout": int(data.get("default_timeout", 30)),
        "accounts": accounts,
    }


def _test_account_connectivity(
    account: AccountConfig,
    timeout: int,
) -> dict[str, Any]:
    proxy_cfg = account.parsed_proxy
    pw = account.password.get_secret_value()
    user = account.login_username

    imap_res: dict[str, Any] = {"ok": False, "detail": ""}
    smtp_res: dict[str, Any] = {"ok": False, "detail": ""}

    # 1. Test IMAP
    imap_client = None
    try:
        if account.imap_ssl:
            imap_client = ProxiedIMAP4_SSL(
                host=account.imap_host,
                port=account.imap_port,
                timeout=timeout,
                proxy_config=proxy_cfg,
            )
        else:
            imap_client = ProxiedIMAP4(
                host=account.imap_host,
                port=account.imap_port,
                timeout=timeout,
                proxy_config=proxy_cfg,
            )
            imap_client.starttls()

        typ, _ = imap_client.login(user, pw)
        if typ != "OK":
            raise RuntimeError("IMAP login returned non-OK")

        host_lower = account.imap_host.lower()
        if account.imap_id or any(host_lower.endswith(d) for d in _NETEASE_DOMAINS):
            id_map = account.imap_id or _DEFAULT_IMAP_ID
            try:
                imap_client.xatom("ID", _format_imap_id_arg(id_map))
            except Exception:
                pass

        ltyp, folders = imap_client.list()
        styp, _ = imap_client.select("INBOX", readonly=True)
        folder_count = len([f for f in (folders or []) if f]) if ltyp == "OK" else 0
        imap_res = {
            "ok": styp == "OK",
            "detail": f"登录成功，发现 {folder_count} 个文件夹，INBOX 可读取"
            if styp == "OK"
            else "登录成功但无法选择 INBOX",
        }
    except Exception as exc:
        imap_res = {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}
    finally:
        if imap_client is not None:
            try:
                imap_client.logout()
            except Exception:
                pass

    # 2. Test SMTP
    smtp_client = None
    try:
        if account.smtp_ssl:
            smtp_client = ProxiedSMTP_SSL(
                host=account.smtp_host,
                port=account.smtp_port,
                timeout=timeout,
                proxy_config=proxy_cfg,
            )
        else:
            smtp_client = ProxiedSMTP(
                host=account.smtp_host,
                port=account.smtp_port,
                timeout=timeout,
                proxy_config=proxy_cfg,
            )
            smtp_client.starttls()

        smtp_client.login(user, pw)
        smtp_res = {"ok": True, "detail": "SMTP 登录认证成功"}
    except Exception as exc:
        smtp_res = {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}
    finally:
        if smtp_client is not None:
            try:
                smtp_client.quit()
            except Exception:
                try:
                    smtp_client.close()
                except Exception:
                    pass

    return {
        "ok": bool(imap_res["ok"] and smtp_res["ok"]),
        "imap": imap_res,
        "smtp": smtp_res,
    }


def create_config_ui_server(
    config_path: str | Path | None = None,
    port: int = 0,
) -> tuple[ThreadingHTTPServer, str, str]:
    """Create a localhost-only ThreadingHTTPServer for editing accounts.json."""
    target_path = resolve_writable_config_path(config_path)
    token = secrets.token_urlsafe(16)
    html_bytes = _HTML_TEMPLATE.replace("__TOKEN_JSON__", json.dumps(token)).encode("utf-8")

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _check_api_token(self) -> bool:
            provided = self.headers.get("X-Token", "")
            if not provided or not hmac.compare_digest(provided, token):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid or missing X-Token"})
                return False
            return True

        def _read_json_body(self) -> dict[str, Any]:
            raw_len = self.headers.get("Content-Length", "0")
            try:
                length = int(raw_len)
            except ValueError as exc:
                raise ValueError("Invalid Content-Length header.") from exc
            if length < 0 or length > 1_048_576:
                raise ValueError("Request body size out of allowed range (0-1 MiB).")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("JSON body must be an object.")
            return data

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path == "/":
                qs = parse_qs(parsed.query)
                q_token = (qs.get("token") or [""])[0]
                if not q_token or not hmac.compare_digest(q_token, token):
                    self.send_response(HTTPStatus.FORBIDDEN)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(b"Forbidden: invalid or missing token.")
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html_bytes)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                self.wfile.write(html_bytes)
                return

            if parsed.path == "/api/config":
                if not self._check_api_token():
                    return
                data = _load_raw_for_ui(target_path)
                data["config_path"] = str(target_path)
                self._send_json(HTTPStatus.OK, data)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if not self._check_api_token():
                return

            if parsed.path == "/api/save":
                try:
                    body = self._read_json_body()
                    cfg = AppConfig.model_validate(body)
                    dump = cfg.model_dump(mode="json")
                    for name, acc_cfg in cfg.accounts.items():
                        dump["accounts"][name]["password"] = acc_cfg.password.get_secret_value()
                    target_path.parent.mkdir(parents=True, exist_ok=True)
                    target_path.write_text(
                        json.dumps(dump, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8",
                    )
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "path": str(target_path),
                            "account_count": len(cfg.accounts),
                        },
                    )
                except (ValidationError, ValueError, json.JSONDecodeError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return

            if parsed.path == "/api/test":
                try:
                    body = self._read_json_body()
                    acc_cfg = AccountConfig.model_validate(body.get("account") or {})
                    timeout = int(body.get("timeout") or 30)
                    result = _test_account_connectivity(acc_cfg, timeout=timeout)
                    self._send_json(HTTPStatus.OK, result)
                except (ValidationError, ValueError, json.JSONDecodeError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return

            if parsed.path == "/api/shutdown":
                self._send_json(HTTPStatus.OK, {"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/?token={token}"
    return server, url, token


def run_config_ui(
    config_path: str | Path | None = None,
    port: int = 0,
    open_browser: bool = True,
) -> None:
    """Start the local config UI server and optionally open the default browser."""
    target_path = resolve_writable_config_path(config_path)
    server, url, _token = create_config_ui_server(config_path=target_path, port=port)
    print(f"CONFIG_UI_URL={url}", flush=True)
    print(f"CONFIG_PATH={target_path}", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
