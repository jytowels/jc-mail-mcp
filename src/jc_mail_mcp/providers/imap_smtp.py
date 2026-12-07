"""IMAP/SMTP mail provider with per-account proxy routing, SPECIAL-USE mapping, and auto-reconnect."""

from __future__ import annotations

import email
import email.policy
import imaplib
import logging
import re
import smtplib
import threading
import time
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path
from typing import Any, Callable, Literal, TypeVar

from jc_mail_mcp.config import AccountConfig, ProxyConfig
from jc_mail_mcp.models import (
    DownloadResult,
    EmailDetail,
    EmailSummary,
    ManageResult,
    SendResult,
)
from jc_mail_mcp.providers.base import BaseMailProvider
from jc_mail_mcp.providers.mime_utils import (
    bodystructure_has_attachments,
    decode_mime_header,
    decode_mutf7,
    encode_mutf7,
    extract_body_and_attachments,
    iter_message_attachments,
    parse_imap_list_line,
    quote_imap_mailbox,
)
from jc_mail_mcp.providers.proxy import (
    ProxiedIMAP4,
    ProxiedIMAP4_SSL,
    ProxiedSMTP,
    ProxiedSMTP_SSL,
)

logger = logging.getLogger(__name__)

# Register RFC 2971 IMAP ID command so 163/NetEase accepts client identification.
imaplib.Commands.setdefault("ID", ("NONAUTH", "AUTH", "SELECTED"))

_T = TypeVar("_T")

_NETEASE_DOMAINS = ("163.com", "126.com", "yeah.net", "188.com")
_DEFAULT_IMAP_ID = {
    "name": "jc-mail-mcp",
    "version": "1.0.0",
    "vendor": "jc-mail-mcp",
}

_ROLE_FALLBACKS: dict[str, tuple[str, ...]] = {
    "sent": (
        "sent messages",
        "sent mail",
        "[gmail]/sent mail",
        "sent",
        "已发送",
    ),
    "trash": (
        "deleted messages",
        "[gmail]/trash",
        "trash",
        "deleted items",
        "已删除",
    ),
    "drafts": (
        "drafts",
        "[gmail]/drafts",
        "草稿箱",
    ),
}

_UID_RE = re.compile(rb"\bUID\s+(\d+)", re.IGNORECASE)
_SIZE_RE = re.compile(rb"\bRFC822\.SIZE\s+(\d+)", re.IGNORECASE)
_FLAGS_RE = re.compile(rb"\bFLAGS\s+\(([^)]*)\)", re.IGNORECASE)


def _format_imap_id_arg(id_map: dict[str, str]) -> str:
    pairs: list[str] = []
    for k, v in id_map.items():
        ek = str(k).replace("\\", "\\\\").replace('"', '\\"')
        ev = str(v).replace("\\", "\\\\").replace('"', '\\"')
        pairs.append(f'"{ek}" "{ev}"')
    return "(" + " ".join(pairs) + ")"


def _escape_imap_search_term(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _parse_uid_list(search_data: list[Any]) -> list[str]:
    if not search_data:
        return []
    first = search_data[0]
    if not first:
        return []
    if isinstance(first, bytes):
        text = first.decode("ascii", errors="ignore")
    else:
        text = str(first)
    return [tok for tok in text.split() if tok.isdigit()]


def _parse_fetch_entries(fetch_data: list[Any]) -> list[tuple[bytes, bytes]]:
    """Normalize imaplib FETCH responses into a list of (metadata_bytes, payload_bytes)."""
    entries: list[tuple[bytes, bytes]] = []
    for item in fetch_data or []:
        if isinstance(item, tuple) and len(item) >= 2:
            meta = item[0] if isinstance(item[0], bytes) else str(item[0]).encode("utf-8")
            body = item[1] if isinstance(item[1], bytes) else str(item[1]).encode("utf-8")
            entries.append((meta, body))
        elif isinstance(item, bytes):
            stripped = item.strip()
            if not stripped or stripped == b")":
                continue
            # Merge trailing attributes (e.g. FLAGS after a BODY literal) into the prior entry.
            if entries and not re.match(rb"^\d+\s+\(", stripped):
                prev_meta, prev_body = entries[-1]
                entries[-1] = (prev_meta + b" " + stripped, prev_body)
            else:
                entries.append((stripped, b""))
    return entries


class ImapSmtpProvider(BaseMailProvider):
    """IMAP + SMTP provider with isolated per-account proxy routing."""

    def __init__(
        self,
        account_name: str,
        config: AccountConfig,
        timeout: int = 30,
    ) -> None:
        self.account_name = account_name
        self.config = config
        self.timeout = timeout
        self._proxy_config: ProxyConfig | None = config.parsed_proxy
        self._lock = threading.Lock()
        self._imap: imaplib.IMAP4 | None = None
        self._folders_loaded = False
        self._role_to_folder: dict[str, str] = {}
        self._decoded_to_raw: dict[str, str] = {}
        self._raw_folders: set[str] = set()

    def _connect_imap(self) -> imaplib.IMAP4:
        if self.config.imap_ssl:
            client: imaplib.IMAP4 = ProxiedIMAP4_SSL(
                host=self.config.imap_host,
                port=self.config.imap_port,
                timeout=self.timeout,
                proxy_config=self._proxy_config,
            )
        else:
            client = ProxiedIMAP4(
                host=self.config.imap_host,
                port=self.config.imap_port,
                timeout=self.timeout,
                proxy_config=self._proxy_config,
            )
            client.starttls()

        typ, _ = client.login(
            self.config.login_username,
            self.config.password.get_secret_value(),
        )
        if typ != "OK":
            raise RuntimeError(f"IMAP login failed for account {self.account_name!r}")

        self._maybe_send_imap_id(client)
        self._folders_loaded = False
        self._role_to_folder.clear()
        self._decoded_to_raw.clear()
        self._raw_folders.clear()
        return client

    def _is_netease_host(self) -> bool:
        host_lower = self.config.imap_host.lower()
        return any(host_lower.endswith(dom) for dom in _NETEASE_DOMAINS)

    def _maybe_send_imap_id(self, client: imaplib.IMAP4) -> None:
        id_map = self.config.imap_id or (_DEFAULT_IMAP_ID if self._is_netease_host() else None)
        if not id_map:
            return
        try:
            client.xatom("ID", _format_imap_id_arg(id_map))
        except imaplib.IMAP4.error as exc:
            logger.debug("IMAP ID command ignored by server: %s", exc)

    def _close_imap_unlocked(self) -> None:
        if self._imap is not None:
            try:
                self._imap.logout()
            except Exception:
                try:
                    self._imap.shutdown()
                except Exception:
                    pass
            finally:
                self._imap = None
                self._folders_loaded = False

    def _ensure_imap_unlocked(self) -> imaplib.IMAP4:
        if self._imap is not None:
            try:
                typ, _ = self._imap.noop()
                if typ == "OK":
                    return self._imap
            except Exception:
                pass
            self._close_imap_unlocked()

        self._imap = self._connect_imap()
        return self._imap

    def _with_imap_retry(self, fn: Callable[[imaplib.IMAP4], _T]) -> _T:
        with self._lock:
            client = self._ensure_imap_unlocked()
            try:
                return fn(client)
            except (imaplib.IMAP4.abort, OSError, EOFError, TimeoutError) as exc:
                logger.warning(
                    "IMAP connection lost for %s (%s), reconnecting once...",
                    self.account_name,
                    exc,
                )
                self._close_imap_unlocked()
                client = self._ensure_imap_unlocked()
                return fn(client)

    def _refresh_folders(self, client: imaplib.IMAP4) -> None:
        if self._folders_loaded:
            return
        typ, data = client.list()
        if typ != "OK":
            self._folders_loaded = True
            return

        role_candidates: dict[str, str] = {}
        raw_list: list[tuple[set[str], str, str]] = []

        for line in data or []:
            if not line:
                continue
            parsed = parse_imap_list_line(line)
            if not parsed:
                continue
            flags, _delim, raw_name = parsed
            decoded_name = decode_mutf7(raw_name)
            self._raw_folders.add(raw_name)
            self._decoded_to_raw[raw_name.lower()] = raw_name
            self._decoded_to_raw[decoded_name.lower()] = raw_name
            raw_list.append((flags, decoded_name, raw_name))

            if "\\sent" in flags:
                role_candidates.setdefault("sent", raw_name)
            if "\\trash" in flags:
                role_candidates.setdefault("trash", raw_name)
            if "\\drafts" in flags:
                role_candidates.setdefault("drafts", raw_name)

        # Fallback matching by common folder names when SPECIAL-USE flags are absent.
        for role, fallbacks in _ROLE_FALLBACKS.items():
            if role in role_candidates:
                continue
            for candidate_name in fallbacks:
                if candidate_name in self._decoded_to_raw:
                    role_candidates[role] = self._decoded_to_raw[candidate_name]
                    break

        # Account explicit overrides win over everything.
        for role, configured in self.config.folder_map.items():
            role_key = role.lower()
            resolved = self._decoded_to_raw.get(configured.lower(), configured)
            role_candidates[role_key] = resolved

        role_candidates.setdefault("inbox", "INBOX")
        self._role_to_folder = role_candidates
        self._folders_loaded = True

    def _resolve_folder(self, client: imaplib.IMAP4, folder: str) -> str:
        self._refresh_folders(client)
        cleaned = (folder or "INBOX").strip()
        lower = cleaned.lower()

        if lower == "inbox":
            return self._role_to_folder.get("inbox", "INBOX")
        if lower in self._role_to_folder:
            return self._role_to_folder[lower]
        if lower in self._decoded_to_raw:
            return self._decoded_to_raw[lower]
        if any(ord(ch) > 0x7E for ch in cleaned):
            mutf7 = encode_mutf7(cleaned)
            if mutf7.lower() in self._decoded_to_raw:
                return self._decoded_to_raw[mutf7.lower()]
            return mutf7
        return cleaned

    def _select_folder(
        self,
        client: imaplib.IMAP4,
        folder: str,
        *,
        readonly: bool,
    ) -> str:
        resolved = self._resolve_folder(client, folder)
        typ, data = client.select(quote_imap_mailbox(resolved), readonly=readonly)
        if typ != "OK":
            detail = data[0].decode("utf-8", errors="replace") if data and data[0] else ""
            raise RuntimeError(
                f"Failed to select folder {resolved!r} on {self.account_name!r}: {detail}"
            )
        return resolved

    def _fetch_summaries(
        self,
        client: imaplib.IMAP4,
        uids: list[str],
        display_folder: str,
    ) -> list[EmailSummary]:
        if not uids:
            return []

        uid_seq = ",".join(uids)
        typ, fetch_data = client.uid(
            "FETCH",
            uid_seq,
            "(UID FLAGS RFC822.SIZE BODYSTRUCTURE "
            "BODY.PEEK[HEADER.FIELDS (FROM TO SUBJECT DATE MESSAGE-ID)])",
        )
        if typ != "OK":
            raise RuntimeError(f"IMAP UID FETCH failed on {self.account_name!r}")

        by_uid: dict[str, EmailSummary] = {}
        for meta, header_bytes in _parse_fetch_entries(fetch_data):
            uid_match = _UID_RE.search(meta)
            if not uid_match:
                continue
            uid_str = uid_match.group(1).decode("ascii")

            size_match = _SIZE_RE.search(meta)
            size_bytes = int(size_match.group(1)) if size_match else None

            flags_match = _FLAGS_RE.search(meta)
            flags_raw = flags_match.group(1).decode("ascii", errors="ignore").lower() if flags_match else ""
            unread = "\\seen" not in flags_raw
            has_attachments = bodystructure_has_attachments(meta)

            msg = email.message_from_bytes(header_bytes, policy=email.policy.default)
            by_uid[uid_str] = EmailSummary(
                uid=uid_str,
                folder=display_folder,
                from_addr=decode_mime_header(msg.get("From")),
                to_addr=decode_mime_header(msg.get("To")),
                subject=decode_mime_header(msg.get("Subject")) or "(no subject)",
                date=decode_mime_header(msg.get("Date")),
                unread=unread,
                has_attachments=has_attachments,
                size_bytes=size_bytes,
            )

        # Preserve newest-first order requested by uids.
        return [by_uid[uid] for uid in uids if uid in by_uid]

    def list_emails(
        self,
        folder: str = "INBOX",
        limit: int = 10,
        unread_only: bool = False,
    ) -> list[EmailSummary]:
        safe_limit = max(1, min(limit, 100))

        def _op(client: imaplib.IMAP4) -> list[EmailSummary]:
            resolved = self._select_folder(client, folder, readonly=True)
            criteria = "UNSEEN" if unread_only else "ALL"
            typ, search_data = client.uid("SEARCH", None, criteria)
            if typ != "OK":
                raise RuntimeError(f"IMAP UID SEARCH {criteria} failed")
            uids = _parse_uid_list(search_data)
            uids.sort(key=int, reverse=True)
            target_uids = uids[:safe_limit]
            return self._fetch_summaries(client, target_uids, decode_mutf7(resolved))

        return self._with_imap_retry(_op)

    def _search_recent_headers_locally(
        self,
        client: imaplib.IMAP4,
        display_folder: str,
        query: str,
        limit: int,
        scan_window: int = 200,
    ) -> list[EmailSummary]:
        typ, search_data = client.uid("SEARCH", None, "ALL")
        if typ != "OK":
            raise RuntimeError(f"IMAP UID SEARCH ALL failed on {self.account_name!r}")
        all_uids = _parse_uid_list(search_data)
        all_uids.sort(key=int, reverse=True)
        recent_summaries = self._fetch_summaries(client, all_uids[:scan_window], display_folder)
        needle = query.lower()
        matched = [
            item
            for item in recent_summaries
            if needle in item.subject.lower()
            or needle in item.from_addr.lower()
            or needle in item.to_addr.lower()
        ]
        return matched[:limit]

    def search_emails(
        self,
        query: str,
        folder: str = "INBOX",
        limit: int = 10,
    ) -> list[EmailSummary]:
        cleaned_query = query.strip()
        if not cleaned_query:
            raise ValueError("Search query cannot be empty.")
        safe_limit = max(1, min(limit, 100))

        def _op(client: imaplib.IMAP4) -> list[EmailSummary]:
            resolved = self._select_folder(client, folder, readonly=True)
            display_folder = decode_mutf7(resolved)

            if self._is_netease_host():
                return self._search_recent_headers_locally(
                    client, display_folder, cleaned_query, safe_limit
                )

            uids: list[str] = []
            if cleaned_query.isascii():
                q_escaped = _escape_imap_search_term(cleaned_query)
                criteria = f"(OR SUBJECT {q_escaped} (OR FROM {q_escaped} TEXT {q_escaped}))"
                try:
                    typ, search_data = client.uid("SEARCH", None, criteria)
                    if typ == "OK":
                        uids = _parse_uid_list(search_data)
                except imaplib.IMAP4.error as exc:
                    logger.debug("Server rejected ASCII SEARCH (%s); using header fallback", exc)
            else:
                try:
                    client.literal = cleaned_query.encode("utf-8")
                    typ, search_data = client.uid("SEARCH", "CHARSET", "UTF-8", "TEXT")
                    if typ == "OK":
                        uids = _parse_uid_list(search_data)
                except imaplib.IMAP4.error as exc:
                    logger.debug("Server rejected UTF-8 SEARCH (%s); using header fallback", exc)
                finally:
                    client.literal = None

            if uids:
                uids.sort(key=int, reverse=True)
                return self._fetch_summaries(client, uids[:safe_limit], display_folder)

            return self._search_recent_headers_locally(
                client, display_folder, cleaned_query, safe_limit
            )

        return self._with_imap_retry(_op)

    def _fetch_raw_message(
        self,
        client: imaplib.IMAP4,
        uid: str,
        folder: str,
    ) -> tuple[str, bool, bytes]:
        resolved = self._select_folder(client, folder, readonly=True)
        typ, fetch_data = client.uid("FETCH", uid, "(FLAGS BODY.PEEK[])")
        if typ != "OK":
            raise RuntimeError(f"IMAP UID FETCH failed for UID {uid}")

        for meta, body in _parse_fetch_entries(fetch_data):
            if body:
                flags_match = _FLAGS_RE.search(meta)
                flags_raw = (
                    flags_match.group(1).decode("ascii", errors="ignore").lower()
                    if flags_match
                    else ""
                )
                unread = "\\seen" not in flags_raw
                return decode_mutf7(resolved), unread, body

        raise KeyError(f"Email UID {uid!r} not found in folder {folder!r}")

    def read_email(
        self,
        uid: str,
        folder: str = "INBOX",
        max_chars: int = 8000,
    ) -> EmailDetail:
        def _op(client: imaplib.IMAP4) -> EmailDetail:
            display_folder, unread, raw_bytes = self._fetch_raw_message(client, uid, folder)
            msg = email.message_from_bytes(raw_bytes, policy=email.policy.default)
            body_text, truncated, total_chars, attachments = extract_body_and_attachments(
                msg, max_chars=max_chars
            )
            cc_raw = msg.get("Cc")
            return EmailDetail(
                uid=uid,
                folder=display_folder,
                message_id=msg.get("Message-ID"),
                in_reply_to=msg.get("In-Reply-To"),
                from_addr=decode_mime_header(msg.get("From")),
                to_addr=decode_mime_header(msg.get("To")),
                cc_addr=decode_mime_header(cc_raw) if cc_raw else None,
                subject=decode_mime_header(msg.get("Subject")) or "(no subject)",
                date=decode_mime_header(msg.get("Date")),
                unread=unread,
                body_text=body_text,
                truncated=truncated,
                total_chars=total_chars,
                attachments=attachments,
            )

        return self._with_imap_retry(_op)

    def download_attachment(
        self,
        uid: str,
        filename: str,
        save_dir: str,
        folder: str = "INBOX",
    ) -> DownloadResult:
        def _op(client: imaplib.IMAP4) -> DownloadResult:
            display_folder, _unread, raw_bytes = self._fetch_raw_message(client, uid, folder)
            msg = email.message_from_bytes(raw_bytes, policy=email.policy.default)
            attachments = iter_message_attachments(msg)

            target = next(
                (pair for pair in attachments if pair[0].filename == filename),
                None,
            )
            if target is None:
                lowered = filename.lower()
                target = next(
                    (pair for pair in attachments if pair[0].filename.lower() == lowered),
                    None,
                )
            if target is None:
                available = ", ".join(meta.filename for meta, _ in attachments) or "(none)"
                raise FileNotFoundError(
                    f"Attachment {filename!r} not found in UID {uid}. Available: {available}"
                )

            meta, payload = target
            dest_dir = Path(save_dir).expanduser().resolve()
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest_path = (dest_dir / meta.filename).resolve()
            if dest_dir != dest_path and dest_dir not in dest_path.parents:
                raise ValueError(f"Unsafe attachment path resolved outside {dest_dir}")

            dest_path.write_bytes(payload)
            return DownloadResult(
                uid=uid,
                folder=display_folder,
                filename=meta.filename,
                saved_path=str(dest_path),
                size_bytes=len(payload),
                content_type=meta.content_type,
            )

        return self._with_imap_retry(_op)

    def _fetch_reply_headers(
        self,
        client: imaplib.IMAP4,
        uid: str,
        folder: str,
    ) -> tuple[str | None, str | None, str]:
        self._select_folder(client, folder, readonly=True)
        typ, fetch_data = client.uid(
            "FETCH",
            uid,
            "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID REFERENCES SUBJECT)])",
        )
        if typ != "OK":
            raise RuntimeError(f"Failed to fetch headers for reply_to_uid {uid}")

        for _meta, header_bytes in _parse_fetch_entries(fetch_data):
            if header_bytes:
                msg = email.message_from_bytes(header_bytes, policy=email.policy.default)
                return (
                    msg.get("Message-ID"),
                    msg.get("References"),
                    decode_mime_header(msg.get("Subject")),
                )

        raise KeyError(f"Original email UID {uid!r} not found in folder {folder!r}")

    def _send_via_smtp(self, msg: EmailMessage) -> None:
        if self.config.smtp_ssl:
            smtp: smtplib.SMTP = ProxiedSMTP_SSL(
                host=self.config.smtp_host,
                port=self.config.smtp_port,
                timeout=self.timeout,
                proxy_config=self._proxy_config,
            )
        else:
            smtp = ProxiedSMTP(
                host=self.config.smtp_host,
                port=self.config.smtp_port,
                timeout=self.timeout,
                proxy_config=self._proxy_config,
            )
            smtp.starttls()

        try:
            smtp.login(
                self.config.login_username,
                self.config.password.get_secret_value(),
            )
            smtp.send_message(msg)
        finally:
            try:
                smtp.quit()
            except Exception:
                smtp.close()

    def _save_to_sent(self, msg: EmailMessage, message_id: str) -> tuple[bool, str | None, str | None]:
        try:
            def _op(client: imaplib.IMAP4) -> tuple[bool, str | None, str | None]:
                self._refresh_folders(client)
                sent_folder = self._role_to_folder.get("sent")
                if not sent_folder:
                    return False, None, "Could not locate Sent folder to save a copy."

                # Avoid duplicate copies on servers like Gmail that auto-save SMTP mail.
                typ, _ = client.select(quote_imap_mailbox(sent_folder), readonly=False)
                if typ != "OK":
                    return False, decode_mutf7(sent_folder), f"Could not select Sent folder {sent_folder!r}."

                if message_id:
                    escaped_id = _escape_imap_search_term(message_id)
                    try:
                        styp, sdata = client.uid("SEARCH", None, f"HEADER Message-ID {escaped_id}")
                        if styp == "OK" and _parse_uid_list(sdata):
                            return True, decode_mutf7(sent_folder), None
                    except imaplib.IMAP4.error:
                        pass

                atyp, _ = client.append(
                    quote_imap_mailbox(sent_folder),
                    r"(\Seen)",
                    imaplib.Time2Internaldate(time.time()),
                    msg.as_bytes(),
                )
                if atyp == "OK":
                    return True, decode_mutf7(sent_folder), None
                return False, decode_mutf7(sent_folder), "IMAP APPEND to Sent folder returned non-OK."

            return self._with_imap_retry(_op)
        except Exception as exc:
            return False, None, f"Email sent, but failed to save to Sent folder: {exc}"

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
        if not to:
            raise ValueError("At least one recipient in 'to' is required.")

        cc_list = cc or []
        effective_subject = subject
        in_reply_to: str | None = None
        references: str | None = None

        if reply_to_uid is not None:
            orig_id, orig_refs, orig_subject = self._with_imap_retry(
                lambda client: self._fetch_reply_headers(client, reply_to_uid, folder)
            )
            if orig_id:
                in_reply_to = orig_id.strip()
                ref_tokens = (orig_refs.split() if orig_refs else [])
                if in_reply_to not in ref_tokens:
                    ref_tokens.append(in_reply_to)
                references = " ".join(ref_tokens)
            if not effective_subject.strip() and orig_subject:
                effective_subject = orig_subject
            if effective_subject and not effective_subject.lower().startswith("re:"):
                effective_subject = f"Re: {effective_subject}"

        if not confirm:
            preview = body[:500] + ("..." if len(body) > 500 else "")
            return SendResult(
                status="confirmation_required",
                account=self.account_name,
                to=to,
                cc=cc_list,
                subject=effective_subject,
                in_reply_to=in_reply_to,
                preview_body=preview,
            )

        msg = EmailMessage()
        from_header = (
            formataddr((self.config.display_name, self.config.email))
            if self.config.display_name
            else self.config.email
        )
        domain = self.config.email.split("@")[-1] if "@" in self.config.email else "localhost"
        msg_id = make_msgid(domain=domain)

        msg["From"] = from_header
        msg["To"] = ", ".join(to)
        if cc_list:
            msg["Cc"] = ", ".join(cc_list)
        msg["Subject"] = effective_subject
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = msg_id
        if in_reply_to:
            msg["In-Reply-To"] = in_reply_to
        if references:
            msg["References"] = references
        msg.set_content(body)

        self._send_via_smtp(msg)
        saved_to_sent, sent_folder, warning = self._save_to_sent(msg, msg_id)

        return SendResult(
            status="sent",
            account=self.account_name,
            to=to,
            cc=cc_list,
            subject=effective_subject,
            message_id=msg_id,
            in_reply_to=in_reply_to,
            saved_to_sent=saved_to_sent,
            sent_folder=sent_folder,
            warning=warning,
        )

    def manage_email(
        self,
        uid: str,
        action: Literal["mark_read", "mark_unread", "trash"],
        folder: str = "INBOX",
    ) -> ManageResult:
        def _op(client: imaplib.IMAP4) -> ManageResult:
            resolved = self._select_folder(client, folder, readonly=False)
            display_folder = decode_mutf7(resolved)

            if action == "mark_read":
                typ, _ = client.uid("STORE", uid, "+FLAGS", r"(\Seen)")
                if typ != "OK":
                    raise RuntimeError(f"Failed to mark UID {uid} as read")
                return ManageResult(
                    account=self.account_name,
                    uid=uid,
                    folder=display_folder,
                    action=action,
                    success=True,
                    detail=f"Marked UID {uid} as read.",
                )

            if action == "mark_unread":
                typ, _ = client.uid("STORE", uid, "-FLAGS", r"(\Seen)")
                if typ != "OK":
                    raise RuntimeError(f"Failed to mark UID {uid} as unread")
                return ManageResult(
                    account=self.account_name,
                    uid=uid,
                    folder=display_folder,
                    action=action,
                    success=True,
                    detail=f"Marked UID {uid} as unread.",
                )

            if action == "trash":
                self._refresh_folders(client)
                trash_folder = self._role_to_folder.get("trash")
                if not trash_folder:
                    raise RuntimeError(
                        f"Could not locate Trash folder for account {self.account_name!r}."
                    )
                if resolved.lower() == trash_folder.lower():
                    raise ValueError(
                        "Email is already in Trash; permanent deletion is disabled in jc-mail-mcp."
                    )

                caps = {c.upper() for c in getattr(client, "capabilities", ())}
                quoted_trash = quote_imap_mailbox(trash_folder)
                if "MOVE" in caps:
                    typ, _ = client.uid("MOVE", uid, quoted_trash)
                    if typ != "OK":
                        raise RuntimeError(f"IMAP UID MOVE to {trash_folder!r} failed")
                else:
                    typ, _ = client.uid("COPY", uid, quoted_trash)
                    if typ != "OK":
                        raise RuntimeError(f"IMAP UID COPY to {trash_folder!r} failed")
                    styp, _ = client.uid("STORE", uid, "+FLAGS", r"(\Deleted)")
                    if styp != "OK":
                        raise RuntimeError(f"Failed to mark source UID {uid} deleted after copy")
                    if "UIDPLUS" in caps:
                        client.uid("EXPUNGE", uid)

                return ManageResult(
                    account=self.account_name,
                    uid=uid,
                    folder=display_folder,
                    action=action,
                    success=True,
                    detail=f"Moved UID {uid} to Trash ({decode_mutf7(trash_folder)}).",
                )

            raise ValueError(f"Unsupported action: {action!r}")

        return self._with_imap_retry(_op)

    def close(self) -> None:
        with self._lock:
            self._close_imap_unlocked()
