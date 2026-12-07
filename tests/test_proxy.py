"""Tests for isolated per-account proxy socket creation."""

from __future__ import annotations

import socket
from unittest.mock import MagicMock

import socks

from jc_mail_mcp.config import parse_proxy_url
from jc_mail_mcp.providers.proxy import create_proxied_socket


def test_direct_socket_uses_socket_create_connection(monkeypatch) -> None:
    fake_sock = MagicMock(spec=socket.socket)
    mock_create = MagicMock(return_value=fake_sock)
    monkeypatch.setattr(socket, "create_connection", mock_create)

    sock = create_proxied_socket("imap.163.com", 993, timeout=15.0, proxy_config=None)
    assert sock is fake_sock
    mock_create.assert_called_once_with(("imap.163.com", 993), timeout=15.0)


def test_proxied_socket_uses_socksocket_without_global_mutation(monkeypatch) -> None:
    orig_socksocket = socks.socksocket
    original_default_proxy = socks.get_default_proxy()
    original_socket_cls = socket.socket

    created_instances: list[MagicMock] = []

    def _fake_socksocket(*args, **kwargs):
        inst = MagicMock()
        created_instances.append(inst)
        return inst

    monkeypatch.setattr(socks, "socksocket", _fake_socksocket)
    proxy_cfg = parse_proxy_url("socks5://user:pw@127.0.0.1:7890")
    sock = create_proxied_socket("imap.gmail.com", 993, timeout=20.0, proxy_config=proxy_cfg)

    assert len(created_instances) == 1
    assert sock is created_instances[0]
    sock.set_proxy.assert_called_once_with(
        proxy_type=socks.SOCKS5,
        addr="127.0.0.1",
        port=7890,
        rdns=True,
        username="user",
        password="pw",
    )
    sock.settimeout.assert_called_once_with(20.0)
    sock.connect.assert_called_once_with(("imap.gmail.com", 993))

    # Global socket and default proxy remain untouched.
    assert orig_socksocket.default_proxy == original_default_proxy
    assert socket.socket is original_socket_cls
