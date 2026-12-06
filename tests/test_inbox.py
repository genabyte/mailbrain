"""Pruebas de filtros, paginación y fragmentos HTMX de la bandeja."""

from __future__ import annotations

from datetime import datetime

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.db.models import Category, Message
from app.domain.enums import MailAuthMethod
from app.i18n import t
from app.repositories.account_repo import DEMO_ACCOUNT_ID
from app.web import deps


def test_inbox_lists_fictional_messages(client: TestClient) -> None:
    response = client.get("/inbox")
    assert response.status_code == 200
    assert "Factura FN-2026-0881" in response.text
    assert "Error 500 al exportar informes PDF" in response.text


def test_search_filter(client: TestClient) -> None:
    response = client.get("/inbox", params={"q": "factura"})
    assert "Factura FN-2026-0881" in response.text
    assert "Propuesta de campaña de otoño" not in response.text


def test_category_filter(client: TestClient) -> None:
    response = client.get("/inbox", params={"category": "spam"})
    assert "Últimas ofertas solo para ti" in response.text
    assert "Factura FN-2026-0881" not in response.text


def test_status_filter(client: TestClient) -> None:
    response = client.get("/inbox/results", params={"status": "error"})
    assert "No puedo acceder al panel de clientes" in response.text
    assert "Factura FN-2026-0881" not in response.text


def test_htmx_results_returns_fragment_only(client: TestClient) -> None:
    response = client.get("/inbox/results", params={"category": "factura"})
    assert response.status_code == 200
    assert "<table" in response.text
    assert "<html" not in response.text
    assert "Factura FN-2026-0881" in response.text
    assert "Error 500 al exportar informes PDF" not in response.text


def test_empty_results_message(client: TestClient) -> None:
    response = client.get("/inbox/results", params={"q": "no-existe-este-texto"})
    assert t("common.no_results") in response.text


def test_pagination_controls(client: TestClient) -> None:
    first = client.get("/inbox/results", params={"page": 1, "size": 5})
    second = client.get("/inbox/results", params={"page": 2, "size": 5})
    assert t("inbox.next") in first.text
    assert t("inbox.prev") in second.text
    assert first.text != second.text


def _add_real_account_message() -> None:
    deps.ensure_database()
    sessions = deps.demo_session_factory()
    deps.get_account_repository().upsert_imap(
        "imap-principal",
        host="imap.ejemplo.com",
        port=993,
        use_ssl=True,
        username="usuario",
        auth_method=MailAuthMethod.PASSWORD,
        folder="INBOX",
        display_name="Buzón real",
        email_address="usuario@ejemplo.com",
    )
    with sessions() as session:
        category_id = session.scalar(select(func.min(Category.id)))
        session.add(
            Message(
                id="MSG-REAL-IMAP",
                account_id="imap-principal",
                provider="imap",
                provider_message_id="<real-1@example.com>",
                folder="INBOX",
                message_id_header="real-1@example.com",
                sender_name="Proveedor real",
                sender_email="real@example.com",
                recipients_json=[],
                subject="Correo real sincronizado",
                sent_at=datetime(2026, 11, 22, 9, 0),
                body_text="Contenido del correo real.",
                category_id=int(category_id or 1),
                created_at=datetime(2026, 11, 22, 9, 0),
                updated_at=datetime(2026, 11, 22, 9, 0),
            )
        )
        session.commit()


def test_account_filter_preselects_real_account(client: TestClient) -> None:
    _add_real_account_message()

    page = client.get("/inbox")
    assert page.status_code == 200
    assert 'value="imap-principal" selected' in page.text
    assert t("inbox.filter.all_accounts") in page.text
    assert t("inbox.account.demo") in page.text
    assert "Correo real sincronizado" in page.text
    assert "Factura FN-2026-0881" not in page.text

    fragment = client.get("/inbox/results", params={"account_id": DEMO_ACCOUNT_ID})
    assert "Factura FN-2026-0881" in fragment.text
    assert "Correo real sincronizado" not in fragment.text

    all_accounts = client.get("/inbox/results", params={"account_id": ""})
    assert "Factura FN-2026-0881" in all_accounts.text
    assert "Correo real sincronizado" in all_accounts.text
