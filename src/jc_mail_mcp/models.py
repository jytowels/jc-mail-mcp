"""Pydantic data models for jc-mail-mcp."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class AccountSummary(BaseModel):
    """Sanitized summary of a configured email account (no secrets)."""

    name: str
    email: str
    provider: str
    read_only: bool
    proxy_enabled: bool
    proxy_scheme: str | None = None


class EmailSummary(BaseModel):
    """Lightweight email envelope metadata returned by list/search tools."""

    uid: str
    folder: str
    from_addr: str
    to_addr: str
    subject: str
    date: str
    unread: bool
    has_attachments: bool
    size_bytes: int | None = None


class AttachmentMeta(BaseModel):
    """Metadata of an email attachment without raw payload bytes."""

    filename: str
    content_type: str
    size_bytes: int
    is_inline: bool = False


class EmailDetail(BaseModel):
    """Full cleaned email body and attachment metadata returned by read_email."""

    uid: str
    folder: str
    message_id: str | None = None
    in_reply_to: str | None = None
    from_addr: str
    to_addr: str
    cc_addr: str | None = None
    subject: str
    date: str
    unread: bool
    body_text: str
    truncated: bool
    total_chars: int
    attachments: list[AttachmentMeta] = Field(default_factory=list)


class DownloadResult(BaseModel):
    """Result of saving an email attachment to disk."""

    uid: str
    folder: str
    filename: str
    saved_path: str
    size_bytes: int
    content_type: str


class SendResult(BaseModel):
    """Result of send_email (confirmation preview or actual delivery status)."""

    status: Literal["sent", "confirmation_required"]
    account: str
    to: list[str]
    cc: list[str] = Field(default_factory=list)
    subject: str
    message_id: str | None = None
    in_reply_to: str | None = None
    saved_to_sent: bool = False
    sent_folder: str | None = None
    warning: str | None = None
    preview_body: str | None = None


class ManageResult(BaseModel):
    """Result of an email state management action."""

    account: str
    uid: str
    folder: str
    action: Literal["mark_read", "mark_unread", "trash"]
    success: bool
    detail: str
