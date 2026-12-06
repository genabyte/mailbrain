"""Parseo de correo RFC 822 con la stdlib: texto plano seguro y sin adjuntos.

Se recibe el mensaje completo (cabeceras incluidas) y se recorre el árbol MIME
con ``policy.default``: las cabeceras RFC 2047 se decodifican solas y
``get_payload(decode=True)`` deshace base64 y quoted-printable. El HTML nunca
se conserva para renderizarlo; solo se extrae texto mediante ``HTMLParser``.
No se cargan imágenes ni recursos externos.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime
from html.parser import HTMLParser

from app.mail.base import FetchedMessage

DEFAULT_MAX_BODY_CHARS = 20_000
_MAX_HEADER_CHARS = 300

_BLOCK_TAGS = {
    "address",
    "article",
    "blockquote",
    "br",
    "div",
    "footer",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "li",
    "main",
    "p",
    "pre",
    "section",
    "table",
    "tr",
}
_SKIP_TAGS = {"script", "style", "noscript", "template", "svg"}


class _HTMLTextExtractor(HTMLParser):
    """Convierte HTML a texto sin interpretarlo ni seguir referencias."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
        elif tag in _BLOCK_TAGS and not self._skip_depth:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS and self._skip_depth:
            self._skip_depth -= 1
        elif tag in _BLOCK_TAGS and not self._skip_depth:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self._parts.append(data)

    def text(self) -> str:
        return _normalize_whitespace("".join(self._parts))


def _normalize_whitespace(value: str) -> str:
    lines = [" ".join(line.split()) for line in value.replace("\r", "\n").split("\n")]
    return "\n".join(line for line in lines if line).strip()


def _strip_mime_artifacts(value: str) -> str:
    """Red de seguridad: quita restos de MIME si el correo venía mal formado."""

    kept: list[str] = []
    for line in value.replace("\r", "\n").split("\n"):
        stripped = line.strip()
        if stripped.startswith("Content-") and ":" in stripped:
            continue
        if stripped.startswith("--") and " " not in stripped and len(stripped) > 4:
            continue
        kept.append(line)
    return "\n".join(kept)


def _clean_header(value: str | None) -> str:
    if not value:
        return ""
    text = "".join(char if char.isprintable() else " " for char in str(value))
    return " ".join(text.split())[:_MAX_HEADER_CHARS]


def _decode_part(part: object) -> str:
    payload = part.get_payload(decode=True)  # type: ignore[attr-defined]
    if payload is None:
        raw = part.get_payload()  # type: ignore[attr-defined]
        return raw if isinstance(raw, str) else ""
    charset = part.get_content_charset() or "utf-8"  # type: ignore[attr-defined]
    try:
        return payload.decode(charset, errors="replace")
    except LookupError:
        return payload.decode("utf-8", errors="replace")


def _naive_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is not None:
        value = value.astimezone(UTC)
    return value.replace(tzinfo=None)


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return _naive_utc(parsedate_to_datetime(value))
    except (TypeError, ValueError, OverflowError):
        return None


def _attachments(part: object) -> bool:
    disposition = str(part.get("Content-Disposition") or "").lower()  # type: ignore[attr-defined]
    return "attachment" in disposition or bool(part.get_filename())  # type: ignore[attr-defined]


def parse_message(
    raw: bytes,
    *,
    uid: int,
    size_bytes: int = 0,
    internal_date: datetime | None = None,
    max_body_chars: int = DEFAULT_MAX_BODY_CHARS,
) -> FetchedMessage:
    """Convierte un mensaje RFC 822 en un ``FetchedMessage`` acotado."""

    message = BytesParser(policy=policy.default).parsebytes(raw or b"")
    plain_parts: list[str] = []
    html_parts: list[str] = []
    attachment_count = 0

    for part in message.walk():
        if part.is_multipart():
            continue
        if _attachments(part):
            attachment_count += 1
            continue
        content = _decode_part(part)
        content_type = part.get_content_type()
        if content_type == "text/plain":
            plain_parts.append(content)
        elif content_type == "text/html":
            html_parts.append(content)

    if plain_parts:
        body = _normalize_whitespace(_strip_mime_artifacts("\n".join(plain_parts)))
    elif html_parts:
        extractor = _HTMLTextExtractor()
        extractor.feed(_strip_mime_artifacts("\n".join(html_parts)))
        extractor.close()
        body = extractor.text()
    else:
        body = ""

    truncated = len(body) > max_body_chars
    if truncated:
        body = body[:max_body_chars].rstrip()

    sender_email = ""
    sender_name = ""
    addresses = getaddresses([str(message.get("From") or "")])
    if addresses:
        sender_name, sender_email = addresses[0][0], addresses[0][1]
    recipients = tuple(
        _clean_header(address)
        for _name, address in getaddresses(
            [str(message.get("To") or ""), str(message.get("Cc") or "")]
        )
        if address
    )

    header_id = _clean_header(message.get("Message-ID")).strip("<>")
    sent_at = _parse_date(str(message.get("Date") or "")) or _naive_utc(internal_date)
    if sent_at is None:
        sent_at = datetime.now(UTC).replace(tzinfo=None)
    subject = _clean_header(message.get("Subject")) or "(sin asunto)"

    if header_id:
        provider_message_id = header_id[:255]
    else:
        fingerprint = "|".join((sender_email, subject, sent_at.isoformat(), body)).encode("utf-8")
        provider_message_id = f"gen-{hashlib.sha256(fingerprint).hexdigest()[:32]}"

    return FetchedMessage(
        uid=uid,
        provider_message_id=provider_message_id,
        message_id_header=header_id or None,
        subject=subject,
        sender_name=_clean_header(sender_name) or sender_email or "Desconocido",
        sender_email=_clean_header(sender_email),
        recipients=recipients,
        sent_at=sent_at,
        received_at=_naive_utc(internal_date),
        body_text=body,
        body_truncated=truncated,
        has_attachments=attachment_count > 0,
        attachment_count=attachment_count,
        size_bytes=max(int(size_bytes), 0),
        content_hash=hashlib.sha256(body.encode("utf-8")).hexdigest(),
    )


__all__ = ["DEFAULT_MAX_BODY_CHARS", "parse_message"]
