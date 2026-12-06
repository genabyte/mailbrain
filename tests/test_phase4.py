"""Pruebas de la Fase 4: IMAP solo lectura, secretos y sincronización."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from imapclient.exceptions import LoginError

from app.db.models import MailAccount, Message
from app.domain.enums import MailAuthMethod, SyncStatus
from app.i18n import t
from app.mail.base import MailAccountConfig, SyncCursor
from app.mail.imap_provider import IMAPProvider
from app.mail.parsing import parse_message
from app.repositories.account_repo import AccountRepository
from app.repositories.settings_repo import SettingsRepository
from app.repositories.sync_repo import SyncRunRepository
from app.schemas.mail import MailAccountView
from app.services.sync_service import DEFAULT_IMAP_ACCOUNT_ID, SyncService
from app.web import deps

SECRET = "password-super-secreto-1234"

RAW_HTML_EMAIL = (
    b"From: Ana <ana@example.com>\r\n"
    b"To: equipo@genabyte.com\r\n"
    b"Subject: Pedido importante\r\n"
    b"Date: Thu, 21 Nov 2026 10:00:00 +0000\r\n"
    b"Message-ID: <pedido-1@example.com>\r\n"
    b"Content-Type: text/html; charset=utf-8\r\n\r\n"
    b"<html><body><script>alert(1)</script><p>Hola, pedido listo.</p></body></html>"
)
RAW_TEXT_EMAIL = (
    b"From: Luis <luis@example.com>\r\n"
    b"To: equipo@genabyte.com\r\n"
    b"Subject: Informe\r\n"
    b"Date: Thu, 21 Nov 2026 11:00:00 +0000\r\n"
    b"Message-ID: <informe-2@example.com>\r\n"
    b"Content-Type: text/plain; charset=utf-8\r\n\r\n"
    b"Informe semanal adjunto."
)
RAW_TEXT_EMAIL_3 = RAW_TEXT_EMAIL.replace(b"<informe-2@example.com>", b"<informe-3@example.com>")
MESSAGES: dict[int, tuple[bytes, datetime, int]] = {
    1: (RAW_HTML_EMAIL, datetime(2026, 11, 21, 10, 0, tzinfo=UTC), len(RAW_HTML_EMAIL)),
    2: (RAW_TEXT_EMAIL, datetime(2026, 11, 21, 11, 0, tzinfo=UTC), len(RAW_TEXT_EMAIL)),
    3: (RAW_TEXT_EMAIL_3, datetime(2026, 11, 21, 12, 0, tzinfo=UTC), len(RAW_TEXT_EMAIL_3)),
}


class FakeIMAPClient:
    """Doble que registra comandos; no habla con ningún servidor."""

    instances: list[FakeIMAPClient] = []
    uidvalidity = 42

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.calls: list[tuple[Any, ...]] = []
        self.messages = dict(MESSAGES)
        FakeIMAPClient.instances.append(self)

    @property
    def commands(self) -> list[str]:
        return [str(call[0]) for call in self.calls]

    def login(self, username: str, password: str) -> None:
        self.calls.append(("LOGIN", username, "***"))
        if password == "bad":
            raise LoginError("invalid")

    def list_folders(self) -> list[tuple[bytes, bytes, str]]:
        self.calls.append(("LIST",))
        return [(b"\\HasNoChildren", b"/", "INBOX")]

    def select_folder(self, folder: str, readonly: bool = False) -> dict[bytes, Any]:
        self.calls.append(("SELECT", folder, readonly))
        return {b"UIDVALIDITY": self.uidvalidity, b"EXISTS": len(self.messages)}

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
        result: dict[int, dict[bytes, Any]] = {}
        for uid in messages:
            raw, internal_date, size = self.messages[uid]
            result[uid] = {
                b"UID": uid,
                b"RFC822.SIZE": size,
                b"INTERNALDATE": internal_date,
                b"FLAGS": (b"\\Seen",),
                b"BODY[]": raw,
                b"BODY.PEEK[]": raw,
            }
        return result

    def noop(self) -> None:
        self.calls.append(("NOOP",))

    def logout(self) -> None:
        self.calls.append(("LOGOUT",))

    def starttls(self, ssl_context: Any = None) -> None:
        self.calls.append(("STARTTLS",))


def _config(
    *,
    auth_method: MailAuthMethod = MailAuthMethod.PASSWORD,
    secret: str | None = SECRET,
) -> MailAccountConfig:
    return MailAccountConfig(
        id=DEFAULT_IMAP_ACCOUNT_ID,
        host="imap.ejemplo.com",
        port=993,
        use_ssl=True,
        username="usuario",
        secret=secret,
        folder="INBOX",
        auth_method=auth_method,
    )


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


def _save(service: SyncService, *, auth_method: MailAuthMethod = MailAuthMethod.PASSWORD) -> MailAccountView:
    return service.save_account(
        host="imap.ejemplo.com",
        port=993,
        use_ssl=True,
        username="usuario",
        auth_method=auth_method,
        folder="INBOX",
        display_name="Buzón de prueba",
        email_address="usuario@ejemplo.com",
        secret=SECRET,
        clear_secret=False,
    )


def csrf_headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get("mailbrain_csrf")
    assert token
    return {"X-CSRF-Token": token}


@pytest.fixture(autouse=True)
def _reset_fake() -> None:
    FakeIMAPClient.instances.clear()
    FakeIMAPClient.uidvalidity = 42


# ---------- Conexión y modo solo lectura ----------


def test_test_connection_is_readonly_without_store_or_xoauth2() -> None:
    FakeIMAPClient()
    provider = IMAPProvider(client_factory=FakeIMAPClient)
    status = provider.test_connection(_config())

    client = FakeIMAPClient.instances[-1]
    assert status.available is True
    assert status.code == "OK"
    assert ("SELECT", "INBOX", True) in client.calls
    assert "STORE" not in client.commands
    assert "APPEND" not in client.commands
    assert "COPY" not in client.commands
    assert "EXPUNGE" not in client.commands
    assert not any("XOAUTH2" in str(call).upper() for call in client.calls)
    assert client.kwargs["ssl_context"] is not None


def test_password_failure_is_normalized() -> None:
    FakeIMAPClient()
    config = _config(secret="bad")
    status = IMAPProvider(client_factory=FakeIMAPClient).test_connection(config)

    assert status.available is False
    assert status.code == "AUTH_FAILED"
    assert SECRET not in str(status)


def test_oauth2_is_reserved_and_never_opens_a_client() -> None:
    def forbidden(**_kwargs: Any) -> None:
        raise AssertionError("OAuth2 no debe crear cliente IMAP")

    provider = IMAPProvider(client_factory=forbidden)
    config = _config(auth_method=MailAuthMethod.OAUTH2, secret="dummy-token")

    status = provider.test_connection(config)

    assert status.code == "OAUTH2_POSTPONED"
    assert status.available is False
    assert provider.fetch_messages(config, [1]) == ()
    assert MailAuthMethod.OAUTH2.value == "oauth2"


def test_starttls_is_used_when_ssl_is_disabled() -> None:
    FakeIMAPClient()
    config = MailAccountConfig(
        id="imap-143",
        host="imap.ejemplo.com",
        port=143,
        use_ssl=False,
        username="usuario",
        secret=SECRET,
    )
    IMAPProvider(client_factory=FakeIMAPClient).test_connection(config)

    client = FakeIMAPClient.instances[-1]
    assert "STARTTLS" in client.commands
    assert client.kwargs["ssl"] is False


# ---------- Parseo y fetch ----------


def test_fetch_uses_body_peek_and_returns_safe_text() -> None:
    FakeIMAPClient()
    result = IMAPProvider(client_factory=FakeIMAPClient).fetch_messages(_config(), [1])
    client = FakeIMAPClient.instances[-1]

    fetch_calls = [call for call in client.calls if call[0] == "FETCH"]
    assert fetch_calls
    assert "BODY.PEEK[]" in fetch_calls[0][2]
    assert "STORE" not in client.commands
    assert len(result) == 1
    assert "Hola, pedido listo." in result[0].body_text
    assert "<script" not in result[0].body_text
    assert "alert(1)" not in result[0].body_text
    assert result[0].provider_message_id == "pedido-1@example.com"


def test_parser_truncates_and_flags_large_bodies() -> None:
    raw = (
        b"From: A <a@example.com>\r\nSubject: Largo\r\n"
        b"Content-Type: text/plain\r\n\r\n" + (b"x" * 500)
    )
    parsed = parse_message(raw, uid=9, max_body_chars=50)

    assert len(parsed.body_text) == 50
    assert parsed.body_truncated is True
    assert parsed.content_hash


def test_html_only_message_does_not_keep_html() -> None:
    parsed = parse_message(RAW_HTML_EMAIL, uid=1)

    # FetchedMessage no expone cuerpo HTML: solo texto seguro para el prompt.
    assert "<html>" not in parsed.body_text
    assert "<script>" not in parsed.body_text
    assert parsed.has_attachments is False


# ---------- Secretos ----------


def test_secret_is_encrypted_masked_and_absent_from_logs(client: TestClient, caplog: Any) -> None:
    caplog.set_level("DEBUG")
    service = _service(IMAPProvider(client_factory=FakeIMAPClient))
    view = _save(service)

    with deps.demo_session_factory()() as session:
        row = session.get(MailAccount, view.id)
        assert row is not None
        assert row.secret_enc
        assert SECRET not in row.secret_enc

    assert view.has_secret is True
    assert SECRET not in view.secret_masked
    assert view.secret_masked.endswith("1234")

    client.get("/settings")
    page = client.get("/settings")
    assert SECRET not in page.text
    assert view.secret_masked in page.text
    assert SECRET not in caplog.text


def test_environment_is_not_used_for_mail_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAILBRAIN_IMAP_PASSWORD", SECRET)
    service = _service(IMAPProvider(client_factory=FakeIMAPClient))
    view = service.account_view()
    assert view is None or view.has_secret is False


# ---------- Sincronización ----------


def test_sync_batches_checkpoints_and_deduplicates() -> None:
    FakeIMAPClient()
    provider = IMAPProvider(client_factory=FakeIMAPClient)
    service = _service(provider)
    _save(service)

    run = service.prepare_sync(force=True)
    assert run is not None
    finished = service.run_batch(run.id, batch_size=2, max_batches=3)
    assert finished is not None
    assert finished.status is SyncStatus.COMPLETED
    assert finished.processed == 3
    assert finished.inserted == 3
    assert finished.duplicates == 0
    assert '"last_uid": 3' in finished.cursor_after

    with deps.demo_session_factory()() as session:
        from sqlalchemy import func, select

        assert (
            session.scalar(
                select(func.count())
                .select_from(Message)
                .where(Message.account_id == DEFAULT_IMAP_ACCOUNT_ID)
            )
            == 3
        )

    # Cambio de UIDVALIDITY: el cursor se resetea y la dedup evita repetir filas.
    FakeIMAPClient.uidvalidity = 43
    second = service.prepare_sync(force=True)
    assert second is not None
    repeated = service.run_batch(second.id, batch_size=2, max_batches=3)
    assert repeated is not None
    assert repeated.inserted == 0
    assert repeated.duplicates == 3

    with deps.demo_session_factory()() as session:
        from sqlalchemy import func, select

        assert (
            session.scalar(
                select(func.count())
                .select_from(Message)
                .where(Message.account_id == DEFAULT_IMAP_ACCOUNT_ID)
            )
            == 3
        )

    all_commands = [call for client in FakeIMAPClient.instances for call in client.commands]
    assert "STORE" not in all_commands
    assert "APPEND" not in all_commands
    assert "EXPUNGE" not in all_commands
    assert not any("XOAUTH2" in str(call).upper() for call in all_commands)


def test_pause_and_resume_advance_checkpoint() -> None:
    FakeIMAPClient()
    service = _service(IMAPProvider(client_factory=FakeIMAPClient))
    _save(service)
    run = service.prepare_sync(force=True)
    assert run is not None

    paused = service.pause(run.id)
    assert paused is not None
    assert paused.status is SyncStatus.PAUSED
    assert service.run_batch(run.id) == paused

    resumed = service.resume(run.id)
    assert resumed is not None
    assert resumed.status is SyncStatus.COMPLETED
    checkpoint = SyncCursor.decode(resumed.cursor_after)
    assert checkpoint is not None
    assert checkpoint.uidvalidity == "42"
    assert checkpoint.last_uid == 3


def test_oauth2_sync_route_never_attempts_xoauth2(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(**_kwargs: Any) -> None:
        raise AssertionError("la UI no debe abrir IMAP con OAuth2")

    monkeypatch.setattr(deps, "IMAPProvider", lambda: IMAPProvider(client_factory=forbidden))
    client.get("/settings")
    headers = csrf_headers(client)

    saved = client.post(
        "/settings/mail",
        headers=headers,
        data={
            "display_name": "Buzón OAuth",
            "host": "imap.ejemplo.com",
            "port": "993",
            "use_ssl": "true",
            "auth_method": "oauth2",
            "username": "usuario",
            "password": "token-prohibido",
            "folder": "INBOX",
        },
    )
    assert saved.status_code == 200
    assert t("settings.mail.oauth2_notice") in saved.text

    tested = client.post("/settings/mail/test", headers=headers)
    assert tested.status_code == 200
    assert t("settings.mail.test.oauth2_postponed") in tested.text

    synced = client.post("/settings/mail/sync", headers=headers)
    assert synced.status_code == 200
    assert "OAUTH2_POSTPONED" in synced.text


# ---------- UI ----------


def test_ui_remains_intact_with_mail_section(client: TestClient) -> None:
    for path in ("/dashboard", "/inbox", "/messages/MSG-1039", "/categories", "/activity", "/settings"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert "settings.ai." not in response.text
        assert "settings.mail." not in response.text

    settings = client.get("/settings")
    assert t("settings.mail.hint") in settings.text
    assert t("settings.mail.sync_start") in settings.text
    assert "id=\"mail\"" in settings.text
    assert "id=\"ia\"" in settings.text
