"""Mail provider implementations."""

from jc_mail_mcp.providers.base import BaseMailProvider
from jc_mail_mcp.providers.imap_smtp import ImapSmtpProvider

__all__ = ["BaseMailProvider", "ImapSmtpProvider"]
