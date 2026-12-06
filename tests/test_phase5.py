"""Fase 5: Microsoft Graph con MSAL aislado, PKCE, Delta Query y UI intacta."""

from __future__ import annotations

import json
from base64 import urlsafe_b64encode
from hashlib import sha256
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.db.models import MailAccount, Message, OAuthToken
from app.mail.base import InteractionRequired, SyncCursor
from app.mail.graph_provider import DEFAULT_SCOPES, GRAPH_BASE, PREFER_TEXT, GraphProvider
from app.main import app
from app.repositories.account_repo import AccountRepository
from app.repositories.oauth_repo import DEFAULT_GRAPH_ACCOUNT_ID, OAuthTokenRepository
from app.repositories.settings_repo import SettingsRepository
from app.repositories.sync_repo import SyncRunRepository
from app.services.graph_service import GraphService, OAuthFlowError
from app.services.sync_service import SyncService
from app.web import deps

ACCESS = "ACCESS-TOKEN-FASE-5"
REFRESH = "REFRESH-TOKEN-FASE-5"
CACHE = {"Account": {"home_account_id": "hid", "tenant_id": "tid-123"}}
DELTA = "https://graph.microsoft.com/v1.0/me/messages/delta?$dtoken=abc"


class FakeAuthClient:
    """Doble de MSAL: registra parámetros y nunca abre red."""

    def __init__(self, *, interaction: bool = False) -> None:
        self.interaction = interaction
        self.authorization_calls: list[dict[str, str]] = []
        self.redeem_calls: list[dict[str, str]] = []
        self.silent_calls: list[dict[str, Any]] = []

    def authorization_url(
        self, *, state: str, code_challenge: str, redirect_uri: str
    ) -> str:
        self.authorization_calls.append(
            {
                "state": state,
                "code_challenge": code_challenge,
                "redirect_uri": redirect_uri,
            }
        )
        return (
            "https://login.microsoftonline.com/organizations/oauth2/v2.0/authorize?"
            f"state={state}&code_challenge={code_challenge}&scope={' '.join(DEFAULT_SCOPES)}"
        )

    def _result(self) -> dict[str, Any]:
        return {
            "access_token": ACCESS,
            "refresh_token": REFRESH,
            "expires_in": 3600,
            "tenant_id": "tid-123",
            "scopes": list(DEFAULT_SCOPES),
            "email": "ana@genabyte.com",
            "display_name": "Ana Genabyte",
            "token_cache": CACHE,
            "id_token_claims": {
                "preferred_username": "ana@genabyte.com",
                "name": "Ana Genabyte",
            },
        }

    def redeem_code(
        self, *, code: str, state: str, code_verifier: str, redirect_uri: str
    ) -> dict[str, Any]:
        self.redeem_calls.append(
            {
                "code": code,
                "state": state,
                "code_verifier": code_verifier,
                "redirect_uri": redirect_uri,
            }
        )
        return self._result()

    def acquire_silent(
        self, *, token_cache: dict[str, Any], scopes: tuple[str, ...], account_hint: str
    ) -> dict[str, Any] | None:
        self.silent_calls.append(
            {"token_cache": token_cache, "scopes": scopes, "account_hint": account_hint}
        )
        if self.interaction:
            raise InteractionRequired("interaction_required")
        return self._result()


class FakeGraphHttp:
    """Solo implementa GET: cualquier escritura fallaría en las pruebas."""

    def __init__(self, payloads: list[dict[str, Any]]) -> None:
        self.payloads = list(payloads)
        self.calls: list[dict[str, Any]] = []

    def get(
        self, url: str, *, headers: dict[str, str], params: dict[str, str] | None = None
    ) -> dict[str, Any]:
        self.calls.append({"url": url, "headers": dict(headers), "params": params})
        return self.payloads.pop(0)


@pytest.fixture(autouse=True)
def _reset_state() -> None:
    deps.reset_demo_state()


def _settings() -> Settings:
    return Settings(
        graph_client_id="cliente-publico-123",
        graph_authority="https://login.microsoftonline.com/organizations/v2.0",
        graph_redirect_uri="http://localhost:8000/auth/graph/callback",
    )


def _service(auth: FakeAuthClient) -> GraphService:
    deps.ensure_database()
    sessions = deps.demo_session_factory()
    return GraphService(
        settings=_settings(),
        tokens=OAuthTokenRepository(sessions),
        accounts=AccountRepository(sessions),
        sessions=sessions,
        auth_client=auth,
    )


def _login(service: GraphService) -> tuple[str, FakeAuthClient]:
    auth = service._auth  # noqa: SLF001 - doble inyectado en el test
    assert isinstance(auth, FakeAuthClient)
    return auth.authorization_calls[0]["state"], auth


def csrf_headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get("mailbrain_csrf")
    assert token
    return {"X-CSRF-Token": token}


# ---------- state / PKCE / scopes ----------


def test_login_uses_exact_scopes_pkce_and_single_use_state() -> None:
    auth = FakeAuthClient()
    service = _service(auth)
    url, state = service.begin_login()
    assert "Mail.Send" not in url and "Mail.ReadWrite" not in url
    query = parse_qs(urlsplit(url).query)
    assert query["scope"] == ["Mail.Read User.Read offline_access"]
    assert query["code_challenge"][0]

    service.complete_login(code="CODE-123", state=state, cookie_state=state)
    redeem = auth.redeem_calls[0]
    assert redeem["state"] == state
    assert redeem["code_verifier"]
    # El verifier enviado a MSAL debe corresponder al challenge de la URL.
    expected = (
        urlsafe_b64encode(sha256(redeem["code_verifier"].encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    assert expected == query["code_challenge"][0]

    with pytest.raises(OAuthFlowError) as reused:
        service.complete_login(code="CODE-123", state=state, cookie_state=state)
    assert reused.value.code == "invalid_state"
    with pytest.raises(OAuthFlowError) as mismatch:
        service.begin_login()
        new_state, _auth = _login(service)
        service.complete_login(code="CODE-123", state=new_state, cookie_state="otro")
    assert mismatch.value.code == "invalid_state"


def test_msal_auth_client_builds_pkce_url_without_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.mail.graph_provider import MsalGraphAuthClient

    class FakeAuthority:
        authorization_endpoint = "https://login.microsoftonline.com/organizations/oauth2/v2.0/authorize?foo=bar"

    class FakeApp:
        authority = FakeAuthority()

    client = MsalGraphAuthClient(
        client_id="cliente-publico",
        authority="https://login.microsoftonline.com/organizations/v2.0",
    )
    monkeypatch.setattr(client, "_app", lambda: FakeApp())
    url = client.authorization_url(
        state="ESTADO",
        code_challenge="DESAFIO",
        redirect_uri="http://localhost:8000/auth/graph/callback",
    )
    query = parse_qs(urlsplit(url).query)
    assert query["client_id"] == ["cliente-publico"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["code_challenge"] == ["DESAFIO"]
    assert query["state"] == ["ESTADO"]
    assert query["scope"] == ["Mail.Read User.Read offline_access"]
    assert "client_secret" not in url and "foo" in query


def test_callback_rejects_state_mismatch(client: TestClient) -> None:
    service = _service(FakeAuthClient())
    app.dependency_overrides[deps.get_graph_service] = lambda: service
    try:
        response = client.get(
            "/auth/graph/callback",
            params={"code": "CODE", "state": "ESTADO-DEL-ATAQUANTE"},
            follow_redirects=False,
        )
        assert response.status_code == 302
        assert "graph_error=invalid_state" in response.headers["location"]
        assert not service._auth.redeem_calls  # noqa: SLF001
    finally:
        app.dependency_overrides.clear()


def test_login_sets_httponly_strict_state_cookie(client: TestClient) -> None:
    service = _service(FakeAuthClient())
    app.dependency_overrides[deps.get_graph_service] = lambda: service
    try:
        response = client.get("/auth/graph/login", follow_redirects=False)
        assert response.status_code == 302
        cookie = response.headers.get("set-cookie", "")
        assert "mailbrain_oauth_state=" in cookie
        assert "HttpOnly" in cookie and "SameSite=lax" in cookie
        assert "Max-Age=300" in cookie
    finally:
        app.dependency_overrides.clear()


# ---------- cifrado y vistas seguras ----------


def test_tokens_and_msal_cache_are_encrypted_and_never_exposed() -> None:
    auth = FakeAuthClient()
    service = _service(auth)
    _url, state = service.begin_login()
    view = service.complete_login(code="CODE", state=state, cookie_state=state)
    assert view.connected and view.tenant_id == "tid-123"
    assert view.email_address == "ana@genabyte.com"
    assert set(view.scopes) == set(DEFAULT_SCOPES)
    assert not any(
        secret in json.dumps(view.__dict__, default=str)
        for secret in (ACCESS, REFRESH, json.dumps(CACHE))
    )

    with deps.demo_session_factory()() as session:
        row = session.scalar(
            select(OAuthToken).where(OAuthToken.account_id == DEFAULT_GRAPH_ACCOUNT_ID)
        )
        assert row is not None
        assert row.access_token_enc and row.refresh_token_enc and row.token_cache_enc
        for plaintext in (ACCESS, REFRESH, json.dumps(CACHE)):
            assert plaintext not in row.access_token_enc
            assert plaintext not in (row.refresh_token_enc or "")
            assert plaintext not in row.token_cache_enc
        assert row.tenant_id == "tid-123"
        account = session.get(MailAccount, DEFAULT_GRAPH_ACCOUNT_ID)
        assert account is not None and account.type == "graph"


def test_interaction_required_keeps_refresh_and_flags_reconnect() -> None:
    auth = FakeAuthClient(interaction=True)
    service = _service(auth)
    _url, state = service.begin_login()
    service.complete_login(code="CODE", state=state, cookie_state=state)
    with deps.demo_session_factory()() as session:
        row = session.scalar(select(OAuthToken))
        assert row is not None
        row.expires_at = None  # fuerza refresh silencioso
        session.commit()

    with pytest.raises(InteractionRequired):
        service.access_token()
    assert auth.silent_calls and auth.silent_calls[0]["scopes"] == DEFAULT_SCOPES
    assert service.view().needs_reconnect
    with deps.demo_session_factory()() as session:
        row = session.scalar(select(OAuthToken))
        assert row is not None
        assert row.refresh_token_enc  # no se pierde el refresh
        assert row.access_token_enc is None


# ---------- Delta Query y paginación ----------


def _message(item_id: str, subject: str) -> dict[str, Any]:
    return {
        "id": item_id,
        "subject": subject,
        "body": {"content": f"Cuerpo de {subject}"},
        "from": {"emailAddress": {"name": "Ana", "address": "ana@genabyte.com"}},
        "toRecipients": [],
        "receivedDateTime": "2026-11-20T10:00:00Z",
        "size": 120,
    }


def test_graph_provider_paginates_and_persists_delta_link() -> None:
    deps.ensure_database()
    sessions = deps.demo_session_factory()
    accounts = AccountRepository(sessions)
    accounts.upsert_graph(
        DEFAULT_GRAPH_ACCOUNT_ID,
        email_address="ana@genabyte.com",
        display_name="Ana",
    )
    http = FakeGraphHttp(
        [
            {
                "value": [_message("g-1", "Uno"), _message("g-2", "Dos")],
                "@odata.nextLink": f"{GRAPH_BASE}/me/messages/delta?$skiptoken=1",
            },
            {
                "value": [_message("g-3", "Tres"), {"id": "g-0", "@removed": {"reason": "deleted"}}],
                "@odata.deltaLink": DELTA,
            },
        ]
    )
    provider = GraphProvider(token_provider=lambda: ACCESS, http=http, max_pages=4)
    service = SyncService(
        accounts=accounts,
        runs=SyncRunRepository(sessions),
        sessions=sessions,
        settings=SettingsRepository(sessions),
        provider_factory=lambda: pytest.fail("IMAP no debe usarse para Graph"),  # type: ignore[arg-type]
        graph_provider_factory=lambda: provider,
    )
    prepared = service.prepare_sync(DEFAULT_GRAPH_ACCOUNT_ID, force=True)
    assert prepared is not None
    run = service.run_batch(prepared.id, batch_size=2, max_batches=1)
    assert run is not None and run.status.value == "completed"
    assert run.inserted == 3
    cursor = SyncCursor.decode(run.cursor_after)
    assert cursor is not None and cursor.delta_link == DELTA
    assert len(http.calls) == 2
    assert all(call["headers"]["Prefer"] == PREFER_TEXT for call in http.calls)
    assert all(call["headers"]["Authorization"] == f"Bearer {ACCESS}" for call in http.calls)
    assert http.calls[0]["params"] == {"$top": "50"}
    assert "skiptoken=1" in http.calls[1]["url"]
    with sessions() as session:
        ids = set(
            session.scalars(
                select(Message.provider_message_id).where(
                    Message.account_id == DEFAULT_GRAPH_ACCOUNT_ID
                )
            )
        )
    assert ids == {"g-1", "g-2", "g-3"}


def test_delta_link_advances_only_after_all_pages_are_consumed() -> None:
    deps.ensure_database()
    sessions = deps.demo_session_factory()
    accounts = AccountRepository(sessions)
    accounts.upsert_graph(
        DEFAULT_GRAPH_ACCOUNT_ID,
        email_address="ana@genabyte.com",
        display_name="Ana",
    )
    runs = SyncRunRepository(sessions)

    def _service(provider: GraphProvider) -> SyncService:
        return SyncService(
            accounts=accounts,
            runs=runs,
            sessions=sessions,
            settings=SettingsRepository(sessions),
            provider_factory=lambda: pytest.fail("IMAP no debe usarse para Graph"),  # type: ignore[arg-type]
            graph_provider_factory=lambda: provider,
        )

    first = _service(
        GraphProvider(
            token_provider=lambda: ACCESS,
            http=FakeGraphHttp(
                [
                    {
                        "value": [_message("p-1", "Uno")],
                        "@odata.nextLink": f"{GRAPH_BASE}/me/messages/delta?$skiptoken=2",
                    }
                ]
            ),
            max_pages=1,
        )
    )
    prepared = first.prepare_sync(DEFAULT_GRAPH_ACCOUNT_ID, force=True)
    assert prepared is not None
    partial = first.run_batch(prepared.id, batch_size=1)
    assert partial is not None and partial.status.value == "completed"
    assert SyncCursor.decode(partial.cursor_after).delta_link is None  # type: ignore[union-attr]

    second = _service(
        GraphProvider(
            token_provider=lambda: ACCESS,
            http=FakeGraphHttp([{"value": [_message("p-2", "Dos")], "@odata.deltaLink": DELTA}]),
            max_pages=1,
        )
    )
    prepared = second.prepare_sync(DEFAULT_GRAPH_ACCOUNT_ID, force=True)
    assert prepared is not None
    final = second.run_batch(prepared.id, batch_size=1)
    assert final is not None and final.status.value == "completed"
    assert SyncCursor.decode(final.cursor_after).delta_link == DELTA  # type: ignore[union-attr]
    with sessions() as session:
        ids = set(
            session.scalars(
                select(Message.provider_message_id).where(
                    Message.account_id == DEFAULT_GRAPH_ACCOUNT_ID
                )
            )
        )
    assert ids == {"p-1", "p-2"}


def test_graph_provider_reuses_delta_link_without_network_writes() -> None:
    deps.ensure_database()
    sessions = deps.demo_session_factory()
    accounts = AccountRepository(sessions)
    accounts.upsert_graph(
        DEFAULT_GRAPH_ACCOUNT_ID,
        email_address="ana@genabyte.com",
        display_name="Ana",
    )
    runs = SyncRunRepository(sessions)
    run = runs.create(DEFAULT_GRAPH_ACCOUNT_ID, "inbox", SyncCursor("inbox", 7, DELTA).encode())
    http = FakeGraphHttp([{"value": [], "@odata.deltaLink": DELTA}])
    provider = GraphProvider(token_provider=lambda: {"access_token": ACCESS}, http=http)
    service = SyncService(
        accounts=accounts,
        runs=runs,
        sessions=sessions,
        settings=SettingsRepository(sessions),
        provider_factory=lambda: pytest.fail("IMAP no debe usarse para Graph"),  # type: ignore[arg-type]
        graph_provider_factory=lambda: provider,
    )
    result = service.run_batch(run.id, batch_size=5)
    assert result is not None and result.status.value == "completed"
    assert http.calls[0]["url"] == DELTA
    assert http.calls[0]["params"] is None
    assert SyncCursor.decode(result.cursor_after) is not None
    assert SyncCursor.decode(result.cursor_after).delta_link == DELTA  # type: ignore[union-attr]
    assert not hasattr(http, "post") and not hasattr(http, "delete")


# ---------- UI ----------


def test_settings_ui_keeps_six_pages_and_graph_section(client: TestClient) -> None:
    service = _service(FakeAuthClient())
    app.dependency_overrides[deps.get_graph_service] = lambda: service
    try:
        for path in (
            "/dashboard",
            "/inbox",
            "/messages/MSG-1039",
            "/categories",
            "/activity",
            "/settings",
        ):
            response = client.get(path)
            assert response.status_code == 200
        settings_html = client.get("/settings").text
        for section in ('id="mail"', 'id="microsoft"', 'id="ia"', 'id="toast-container"'):
            assert section in settings_html
        assert "/auth/graph/login" in settings_html
        assert ACCESS not in settings_html and REFRESH not in settings_html
        assert "settings.microsoft." not in settings_html

        bad = client.post("/auth/graph/disconnect", headers={"X-CSRF-Token": "malo"})
        assert bad.status_code == 403
        response = client.post("/auth/graph/disconnect", headers=csrf_headers(client))
        assert response.status_code == 200
        assert 'hx-swap-oob="true"' in response.text
    finally:
        app.dependency_overrides.clear()
