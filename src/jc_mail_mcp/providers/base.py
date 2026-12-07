"""Abstract mail provider interface for jc-mail-mcp."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Literal

from jc_mail_mcp.models import (
    DownloadResult,
    EmailDetail,
    EmailSummary,
    ManageResult,
    SendResult,
)


class BaseMailProvider(ABC):
    """Abstract base class for email providers (IMAP/SMTP, future OAuth2/REST)."""

    @abstractmethod
    def list_emails(
        self,
        folder: str = "INBOX",
        limit: int = 10,
        unread_only: bool = False,
    ) -> list[EmailSummary]:
        """List lightweight email summaries ordered newest-first."""

    @abstractmethod
    def search_emails(
        self,
        query: str,
        folder: str = "INBOX",
        limit: int = 10,
    ) -> list[EmailSummary]:
        """Search emails in a folder and return lightweight summaries."""

    @abstractmethod
    def read_email(
        self,
        uid: str,
        folder: str = "INBOX",
        max_chars: int = 8000,
    ) -> EmailDetail:
        """Fetch full message by UID, clean body text, and list attachment metadata."""

    @abstractmethod
    def download_attachment(
        self,
        uid: str,
        filename: str,
        save_dir: str,
        folder: str = "INBOX",
    ) -> DownloadResult:
        """Download a specific attachment from an email to a local directory."""

    @abstractmethod
    def send_email(
        self,
        to: list[str],
        subject: str,
        body: str,
        reply_to_uid: str | None = None,
        folder: str = "INBOX",
        cc: list[str] | None = None,
        confirm: bool = False,
    ) -> SendResult:
        """Send or reply to an email (with confirmation preview when confirm=False)."""

    @abstractmethod
    def manage_email(
        self,
        uid: str,
        action: Literal["mark_read", "mark_unread", "trash"],
        folder: str = "INBOX",
    ) -> ManageResult:
        """Mark read/unread or soft-delete (move to Trash) a single email."""

    @abstractmethod
    def close(self) -> None:
        """Release any open network connections."""
