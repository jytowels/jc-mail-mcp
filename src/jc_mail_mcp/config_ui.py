"""Simple local web UI for configuring jc-mail-mcp accounts and proxies."""

from __future__ import annotations

import hmac
import json
import os
import secrets
import socket
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor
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

COMMON_PROXY_PORTS: tuple[int, ...] = (
    7890,
    7897,
    10808,
    10809,
    1080,
    2080,
    20170,
    1087,
    8080,
)

_PROXY_PORT_HINTS: dict[int, str] = {
    7890: "Clash / Mihomo",
    7897: "Clash Verge",
    10808: "v2rayN SOCKS",
    10809: "v2rayN HTTP",
    1080: "SOCKS 常用",
    2080: "NekoBox / sing-box",
    20170: "v2rayA",
    1087: "Surge / Clash HTTP",
    8080: "HTTP 代理",
}

_HTML_TEMPLATE = r"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>jc-mail-mcp — 邮箱账号与代理路由配置</title>
  <style>
    :root {
      --bg: #eff1ec;
      --surface: #ffffff;
      --surface-subtle: #f6f7f4;
      --surface-muted: #ebede7;
      --ink: #181a18;
      --ink-secondary: #484e48;
      --ink-muted: #5a615a;
      --line: #d9ddd5;
      --line-soft: #eaede7;
      --accent: #1b52b5;
      --accent-hover: #143f8e;
      --accent-soft: #eaf1ff;
      --accent-ink: #164396;
      --ok-bg: #e7f5ed;
      --ok-ink: #0f5a36;
      --warn-bg: #fef3dc;
      --warn-ink: #7a4400;
      --err-bg: #fdecec;
      --err-ink: #9e1f16;
      --radius-lg: 10px;
      --radius-md: 7px;
      --radius-sm: 5px;
      --shadow-card: 0 1px 2px rgba(20, 24, 20, 0.05);
      --font-sans: "Segoe UI", "PingFang SC", "Microsoft YaHei", system-ui, -apple-system, sans-serif;
      --font-mono: "Cascadia Mono", "Consolas", "SFMono-Regular", ui-monospace, monospace;
      --ease-out: cubic-bezier(0.2, 0.8, 0.2, 1);
    }

    *, *::before, *::after { box-sizing: border-box; }

    html, body {
      margin: 0;
      padding: 0;
      background: var(--bg);
      color: var(--ink);
      font-family: var(--font-sans);
      font-size: 14px;
      line-height: 1.5;
      -webkit-font-smoothing: antialiased;
    }

    button, input, select {
      font-family: inherit;
      font-size: inherit;
      line-height: 1.4;
    }

    code, .mono {
      font-family: var(--font-mono);
      font-variant-numeric: tabular-nums;
    }

    /* Sticky single-line header */
    .topbar {
      position: sticky;
      top: 0;
      z-index: 20;
      background: var(--surface);
      border-bottom: 1px solid var(--line);
    }
    .topbar-inner {
      max-width: 1240px;
      margin: 0 auto;
      padding: 10px 20px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 14px;
      flex-wrap: wrap;
    }
    .brand {
      display: flex;
      align-items: center;
      gap: 10px;
      min-width: 0;
      flex: 1 1 320px;
    }
    .brand-mark {
      width: 30px;
      height: 30px;
      border-radius: 7px;
      background: var(--accent);
      color: #ffffff;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
    }
    .brand-title {
      font-size: 16px;
      font-weight: 700;
      letter-spacing: -0.01em;
      white-space: nowrap;
      margin: 0;
    }
    .path-pill {
      font-family: var(--font-mono);
      font-size: 12px;
      color: var(--ink-secondary);
      background: var(--surface-subtle);
      padding: 3px 9px;
      border-radius: 999px;
      max-width: 440px;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .topbar-actions {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }

    .dirty-pill {
      font-size: 12px;
      font-weight: 600;
      padding: 4px 10px;
      border-radius: 999px;
      background: var(--surface-muted);
      color: var(--ink-secondary);
      white-space: nowrap;
    }
    .dirty-pill.is-dirty {
      background: var(--warn-bg);
      color: var(--warn-ink);
    }
    .dirty-pill.is-saved {
      background: var(--ok-bg);
      color: var(--ok-ink);
    }

    /* Buttons */
    .btn {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 6px;
      padding: 7px 14px;
      min-height: 36px;
      border-radius: var(--radius-md);
      border: 1px solid var(--line);
      background: var(--surface);
      color: var(--ink);
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
      white-space: nowrap;
      transition: background 140ms var(--ease-out), border-color 140ms var(--ease-out), transform 100ms var(--ease-out);
    }
    .btn:hover:not(:disabled) {
      background: var(--surface-subtle);
      border-color: #c8cdc4;
    }
    .btn:active:not(:disabled) { transform: translateY(1px); }
    .btn:disabled { opacity: 0.55; cursor: not-allowed; }
    .btn:focus-visible, input:focus-visible, select:focus-visible, summary:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }

    .btn-primary {
      background: var(--accent);
      border-color: var(--accent);
      color: #ffffff;
    }
    .btn-primary:hover:not(:disabled) {
      background: var(--accent-hover);
      border-color: var(--accent-hover);
    }
    .btn-danger {
      color: var(--err-ink);
      border-color: #ebc2be;
      background: #fff8f8;
    }
    .btn-danger:hover:not(:disabled) {
      background: var(--err-bg);
      border-color: #dfa09a;
    }
    .btn-ghost {
      border-color: transparent;
      background: transparent;
      color: var(--ink-secondary);
      padding: 6px 10px;
    }
    .btn-ghost:hover:not(:disabled) {
      background: var(--surface-muted);
      color: var(--ink);
      border-color: transparent;
    }
    .btn-sm {
      min-height: 30px;
      padding: 4px 10px;
      font-size: 12px;
    }

    /* Main Page Shell */
    .shell {
      max-width: 1240px;
      margin: 0 auto;
      padding: 14px 20px 32px;
      animation: pageEnter 180ms var(--ease-out) both;
    }
    @keyframes pageEnter {
      from { opacity: 0; transform: translateY(4px); }
      to { opacity: 1; transform: translateY(0); }
    }
    @media (prefers-reduced-motion: reduce) {
      .shell { animation: none; }
      .btn, .chip, .acct-item { transition: none; }
    }

    /* Global Notice Banner */
    .banner {
      margin-bottom: 14px;
      padding: 12px 16px;
      border-radius: var(--radius-md);
      border-left: 4px solid var(--accent);
      background: var(--accent-soft);
      color: var(--accent-ink);
      display: none;
      align-items: flex-start;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
    }
    .banner.show { display: flex; }
    .banner.ok { background: var(--ok-bg); border-left-color: var(--ok-ink); color: var(--ok-ink); }
    .banner.err { background: var(--err-bg); border-left-color: var(--err-ink); color: var(--err-ink); }
    .banner.warn { background: var(--warn-bg); border-left-color: var(--warn-ink); color: var(--warn-ink); }
    .banner-main { flex: 1 1 420px; font-size: 13px; }
    .banner-title { font-weight: 700; margin-bottom: 3px; }
    .banner-cmd {
      margin-top: 8px;
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }
    .banner-cmd code {
      background: rgba(255, 255, 255, 0.78);
      color: var(--ink);
      padding: 4px 8px;
      border-radius: var(--radius-sm);
      font-size: 12px;
      word-break: break-all;
    }

    /* Compact Control Strip (First Row in Viewport) */
    .control-strip {
      background: var(--surface);
      border-radius: var(--radius-lg);
      box-shadow: var(--shadow-card);
      padding: 11px 16px;
      margin-bottom: 12px;
      display: flex;
      flex-direction: column;
      gap: 9px;
    }
    .control-top {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 14px;
      flex-wrap: wrap;
    }
    .control-group {
      display: flex;
      align-items: center;
      gap: 16px;
      flex-wrap: wrap;
    }
    .switch-label {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      cursor: pointer;
      font-weight: 600;
      font-size: 13px;
      color: var(--ink);
      min-height: 32px;
    }
    .switch-label input[type="checkbox"] {
      width: 17px;
      height: 17px;
      accent-color: var(--accent);
      cursor: pointer;
      margin: 0;
    }
    .inline-field {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      font-size: 13px;
      color: var(--ink-secondary);
      font-weight: 500;
    }
    .inline-field input[type="number"] {
      width: 74px;
      padding: 5px 8px;
      border: 1px solid var(--line);
      border-radius: var(--radius-sm);
      background: var(--surface);
      color: var(--ink);
      font-variant-numeric: tabular-nums;
    }
    .probe-summary {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
      font-size: 12px;
      color: var(--ink-secondary);
    }
    .probe-dot {
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: var(--ink-muted);
      display: inline-block;
      flex-shrink: 0;
    }
    .probe-dot.live { background: var(--ok-ink); }

    .preset-bar {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
      padding-top: 10px;
      border-top: 1px solid var(--line-soft);
    }
    .preset-label {
      font-size: 12px;
      font-weight: 600;
      color: var(--ink-secondary);
      margin-right: 2px;
    }
    .preset-btn {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      padding: 5px 12px;
      min-height: 32px;
      border-radius: 999px;
      border: none;
      background: var(--surface-muted);
      color: var(--ink);
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
      transition: background 140ms var(--ease-out), color 140ms var(--ease-out);
    }
    .preset-btn:hover {
      background: var(--accent-soft);
      color: var(--accent-ink);
    }

    /* Master-Detail Workspace */
    .workspace {
      display: grid;
      grid-template-columns: 280px minmax(0, 1fr);
      gap: 14px;
      align-items: start;
    }

    .sidebar {
      background: var(--surface);
      border-radius: var(--radius-lg);
      box-shadow: var(--shadow-card);
      padding: 12px;
    }
    .sidebar-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 2px 6px 10px;
      font-size: 12px;
      font-weight: 700;
      color: var(--ink-secondary);
    }
    .acct-list {
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .acct-item {
      width: 100%;
      text-align: left;
      padding: 10px 11px;
      border-radius: var(--radius-md);
      border: 1px solid transparent;
      background: transparent;
      cursor: pointer;
      display: flex;
      flex-direction: column;
      gap: 5px;
      transition: background 140ms var(--ease-out), border-color 140ms var(--ease-out);
    }
    .acct-item:hover {
      background: var(--surface-subtle);
    }
    .acct-item.active {
      background: var(--accent-soft);
      border-color: #b7cef7;
    }
    .acct-item-top {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }
    .acct-key {
      font-family: var(--font-mono);
      font-size: 14px;
      font-weight: 700;
      color: var(--ink);
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .acct-email {
      font-size: 12px;
      color: var(--ink-secondary);
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .acct-badges {
      display: flex;
      align-items: center;
      gap: 5px;
      flex-wrap: wrap;
    }
    .badge {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      padding: 2px 7px;
      border-radius: 999px;
      font-size: 12px;
      font-weight: 600;
      line-height: 1.35;
    }
    .badge-direct { background: var(--ok-bg); color: var(--ok-ink); }
    .badge-proxy { background: var(--accent-soft); color: var(--accent-ink); }
    .badge-ro { background: var(--warn-bg); color: var(--warn-ink); }
    .badge-err { background: var(--err-bg); color: var(--err-ink); }
    .badge-neutral { background: var(--surface-muted); color: var(--ink-secondary); }

    /* Editor Panel (spacing + soft hairlines, zero nested boxes) */
    .editor {
      background: var(--surface);
      border-radius: var(--radius-lg);
      box-shadow: var(--shadow-card);
      padding: 18px 22px 22px;
      min-width: 0;
    }
    .editor-head {
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
      padding-bottom: 14px;
      border-bottom: 1px solid var(--line-soft);
    }
    .editor-title-row {
      display: flex;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
    }
    .editor-title {
      margin: 0;
      font-size: 18px;
      font-weight: 700;
      font-family: var(--font-mono);
    }
    .editor-sub {
      margin-top: 4px;
      font-size: 12px;
      color: var(--ink-secondary);
    }
    .editor-actions {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }

    .provider-tip {
      margin-top: 14px;
      padding: 10px 14px;
      border-radius: var(--radius-md);
      background: var(--surface-subtle);
      border-left: 3px solid var(--accent);
      font-size: 13px;
      color: var(--ink-secondary);
      display: flex;
      flex-direction: column;
      gap: 4px;
    }
    .provider-tip strong { color: var(--ink); }
    .provider-tip-actions { margin-top: 4px; }

    .section {
      margin-top: 18px;
      padding-top: 15px;
      border-top: 1px solid var(--line-soft);
    }
    .section.first {
      margin-top: 14px;
      padding-top: 0;
      border-top: none;
    }
    .section-title {
      margin: 0 0 10px;
      font-size: 13px;
      font-weight: 700;
      color: var(--ink);
      letter-spacing: 0.01em;
    }

    .field-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 12px 18px;
    }
    .field {
      display: flex;
      flex-direction: column;
      gap: 5px;
      min-width: 0;
    }
    .field.full { grid-column: 1 / -1; }
    .field-label {
      font-size: 13px;
      font-weight: 600;
      color: var(--ink);
    }
    .field-hint {
      font-size: 12px;
      color: var(--ink-muted);
    }

    .input {
      width: 100%;
      min-height: 38px;
      padding: 7px 11px;
      border: 1px solid var(--line);
      border-radius: var(--radius-md);
      background: var(--surface);
      color: var(--ink);
      font-size: 14px;
      transition: border-color 140ms var(--ease-out);
    }
    .input::placeholder { color: #6c726c; }
    .input:hover { border-color: #c2c7be; }
    .input:focus { border-color: var(--accent); outline: none; box-shadow: 0 0 0 3px rgba(27, 82, 181, 0.14); }
    .input.mono { font-family: var(--font-mono); }

    .input-group {
      display: flex;
      align-items: stretch;
      gap: 8px;
    }
    .input-group .input { flex: 1 1 auto; min-width: 0; }

    /* Proxy Suggestion Chips */
    .chip-group {
      display: flex;
      align-items: center;
      gap: 7px;
      flex-wrap: wrap;
      margin-top: 8px;
    }
    .chip {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      min-height: 32px;
      padding: 4px 10px;
      border-radius: 999px;
      border: 1px solid var(--line);
      background: var(--surface-subtle);
      color: var(--ink-secondary);
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
      transition: background 140ms var(--ease-out), border-color 140ms var(--ease-out), color 140ms var(--ease-out);
    }
    .chip:hover {
      background: var(--accent-soft);
      border-color: #b7cef7;
      color: var(--accent-ink);
    }
    .chip.selected {
      background: var(--accent);
      border-color: var(--accent);
      color: #ffffff;
    }
    .chip.selected-direct {
      background: var(--ok-bg);
      border-color: #93cfa8;
      color: var(--ok-ink);
    }
    .chip-sub {
      font-weight: 500;
      opacity: 0.85;
    }

    /* Advanced Collapsible */
    details.adv {
      margin-top: 20px;
      padding-top: 16px;
      border-top: 1px solid var(--line-soft);
    }
    details.adv summary {
      cursor: pointer;
      font-size: 13px;
      font-weight: 700;
      color: var(--ink-secondary);
      list-style: none;
      display: flex;
      align-items: center;
      gap: 8px;
      user-select: none;
      min-height: 30px;
    }
    details.adv summary::-webkit-details-marker { display: none; }
    details.adv summary::before {
      content: "▸";
      display: inline-block;
      transition: transform 150ms var(--ease-out);
      font-size: 12px;
    }
    details.adv[open] summary::before { transform: rotate(90deg); }
    .adv-body { margin-top: 14px; }

    .server-row {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }
    .server-row .host-in { flex: 1 1 180px; }
    .server-row .port-in { width: 88px; flex: 0 0 88px; }

    /* Connectivity Test Feedback */
    .test-panel {
      margin-top: 18px;
      padding: 13px 15px;
      border-radius: var(--radius-md);
      background: var(--surface-subtle);
      border-left: 4px solid var(--accent);
      display: none;
    }
    .test-panel.show { display: block; }
    .test-panel.ok { background: var(--ok-bg); border-left-color: var(--ok-ink); }
    .test-panel.err { background: var(--err-bg); border-left-color: var(--err-ink); }
    .test-panel-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      font-size: 13px;
      font-weight: 700;
      margin-bottom: 8px;
    }
    .test-lines {
      display: flex;
      flex-direction: column;
      gap: 6px;
      font-size: 13px;
    }
    .test-line {
      display: flex;
      align-items: baseline;
      gap: 8px;
      flex-wrap: wrap;
    }
    .test-proto {
      font-family: var(--font-mono);
      font-weight: 700;
      min-width: 48px;
    }
    .test-ms {
      font-family: var(--font-mono);
      font-size: 12px;
      color: var(--ink-secondary);
      font-variant-numeric: tabular-nums;
    }

    /* Empty State */
    .empty-state {
      padding: 36px 20px;
      text-align: center;
      color: var(--ink-secondary);
    }
    .empty-state h2 {
      margin: 0 0 8px;
      font-size: 16px;
      color: var(--ink);
    }
    .empty-state p {
      margin: 0 0 16px;
      font-size: 13px;
    }

    .ro-override-note {
      margin-top: 4px;
      font-size: 12px;
      color: var(--warn-ink);
      font-weight: 600;
    }

    /* Responsive Mobile */
    @media (max-width: 820px) {
      .topbar-inner { padding: 10px 14px; }
      .path-pill { max-width: 100%; }
      .shell { padding: 12px 14px 32px; }
      .workspace { grid-template-columns: 1fr; }
      .field-grid { grid-template-columns: 1fr; }
      .editor { padding: 16px; }
      input, select, .input, .inline-field input[type="number"] { font-size: 16px; }
      .acct-list {
        display: grid;
        grid-template-columns: repeat(2, minmax(0, 1fr));
        gap: 8px;
      }
      .acct-item {
        min-width: 0;
        padding: 9px 10px;
      }
    }
  </style>
</head>
<body>
  <header class="topbar">
    <div class="topbar-inner">
      <div class="brand">
        <span class="brand-mark" aria-hidden="true">
          <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
            <rect x="2" y="4" width="20" height="16" rx="2.5"></rect>
            <path d="M22 6 12 13 2 6"></path>
          </svg>
        </span>
        <h1 class="brand-title">jc-mail-mcp</h1>
        <span class="path-pill" id="cfg-path" title="配置文件路径">加载中...</span>
      </div>
      <div class="topbar-actions">
        <span class="dirty-pill" id="dirty-pill">读取中</span>
        <button type="button" class="btn btn-ghost" id="btn-shutdown" onclick="shutdownServer()">关闭服务</button>
        <button type="button" class="btn btn-primary" id="btn-save" onclick="saveConfig()">保存配置</button>
      </div>
    </div>
  </header>

  <main class="shell">
    <div class="banner" id="global-banner" role="status" aria-live="polite">
      <div class="banner-main" id="global-banner-body"></div>
      <button type="button" class="btn btn-sm btn-ghost" onclick="hideBanner()">收起</button>
    </div>

    <section class="control-strip" aria-label="全局选项与快速添加账号">
      <div class="control-top">
        <div class="control-group">
          <label class="switch-label" for="global-readonly">
            <input id="global-readonly" type="checkbox" onchange="onGlobalChange()" />
            <span>全局只读保护（read_only）</span>
          </label>
          <label class="inline-field" for="default-timeout">
            <span>默认超时</span>
            <input id="default-timeout" type="number" min="1" max="300" value="30" oninput="onGlobalChange()" />
            <span>秒</span>
          </label>
        </div>
        <div class="probe-summary">
          <span class="probe-dot" id="probe-dot"></span>
          <span id="probe-text">正在探测本机代理端口...</span>
          <button type="button" class="btn btn-sm" id="btn-reprobe" onclick="refreshProxies()">重新探测</button>
        </div>
      </div>

      <div class="preset-bar">
        <span class="preset-label">添加账号：</span>
        <button type="button" class="preset-btn" onclick="addPresetAccount('163')">+ 163 邮箱</button>
        <button type="button" class="preset-btn" onclick="addPresetAccount('126')">+ 126 邮箱</button>
        <button type="button" class="preset-btn" onclick="addPresetAccount('qq')">+ QQ 邮箱</button>
        <button type="button" class="preset-btn" onclick="addPresetAccount('gmail')">+ Gmail</button>
        <button type="button" class="preset-btn" onclick="addPresetAccount('icloud')">+ iCloud</button>
        <button type="button" class="preset-btn" onclick="addPresetAccount('custom')">+ Outlook / 自定义 IMAP+SMTP</button>
      </div>
    </section>

    <div class="workspace">
      <aside class="sidebar" aria-label="已配置账号列表">
        <div class="sidebar-head">
          <span>已配置账号</span>
          <span id="acct-count">0 个</span>
        </div>
        <div class="acct-list" id="acct-list"></div>
      </aside>

      <section class="editor" id="editor-panel" aria-label="账号配置详情"></section>
    </div>
  </main>

  <script>
    const TOKEN = __TOKEN_JSON__;

    const PRESETS = {
      "163": {
        label: "163 邮箱",
        key: "163",
        imap_host: "imap.163.com", imap_port: 993, imap_ssl: true,
        smtp_host: "smtp.163.com", smtp_port: 465, smtp_ssl: true,
        proxy: "",
        authTip: "请登录 163 网页邮箱「设置 → POP3/SMTP/IMAP」开启服务，并填写生成的「客户端授权密码」（请勿填写网页登录密码）。",
        compatTip: "内置网易 RFC 2971 IMAP ID 握手与 SPECIAL-USE 中文文件夹自动兼容。"
      },
      "126": {
        label: "126 邮箱",
        key: "126",
        imap_host: "imap.126.com", imap_port: 993, imap_ssl: true,
        smtp_host: "smtp.126.com", smtp_port: 465, smtp_ssl: true,
        proxy: "",
        authTip: "请登录 126 网页邮箱「设置 → POP3/SMTP/IMAP」开启服务，并填写生成的「客户端授权密码」（请勿填写网页登录密码）。",
        compatTip: "内置网易 RFC 2971 IMAP ID 握手与 SPECIAL-USE 中文文件夹自动兼容。"
      },
      "qq": {
        label: "QQ 邮箱",
        key: "qq",
        imap_host: "imap.qq.com", imap_port: 993, imap_ssl: true,
        smtp_host: "smtp.qq.com", smtp_port: 465, smtp_ssl: true,
        proxy: "",
        authTip: "请在 QQ 邮箱网页版「设置 → 账户 → POP3/IMAP/SMTP」开启服务并生成 16 位授权码（非 QQ 登录密码）。",
        compatTip: ""
      },
      "gmail": {
        label: "Gmail",
        key: "gmail",
        imap_host: "imap.gmail.com", imap_port: 993, imap_ssl: true,
        smtp_host: "smtp.gmail.com", smtp_port: 465, smtp_ssl: true,
        proxy: "",
        authTip: "请在 Google 账号开启「两步验证」后，生成 16 位「应用专用密码 (App Password)」填入（非 Google 账号密码）。",
        compatTip: "Gmail 支持按账号独立走本地代理，无需全局 TUN；如直连超时，可在下方点选探测到的本地端口。"
      },
      "icloud": {
        label: "iCloud",
        key: "icloud",
        imap_host: "imap.mail.me.com", imap_port: 993, imap_ssl: true,
        smtp_host: "smtp.mail.me.com", smtp_port: 587, smtp_ssl: false,
        proxy: "",
        authTip: "请在 Apple ID「登录与安全 → App 专用密码」生成专用密码（非 Apple ID 密码）；SMTP 默认 587 STARTTLS。",
        compatTip: ""
      },
      "custom": {
        label: "Outlook / 自定义 IMAP+SMTP",
        key: "mail",
        imap_host: "", imap_port: 993, imap_ssl: true,
        smtp_host: "", smtp_port: 465, smtp_ssl: true,
        proxy: "",
        authTip: "可手动配置任意企业邮局或自建 IMAP/SMTP；使用 Outlook / Office 365 时可点击下方按钮快速填入常用服务器。",
        compatTip: "注意：部分 Microsoft 365 / 个人 Outlook 账号若禁用基础密码认证，需确认账号已开启应用密码或 IMAP 权限。"
      }
    };

    const state = {
      configPath: "",
      read_only: false,
      default_timeout: 30,
      accounts: [],
      detectedProxies: [],
      selectedIdx: 0,
      savedSnapshot: "",
      isShutDown: false
    };

    function esc(s) {
      return String(s ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
    }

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

    function computeSnapshot() {
      return JSON.stringify({
        read_only: !!state.read_only,
        default_timeout: Number(state.default_timeout) || 30,
        accounts: state.accounts.map(a => ({
          name: (a.name || "").trim(),
          email: (a.email || "").trim(),
          display_name: (a.display_name || "").trim(),
          username: (a.username || "").trim(),
          password: a.password || "",
          imap_host: (a.imap_host || "").trim(),
          imap_port: Number(a.imap_port) || 993,
          imap_ssl: !!a.imap_ssl,
          smtp_host: (a.smtp_host || "").trim(),
          smtp_port: Number(a.smtp_port) || 465,
          smtp_ssl: !!a.smtp_ssl,
          proxy: (a.proxy || "").trim(),
          read_only: !!a.read_only
        }))
      });
    }

    function updateDirtyUI() {
      const pill = document.getElementById("dirty-pill");
      if (!state.savedSnapshot) return;
      const dirty = computeSnapshot() !== state.savedSnapshot;
      pill.textContent = dirty ? "有未保存更改" : "已同步磁盘";
      pill.className = "dirty-pill " + (dirty ? "is-dirty" : "is-saved");
      window.onbeforeunload = (dirty && !state.isShutDown) ? () => true : null;
    }

    function showBanner(title, detail, tone = "info", commandText = "") {
      const box = document.getElementById("global-banner");
      const body = document.getElementById("global-banner-body");
      box.className = "banner show " + tone;
      let html = `<div class="banner-title">${esc(title)}</div>`;
      if (detail) {
        html += `<div>${esc(detail)}</div>`;
      }
      if (commandText) {
        html += `
          <div class="banner-cmd">
            <code id="reload-cmd">${esc(commandText)}</code>
            <button type="button" class="btn btn-sm" onclick="copyReloadCmd()">复制重载命令</button>
          </div>
        `;
      }
      body.innerHTML = html;
    }

    function hideBanner() {
      document.getElementById("global-banner").className = "banner";
    }

    async function copyReloadCmd() {
      const cmdEl = document.getElementById("reload-cmd");
      if (!cmdEl) return;
      try {
        await navigator.clipboard.writeText(cmdEl.textContent);
        const btn = cmdEl.parentElement.querySelector("button");
        if (btn) {
          btn.textContent = "已复制";
          setTimeout(() => { btn.textContent = "复制重载命令"; }, 1600);
        }
      } catch {
        // Ignore clipboard denial on non-HTTPS origins if any
      }
    }

    function renderProbeStatus() {
      const dot = document.getElementById("probe-dot");
      const text = document.getElementById("probe-text");
      const list = state.detectedProxies || [];
      if (list.length > 0) {
        dot.className = "probe-dot live";
        const ports = list.map(p => p.port).join(", ");
        text.textContent = `探测到本机监听端口：${ports}（可点选或保持直连）`;
      } else {
        dot.className = "probe-dot";
        text.textContent = "未探测到常用本机代理端口（7890 / 7897 / 10808 等），直连可直接使用";
      }
    }

    function inferGuidance(acc) {
      const host = (acc.imap_host || "").toLowerCase();
      const email = (acc.email || "").toLowerCase();
      if (host.includes("163.com") || email.endsWith("@163.com")) return { kind: "163", ...PRESETS["163"] };
      if (host.includes("126.com") || host.includes("yeah.net") || email.endsWith("@126.com")) return { kind: "126", ...PRESETS["126"] };
      if (host.includes("qq.com") || email.endsWith("@qq.com")) return { kind: "qq", ...PRESETS["qq"] };
      if (host.includes("gmail.com") || email.endsWith("@gmail.com")) return { kind: "gmail", ...PRESETS["gmail"] };
      if (host.includes("mail.me.com") || email.endsWith("@icloud.com") || email.endsWith("@me.com")) return { kind: "icloud", ...PRESETS["icloud"] };
      return { kind: "custom", ...PRESETS["custom"] };
    }

    function proxySummaryLabel(proxyStr) {
      const p = (proxyStr || "").trim();
      if (!p) return { text: "直连", cls: "badge-direct" };
      try {
        const u = new URL(p);
        const scheme = u.protocol.replace(":", "").toUpperCase();
        return { text: `${scheme} :${u.port || ""}`, cls: "badge-proxy" };
      } catch {
        return { text: "代理", cls: "badge-proxy" };
      }
    }

    function renderSidebar() {
      const listEl = document.getElementById("acct-list");
      const countEl = document.getElementById("acct-count");
      countEl.textContent = `${state.accounts.length} 个`;
      listEl.innerHTML = "";

      if (state.accounts.length === 0) {
        listEl.innerHTML = `<div class="field-hint" style="padding:8px 6px">暂无账号，请点击上方预设添加。</div>`;
        return;
      }

      state.accounts.forEach((acc, idx) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "acct-item" + (idx === state.selectedIdx ? " active" : "");
        btn.id = `sidebar-item-${idx}`;
        btn.onclick = () => selectAccount(idx);
        btn.innerHTML = buildSidebarItemInner(acc);
        listEl.appendChild(btn);
      });
    }

    function buildSidebarItemInner(acc) {
      const proxyBadge = proxySummaryLabel(acc.proxy);
      const effRo = state.read_only || acc.read_only;
      const testBadge = acc._testState
        ? (acc._testState.ok
            ? `<span class="badge badge-direct">已连通</span>`
            : `<span class="badge badge-err">连接失败</span>`)
        : "";
      const roBadge = effRo
        ? `<span class="badge badge-ro">${state.read_only && !acc.read_only ? "全局只读" : "只读"}</span>`
        : "";
      const keyDisplay = (acc.name || "").trim() || "(未命名标识)";
      const mailDisplay = (acc.email || "").trim() || "未填写邮箱地址";

      return `
        <div class="acct-item-top">
          <span class="acct-key">${esc(keyDisplay)}</span>
          <span class="badge ${proxyBadge.cls}">${esc(proxyBadge.text)}</span>
        </div>
        <div class="acct-email">${esc(mailDisplay)}</div>
        ${(roBadge || testBadge) ? `<div class="acct-badges">${roBadge}${testBadge}</div>` : ""}
      `;
    }

    function syncSidebarItem(idx) {
      const el = document.getElementById(`sidebar-item-${idx}`);
      if (el && state.accounts[idx]) {
        el.innerHTML = buildSidebarItemInner(state.accounts[idx]);
      }
      updateDirtyUI();
    }

    function selectAccount(idx) {
      if (idx < 0 || idx >= state.accounts.length) return;
      state.selectedIdx = idx;
      renderSidebar();
      renderEditor();
    }

    function renderProxyChipsHTML(idx, currentProxy) {
      const current = (currentProxy || "").trim();
      const chips = [];
      const isDirect = current === "";
      chips.push(
        `<button type="button" class="chip ${isDirect ? "selected-direct" : ""}" onclick="setProxy(${idx}, '')">直连 / 无代理</button>`
      );

      for (const item of state.detectedProxies || []) {
        const s5 = item.socks5;
        const hp = item.http;
        chips.push(
          `<button type="button" class="chip ${current === s5 ? "selected" : ""}" onclick="setProxy(${idx}, '${esc(s5)}')">` +
          `<span class="mono">${esc(s5)}</span><span class="chip-sub">(${esc(item.label)})</span></button>`
        );
        chips.push(
          `<button type="button" class="chip ${current === hp ? "selected" : ""}" onclick="setProxy(${idx}, '${esc(hp)}')">` +
          `<span class="mono">${esc(hp)}</span></button>`
        );
      }
      return chips.join("");
    }

    function renderEditor() {
      const panel = document.getElementById("editor-panel");
      if (state.accounts.length === 0 || state.selectedIdx < 0 || state.selectedIdx >= state.accounts.length) {
        panel.innerHTML = `
          <div class="empty-state">
            <h2>尚未配置任何邮箱账号</h2>
            <p>点击上方预设（如「+ 163 邮箱」「+ Gmail」）即可创建首个邮箱配置；各账号可独立选择直连或本机代理。</p>
            <div style="display:flex;gap:8px;justify-content:center;flex-wrap:wrap">
              <button type="button" class="btn btn-primary" onclick="addPresetAccount('163')">+ 添加 163 邮箱（直连）</button>
              <button type="button" class="btn" onclick="addPresetAccount('gmail')">+ 添加 Gmail（代理）</button>
            </div>
          </div>
        `;
        return;
      }

      const idx = state.selectedIdx;
      const acc = state.accounts[idx];
      const guide = inferGuidance(acc);
      const pBadge = proxySummaryLabel(acc.proxy);
      const pwType = acc._showPw ? "text" : "password";
      const pwLabel = acc._showPw ? "隐藏" : "显示";
      const needsAdvOpen = !acc.imap_host || !acc.smtp_host || guide.kind === "custom" || !!acc.username;

      panel.innerHTML = `
        <div class="editor-head">
          <div>
            <div class="editor-title-row">
              <h2 class="editor-title" id="editor-key-heading">${esc((acc.name || "").trim() || "新账号")}</h2>
              <span class="badge ${pBadge.cls}" id="editor-proxy-badge">${esc(pBadge.text)}</span>
              ${(state.read_only || acc.read_only) ? `<span class="badge badge-ro">${state.read_only && !acc.read_only ? "全局只读生效中" : "账号只读"}</span>` : ""}
            </div>
            <div class="editor-sub">AI Agent 调用参数：<code id="agent-key-code">account="${esc((acc.name || "").trim() || "...")}"</code></div>
          </div>
          <div class="editor-actions">
            <button type="button" class="btn btn-primary" id="btn-test-${idx}" onclick="testAccount(${idx})">测试连接（IMAP + SMTP）</button>
            <button type="button" class="btn btn-danger" onclick="removeAccount(${idx})">删除账号</button>
          </div>
        </div>

        <div class="provider-tip">
          <div><strong>${esc(guide.label)} 授权提示：</strong>${esc(guide.authTip)}</div>
          ${guide.compatTip ? `<div>${esc(guide.compatTip)}</div>` : ""}
          ${guide.kind === "custom" ? `
            <div class="provider-tip-actions">
              <button type="button" class="btn btn-sm" onclick="fillOutlookPreset(${idx})">一键填入 Outlook / Office 365 参数</button>
            </div>
          ` : ""}
        </div>

        <div class="section first">
          <h3 class="section-title">身份与授权凭证</h3>
          <div class="field-grid">
            <div class="field">
              <label class="field-label" for="f-name-${idx}">账号标识（account key）</label>
              <input id="f-name-${idx}" class="input mono" type="text" value="${esc(acc.name)}"
                placeholder="如 163、gmail、work"
                oninput="onAccountField(${idx}, 'name', this.value)" />
              <span class="field-hint">供 AI Agent 在调用工具时指定账号，不可重复。</span>
            </div>

            <div class="field">
              <label class="field-label" for="f-email-${idx}">邮箱地址</label>
              <input id="f-email-${idx}" class="input" type="email" value="${esc(acc.email)}"
                placeholder="name@example.com"
                oninput="onAccountField(${idx}, 'email', this.value)" />
              <span class="field-hint">用于收发信件及默认 IMAP/SMTP 登录账号。</span>
            </div>

            <div class="field">
              <label class="field-label" for="f-dn-${idx}">发件人显示名（可选）</label>
              <input id="f-dn-${idx}" class="input" type="text" value="${esc(acc.display_name)}"
                placeholder="留空则使用邮箱默认名称"
                oninput="onAccountField(${idx}, 'display_name', this.value)" />
              <span class="field-hint">留空则不附加自定义名称（Gmail 等自动使用账号默认名）。</span>
            </div>

            <div class="field">
              <label class="field-label" for="f-pw-${idx}">客户端授权码 / 应用密码</label>
              <div class="input-group">
                <input id="f-pw-${idx}" class="input mono" type="${pwType}" value="${esc(acc.password)}"
                  placeholder="请填授权码或 App Password（非网页密码）"
                  oninput="onAccountField(${idx}, 'password', this.value)" />
                <button type="button" class="btn" id="btn-pw-${idx}" aria-pressed="${acc._showPw ? "true" : "false"}" onclick="togglePw(${idx})">${pwLabel}</button>
              </div>
              <span class="field-hint">仅写入本地 accounts.json，不会上传外部网络。</span>
            </div>
          </div>
        </div>

        <div class="section">
          <h3 class="section-title">代理路由与安全保护</h3>
          <div class="field-grid">
            <div class="field full">
              <label class="field-label" for="proxy-${idx}">本账号网络出口（留空 = 直连）</label>
              <input id="proxy-${idx}" class="input mono" type="text" value="${esc(acc.proxy)}"
                placeholder="留空直连，或填写 socks5://127.0.0.1:7890 / http://127.0.0.1:7890"
                oninput="onProxyInput(${idx}, this.value)" />
              <div class="chip-group" id="proxy-chips-${idx}">
                ${renderProxyChipsHTML(idx, acc.proxy)}
              </div>
              <span class="field-hint">支持单进程内不同账号分别直连或走不同代理（支持 socks5 / socks5h / socks4 / socks4a / http）。</span>
            </div>

            <div class="field full">
              <label class="switch-label" for="f-ro-${idx}">
                <input id="f-ro-${idx}" type="checkbox" ${acc.read_only ? "checked" : ""}
                  onchange="onAccountBool(${idx}, 'read_only', this.checked)" />
                <span>开启本账号只读保护（仅允许读信与搜索，禁止发信/移动/删改邮件）</span>
              </label>
              ${state.read_only ? `<div class="ro-override-note">当前已开启「全局只读保护」，本账号实际处于只读状态。</div>` : ""}
            </div>
          </div>
        </div>

        <details class="adv" ${needsAdvOpen ? "open" : ""}>
          <summary>IMAP / SMTP 服务器与登录参数（高级）</summary>
          <div class="adv-body field-grid">
            <div class="field">
              <label class="field-label" for="f-imap-host-${idx}">IMAP 主机 / 端口</label>
              <div class="server-row">
                <input id="f-imap-host-${idx}" class="input mono host-in" type="text" value="${esc(acc.imap_host)}"
                  placeholder="imap.example.com"
                  oninput="onAccountField(${idx}, 'imap_host', this.value)" />
                <input id="f-imap-port-${idx}" class="input mono port-in" type="number" min="1" max="65535" value="${Number(acc.imap_port) || 993}"
                  aria-label="IMAP 端口"
                  oninput="onAccountNum(${idx}, 'imap_port', this.value, 993)" />
                <label class="switch-label">
                  <input type="checkbox" ${acc.imap_ssl ? "checked" : ""} onchange="onAccountBool(${idx}, 'imap_ssl', this.checked)" />
                  <span>SSL</span>
                </label>
              </div>
            </div>

            <div class="field">
              <label class="field-label" for="f-smtp-host-${idx}">SMTP 主机 / 端口</label>
              <div class="server-row">
                <input id="f-smtp-host-${idx}" class="input mono host-in" type="text" value="${esc(acc.smtp_host)}"
                  placeholder="smtp.example.com"
                  oninput="onAccountField(${idx}, 'smtp_host', this.value)" />
                <input id="f-smtp-port-${idx}" class="input mono port-in" type="number" min="1" max="65535" value="${Number(acc.smtp_port) || 465}"
                  aria-label="SMTP 端口"
                  oninput="onAccountNum(${idx}, 'smtp_port', this.value, 465)" />
                <label class="switch-label">
                  <input type="checkbox" ${acc.smtp_ssl ? "checked" : ""} onchange="onAccountBool(${idx}, 'smtp_ssl', this.checked)" />
                  <span>SSL</span>
                </label>
              </div>
              <span class="field-hint">465 端口通常勾选 SSL；587 端口请取消勾选以使用 STARTTLS。</span>
            </div>

            <div class="field full">
              <label class="field-label" for="f-user-${idx}">独立登录用户名（可选）</label>
              <input id="f-user-${idx}" class="input mono" type="text" value="${esc(acc.username)}"
                placeholder="默认与邮箱地址一致，一般情况留空即可"
                oninput="onAccountField(${idx}, 'username', this.value)" />
            </div>
          </div>
        </details>

        <div class="test-panel" id="test-res-${idx}" aria-live="polite"></div>
      `;

      renderTestResult(idx);
    }

    function renderTestResult(idx) {
      const box = document.getElementById(`test-res-${idx}`);
      const acc = state.accounts[idx];
      if (!box || !acc) return;

      if (acc._testing) {
        box.className = "test-panel show";
        box.innerHTML = `<div class="test-panel-head"><span>正在握手测试 IMAP 与 SMTP...</span></div><div class="field-hint">将按当前设置的超时时间及代理策略发起连接。</div>`;
        return;
      }

      if (acc._testError) {
        box.className = "test-panel show err";
        box.innerHTML = `<div class="test-panel-head"><span>测试无法发起</span></div><div>${esc(acc._testError)}</div>`;
        return;
      }

      const res = acc._testState;
      if (!res) {
        box.className = "test-panel";
        box.innerHTML = "";
        return;
      }

      box.className = "test-panel show " + (res.ok ? "ok" : "err");
      const totalMs = res.elapsed_ms != null ? `${res.elapsed_ms} ms` : "";
      const imapMs = res.imap?.elapsed_ms != null ? `(${res.imap.elapsed_ms} ms)` : "";
      const smtpMs = res.smtp?.elapsed_ms != null ? `(${res.smtp.elapsed_ms} ms)` : "";
      box.innerHTML = `
        <div class="test-panel-head">
          <span>${res.ok ? "连接测试通过（IMAP + SMTP 均可用）" : "连接测试未全部通过"}</span>
          ${totalMs ? `<span class="test-ms">总耗时 ${esc(totalMs)}</span>` : ""}
        </div>
        <div class="test-lines">
          <div class="test-line">
            <span class="test-proto">IMAP</span>
            <span class="badge ${res.imap.ok ? "badge-direct" : "badge-err"}">${res.imap.ok ? "成功" : "失败"}</span>
            <span>${esc(res.imap.detail)}</span>
            <span class="test-ms">${esc(imapMs)}</span>
          </div>
          <div class="test-line">
            <span class="test-proto">SMTP</span>
            <span class="badge ${res.smtp.ok ? "badge-direct" : "badge-err"}">${res.smtp.ok ? "成功" : "失败"}</span>
            <span>${esc(res.smtp.detail)}</span>
            <span class="test-ms">${esc(smtpMs)}</span>
          </div>
        </div>
      `;
    }

    function onGlobalChange() {
      state.read_only = document.getElementById("global-readonly").checked;
      state.default_timeout = Number(document.getElementById("default-timeout").value) || 30;
      renderSidebar();
      renderEditor();
      updateDirtyUI();
    }

    function onAccountField(idx, field, val) {
      const acc = state.accounts[idx];
      if (!acc) return;
      acc[field] = val;
      if (field === "name") {
        const heading = document.getElementById("editor-key-heading");
        const code = document.getElementById("agent-key-code");
        const cleaned = val.trim() || "新账号";
        if (heading) heading.textContent = cleaned;
        if (code) code.textContent = `account="${val.trim() || "..."}"`;
      }
      syncSidebarItem(idx);
    }

    function onAccountNum(idx, field, val, fallback) {
      const acc = state.accounts[idx];
      if (!acc) return;
      const n = Number(val);
      acc[field] = Number.isFinite(n) && n > 0 ? n : fallback;
      updateDirtyUI();
    }

    function onAccountBool(idx, field, checked) {
      const acc = state.accounts[idx];
      if (!acc) return;
      acc[field] = !!checked;
      if (field === "read_only") {
        renderSidebar();
        renderEditor();
      }
      updateDirtyUI();
    }

    function onProxyInput(idx, val) {
      const acc = state.accounts[idx];
      if (!acc) return;
      acc.proxy = val;
      const badge = document.getElementById("editor-proxy-badge");
      if (badge) {
        const info = proxySummaryLabel(val);
        badge.className = "badge " + info.cls;
        badge.textContent = info.text;
      }
      const chipsEl = document.getElementById(`proxy-chips-${idx}`);
      if (chipsEl) {
        chipsEl.innerHTML = renderProxyChipsHTML(idx, val);
      }
      syncSidebarItem(idx);
    }

    function setProxy(idx, val) {
      const input = document.getElementById(`proxy-${idx}`);
      if (input) input.value = val;
      onProxyInput(idx, val);
    }

    function togglePw(idx) {
      const acc = state.accounts[idx];
      if (!acc) return;
      acc._showPw = !acc._showPw;
      const inp = document.getElementById(`f-pw-${idx}`);
      const btn = document.getElementById(`btn-pw-${idx}`);
      if (inp) inp.type = acc._showPw ? "text" : "password";
      if (btn) {
        btn.textContent = acc._showPw ? "隐藏" : "显示";
        btn.setAttribute("aria-pressed", acc._showPw ? "true" : "false");
      }
    }

    function fillOutlookPreset(idx) {
      const acc = state.accounts[idx];
      if (!acc) return;
      acc.imap_host = "outlook.office365.com";
      acc.imap_port = 993;
      acc.imap_ssl = true;
      acc.smtp_host = "smtp.office365.com";
      acc.smtp_port = 587;
      acc.smtp_ssl = false;
      if (!acc.name || acc.name === "mail") {
        const existing = new Set(state.accounts.map((a, i) => i === idx ? "" : a.name));
        if (!existing.has("outlook")) acc.name = "outlook";
      }
      renderSidebar();
      renderEditor();
      updateDirtyUI();
    }

    function addPresetAccount(kind) {
      const p = PRESETS[kind] || PRESETS["custom"];
      let name = p.key;
      const existing = new Set(state.accounts.map(a => (a.name || "").trim()));
      let n = 2;
      while (existing.has(name)) {
        name = `${p.key}_${n++}`;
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
        read_only: false,
        timeout: null,
        imap_id: null,
        folder_map: null,
        _showPw: false,
        _testing: false,
        _testState: null,
        _testError: ""
      });
      state.selectedIdx = state.accounts.length - 1;
      renderSidebar();
      renderEditor();
      updateDirtyUI();
      const emailInput = document.getElementById(`f-email-${state.selectedIdx}`);
      if (emailInput) emailInput.focus();
    }

    function removeAccount(idx) {
      if (idx < 0 || idx >= state.accounts.length) return;
      state.accounts.splice(idx, 1);
      if (state.accounts.length === 0) {
        state.selectedIdx = -1;
      } else if (state.selectedIdx >= state.accounts.length) {
        state.selectedIdx = state.accounts.length - 1;
      }
      renderSidebar();
      renderEditor();
      updateDirtyUI();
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
      if (acc.timeout != null && Number(acc.timeout) > 0) obj.timeout = Number(acc.timeout);
      if (acc.imap_id && typeof acc.imap_id === "object") obj.imap_id = acc.imap_id;
      if (acc.folder_map && typeof acc.folder_map === "object" && Object.keys(acc.folder_map).length > 0) {
        obj.folder_map = acc.folder_map;
      }
      return obj;
    }

    function buildPayload() {
      state.read_only = document.getElementById("global-readonly").checked;
      state.default_timeout = Number(document.getElementById("default-timeout").value) || 30;
      const accountsObj = {};
      for (let i = 0; i < state.accounts.length; i++) {
        const acc = state.accounts[i];
        const key = (acc.name || "").trim();
        if (!key) {
          selectAccount(i);
          throw new Error("存在空的账号标识，请先填写（如 163 / gmail）后再保存。");
        }
        if (accountsObj[key]) {
          selectAccount(i);
          throw new Error(`账号标识重复：${key}，请修改为唯一名称。`);
        }
        if (!(acc.email || "").trim()) {
          selectAccount(i);
          throw new Error(`账号「${key}」缺少邮箱地址。`);
        }
        if (!(acc.password || "").trim()) {
          selectAccount(i);
          throw new Error(`账号「${key}」缺少客户端授权码或应用密码。`);
        }
        if (!(acc.imap_host || "").trim() || !(acc.smtp_host || "").trim()) {
          selectAccount(i);
          throw new Error(`账号「${key}」缺少 IMAP 或 SMTP 主机地址（可在高级参数中填写）。`);
        }
        accountsObj[key] = toAccountPayload(acc);
      }
      return {
        read_only: state.read_only,
        default_timeout: state.default_timeout,
        accounts: accountsObj
      };
    }

    async function testAccount(idx) {
      const acc = state.accounts[idx];
      if (!acc) return;
      acc._testError = "";

      if (!(acc.email || "").trim() || !(acc.password || "").trim() || !(acc.imap_host || "").trim() || !(acc.smtp_host || "").trim()) {
        acc._testError = "请先填写邮箱地址、授权码以及 IMAP / SMTP 主机地址再测试连接。";
        renderTestResult(idx);
        return;
      }

      acc._testing = true;
      const btn = document.getElementById(`btn-test-${idx}`);
      if (btn) btn.disabled = true;
      renderTestResult(idx);

      try {
        const timeout = Number(document.getElementById("default-timeout").value) || 30;
        const res = await apiFetch("/api/test", {
          method: "POST",
          body: JSON.stringify({
            name: acc.name || "test",
            timeout,
            account: toAccountPayload(acc)
          })
        });
        acc._testState = res;
      } catch (e) {
        acc._testError = "测试请求失败：" + e.message;
      } finally {
        acc._testing = false;
        if (btn) btn.disabled = false;
        renderSidebar();
        if (state.selectedIdx === idx) renderTestResult(idx);
      }
    }

    async function refreshProxies() {
      const btn = document.getElementById("btn-reprobe");
      if (btn) btn.disabled = true;
      try {
        const data = await apiFetch("/api/proxies");
        state.detectedProxies = data.detected_proxies || [];
        renderProbeStatus();
        if (state.selectedIdx >= 0 && state.accounts[state.selectedIdx]) {
          const chipsEl = document.getElementById(`proxy-chips-${state.selectedIdx}`);
          if (chipsEl) {
            chipsEl.innerHTML = renderProxyChipsHTML(state.selectedIdx, state.accounts[state.selectedIdx].proxy);
          }
        }
      } catch (e) {
        showBanner("代理端口探测失败", e.message, "err");
      } finally {
        if (btn) btn.disabled = false;
      }
    }

    async function saveConfig() {
      const btn = document.getElementById("btn-save");
      if (btn) btn.disabled = true;
      try {
        const payload = buildPayload();
        const res = await apiFetch("/api/save", {
          method: "POST",
          body: JSON.stringify(payload)
        });
        state.savedSnapshot = computeSnapshot();
        updateDirtyUI();
        showBanner(
          `配置已保存（共 ${res.account_count} 个账号）`,
          `写入位置：${res.path}。若正通过 Magpie 或 Claude / Cursor 等客户端运行 MCP，可复制下方命令重载使新配置生效（自定义路径需确保 JC_MAIL_CONFIG 指向该文件）：`,
          "ok",
          "magpie library mcp off jc-mail; magpie library mcp on jc-mail"
        );
      } catch (e) {
        showBanner("保存失败", e.message, "err");
      } finally {
        if (btn && !state.isShutDown) btn.disabled = false;
      }
    }

    async function shutdownServer() {
      const dirty = state.savedSnapshot && computeSnapshot() !== state.savedSnapshot;
      if (dirty && !state._confirmShutdown) {
        state._confirmShutdown = true;
        showBanner(
          "尚有未保存的更改",
          "请先点击右上角「保存配置」，或再次点击「关闭服务」放弃未保存修改并退出。",
          "warn"
        );
        return;
      }
      try {
        await apiFetch("/api/shutdown", { method: "POST", body: "{}" });
        state.isShutDown = true;
        window.onbeforeunload = null;
        document.getElementById("btn-save").disabled = true;
        document.getElementById("btn-shutdown").disabled = true;
        showBanner("本地配置服务已停止", "所有本地服务端口已释放，您可以安全关闭此浏览器标签页。", "info");
      } catch (e) {
        showBanner("关闭请求失败", e.message, "err");
      }
    }

    async function init() {
      try {
        const data = await apiFetch("/api/config");
        state.configPath = data.config_path || "";
        const pathEl = document.getElementById("cfg-path");
        pathEl.textContent = state.configPath;
        pathEl.title = state.configPath;

        state.read_only = !!data.read_only;
        state.default_timeout = data.default_timeout || 30;
        state.detectedProxies = data.detected_proxies || [];
        document.getElementById("global-readonly").checked = state.read_only;
        document.getElementById("default-timeout").value = state.default_timeout;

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
          read_only: !!acc.read_only,
          timeout: acc.timeout ?? null,
          imap_id: acc.imap_id ?? null,
          folder_map: acc.folder_map ?? null,
          _showPw: false,
          _testing: false,
          _testState: null,
          _testError: ""
        }));

        state.selectedIdx = state.accounts.length > 0 ? 0 : -1;
        state.savedSnapshot = computeSnapshot();
        renderProbeStatus();
        renderSidebar();
        renderEditor();
        updateDirtyUI();
      } catch (e) {
        showBanner("加载配置失败", e.message, "err");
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


def _probe_local_port(port: int, timeout: float = 0.1) -> bool:
    """Return True if 127.0.0.1:<port> accepts a TCP connection within timeout."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(("127.0.0.1", port))
            return True
    except OSError:
        return False


def detect_local_proxies(
    ports: tuple[int, ...] | list[int] | None = None,
    timeout: float = 0.1,
) -> list[dict[str, Any]]:
    """Probe common localhost proxy ports in parallel and return listening endpoints."""
    target_ports = tuple(ports) if ports is not None else COMMON_PROXY_PORTS
    if not target_ports:
        return []

    def _check(port_num: int) -> tuple[int, bool]:
        return port_num, _probe_local_port(port_num, timeout=timeout)

    results: dict[int, bool] = {}
    max_workers = min(len(target_ports), 12)
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        for port_num, is_open in pool.map(_check, target_ports):
            results[port_num] = is_open

    detected: list[dict[str, Any]] = []
    for port_num in target_ports:
        if results.get(port_num):
            detected.append(
                {
                    "host": "127.0.0.1",
                    "port": port_num,
                    "socks5": f"socks5://127.0.0.1:{port_num}",
                    "http": f"http://127.0.0.1:{port_num}",
                    "label": _PROXY_PORT_HINTS.get(port_num, "本地代理"),
                }
            )
    return detected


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

    total_start = time.perf_counter()
    imap_res: dict[str, Any] = {"ok": False, "detail": "", "elapsed_ms": 0}
    smtp_res: dict[str, Any] = {"ok": False, "detail": "", "elapsed_ms": 0}

    # 1. Test IMAP
    imap_start = time.perf_counter()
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
        imap_res["elapsed_ms"] = round((time.perf_counter() - imap_start) * 1000)

    # 2. Test SMTP
    smtp_start = time.perf_counter()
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
        smtp_res["elapsed_ms"] = round((time.perf_counter() - smtp_start) * 1000)

    return {
        "ok": bool(imap_res["ok"] and smtp_res["ok"]),
        "elapsed_ms": round((time.perf_counter() - total_start) * 1000),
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
                data["detected_proxies"] = detect_local_proxies()
                self._send_json(HTTPStatus.OK, data)
                return

            if parsed.path == "/api/proxies":
                if not self._check_api_token():
                    return
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "detected_proxies": detect_local_proxies(),
                        "checked_ports": list(COMMON_PROXY_PORTS),
                    },
                )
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
