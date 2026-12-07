"""Per-account isolated proxy socket factory and stdlib IMAP/SMTP subclasses."""

from __future__ import annotations

import imaplib
import smtplib
import socket
import ssl
import sys

import socks

from jc_mail_mcp.config import ProxyConfig

_PROXY_TYPE_MAP: dict[str, int] = {
    "socks5": socks.SOCKS5,
    "socks5h": socks.SOCKS5,
    "socks4": socks.SOCKS4,
    "socks4a": socks.SOCKS4,
    "http": socks.HTTP,
}


def create_proxied_socket(
    host: str,
    port: int,
    timeout: float | None,
    proxy_config: ProxyConfig | None,
) -> socket.socket:
    """Create a TCP socket directly or via a per-connection PySocks tunnel.

    Never mutates global ``socks.default_proxy`` or ``socket.socket`` so direct
    accounts and proxied accounts coexist cleanly in the same process.
    """
    if timeout is not None and not timeout:
        raise ValueError("Non-blocking socket (timeout=0) is not supported")

    if proxy_config is None:
        if timeout is not None:
            return socket.create_connection((host, port), timeout=timeout)
        return socket.create_connection((host, port))

    proxy_type = _PROXY_TYPE_MAP.get(proxy_config.scheme)
    if proxy_type is None:
        raise ValueError(f"Unsupported proxy scheme: {proxy_config.scheme!r}")

    sock = socks.socksocket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.set_proxy(
            proxy_type=proxy_type,
            addr=proxy_config.host,
            port=proxy_config.port,
            rdns=proxy_config.rdns,
            username=proxy_config.username,
            password=proxy_config.password,
        )
        if timeout is not None:
            sock.settimeout(timeout)
        sock.connect((host, port))
        return sock
    except Exception:
        sock.close()
        raise


class ProxiedIMAP4(imaplib.IMAP4):
    """IMAP4 client supporting isolated per-instance proxy sockets."""

    def __init__(
        self,
        host: str = "",
        port: int = imaplib.IMAP4_PORT,
        timeout: float | None = None,
        proxy_config: ProxyConfig | None = None,
    ) -> None:
        # Must be set before super().__init__ because IMAP4.__init__ connects immediately.
        self._proxy_config = proxy_config
        super().__init__(host=host, port=port, timeout=timeout)

    def _create_socket(self, timeout: float | None) -> socket.socket:
        host = self.host or "localhost"
        sys.audit("imaplib.open", self, self.host, self.port)
        return create_proxied_socket(host, self.port, timeout, self._proxy_config)


class ProxiedIMAP4_SSL(imaplib.IMAP4_SSL):
    """IMAP4_SSL client supporting isolated per-instance proxy sockets."""

    def __init__(
        self,
        host: str = "",
        port: int = imaplib.IMAP4_SSL_PORT,
        ssl_context: ssl.SSLContext | None = None,
        timeout: float | None = None,
        proxy_config: ProxyConfig | None = None,
    ) -> None:
        # Must be set before super().__init__ because IMAP4.__init__ connects immediately.
        self._proxy_config = proxy_config
        super().__init__(
            host=host,
            port=port,
            ssl_context=ssl_context,
            timeout=timeout,
        )

    def _create_socket(self, timeout: float | None) -> socket.socket:
        host = self.host or "localhost"
        sys.audit("imaplib.open", self, self.host, self.port)
        sock = create_proxied_socket(host, self.port, timeout, self._proxy_config)
        try:
            return self.ssl_context.wrap_socket(sock, server_hostname=self.host)
        except Exception:
            sock.close()
            raise


class ProxiedSMTP(smtplib.SMTP):
    """SMTP client supporting isolated per-instance proxy sockets."""

    def __init__(
        self,
        host: str = "",
        port: int = 0,
        local_hostname: str | None = None,
        timeout: float = socket._GLOBAL_DEFAULT_TIMEOUT,  # type: ignore[attr-defined]
        source_address: tuple[str, int] | None = None,
        proxy_config: ProxyConfig | None = None,
    ) -> None:
        self._proxy_config = proxy_config
        super().__init__(
            host=host,
            port=port,
            local_hostname=local_hostname,
            timeout=timeout,
            source_address=source_address,
        )

    def _get_socket(
        self,
        host: str,
        port: int,
        timeout: float | None,
    ) -> socket.socket:
        if self.debuglevel > 0:
            self._print_debug("connect: to", (host, port), self.source_address)
        effective_timeout = (
            None
            if timeout is socket._GLOBAL_DEFAULT_TIMEOUT  # type: ignore[attr-defined]
            else timeout
        )
        return create_proxied_socket(host, port, effective_timeout, self._proxy_config)


class ProxiedSMTP_SSL(smtplib.SMTP_SSL):
    """SMTP_SSL client supporting isolated per-instance proxy sockets."""

    def __init__(
        self,
        host: str = "",
        port: int = 0,
        local_hostname: str | None = None,
        timeout: float = socket._GLOBAL_DEFAULT_TIMEOUT,  # type: ignore[attr-defined]
        source_address: tuple[str, int] | None = None,
        context: ssl.SSLContext | None = None,
        proxy_config: ProxyConfig | None = None,
    ) -> None:
        self._proxy_config = proxy_config
        super().__init__(
            host=host,
            port=port,
            local_hostname=local_hostname,
            timeout=timeout,
            source_address=source_address,
            context=context,
        )

    def _get_socket(
        self,
        host: str,
        port: int,
        timeout: float | None,
    ) -> socket.socket:
        if self.debuglevel > 0:
            self._print_debug("connect:", (host, port))
        effective_timeout = (
            None
            if timeout is socket._GLOBAL_DEFAULT_TIMEOUT  # type: ignore[attr-defined]
            else timeout
        )
        sock = create_proxied_socket(host, port, effective_timeout, self._proxy_config)
        try:
            server_hostname = getattr(self, "_host", None) or host
            return self.context.wrap_socket(sock, server_hostname=server_hostname)
        except Exception:
            sock.close()
            raise
