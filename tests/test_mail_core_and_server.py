"""Tests for MailCore safety checks and FastMCP tool registration."""

from __future__ import annotations

import asyncio

import pytest

from jc_mail_mcp.config import AppConfig
from jc_mail_mcp.mail_core import MailCore
from jc_mail_mcp.server import mcp


def _sample_config(*, global_read_only: bool = False, acc_read_only: bool = False) -> AppConfig:
    return AppConfig.model_validate(
        {
            "read_only": global_read_only,
            "accounts": {
                "163": {
                    "email": "me@163.com",
                    "password": "secret-163-password",
                    "imap_host": "imap.163.com",
                    "smtp_host": "smtp.163.com",
                    "proxy": None,
                    "read_only": acc_read_only,
                },
                "gmail": {
                    "email": "me@gmail.com",
                    "password": "secret-gmail-password",
                    "imap_host": "imap.gmail.com",
                    "smtp_host": "smtp.gmail.com",
                    "proxy": "socks5://127.0.0.1:7890",
                    "read_only": False,
                },
            },
        }
    )


def test_list_accounts_sanitized() -> None:
    core = MailCore(config=_sample_config(acc_read_only=True))
    accounts = core.list_accounts()
    assert len(accounts) == 2
    by_name = {a.name: a for a in accounts}
    assert by_name["163"].read_only is True
    assert by_name["163"].proxy_enabled is False
    assert by_name["gmail"].proxy_enabled is True
    assert by_name["gmail"].proxy_scheme == "socks5"
    serialized = str([a.model_dump() for a in accounts])
    assert "secret-163-password" not in serialized
    assert "secret-gmail-password" not in serialized


def test_read_only_blocks_send_and_manage() -> None:
    core_acc_ro = MailCore(config=_sample_config(acc_read_only=True))
    with pytest.raises(PermissionError, match="read-only"):
        core_acc_ro.send_email("163", "a@b.com", "hi", "body", confirm=True)
    with pytest.raises(PermissionError, match="read-only"):
        core_acc_ro.manage_email("163", "101", "trash")

    core_global_ro = MailCore(config=_sample_config(global_read_only=True))
    with pytest.raises(PermissionError, match="read-only"):
        core_global_ro.send_email("gmail", "a@b.com", "hi", "body", confirm=False)


def test_uid_validation() -> None:
    core = MailCore(config=_sample_config())
    with pytest.raises(ValueError, match="numeric IMAP UID"):
        core.read_email("163", "not-a-uid")
    with pytest.raises(ValueError, match="numeric IMAP UID"):
        core.manage_email("163", "", "mark_read")


def test_mcp_registers_exact_seven_tools() -> None:
    tools = asyncio.run(mcp.list_tools())
    names = {t.name for t in tools}
    assert names == {
        "list_accounts",
        "list_emails",
        "search_emails",
        "read_email",
        "download_attachment",
        "send_email",
        "manage_email",
    }
