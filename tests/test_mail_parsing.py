"""Regresión: correo real multipart, UIDs recientes y reparación IMAP."""

from __future__ import annotations

import base64
import quopri
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import func, select

from app.db.models import Category, Message
from app.domain.enums import MailAuthMethod, SyncStatus
from app.mail.base import MailAccountConfig
from app.mail.imap_provider import IMAPProvider
from app.mail.parsing import parse_message
from app.repositories.account_repo import AccountRepository
from app.repositories.settings_repo import SettingsRepository
from app.repositories.sync_repo import SyncRunRepository
from app.services.sync_service import DEFAULT_IMAP_ACCOUNT_ID, SyncService
from app.web import deps

_FROM_NAME = base64.b64encode("María ñ".encode()).decode()
_SUBJECT = base64.b64encode("Pedido confirmado €".encode()).decode()
_PLAIN = base64.b64encode("Hola María, tu pedido está listo.".encode()).decode()
_HTML = quopri.encodestring(
    b"<html><body><p>Hola Mar&iacute;a, tu pedido est&aacute; listo.</p></body></html>"
).decode()

MULTIPART_RAW = (
    f"From: =?UTF-8?B?{_FROM_NAME}?= <maria@example.com>\r\n"
    f"To: =?UTF-8?B?{_FROM_NAME}?= <maria@example.com>, Otro <otro@example.com>\r\n"
    "Cc: cc@example.com\r\n"
    f"Subject: =?UTF-8?B?{_SUBJECT}?=\r\n"
    "Date: Thu, 21 Nov 2026 10:00:00 +0000\r\n"
    "Message-ID: <pedido-77@example.com>\r\n"
    "MIME-Version: 1.0\r\n"
    'Content-Type: multipart/mixed; boundary="FRONTERA-MIXED"\r\n\r\n'
    "--FRONTERA-MIXED\r\n"
    "Content-Type: multipart/alternative; boundary=\"FRONTERA-ALT\"\r\n\r\n"
    "--FRONTERA-ALT\r\n"
    "Content-Type: text/plain; charset=utf-8\r\n"
    "Content-Transfer-Encoding: base64\r\n\r\n"
    f"{_PLAIN}\r\n"
    "--FRONTERA-ALT\r\n"
    "Content-Type: text/html; charset=utf-8\r\n"
    "Content-Transfer-Encoding: quoted-printable\r\n\r\n"
    f"{_HTML}\r\n"
    "--FRONTERA-ALT--\r\n"
    "--FRONTERA-MIXED\r\n"
    "Content-Type: application/pdf; name=\"factura.pdf\"\r\n"
    "Content-Disposition: attachment; filename=\"factura.pdf\"\r\n"
    "Content-Transfer-Encoding: base64\r\n\r\n"
    "JVBERi0xLjQK\r\n"
    "--FRONTERA-MIXED--\r\n"
).encode()


class FakeClient:
    """Doble IMAP con mensajes numerados y RFC822 completo."""

    instances: list[FakeClient] = []

    def __init__(self, messages: dict[int, bytes] | None = None, **_kwargs: Any) -> None:
        if messages is None:
            messages = {
                uid: MULTIPART_RAW.replace(
                    b"<pedido-77@example.com>", f"<pedido-{uid}@example.com>".encode()
                )
                for uid in range(1, 7)
            }
        self.messages = messages
        self.calls: list[tuple[Any, ...]] = []
        FakeClient.instances.append(self)

    def login(self, _username: str, _password: str) -> None:
        self.calls.append(("LOGIN",))

    def select_folder(self, folder: str, readonly: bool = False) -> dict[bytes, Any]:
        self.calls.append(("SELECT", folder, readonly))
        return {b"UIDVALIDITY": 7, b"EXISTS": len(self.messages)}

    def search(self, criteria: Any = "ALL", charset: str | None = None) -> list[int]:
        self.calls.append(("SEARCH", criteria))
        return sorted(self.messages)

    def fetch(
        self,
        messages: list[int],
        data: list[str],
        modifiers: list[str] | None = None,
    ) -> dict[int, dict[bytes, Any]]:
        self.calls.append(("FETCH", tuple(messages), tuple(data)))
        return {
            uid: {
                b"UID": uid,
                b"RFC822.SIZE": len(raw),
                b"INTERNALDATE": datetime(2026, 11, 21, 10, 0, tzinfo=UTC),
                b"FLAGS": (),
                b"BODY[]": raw,
                b"BODY.PEEK[]": raw,
            }
            for uid, raw in self.messages.items()
            if uid in messages
        }

    def logout(self) -> None:
        self.calls.append(("LOGOUT",))


def _config() -> MailAccountConfig:
    return MailAccountConfig(
        id=DEFAULT_IMAP_ACCOUNT_ID,
        host="imap.ejemplo.com",
        port=993,
        use_ssl=True,
        username="usuario",
        secret="secreto",
        folder="INBOX",
        auth_method=MailAuthMethod.PASSWORD,
    )


@pytest.fixture(autouse=True)
def _reset() -> None:
    deps.reset_demo_state()
    FakeClient.instances.clear()
    yield
    deps.reset_demo_state()


def test_parse_multipart_decodes_headers_both_encodings_and_ignores_attachment() -> None:
    parsed = parse_message(MULTIPART_RAW, uid=1, size_bytes=len(MULTIPART_RAW))

    assert parsed.subject == "Pedido confirmado €"
    assert parsed.sender_name == "María ñ"
    assert parsed.sender_email == "maria@example.com"
    assert parsed.recipients == ("maria@example.com", "otro@example.com", "cc@example.com")
    assert parsed.message_id_header == "pedido-77@example.com"
    assert parsed.provider_message_id == "pedido-77@example.com"
    assert parsed.sent_at == datetime(2026, 11, 21, 10, 0)
    assert "Hola María, tu pedido está listo." in parsed.body_text
    assert "<html>" not in parsed.body_text
    assert "FRONTERA" not in parsed.body_text
    assert "Content-Transfer-Encoding" not in parsed.body_text
    assert "base64" not in parsed.body_text
    assert parsed.has_attachments is True
    assert parsed.attachment_count == 1


def test_fetch_metadata_keeps_only_the_newest_uids() -> None:
    provider = IMAPProvider(client_factory=FakeClient)
    snapshot = provider.fetch_metadata(_config(), limit=3)

    assert [item.uid for item in snapshot.messages] == [4, 5, 6]
    fetch_call = next(call for call in FakeClient.instances[-1].calls if call[0] == "FETCH")
    assert fetch_call[1] == (6, 5, 4)  # del más reciente al más antiguo


def test_fetch_messages_requests_full_rfc822_and_parses_it() -> None:
    result = IMAPProvider(client_factory=FakeClient).fetch_messages(_config(), [6, 5])

    fetch_call = next(call for call in FakeClient.instances[-1].calls if call[0] == "FETCH")
    assert "BODY.PEEK[]" in fetch_call[2]
    assert [item.uid for item in result] == [6, 5]
    assert result[0].subject == "Pedido confirmado €"
    assert result[0].message_id_header == "pedido-6@example.com"
    assert "Content-Transfer-Encoding" not in result[0].body_text


def _service(provider: IMAPProvider) -> SyncService:
    deps.ensure_database()
    sessions = deps.demo_session_factory()
    return SyncService(
        accounts=AccountRepository(sessions),
        runs=SyncRunRepository(sessions),
        sessions=sessions,
        settings=SettingsRepository(sessions),
        provider_factory=lambda: provider,
    )


def _save_account(service: SyncService) -> None:
    service.save_account(
        host="imap.ejemplo.com",
        port=993,
        use_ssl=True,
        username="usuario",
        auth_method=MailAuthMethod.PASSWORD,
        folder="INBOX",
        display_name="Buzón real",
        email_address="usuario@ejemplo.com",
        secret="secreto",
        clear_secret=False,
    )


def test_repair_removes_malformed_rows_and_reimports_them() -> None:
    service = _service(IMAPProvider(client_factory=FakeClient))
    _save_account(service)
    sessions = deps.demo_session_factory()
    with sessions() as session:
        category_id = session.scalar(select(func.min(Category.id)))
        session.add(
            Message(
                id="MSG-MALFORMADO",
                account_id=DEFAULT_IMAP_ACCOUNT_ID,
                provider="imap",
                provider_message_id="gen-malformado",
                folder="INBOX",
                message_id_header=None,
                sender_name="Desconocido",
                sender_email="",
                recipients_json=[],
                subject="(sin asunto)",
                sent_at=datetime(2026, 11, 21, 10, 0),
                body_text="--0000\r\nContent-Transfer-Encoding: base64\r\nSGVsbG8=",
                category_id=int(category_id or 1),
                created_at=datetime(2026, 11, 21, 10, 0),
                updated_at=datetime(2026, 11, 21, 10, 0),
            )
        )
        session.commit()

    removed, run = service.prepare_repair()
    assert removed == 1
    assert run is not None and run.cursor_after == ""

    finished = service.run_repair(run.id)
    assert finished is not None and finished.status is SyncStatus.COMPLETED
    assert finished.inserted == len(FakeClient.instances[-1].messages)
    with sessions() as session:
        assert session.get(Message, "MSG-MALFORMADO") is None
        rows = list(
            session.scalars(
                select(Message).where(Message.account_id == DEFAULT_IMAP_ACCOUNT_ID)
            )
        )
        assert len(rows) == 6
        assert all(row.message_id_header for row in rows)
        assert all(row.subject == "Pedido confirmado €" for row in rows)
