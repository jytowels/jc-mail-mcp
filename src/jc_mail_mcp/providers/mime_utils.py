"""MIME header decoding, IMAP modified UTF-7, HTML cleaning, and attachment helpers."""

from __future__ import annotations

import base64
import re
from email.header import decode_header
from email.message import Message
from pathlib import PurePosixPath, PureWindowsPath

import html2text
from bs4 import BeautifulSoup

from jc_mail_mcp.models import AttachmentMeta

_CHARSET_ALIASES: dict[str, str] = {
    "gb2312": "gb18030",
    "gbk": "gb18030",
    "gb_2312-80": "gb18030",
    "csgb2312": "gb18030",
    "x-gbk": "gb18030",
    "unknown-8bit": "utf-8",
}

_IMAP_LIST_RE = re.compile(
    r'^\((?P<flags>[^)]*)\)\s+(?P<delim>"(?:\\.|[^"])*"|NIL)\s+(?P<name>.+)$',
    re.IGNORECASE,
)

_ATTACHMENT_TOKEN_RE = re.compile(rb'"ATTACHMENT"', re.IGNORECASE)
_MEDIA_NAME_RE = re.compile(
    rb'"(?:APPLICATION|IMAGE|AUDIO|VIDEO)"[^)]*"(?:NAME|FILENAME)"',
    re.IGNORECASE,
)


def _normalize_charset(charset: str | None) -> str:
    if not charset:
        return "utf-8"
    lowered = charset.strip().lower()
    return _CHARSET_ALIASES.get(lowered, lowered)


def decode_mime_header(value: str | None) -> str:
    """Decode an RFC 2047 MIME header safely, handling Chinese charsets gracefully."""
    if not value:
        return ""
    parts: list[str] = []
    try:
        chunks = decode_header(value)
    except Exception:
        return str(value).strip()

    for raw_part, charset in chunks:
        if isinstance(raw_part, bytes):
            enc = _normalize_charset(charset)
            try:
                parts.append(raw_part.decode(enc, errors="replace"))
            except LookupError:
                parts.append(raw_part.decode("utf-8", errors="replace"))
        else:
            parts.append(raw_part)
    return "".join(parts).strip()


def encode_mutf7(text: str) -> str:
    """Encode a Unicode mailbox name to IMAP Modified UTF-7 (RFC 3501 5.1.3)."""
    result: list[str] = []
    non_ascii_buf: list[str] = []

    def _flush_buf() -> None:
        if not non_ascii_buf:
            return
        chunk = "".join(non_ascii_buf).encode("utf-16-be")
        b64 = base64.b64encode(chunk).decode("ascii").rstrip("=").replace("/", ",")
        result.append(f"&{b64}-")
        non_ascii_buf.clear()

    for ch in text:
        code = ord(ch)
        if 0x20 <= code <= 0x7E:
            _flush_buf()
            if ch == "&":
                result.append("&-")
            else:
                result.append(ch)
        else:
            non_ascii_buf.append(ch)

    _flush_buf()
    return "".join(result)


def decode_mutf7(text: str) -> str:
    """Decode an IMAP Modified UTF-7 mailbox name (RFC 3501 5.1.3) to Unicode."""
    result: list[str] = []
    i = 0
    length = len(text)
    while i < length:
        ch = text[i]
        if ch != "&":
            result.append(ch)
            i += 1
            continue

        dash_idx = text.find("-", i + 1)
        if dash_idx == -1:
            result.append(text[i:])
            break

        if dash_idx == i + 1:
            result.append("&")
            i = dash_idx + 1
            continue

        encoded = text[i + 1 : dash_idx].replace(",", "/")
        pad_len = (-len(encoded)) % 4
        b64 = encoded + ("=" * pad_len)
        try:
            decoded_bytes = base64.b64decode(b64, validate=True)
            result.append(decoded_bytes.decode("utf-16-be"))
        except Exception:
            result.append(text[i : dash_idx + 1])
        i = dash_idx + 1

    return "".join(result)


def _unquote_imap_string(raw: str) -> str:
    text = raw.strip()
    if len(text) >= 2 and text.startswith('"') and text.endswith('"'):
        inner = text[1:-1]
        return inner.replace(r"\\", "\\").replace(r'\"', '"')
    return text


def parse_imap_list_line(line: bytes | str) -> tuple[set[str], str, str] | None:
    """Parse one IMAP LIST response line into ``(flags_lower, delimiter, raw_name)``."""
    text = line.decode("utf-8", errors="replace") if isinstance(line, bytes) else line
    match = _IMAP_LIST_RE.match(text.strip())
    if not match:
        return None

    flags_raw = match.group("flags").strip()
    flags = {tok.lower() for tok in flags_raw.split() if tok}

    delim_raw = match.group("delim")
    delim = "" if delim_raw.upper() == "NIL" else _unquote_imap_string(delim_raw)

    name_raw = match.group("name").strip()
    raw_name = _unquote_imap_string(name_raw)
    return flags, delim, raw_name


def quote_imap_mailbox(name: str) -> str:
    """Quote an IMAP mailbox name safely for SELECT/COPY/MOVE/APPEND commands."""
    escaped = name.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def html_to_clean_text(html: str) -> str:
    """Strip scripts/styles from HTML and convert to clean readable text/Markdown."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "head"]):
        tag.decompose()

    converter = html2text.HTML2Text()
    converter.ignore_images = True
    converter.ignore_emphasis = False
    converter.body_width = 0
    converter.skip_internal_links = True
    converter.inline_links = True

    rendered = converter.handle(str(soup))
    rendered = rendered.replace("\r\n", "\n").replace("\r", "\n")
    rendered = re.sub(r"\n{3,}", "\n\n", rendered)
    return rendered.strip()


def sanitize_filename(filename: str) -> str:
    """Sanitize a remote attachment filename to prevent path traversal."""
    decoded = decode_mime_header(filename)
    # Strip directory prefixes using both POSIX and Windows semantics.
    name = PureWindowsPath(decoded).name
    name = PurePosixPath(name).name
    # Remove control chars and Windows-forbidden filename characters.
    name = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", name).strip().strip(".")
    if not name or name in {".", ".."}:
        return "attachment.bin"
    return name


def _decode_part_text(part: Message) -> str:
    payload = part.get_payload(decode=True)
    if payload is None:
        raw = part.get_payload()
        return str(raw) if isinstance(raw, str) else ""
    charset = _normalize_charset(part.get_content_charset())
    try:
        return payload.decode(charset, errors="replace")
    except LookupError:
        return payload.decode("utf-8", errors="replace")


def iter_message_attachments(msg: Message) -> list[tuple[AttachmentMeta, bytes]]:
    """Extract all attachment parts with metadata and decoded bytes."""
    attachments: list[tuple[AttachmentMeta, bytes]] = []
    unnamed_counter = 0

    for part in msg.walk():
        if part.is_multipart():
            continue

        content_type = (part.get_content_type() or "application/octet-stream").lower()
        disposition = (part.get_content_disposition() or "").lower()
        raw_filename = part.get_filename()

        is_attachment = disposition == "attachment" or (
            raw_filename is not None and content_type not in {"text/plain", "text/html"}
        ) or (
            disposition == "inline"
            and raw_filename is not None
            and not content_type.startswith("text/")
        )

        if not is_attachment:
            continue

        payload = part.get_payload(decode=True)
        if payload is None:
            raw_payload = part.get_payload()
            payload = (
                raw_payload.encode("utf-8", errors="replace")
                if isinstance(raw_payload, str)
                else b""
            )

        if raw_filename:
            filename = sanitize_filename(raw_filename)
        else:
            unnamed_counter += 1
            ext = content_type.split("/")[-1].split("+")[0] if "/" in content_type else "bin"
            filename = f"attachment_{unnamed_counter}.{ext}"

        attachments.append(
            (
                AttachmentMeta(
                    filename=filename,
                    content_type=content_type,
                    size_bytes=len(payload),
                    is_inline=(disposition == "inline"),
                ),
                payload,
            )
        )

    return attachments


def extract_body_and_attachments(
    msg: Message,
    max_chars: int = 8000,
) -> tuple[str, bool, int, list[AttachmentMeta]]:
    """Extract clean text body (truncated to max_chars) and attachment metadata."""
    plain_parts: list[str] = []
    html_parts: list[str] = []

    for part in msg.walk():
        if part.is_multipart():
            continue
        disposition = (part.get_content_disposition() or "").lower()
        if disposition == "attachment":
            continue

        ctype = (part.get_content_type() or "").lower()
        if ctype == "text/plain" and not part.get_filename():
            text = _decode_part_text(part).strip()
            if text:
                plain_parts.append(text)
        elif ctype == "text/html" and not part.get_filename():
            html = _decode_part_text(part).strip()
            if html:
                html_parts.append(html)

    if plain_parts:
        full_body = "\n\n".join(plain_parts)
    elif html_parts:
        full_body = html_to_clean_text("\n".join(html_parts))
    else:
        full_body = ""

    full_body = full_body.replace("\r\n", "\n").replace("\r", "\n").strip()
    total_chars = len(full_body)

    truncated = False
    body_text = full_body
    if max_chars > 0 and total_chars > max_chars:
        truncated = True
        notice = f"\n\n... [truncated, showing {max_chars} of {total_chars} chars]"
        body_text = full_body[:max_chars].rstrip() + notice

    attachments = [meta for meta, _ in iter_message_attachments(msg)]
    return body_text, truncated, total_chars, attachments


def bodystructure_has_attachments(raw_fetch_bytes: bytes) -> bool:
    """Heuristic check on an IMAP FETCH response for attachments."""
    if _ATTACHMENT_TOKEN_RE.search(raw_fetch_bytes):
        return True
    if _MEDIA_NAME_RE.search(raw_fetch_bytes):
        return True
    return False


def parse_address_list(raw: str | list[str] | None) -> list[str]:
    """Normalize a recipient string (comma/semicolon-separated) or list."""
    if raw is None:
        return []
    if isinstance(raw, list):
        items = raw
    else:
        items = re.split(r"[,;]", raw)
    return [item.strip() for item in items if item and item.strip()]
