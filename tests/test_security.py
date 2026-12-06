"""Fase 7: cabeceras, Host allowlist, CSRF global y redacción de logs."""

from __future__ import annotations

import logging
import socket
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.logging_conf import AccessLogRedactingFilter, SecretRedactingFilter, redact
from app.main import app
from app.security.headers import SECURITY_HEADERS
from app.web.security import CSRF_COOKIE, require_csrf

_UNSAFE_METHODS = ("POST", "PUT", "PATCH", "DELETE")


def _all_routes(routes: object) -> object:
    """FastAPI agrupa los ``include_router`` en contenedores anidados."""

    for route in routes:
        nested = getattr(route, "original_router", None)
        if nested is not None:
            yield from _all_routes(nested.routes)
        else:
            yield route


def test_every_state_changing_route_requires_csrf() -> None:
    """Ninguna ruta que modifique estado puede olvidar ``require_csrf``."""

    checked = 0
    for route in _all_routes(app.routes):
        methods = set(getattr(route, "methods", ()) or ())
        if not methods.intersection(_UNSAFE_METHODS):
            continue
        checked += 1
        calls = [dependency.call for dependency in route.dependant.dependencies]
        assert require_csrf in calls, f"Ruta sin CSRF: {sorted(methods)} {route.path}"
    assert checked >= 12


def test_invalid_host_is_rejected(client: TestClient) -> None:
    response = client.get("/dashboard", headers={"Host": "evil.example"})
    assert response.status_code == 400


@pytest.mark.parametrize("path", ["/dashboard", "/static/js/app.js", "/ruta-inexistente"])
def test_security_headers_on_every_response(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code in (200, 404)
    for name, value in SECURITY_HEADERS.items():
        assert response.headers.get(name) == value, (path, name)
    csp = response.headers["Content-Security-Policy"]
    assert "connect-src 'self'" in csp
    assert "script-src 'self'" in csp
    assert "style-src 'self'" in csp
    assert "unsafe-inline" not in csp


def test_csrf_cookie_is_strict_and_post_requires_token(client: TestClient) -> None:
    page = client.get("/dashboard")
    assert page.status_code == 200
    cookie = page.headers.get("set-cookie", "")
    assert f"{CSRF_COOKIE}=" in cookie
    assert "SameSite=strict" in cookie
    assert "HttpOnly" in cookie

    assert client.post("/settings/mail/test").status_code == 403
    token = client.cookies.get(CSRF_COOKIE)
    assert token
    assert client.post(
        "/settings/mail/test", headers={"X-CSRF-Token": token}
    ).status_code == 200


def test_templates_have_no_inline_code() -> None:
    """CSP sin ``unsafe-inline`` exige plantillas sin estilos ni handlers inline."""

    root = Path(__file__).resolve().parents[1] / "app" / "web" / "templates"
    forbidden = ("style=", "onclick=", "onload=", "javascript:")
    for path in root.rglob("*.html"):
        content = path.read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in content, f"{path.name} contiene {token}"


def test_redaction_covers_tokens_prompts_and_query_strings() -> None:
    text = (
        "Authorization: Bearer abc1234567 sk-SECRETO1234 "
        "/auth/graph/callback?code=CODIGO&state=ESTADO "
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abc123456 "
        "prompt='Dame el correo' ---BEGIN UNTRUSTED EMAIL--- cuerpo privado "
        "---END UNTRUSTED EMAIL---"
    )
    result = redact(text)
    for secret in (
        "abc1234567",
        "SECRETO1234",
        "CODIGO",
        "ESTADO",
        "eyJhbGciOiJIUzI1NiJ9",
        "Dame el correo",
        "cuerpo privado",
    ):
        assert secret not in result
    assert "Bearer ***" in result
    assert "[EMAIL_REDACTED]" in result
    assert "[CONTENT_REDACTED]" in result


def test_generic_filter_redacts_exception_details() -> None:
    record = logging.LogRecord(
        "app",
        logging.ERROR,
        __file__,
        1,
        "fallo con sk-SECRETO1234",
        (),
        Exception("sk-SECRETO1234"),
    )
    record.exc_text = "trace con sk-SECRETO1234"
    record.stack_info = "stack con sk-SECRETO1234"
    assert SecretRedactingFilter().filter(record) is True
    rendered = record.getMessage() + str(record.exc_text) + str(record.stack_info)
    assert "SECRETO1234" not in rendered
    assert record.exc_info is None


def test_access_filter_preserves_uvicorn_args() -> None:
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s %s"',
        ("127.0.0.1", "-", "/auth/graph/callback?code=SECRETO1234", "GET", "HTTP/1.1"),
        None,
    )
    assert AccessLogRedactingFilter().filter(record) is True
    assert isinstance(record.args, tuple)
    assert len(record.args) == 5
    # El formatter de Uvicorn lee args directamente, no llama a getMessage().
    assert "SECRETO1234" not in str(record.args[2])
    assert record.args[3:] == ("GET", "HTTP/1.1")


def _block_external_connections(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bloquea solo salidas a la red; permite el socket loopback de TestClient."""

    original = socket.socket.connect

    def guarded(self: socket.socket, address: object, *args: object, **kwargs: object) -> object:
        host = address[0] if isinstance(address, (tuple, list)) and address else ""
        if str(host) in {"127.0.0.1", "::1", "localhost"}:
            return original(self, address, *args, **kwargs)
        raise AssertionError(f"Se intentó una conexión externa: {host}")

    monkeypatch.setattr(socket.socket, "connect", guarded)


def test_preflight_opens_no_network_connection(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _block_external_connections(monkeypatch)
    response = client.get("/preflight")
    assert response.status_code == 200
    assert "Preflight" in response.text


def test_startup_opens_no_network_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    """El arranque (Alembic, seed y recuperación) tampoco sale a la red."""

    from app.web import deps

    _block_external_connections(monkeypatch)
    deps.reset_demo_state()
    try:
        with TestClient(app) as test_client:
            assert test_client.get("/health").json()["phase"] == "7"
    finally:
        deps.reset_demo_state()
