"""MCPServer entrypoint exposing 7 concise multi-account email tools."""

from __future__ import annotations

import argparse
import logging
import sys
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer

from jc_mail_mcp.mail_core import MailCore

# Always log to stderr; stdout is reserved for MCP stdio JSON-RPC framing.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stderr,
)

mcp = MCPServer("jc-mail-mcp")
_core = MailCore()


@mcp.tool()
def list_accounts() -> list[dict[str, Any]]:
    """List all configured email accounts with read-only and proxy status (never secrets)."""
    return [acc.model_dump() for acc in _core.list_accounts()]


@mcp.tool()
def list_emails(
    account: str,
    folder: str = "INBOX",
    limit: int = 10,
    unread_only: bool = False,
) -> list[dict[str, Any]]:
    """List lightweight email summaries (UID, sender, subject, date, unread, attachment flag).

    Args:
        account: Account key from list_accounts() (e.g. "163" or "gmail").
        folder: Folder name or semantic role ("INBOX", "sent", "trash", "drafts").
        limit: Maximum number of newest emails to return (1-100).
        unread_only: When True, return only unread messages.
    """
    return [
        item.model_dump()
        for item in _core.list_emails(
            account=account,
            folder=folder,
            limit=limit,
            unread_only=unread_only,
        )
    ]


@mcp.tool()
def search_emails(
    account: str,
    query: str,
    folder: str = "INBOX",
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Search emails by sender, subject, or body keyword and return lightweight summaries.

    Args:
        account: Account key from list_accounts().
        query: Keyword or email address to search for.
        folder: Folder name or semantic role (default "INBOX").
        limit: Maximum number of matches to return (1-100).
    """
    return [
        item.model_dump()
        for item in _core.search_emails(
            account=account,
            query=query,
            folder=folder,
            limit=limit,
        )
    ]


@mcp.tool()
def read_email(
    account: str,
    uid: str,
    folder: str = "INBOX",
    max_chars: int = 8000,
) -> dict[str, Any]:
    """Fetch a single email by UID, clean HTML to plain text, and list attachment metadata.

    Args:
        account: Account key from list_accounts().
        uid: Numeric UID string from list_emails() or search_emails().
        folder: Folder containing the email (default "INBOX").
        max_chars: Truncate cleaned body after this many characters (default 8000).
    """
    return _core.read_email(
        account=account,
        uid=uid,
        folder=folder,
        max_chars=max_chars,
    ).model_dump()


@mcp.tool()
def download_attachment(
    account: str,
    uid: str,
    filename: str,
    save_dir: str,
    folder: str = "INBOX",
) -> dict[str, Any]:
    """Download a specific attachment from an email to a local directory.

    Args:
        account: Account key from list_accounts().
        uid: Numeric UID string of the email.
        filename: Exact attachment filename shown by read_email().
        save_dir: Local directory path where the attachment should be saved.
        folder: Folder containing the email (default "INBOX").
    """
    return _core.download_attachment(
        account=account,
        uid=uid,
        filename=filename,
        save_dir=save_dir,
        folder=folder,
    ).model_dump()


@mcp.tool()
def send_email(
    account: str,
    to: str,
    subject: str,
    body: str,
    reply_to_uid: str | None = None,
    folder: str = "INBOX",
    cc: str | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Send or reply to an email. Call with confirm=False first to preview, then confirm=True to send.

    Args:
        account: Account key from list_accounts().
        to: Recipient email address(es), comma-separated for multiple recipients.
        subject: Email subject (auto-prefixed with "Re:" when replying if needed).
        body: Plain-text email body.
        reply_to_uid: Optional original email UID to thread as a reply (sets In-Reply-To/References).
        folder: Folder containing reply_to_uid (default "INBOX").
        cc: Optional comma-separated CC recipients.
        confirm: Must be True to actually transmit via SMTP and save to Sent; False returns a preview.
    """
    return _core.send_email(
        account=account,
        to=to,
        subject=subject,
        body=body,
        reply_to_uid=reply_to_uid,
        folder=folder,
        cc=cc,
        confirm=confirm,
    ).model_dump()


@mcp.tool()
def manage_email(
    account: str,
    uid: str,
    action: Literal["mark_read", "mark_unread", "trash"],
    folder: str = "INBOX",
) -> dict[str, Any]:
    """Mark an email read/unread or soft-delete it by moving it to Trash (never permanent delete).

    Args:
        account: Account key from list_accounts().
        uid: Numeric UID string of the email.
        action: One of "mark_read", "mark_unread", or "trash".
        folder: Folder containing the email (default "INBOX").
    """
    return _core.manage_email(
        account=account,
        uid=uid,
        action=action,
        folder=folder,
    ).model_dump()


def main() -> None:
    """Run the MCPServer stdio server or the `ui` local configuration page."""
    if len(sys.argv) > 1 and sys.argv[1] == "ui":
        parser = argparse.ArgumentParser(prog="jc-mail-mcp ui")
        parser.add_argument("--config", default=None, help="Path to accounts.json")
        parser.add_argument("--port", type=int, default=0, help="Local port (default: random free port)")
        parser.add_argument("--no-browser", action="store_true", help="Do not auto-open browser")
        args = parser.parse_args(sys.argv[2:])
        from jc_mail_mcp.config_ui import run_config_ui

        run_config_ui(
            config_path=args.config,
            port=args.port,
            open_browser=not args.no_browser,
        )
        return

    try:
        mcp.run()
    finally:
        _core.close()


if __name__ == "__main__":
    main()
