"""Unit tests for ImapSmtpProvider with mocked IMAP/SMTP clients."""

from __future__ import annotations

import imaplib
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from jc_mail_mcp.config import AccountConfig
from jc_mail_mcp.providers.imap_smtp import ImapSmtpProvider


def _make_email_bytes(
    *,
    subject: str = "Hello",
    sender: str = "alice@example.com",
    to: str = "me@163.com",
    message_id: str = "<orig-1@example.com>",
    references: str | None = None,
    html_body: str | None = None,
    plain_body: str = "Plain body content",
    attachment: tuple[str, bytes] | None = None,
) -> bytes:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = "Mon, 07 Dec 2026 10:00:00 +0800"
    msg["Message-ID"] = message_id
    if references:
        msg["References"] = references
    if html_body is not None:
        msg.add_alternative(html_body, subtype="html")
    else:
        msg.set_content(plain_body)
    if attachment is not None:
        fname, data = attachment
        msg.add_attachment(data, maintype="application", subtype="octet-stream", filename=fname)
    return msg.as_bytes()


class FakeIMAPClient:
    """In-memory mock mimicking imaplib.IMAP4 responses."""

    def __init__(self) -> None:
        self.capabilities = ("IMAP4REV1", "MOVE", "UIDPLUS")
        self.commands_log: list[tuple] = []
        self.selected_folder: str | None = None
        self.selected_readonly: bool | None = None
        self.folders: list[bytes] = [
            rb'(\HasNoChildren) "/" "INBOX"',
            rb'(\HasNoChildren \Sent) "/" "&XfJT0ZAB-"',
            rb'(\HasNoChildren \Trash) "/" "&XfJSIJZkkK5O9g-"',
        ]
        self.messages: dict[str, dict[str, dict]] = {
            "INBOX": {
                "101": {
                    "flags": r"()",
                    "raw": _make_email_bytes(
                        subject="Invoice PDF",
                        sender="billing@example.com",
                        message_id="<msg-101@example.com>",
                        plain_body="Please see attached invoice.",
                        attachment=("../../invoice.pdf", b"PDFDATA"),
                    ),
                },
                "102": {
                    "flags": r"(\Seen)",
                    "raw": _make_email_bytes(
                        subject="周报提醒",
                        sender="boss@example.com",
                        message_id="<msg-102@example.com>",
                        html_body="<html><body><script>bad()</script><p>记得发周报</p></body></html>",
                    ),
                },
            },
            "&XfJT0ZAB-": {},
            "&XfJSIJZkkK5O9g-": {},
        }

    def login(self, user: str, password: str):
        self.commands_log.append(("LOGIN", user))
        return ("OK", [b"Logged in"])

    def xatom(self, name: str, *args):
        self.commands_log.append(("XATOM", name, args))
        return ("OK", [b"ID completed"])

    def noop(self):
        return ("OK", [b"NOOP completed"])

    def logout(self):
        self.commands_log.append(("LOGOUT",))
        return ("BYE", [b"Logging out"])

    def list(self):
        return ("OK", self.folders)

    def select(self, mailbox: str, readonly: bool = False):
        unquoted = mailbox.strip('"')
        self.selected_folder = unquoted
        self.selected_readonly = readonly
        self.commands_log.append(("SELECT", unquoted, readonly))
        if unquoted not in self.messages:
            return ("NO", [b"Mailbox does not exist"])
        return ("OK", [b"2"])

    def uid(self, command: str, *args):
        cmd = command.upper()
        self.commands_log.append(("UID", cmd, args))
        folder_msgs = self.messages.get(self.selected_folder or "INBOX", {})

        if cmd == "SEARCH":
            charset = args[0] if args else None
            criteria = args[1] if len(args) > 1 else ""
            if charset == "CHARSET":
                raise imaplib.IMAP4.error("CHARSET UTF-8 not supported")
            if criteria == "UNSEEN":
                matched = [u for u, m in folder_msgs.items() if r"\seen" not in m["flags"].lower()]
            elif criteria == "ALL":
                matched = list(folder_msgs.keys())
            elif criteria.startswith("HEADER Message-ID"):
                matched = []
            else:
                # Simple ASCII substring match on raw message.
                needle = criteria.split('"')[1].lower() if '"' in criteria else ""
                matched = [
                    u for u, m in folder_msgs.items() if needle.encode("utf-8") in m["raw"].lower()
                ]
            return ("OK", [" ".join(matched).encode("ascii")])

        if cmd == "FETCH":
            uid_arg = str(args[0])
            spec = str(args[1])
            uids = uid_arg.split(",")
            results = []
            for u in uids:
                if u not in folder_msgs:
                    continue
                entry = folder_msgs[u]
                raw = entry["raw"]
                flags = entry["flags"]
                if "BODY.PEEK[]" in spec:
                    meta = f"1 (UID {u} FLAGS ({flags}) BODY[] {{{len(raw)}}})".encode("ascii")
                    results.append((meta, raw))
                elif "HEADER.FIELDS" in spec:
                    header_part = raw.split(b"\r\n\r\n", 1)[0] + b"\r\n"
                    bs = b'("ATTACHMENT")' if b"invoice.pdf" in raw else b'("TEXT" "PLAIN")'
                    meta = (
                        f"1 (UID {u} FLAGS ({flags}) RFC822.SIZE {len(raw)} BODYSTRUCTURE "
                    ).encode("ascii") + bs + b")"
                    results.append((meta, header_part))
            return ("OK", results)

        if cmd == "STORE":
            uid_arg, op, flags = str(args[0]), str(args[1]), str(args[2])
            if uid_arg in folder_msgs:
                if op == "+FLAGS" and "Seen" in flags:
                    folder_msgs[uid_arg]["flags"] = r"(\Seen)"
                elif op == "-FLAGS" and "Seen" in flags:
                    folder_msgs[uid_arg]["flags"] = r"()"
            return ("OK", [b"STORE completed"])

        if cmd == "MOVE":
            uid_arg, dest = str(args[0]), str(args[1]).strip('"')
            if uid_arg in folder_msgs:
                self.messages.setdefault(dest, {})[uid_arg] = folder_msgs.pop(uid_arg)
            return ("OK", [b"MOVE completed"])

        if cmd == "COPY":
            uid_arg, dest = str(args[0]), str(args[1]).strip('"')
            if uid_arg in folder_msgs:
                self.messages.setdefault(dest, {})[uid_arg] = dict(folder_msgs[uid_arg])
            return ("OK", [b"COPY completed"])

        if cmd == "EXPUNGE":
            return ("OK", [b"EXPUNGE completed"])

        return ("OK", [])

    def append(self, mailbox: str, flags: str, date_time, message: bytes):
        dest = mailbox.strip('"')
        self.commands_log.append(("APPEND", dest))
        self.messages.setdefault(dest, {})["999"] = {"flags": flags, "raw": message}
        return ("OK", [b"APPEND completed"])


def _make_163_account() -> AccountConfig:
    return AccountConfig(
        email="me@163.com",
        display_name="JC",
        password="auth-code",
        imap_host="imap.163.com",
        smtp_host="smtp.163.com",
        proxy=None,
    )


def test_163_id_command_list_search_read_and_download(tmp_path: Path, monkeypatch) -> None:
    fake_imap = FakeIMAPClient()
    provider = ImapSmtpProvider("163", _make_163_account())
    monkeypatch.setattr(provider, "_connect_imap", lambda: _connect_with_id(provider, fake_imap))

    def _connect_with_id(prov: ImapSmtpProvider, client: FakeIMAPClient) -> FakeIMAPClient:
        client.login("me@163.com", "auth-code")
        prov._maybe_send_imap_id(client)  # type: ignore[arg-type]
        return client

    items = provider.list_emails(limit=10)
    assert [i.uid for i in items] == ["102", "101"]
    assert items[0].unread is False
    assert items[1].unread is True
    assert items[1].has_attachments is True
    assert any(cmd[0] == "XATOM" and cmd[1] == "ID" for cmd in fake_imap.commands_log)

    # Non-ASCII search triggers CHARSET UTF-8 error -> Python header fallback succeeds.
    matches = provider.search_emails("周报")
    assert [m.uid for m in matches] == ["102"]

    # Read HTML email strips script tag.
    detail = provider.read_email("102")
    assert "bad()" not in detail.body_text
    assert "记得发周报" in detail.body_text

    # Download sanitized attachment.
    dl = provider.download_attachment("101", "invoice.pdf", str(tmp_path))
    assert Path(dl.saved_path) == (tmp_path / "invoice.pdf").resolve()
    assert Path(dl.saved_path).read_bytes() == b"PDFDATA"


def test_send_email_confirmation_threading_and_save_to_sent(monkeypatch) -> None:
    fake_imap = FakeIMAPClient()
    provider = ImapSmtpProvider("163", _make_163_account())
    monkeypatch.setattr(provider, "_connect_imap", lambda: fake_imap)

    # Preview mode does not send SMTP.
    sent_messages: list[EmailMessage] = []
    monkeypatch.setattr(provider, "_send_via_smtp", lambda msg: sent_messages.append(msg))

    preview = provider.send_email(
        to=["bob@example.com"],
        subject="Weekly Update",
        body="Done!",
        reply_to_uid="102",
        confirm=False,
    )
    assert preview.status == "confirmation_required"
    assert preview.subject == "Re: Weekly Update"
    assert preview.in_reply_to == "<msg-102@example.com>"
    assert len(sent_messages) == 0

    # Confirmed mode sends SMTP and appends to MUTF-7 Sent folder.
    result = provider.send_email(
        to=["bob@example.com"],
        subject="Weekly Update",
        body="Done!",
        reply_to_uid="102",
        confirm=True,
    )
    assert result.status == "sent"
    assert result.saved_to_sent is True
    assert result.sent_folder == "已发送"
    assert len(sent_messages) == 1
    assert sent_messages[0]["In-Reply-To"] == "<msg-102@example.com>"
    assert "<msg-102@example.com>" in sent_messages[0]["References"]
    assert "999" in fake_imap.messages["&XfJT0ZAB-"]


def test_send_email_handles_append_failure_gracefully(monkeypatch) -> None:
    fake_imap = FakeIMAPClient()
    fake_imap.append = MagicMock(side_effect=RuntimeError("append denied"))  # type: ignore[method-assign]
    provider = ImapSmtpProvider("163", _make_163_account())
    monkeypatch.setattr(provider, "_connect_imap", lambda: fake_imap)
    monkeypatch.setattr(provider, "_send_via_smtp", lambda msg: None)

    result = provider.send_email(
        to=["bob@example.com"],
        subject="Hi",
        body="Hello",
        confirm=True,
    )
    assert result.status == "sent"
    assert result.saved_to_sent is False
    assert result.warning is not None


def test_manage_email_flags_trash_and_reject_trash_delete(monkeypatch) -> None:
    fake_imap = FakeIMAPClient()
    provider = ImapSmtpProvider("163", _make_163_account())
    monkeypatch.setattr(provider, "_connect_imap", lambda: fake_imap)

    r1 = provider.manage_email("101", "mark_read")
    assert r1.success is True
    assert fake_imap.messages["INBOX"]["101"]["flags"] == r"(\Seen)"

    r2 = provider.manage_email("101", "mark_unread")
    assert r2.success is True
    assert fake_imap.messages["INBOX"]["101"]["flags"] == r"()"

    # Trash moves from INBOX to Trash (&XfJSIJZkkK5O9g-).
    r3 = provider.manage_email("101", "trash")
    assert r3.success is True
    assert "101" not in fake_imap.messages["INBOX"]
    assert "101" in fake_imap.messages["&XfJSIJZkkK5O9g-"]

    # Refuses permanent deletion when already in Trash.
    with pytest.raises(ValueError, match="already in Trash"):
        provider.manage_email("101", "trash", folder="trash")


def test_imap_auto_reconnect_on_abort(monkeypatch) -> None:
    good_imap = FakeIMAPClient()
    bad_imap = FakeIMAPClient()

    def _abort_uid(*args, **kwargs):
        raise imaplib.IMAP4.abort("connection dropped")

    bad_imap.uid = _abort_uid  # type: ignore[method-assign]

    clients = iter([bad_imap, good_imap])
    provider = ImapSmtpProvider("163", _make_163_account())
    monkeypatch.setattr(provider, "_connect_imap", lambda: next(clients))

    items = provider.list_emails(limit=5)
    assert len(items) == 2


def test_search_falls_back_when_server_returns_empty_ok(monkeypatch) -> None:
    class EmptySearchIMAP(FakeIMAPClient):
        def uid(self, command: str, *args):
            if command.upper() == "SEARCH":
                criteria = args[1] if len(args) > 1 else ""
                if criteria != "ALL":
                    return ("OK", [b""])
            return super().uid(command, *args)

    # 1. NetEase host (163) goes straight to local recent header filtering
    prov_163 = ImapSmtpProvider("163", _make_163_account())
    monkeypatch.setattr(prov_163, "_connect_imap", lambda: EmptySearchIMAP())
    assert [m.uid for m in prov_163.search_emails("Invoice")] == ["101"]
    assert [m.uid for m in prov_163.search_emails("周报")] == ["102"]

    # 2. Generic host returning ('OK', [b'']) falls back to local recent header filtering too
    generic_cfg = AccountConfig(
        email="me@example.com",
        password="pw",
        imap_host="imap.example.com",
        smtp_host="smtp.example.com",
    )
    prov_generic = ImapSmtpProvider("generic", generic_cfg)
    monkeypatch.setattr(prov_generic, "_connect_imap", lambda: EmptySearchIMAP())
    assert [m.uid for m in prov_generic.search_emails("Invoice")] == ["101"]
    assert [m.uid for m in prov_generic.search_emails("周报")] == ["102"]


def test_parse_fetch_entries_merges_trailing_flags() -> None:
    from jc_mail_mcp.providers.imap_smtp import _parse_fetch_entries

    raw_response = [
        (b"1 (UID 55 BODY[] {5}", b"hello"),
        b" FLAGS (\\Seen))",
    ]
    entries = _parse_fetch_entries(raw_response)
    assert len(entries) == 1
    meta, body = entries[0]
    assert body == b"hello"
    assert b"UID 55" in meta
    assert b"\\Seen" in meta

