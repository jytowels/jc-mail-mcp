"""Core business logic layer for jc-mail-mcp (decoupled from MCP transport)."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Literal

from jc_mail_mcp.config import AppConfig, load_config, resolve_config_path
from jc_mail_mcp.models import (
    AccountSummary,
    DownloadResult,
    EmailDetail,
    EmailSummary,
    ManageResult,
    SendResult,
)
from jc_mail_mcp.providers.base import BaseMailProvider
from jc_mail_mcp.providers.imap_smtp import ImapSmtpProvider
from jc_mail_mcp.providers.mime_utils import parse_address_list


def _validate_uid(uid: str, field_name: str = "uid") -> str:
    cleaned = uid.strip()
    if not cleaned or not cleaned.isdigit():
        raise ValueError(f"{field_name!r} must be a non-empty numeric IMAP UID string, got {uid!r}.")
    return cleaned


class MailCore:
    """Thread-safe coordinator managing account configuration and mail providers."""

    def __init__(
        self,
        config: AppConfig | None = None,
        config_path: str | Path | None = None,
    ) -> None:
        self._explicit_config = config is not None
        self._config: AppConfig | None = config
        self._config_path_arg = config_path
        self._resolved_path: Path | None = None
        self._config_mtime_ns: int | None = None
        self._providers: dict[str, BaseMailProvider] = {}
        self._lock = threading.RLock()

    def _get_config(self) -> AppConfig:
        with self._lock:
            if self._explicit_config and self._config is not None:
                return self._config

            resolved = resolve_config_path(self._config_path_arg)
            mtime_ns = resolved.stat().st_mtime_ns
            if (
                self._config is None
                or self._resolved_path != resolved
                or self._config_mtime_ns != mtime_ns
            ):
                new_cfg = load_config(resolved)
                self._close_providers_unlocked()
                self._config = new_cfg
                self._resolved_path = resolved
                self._config_mtime_ns = mtime_ns
            return self._config

    def _close_providers_unlocked(self) -> None:
        for provider in self._providers.values():
            try:
                provider.close()
            except Exception:
                pass
        self._providers.clear()

    def get_provider(self, account: str) -> BaseMailProvider:
        """Return a cached provider instance for ``account``."""
        with self._lock:
            cfg = self._get_config()
            account_cfg = cfg.get_account(account)
            if account not in self._providers:
                if account_cfg.provider == "imap_smtp":
                    self._providers[account] = ImapSmtpProvider(
                        account_name=account,
                        config=account_cfg,
                        timeout=cfg.get_timeout(account),
                    )
                else:
                    raise ValueError(f"Unsupported provider type: {account_cfg.provider!r}")
            return self._providers[account]

    def list_accounts(self) -> list[AccountSummary]:
        """Return sanitized summaries of all configured accounts."""
        cfg = self._get_config()
        summaries: list[AccountSummary] = []
        for name, acc in cfg.accounts.items():
            proxy = acc.parsed_proxy
            summaries.append(
                AccountSummary(
                    name=name,
                    email=acc.email,
                    provider=acc.provider,
                    read_only=cfg.is_read_only(name),
                    proxy_enabled=proxy is not None,
                    proxy_scheme=proxy.scheme if proxy is not None else None,
                )
            )
        return summaries

    def list_emails(
        self,
        account: str,
        folder: str = "INBOX",
        limit: int = 10,
        unread_only: bool = False,
    ) -> list[EmailSummary]:
        """List lightweight email summaries for an account."""
        provider = self.get_provider(account)
        return provider.list_emails(folder=folder, limit=limit, unread_only=unread_only)

    def search_emails(
        self,
        account: str,
        query: str,
        folder: str = "INBOX",
        limit: int = 10,
    ) -> list[EmailSummary]:
        """Search emails in a folder and return lightweight summaries."""
        provider = self.get_provider(account)
        return provider.search_emails(query=query, folder=folder, limit=limit)

    def read_email(
        self,
        account: str,
        uid: str,
        folder: str = "INBOX",
        max_chars: int = 8000,
    ) -> EmailDetail:
        """Read cleaned email body and attachment metadata by UID."""
        clean_uid = _validate_uid(uid)
        provider = self.get_provider(account)
        return provider.read_email(uid=clean_uid, folder=folder, max_chars=max_chars)

    def download_attachment(
        self,
        account: str,
        uid: str,
        filename: str,
        save_dir: str,
        folder: str = "INBOX",
    ) -> DownloadResult:
        """Download a specific attachment to ``save_dir``."""
        clean_uid = _validate_uid(uid)
        provider = self.get_provider(account)
        return provider.download_attachment(
            uid=clean_uid,
            filename=filename,
            save_dir=save_dir,
            folder=folder,
        )

    def send_email(
        self,
        account: str,
        to: str | list[str],
        subject: str,
        body: str,
        reply_to_uid: str | None = None,
        folder: str = "INBOX",
        cc: str | list[str] | None = None,
        confirm: bool = False,
    ) -> SendResult:
        """Send or reply to an email unless read-only mode blocks write operations."""
        cfg = self._get_config()
        if cfg.is_read_only(account):
            raise PermissionError(
                f"Account {account!r} is in read-only mode; sending emails is disabled."
            )

        to_list = parse_address_list(to)
        if not to_list:
            raise ValueError("At least one valid recipient address in 'to' is required.")
        cc_list = parse_address_list(cc)
        clean_reply_uid = _validate_uid(reply_to_uid, "reply_to_uid") if reply_to_uid else None

        provider = self.get_provider(account)
        return provider.send_email(
            to=to_list,
            subject=subject,
            body=body,
            reply_to_uid=clean_reply_uid,
            folder=folder,
            cc=cc_list,
            confirm=confirm,
        )

    def manage_email(
        self,
        account: str,
        uid: str,
        action: Literal["mark_read", "mark_unread", "trash"],
        folder: str = "INBOX",
    ) -> ManageResult:
        """Mark read/unread or move to Trash unless read-only mode is enabled."""
        cfg = self._get_config()
        if cfg.is_read_only(account):
            raise PermissionError(
                f"Account {account!r} is in read-only mode; modifying emails is disabled."
            )
        clean_uid = _validate_uid(uid)
        provider = self.get_provider(account)
        return provider.manage_email(uid=clean_uid, action=action, folder=folder)

    def close(self) -> None:
        """Close all cached providers."""
        with self._lock:
            self._close_providers_unlocked()
