"""Configuration loading and proxy URL validation for jc-mail-mcp."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import unquote, urlparse

from pydantic import BaseModel, Field, SecretStr, field_validator

SUPPORTED_PROXY_SCHEMES = frozenset({"socks5", "socks5h", "socks4", "socks4a", "http"})


@dataclass(frozen=True, slots=True)
class ProxyConfig:
    """Parsed proxy endpoint configuration."""

    scheme: str
    host: str
    port: int
    username: str | None = None
    password: str | None = None
    rdns: bool = True


def parse_proxy_url(url: str | None) -> ProxyConfig | None:
    """Parse and validate a proxy URL string.

    Returns ``None`` when ``url`` is ``None`` or blank whitespace.
    """
    if url is None:
        return None
    cleaned = url.strip()
    if not cleaned:
        return None

    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in SUPPORTED_PROXY_SCHEMES:
        supported = ", ".join(sorted(SUPPORTED_PROXY_SCHEMES))
        raise ValueError(
            f"Unsupported proxy scheme {parsed.scheme!r}; expected one of: {supported}"
        )

    host = parsed.hostname
    if not host:
        raise ValueError(f"Proxy URL {url!r} is missing a host.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"Proxy URL {url!r} has an invalid port.") from exc

    if port is None or not (1 <= port <= 65535):
        raise ValueError(f"Proxy URL {url!r} is missing a valid port (1-65535).")

    username = unquote(parsed.username) if parsed.username is not None else None
    password = unquote(parsed.password) if parsed.password is not None else None
    rdns = scheme in {"socks5", "socks5h", "socks4a"}

    return ProxyConfig(
        scheme=scheme,
        host=host,
        port=port,
        username=username,
        password=password,
        rdns=rdns,
    )


class AccountConfig(BaseModel):
    """Configuration for a single email account."""

    provider: Literal["imap_smtp"] = "imap_smtp"
    email: str
    display_name: str | None = None
    username: str | None = None
    password: SecretStr
    imap_host: str
    imap_port: int = Field(default=993, ge=1, le=65535)
    imap_ssl: bool = True
    smtp_host: str
    smtp_port: int = Field(default=465, ge=1, le=65535)
    smtp_ssl: bool = True
    proxy: str | None = None
    read_only: bool = False
    timeout: int | None = Field(default=None, ge=1, le=300)
    imap_id: dict[str, str] | None = None
    folder_map: dict[str, str] = Field(default_factory=dict)

    @field_validator("email", "imap_host", "smtp_host")
    @classmethod
    def _validate_non_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be empty or whitespace.")
        return cleaned

    @field_validator("password")
    @classmethod
    def _validate_password(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("Password / authorization code cannot be empty.")
        return value

    @field_validator("display_name", "username")
    @classmethod
    def _validate_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("proxy")
    @classmethod
    def _validate_proxy(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        parse_proxy_url(value)
        return value.strip()

    @property
    def login_username(self) -> str:
        """Username used for IMAP/SMTP authentication."""
        return self.username or self.email

    @property
    def parsed_proxy(self) -> ProxyConfig | None:
        """Parsed proxy configuration, or ``None`` for direct connection."""
        return parse_proxy_url(self.proxy)


class AppConfig(BaseModel):
    """Top-level configuration loaded from accounts.json."""

    read_only: bool = False
    default_timeout: int = Field(default=30, ge=1, le=300)
    accounts: dict[str, AccountConfig] = Field(default_factory=dict)

    def get_account(self, account_name: str) -> AccountConfig:
        """Return the account config or raise KeyError with available names."""
        if account_name not in self.accounts:
            available = ", ".join(sorted(self.accounts)) or "(none)"
            raise KeyError(
                f"Unknown account {account_name!r}. Configured accounts: {available}"
            )
        return self.accounts[account_name]

    def is_read_only(self, account_name: str) -> bool:
        """Return effective read-only state (global OR account-level)."""
        return self.read_only or self.get_account(account_name).read_only

    def get_timeout(self, account_name: str) -> int:
        """Return effective socket timeout in seconds for an account."""
        account = self.get_account(account_name)
        return account.timeout if account.timeout is not None else self.default_timeout


def resolve_config_path(explicit_path: str | Path | None = None) -> Path:
    """Locate the accounts configuration file according to precedence rules."""
    if explicit_path is not None:
        path = Path(explicit_path).expanduser()
        if not path.is_file():
            raise FileNotFoundError(
                f"Config file not found at {path}. "
                "Copy accounts.example.json to accounts.json or set JC_MAIL_CONFIG."
            )
        return path

    env_path = os.environ.get("JC_MAIL_CONFIG")
    if env_path:
        path = Path(env_path).expanduser()
        if not path.is_file():
            raise FileNotFoundError(
                f"Config file specified by JC_MAIL_CONFIG not found: {path}. "
                "Copy accounts.example.json to accounts.json or update JC_MAIL_CONFIG."
            )
        return path

    candidates = [
        Path.cwd() / "accounts.json",
        Path.home() / ".config" / "jc-mail-mcp" / "accounts.json",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate

    searched = ", ".join(str(p) for p in candidates)
    raise FileNotFoundError(
        f"No accounts.json config file found (checked: {searched}). "
        "Copy accounts.example.json to accounts.json or set JC_MAIL_CONFIG."
    )


def load_config(path: str | Path | None = None) -> AppConfig:
    """Load and validate ``AppConfig`` from disk."""
    resolved = resolve_config_path(path)
    raw_text = resolved.read_text(encoding="utf-8")
    data = json.loads(raw_text)
    return AppConfig.model_validate(data)
