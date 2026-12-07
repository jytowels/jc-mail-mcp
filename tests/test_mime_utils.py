"""Tests for MIME decoding, MUTF-7, IMAP LIST parsing, HTML cleaning, and sanitization."""

from __future__ import annotations

from email.message import EmailMessage

from jc_mail_mcp.providers.mime_utils import (
    bodystructure_has_attachments,
    decode_mime_header,
    decode_mutf7,
    encode_mutf7,
    extract_body_and_attachments,
    html_to_clean_text,
    parse_address_list,
    parse_imap_list_line,
    quote_imap_mailbox,
    sanitize_filename,
)


def test_decode_mime_header_utf8_and_gb2312() -> None:
    utf8_subject = "=?utf-8?B?5rWL6K+V6YKu5Lu2?="  # 测试邮件
    assert decode_mime_header(utf8_subject) == "测试邮件"

    gb_bytes = "中文标题".encode("gb18030")
    import base64

    gb_header = f"=?gb2312?B?{base64.b64encode(gb_bytes).decode('ascii')}?="
    assert decode_mime_header(gb_header) == "中文标题"


def test_mutf7_roundtrip() -> None:
    assert encode_mutf7("已发送") == "&XfJT0ZAB-"
    assert decode_mutf7("&XfJT0ZAB-") == "已发送"
    assert encode_mutf7("A&B") == "A&-B"
    assert decode_mutf7("A&-B") == "A&B"
    assert decode_mutf7("INBOX") == "INBOX"


def test_parse_imap_list_line_and_quote() -> None:
    line1 = rb'(\HasNoChildren \Sent) "/" "[Gmail]/Sent Mail"'
    parsed1 = parse_imap_list_line(line1)
    assert parsed1 == ({r"\hasnochildren", r"\sent"}, "/", "[Gmail]/Sent Mail")

    line2 = rb'(\Sent) "/" &XfJT0ZAB-'
    parsed2 = parse_imap_list_line(line2)
    assert parsed2 == ({r"\sent"}, "/", "&XfJT0ZAB-")
    assert quote_imap_mailbox('[Gmail]/Sent Mail') == '"[Gmail]/Sent Mail"'


def test_html_to_clean_text_strips_scripts_and_styles() -> None:
    raw_html = """
    <html>
      <head><style>.hidden { display: none; }</style></head>
      <body>
        <script>alert('xss');</script>
        <h1>Hello World</h1>
        <p>Visit <a href="https://example.com">Example</a>.</p>
      </body>
    </html>
    """
    cleaned = html_to_clean_text(raw_html)
    assert "alert" not in cleaned
    assert "display: none" not in cleaned
    assert "Hello World" in cleaned
    assert "https://example.com" in cleaned


def test_extract_body_truncation_and_attachments() -> None:
    msg = EmailMessage()
    msg["Subject"] = "Report"
    msg["From"] = "alice@example.com"
    msg["To"] = "bob@example.com"
    msg.set_content("A" * 100)
    msg.add_attachment(
        b"%PDF-1.4...",
        maintype="application",
        subtype="pdf",
        filename="../../evil/report.pdf",
    )

    body, truncated, total_chars, attachments = extract_body_and_attachments(msg, max_chars=20)
    assert truncated is True
    assert total_chars == 100
    assert body.startswith("A" * 20)
    assert "truncated" in body
    assert len(attachments) == 1
    assert attachments[0].filename == "report.pdf"
    assert attachments[0].content_type == "application/pdf"
    assert attachments[0].size_bytes == len(b"%PDF-1.4...")


def test_sanitize_filename_prevents_traversal() -> None:
    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert sanitize_filename(r"..\..\Windows\System32\cmd.exe") == "cmd.exe"
    assert sanitize_filename("...") == "attachment.bin"


def test_bodystructure_and_address_list() -> None:
    assert bodystructure_has_attachments(b'BODYSTRUCTURE (("TEXT" "PLAIN") ("APPLICATION" "PDF" ("NAME" "a.pdf")))')
    assert not bodystructure_has_attachments(b'BODYSTRUCTURE ("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "7BIT" 42 1)')
    assert parse_address_list("a@b.com; c@d.com, e@f.com ") == ["a@b.com", "c@d.com", "e@f.com"]
