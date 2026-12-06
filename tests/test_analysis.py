"""Pruebas del flujo de análisis, cuota y protección CSRF."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.i18n import t
from app.web.deps import demo_quota


def csrf_headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get("mailbrain_csrf")
    assert token, "la petición GET previa debe fijar la cookie CSRF"
    return {"X-CSRF-Token": token}


def test_pending_message_has_no_analysis(client: TestClient) -> None:
    response = client.get("/messages/MSG-1039")
    assert response.status_code == 200
    assert t("message.no_analysis") in response.text


def test_analyzed_message_shows_canonical_fields(client: TestClient) -> None:
    response = client.get("/messages/MSG-1042")
    assert response.status_code == 200
    for text in (
        t("message.summary"),
        t("message.extracted"),
        t("message.actions"),
        "FN-2026-0881",
        "1.248,50 €",
    ):
        assert text in response.text


def test_analysis_requires_csrf_token(client: TestClient) -> None:
    client.get("/messages/MSG-1040")
    response = client.post("/messages/MSG-1040/analyze")
    assert response.status_code == 403


def test_wrong_csrf_token_is_rejected(client: TestClient) -> None:
    client.get("/messages/MSG-1040")
    response = client.post(
        "/messages/MSG-1040/analyze",
        headers={"X-CSRF-Token": "token-incorrecto"},
    )
    assert response.status_code == 403


def test_analyze_updates_panel_and_consumes_one_unit(client: TestClient) -> None:
    client.get("/messages/MSG-1040")
    before = demo_quota().snapshot().used

    response = client.post(
        "/messages/MSG-1040/analyze",
        headers=csrf_headers(client),
        data={"request_id": "prueba-1"},
    )

    assert response.status_code == 200
    assert 'hx-swap-oob="true"' in response.text
    assert t("toast.analysis_title") in response.text
    assert "2026-4417" in response.text
    assert demo_quota().snapshot().used == before + 1


def test_analyze_unknown_fixture_uses_generic_result(client: TestClient) -> None:
    client.get("/messages/MSG-1039")
    response = client.post(
        "/messages/MSG-1039/analyze",
        headers=csrf_headers(client),
        data={"request_id": "prueba-generica"},
    )
    assert response.status_code == 200
    assert "Resumen simulado del correo" in response.text
    assert t("toast.analysis_title") in response.text


def test_request_id_is_idempotent_for_quota(client: TestClient) -> None:
    client.get("/messages/MSG-1041")
    before = demo_quota().snapshot().used
    headers = csrf_headers(client)

    for _ in range(2):
        response = client.post(
            "/messages/MSG-1041/analyze",
            headers=headers,
            data={"request_id": "idempotente"},
        )
        assert response.status_code == 200

    assert demo_quota().snapshot().used == before + 1


def test_missing_message_returns_404(client: TestClient) -> None:
    client.get("/inbox")
    response = client.post(
        "/messages/NO-EXISTE/analyze",
        headers=csrf_headers(client),
    )
    assert response.status_code == 404


def test_cloud_provider_is_not_active_by_default(client: TestClient) -> None:
    """La demo arranca en local; OpenAI existe pero no está activado."""

    response = client.get("/settings")
    assert t("provider.mock") in response.text
    assert t("settings.ai.consent_off") in response.text
