"""Tests for configuration loading and proxy URL parsing."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jc_mail_mcp.config import (
    AppConfig,
    load_config,
    parse_proxy_url,
    resolve_config_path,
)


def test_parse_proxy_url_none_and_blank() -> None:
    assert parse_proxy_url(None) is None
    assert parse_proxy_url("") is None
    assert parse_proxy_url("   ") is None


def test_parse_proxy_url_schemes_and_rdns() -> None:
    p_socks5 = parse_proxy_url("socks5://127.0.0.1:7890")
    assert p_socks5 is not None
    assert p_socks5.scheme == "socks5"
    assert p_socks5.host == "127.0.0.1"
    assert p_socks5.port == 7890
    assert p_socks5.rdns is True

    p_http = parse_proxy_url("http://user:pass%401@proxy.local:8080")
    assert p_http is not None
    assert p_http.scheme == "http"
    assert p_http.username == "user"
    assert p_http.password == "pass@1"
    assert p_http.port == 8080
    assert p_http.rdns is False

    p_socks4 = parse_proxy_url("socks4://127.0.0.1:1080")
    assert p_socks4 is not None
    assert p_socks4.rdns is False

    p_socks4a = parse_proxy_url("socks4a://127.0.0.1:1080")
    assert p_socks4a is not None
    assert p_socks4a.rdns is True


def test_parse_proxy_url_invalid() -> None:
    with pytest.raises(ValueError, match="Unsupported proxy scheme"):
        parse_proxy_url("ftp://127.0.0.1:21")
    with pytest.raises(ValueError, match="missing a valid port"):
        parse_proxy_url("socks5://127.0.0.1")
    with pytest.raises(ValueError, match="missing a host"):
        parse_proxy_url("socks5://:7890")


def test_load_config_and_secret_redaction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_file = tmp_path / "custom_accounts.json"
    cfg_file.write_text(
        json.dumps(
            {
                "read_only": False,
                "default_timeout": 25,
                "accounts": {
                    "163": {
                        "email": "me@163.com",
                        "password": "secret-163-code",
                        "imap_host": "imap.163.com",
                        "smtp_host": "smtp.163.com",
                        "proxy": None,
                        "read_only": True,
                    },
                    "gmail": {
                        "email": "me@gmail.com",
                        "password": "secret-gmail-app-pass",
                        "imap_host": "imap.gmail.com",
                        "smtp_host": "smtp.gmail.com",
                        "proxy": "socks5://127.0.0.1:10808",
                    },
                },
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setenv("JC_MAIL_CONFIG", str(cfg_file))
    resolved = resolve_config_path()
    assert resolved == cfg_file

    cfg = load_config()
    assert isinstance(cfg, AppConfig)
    assert cfg.is_read_only("163") is True
    assert cfg.is_read_only("gmail") is False
    assert cfg.get_timeout("163") == 25
    assert cfg.accounts["163"].login_username == "me@163.com"
    assert "secret-163-code" not in repr(cfg.accounts["163"])
    assert "secret-gmail-app-pass" not in str(cfg)


def test_global_read_only_overrides_account() -> None:
    cfg = AppConfig.model_validate(
        {
            "read_only": True,
            "accounts": {
                "163": {
                    "email": "me@163.com",
                    "password": "code",
                    "imap_host": "imap.163.com",
                    "smtp_host": "smtp.163.com",
                    "read_only": False,
                }
            },
        }
    )
    assert cfg.is_read_only("163") is True


def test_resolve_config_missing_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JC_MAIL_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    with pytest.raises(FileNotFoundError, match="accounts.example.json"):
        resolve_config_path()


def test_account_config_rejects_blank_required_fields() -> None:
    from jc_mail_mcp.config import AccountConfig

    with pytest.raises(ValueError, match="empty"):
        AccountConfig(
            email="   ",
            password="secret",
            imap_host="imap.163.com",
            smtp_host="smtp.163.com",
        )
    with pytest.raises(ValueError, match="Password"):
        AccountConfig(
            email="me@163.com",
            password="   ",
            imap_host="imap.163.com",
            smtp_host="smtp.163.com",
        )
