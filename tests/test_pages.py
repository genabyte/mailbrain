"""Pruebas de carga y estructura de las páginas de la Fase 1."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.i18n import t

PAGES = ["/dashboard", "/inbox", "/categories", "/activity", "/settings", "/preflight"]


@pytest.mark.parametrize("path", PAGES)
def test_pages_render(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 200
    assert "<html" in response.text
    assert "MailBrain" in response.text
    assert 'id="toast-container"' in response.text
    assert 'name="csrf-token"' in response.text


def test_root_redirects_to_dashboard(client: TestClient) -> None:
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "/dashboard"


def test_health_endpoint(client: TestClient) -> None:
    assert client.get("/health").json() == {
        "status": "ok",
        "phase": "7",
        "mode": "demo-local",
    }


def test_unknown_path_shows_spanish_404(client: TestClient) -> None:
    response = client.get("/ruta-inexistente")
    assert response.status_code == 404
    assert t("error.not_found_title") in response.text


def test_local_static_assets(client: TestClient) -> None:
    for path in (
        "/static/css/app.css",
        "/static/js/app.js",
        "/static/js/htmx.min.js",
        "/static/icons/sprite.svg",
    ):
        response = client.get(path)
        assert response.status_code == 200, path
        assert len(response.content) > 0, path


def test_spanish_labels_and_branding(client: TestClient) -> None:
    response = client.get("/dashboard")
    for text in (
        t("dashboard.title"),
        t("nav.dashboard"),
        "Genabyte",
        "DEMO LOCAL",
    ):
        assert text in response.text


def test_untrusted_email_html_is_escaped(client: TestClient) -> None:
    """El correo es dato no confiable: su HTML nunca se ejecuta."""

    for path in ("/inbox", "/messages/MSG-1040"):
        response = client.get(path)
        assert response.status_code == 200
        assert "<script>alert('x')</script>" not in response.text
        assert "&lt;script&gt;" in response.text
