"""Tests for the local web configuration UI server."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from jc_mail_mcp import config_ui


def _http_call(
    url: str,
    *,
    method: str = "GET",
    token: str | None = None,
    payload: dict | None = None,
) -> tuple[int, str]:
    headers: dict[str, str] = {}
    if token is not None:
        headers["X-Token"] = token
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode("utf-8")


def test_config_ui_auth_save_and_test(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_path = tmp_path / "accounts.json"
    cfg_path.write_text(
        json.dumps(
            {
                "read_only": False,
                "default_timeout": 30,
                "accounts": {
                    "163": {
                        "email": "your_name@163.com",
                        "display_name": "Your Name",
                        "password": "YOUR_163_AUTH_CODE",
                        "imap_host": "imap.163.com",
                        "smtp_host": "smtp.163.com",
                        "proxy": None,
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    server, url, token = config_ui.create_config_ui_server(config_path=cfg_path, port=0)
    base_url = url.split("/?", 1)[0]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        # 1. HTML page enforces query token
        bad_code, _ = _http_call(f"{base_url}/?token=wrong")
        assert bad_code == 403
        ok_code, html = _http_call(url)
        assert ok_code == 200
        assert "jc-mail-mcp" in html

        # 2. API rejects missing/wrong token
        api_bad, _ = _http_call(f"{base_url}/api/config")
        assert api_bad == 403

        # 3. GET /api/config clears YOUR_*/your_* placeholders for clean input
        api_ok, raw_cfg = _http_call(f"{base_url}/api/config", token=token)
        assert api_ok == 200
        parsed_cfg = json.loads(raw_cfg)
        assert parsed_cfg["config_path"] == str(cfg_path.resolve())
        assert parsed_cfg["accounts"]["163"]["email"] == ""
        assert parsed_cfg["accounts"]["163"]["display_name"] == ""
        assert parsed_cfg["accounts"]["163"]["password"] == ""

        # 4. POST /api/save rejects invalid proxy and persists valid config
        invalid_status, _ = _http_call(
            f"{base_url}/api/save",
            method="POST",
            token=token,
            payload={
                "read_only": False,
                "default_timeout": 30,
                "accounts": {
                    "gmail": {
                        "email": "me@gmail.com",
                        "password": "app-password",
                        "imap_host": "imap.gmail.com",
                        "smtp_host": "smtp.gmail.com",
                        "proxy": "ftp://127.0.0.1:21",
                    }
                },
            },
        )
        assert invalid_status == 400

        save_status, save_body = _http_call(
            f"{base_url}/api/save",
            method="POST",
            token=token,
            payload={
                "read_only": False,
                "default_timeout": 20,
                "accounts": {
                    "163": {
                        "email": "real@163.com",
                        "password": "real-auth-code",
                        "imap_host": "imap.163.com",
                        "smtp_host": "smtp.163.com",
                        "proxy": None,
                    }
                },
            },
        )
        assert save_status == 200
        assert json.loads(save_body)["account_count"] == 1
        saved_disk = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert saved_disk["accounts"]["163"]["password"] == "real-auth-code"

        # 5. POST /api/test runs mocked IMAP + SMTP connectivity test
        class _FakeIMAP:
            def __init__(self, **kwargs):
                pass

            def login(self, u, p):
                return ("OK", [b"ok"])

            def xatom(self, *args):
                return ("OK", [b"ok"])

            def list(self):
                return ("OK", [b'(\\HasNoChildren) "/" "INBOX"'])

            def select(self, folder, readonly=True):
                return ("OK", [b"1"])

            def logout(self):
                return ("BYE", [])

        class _FakeSMTP:
            def __init__(self, **kwargs):
                pass

            def login(self, u, p):
                return (235, b"ok")

            def quit(self):
                return (221, b"bye")

        monkeypatch.setattr(config_ui, "ProxiedIMAP4_SSL", _FakeIMAP)
        monkeypatch.setattr(config_ui, "ProxiedSMTP_SSL", _FakeSMTP)

        test_status, test_body = _http_call(
            f"{base_url}/api/test",
            method="POST",
            token=token,
            payload={
                "name": "163",
                "timeout": 15,
                "account": {
                    "email": "real@163.com",
                    "password": "real-auth-code",
                    "imap_host": "imap.163.com",
                    "smtp_host": "smtp.163.com",
                    "proxy": None,
                },
            },
        )
        assert test_status == 200
        test_res = json.loads(test_body)
        assert test_res["ok"] is True
        assert test_res["imap"]["ok"] is True
        assert test_res["smtp"]["ok"] is True
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
