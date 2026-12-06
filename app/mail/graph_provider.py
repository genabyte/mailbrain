"""Adaptador Microsoft Graph y envoltorio MSAL (Fase 5).

Este es el **único** módulo que importa ``msal``. Las capas web y de servicios
reciben ``GraphAuthClient``/``GraphHttp`` inyectados y nunca ven tokens.

Reglas de la propuesta aplicadas:
* Public Client multi-tenant, Authorization Code + PKCE, sin client secret.
* Scopes mínimos ``Mail.Read``, ``User.Read``, ``offline_access``.
* ``Prefer: outlook.body-content-type="text"`` y saneamiento del texto.
* Delta Query como mecanismo principal; ``@odata.deltaLink`` se devuelve al
  servicio para guardarlo en ``sync_runs.cursor_after``.
* Cero operaciones de escritura: ni ``POST /messages`` ni ``PATCH`` ni ``DELETE``
  contra Graph (las bajas que detecta delta solo se aplican en la BD local).
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Sequence
from datetime import date, datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from app.domain.enums import MailAuthMethod
from app.mail.base import (
    FetchedMessage,
    GraphHttp,
    InteractionRequired,
    MailAccountConfig,
    MailboxSnapshot,
    MailConnectionStatus,
    MessageMeta,
    SyncCursor,
)
from app.mail.parsing import DEFAULT_MAX_BODY_CHARS, _normalize_whitespace

GRAPH_BASE = "https://graph.microsoft.com/v1.0"
DEFAULT_SCOPES: tuple[str, ...] = ("Mail.Read", "User.Read", "offline_access")
PREFER_TEXT = 'outlook.body-content-type="text"'
_INTERACTION_ERRORS = frozenset(
    {"interaction_required", "consent_required", "login_required", "interactionplaced"}
)


def _msal_authority(authority: str) -> str:
    """MSAL espera ``.../organizations``; la config documenta ``.../v2.0``."""

    return authority.strip().rstrip("/").removesuffix("/v2.0")


class MsalGraphAuthClient:
    """Envoltorio MSAL: traduce errores y nunca devuelve secretos en texto."""

    provider_id = "msal"

    def __init__(
        self,
        *,
        client_id: str,
        authority: str,
        timeout_s: float = 10.0,
    ) -> None:
        self._client_id = client_id
        self._authority = _msal_authority(authority)
        self._timeout_s = timeout_s

    def _app(self, *, token_cache: Any = None) -> Any:
        import msal  # importación diferida: prohibida en web/servicios

        if not self._client_id:
            raise ValueError("graph_client_id_required")
        return msal.PublicClientApplication(
            self._client_id,
            authority=self._authority,
            token_cache=token_cache,
        )

    def authorization_url(
        self, *, state: str, code_challenge: str, redirect_uri: str
    ) -> str:
        endpoint = str(self._app().authority.authorization_endpoint)
        parts = urlsplit(endpoint)
        params = dict(parse_qsl(parts.query, keep_blank_values=True))
        params.update(
            {
                "client_id": self._client_id,
                "response_type": "code",
                "redirect_uri": redirect_uri,
                "response_mode": "query",
                "scope": " ".join(DEFAULT_SCOPES),
                "state": state,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
                "prompt": "select_account",
            }
        )
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), ""))

    def redeem_code(
        self, *, code: str, state: str, code_verifier: str, redirect_uri: str
    ) -> dict[str, Any]:
        app = self._app()
        flow = {
            "state": state,
            "redirect_uri": redirect_uri,
            "scope": list(DEFAULT_SCOPES),
            "code_verifier": code_verifier,
        }
        result = app.acquire_token_by_auth_code_flow(flow, {"code": code, "state": state})
        return self._normalize_result(result, cache=app.token_cache)

    def acquire_silent(
        self, *, token_cache: dict[str, Any], scopes: tuple[str, ...], account_hint: str
    ) -> dict[str, Any] | None:
        import msal  # solo aquí

        cache = msal.TokenCache()
        cache.deserialize(json.dumps(token_cache))
        app = self._app(token_cache=cache)
        accounts = app.get_accounts()
        account = next(
            (item for item in accounts if account_hint and account_hint in str(item)),
            accounts[0] if accounts else None,
        )
        if account is None:
            raise InteractionRequired("interaction_required")
        result = app.acquire_token_silent(list(scopes or DEFAULT_SCOPES), account=account)
        if result is None:
            raise InteractionRequired("interaction_required")
        return self._normalize_result(result, cache=app.token_cache)

    @staticmethod
    def _normalize_result(result: dict[str, Any], *, cache: Any) -> dict[str, Any]:
        error = str(result.get("error") or "").lower()
        if error in _INTERACTION_ERRORS:
            raise InteractionRequired(error)
        if "access_token" not in result:
            return {}
        accounts = cache.get_accounts() if hasattr(cache, "get_accounts") else []
        account = accounts[0] if accounts else {}
        claims = result.get("id_token_claims") or {}
        if not isinstance(claims, dict):
            claims = {}
        return {
            "access_token": result["access_token"],
            "refresh_token": result.get("refresh_token"),
            "expires_in": int(result.get("expires_in", 0)),
            "tenant_id": str(result.get("tenant_id") or account.get("tenant_id") or ""),
            "home_account_id": str(
                result.get("home_account_id") or account.get("home_account_id") or ""
            ),
            "scopes": list(result.get("scope") or result.get("scopes") or DEFAULT_SCOPES),
            "email": str(claims.get("preferred_username") or claims.get("email") or ""),
            "display_name": str(claims.get("name") or ""),
            "token_cache": json.loads(cache.serialize()),
        }


class HttpxGraphHttp:
    """Cliente HTTP de solo lectura para Graph, con timeouts acotados."""

    def __init__(self, *, timeout_s: float = 10.0, client: Any = None) -> None:
        self._timeout_s = timeout_s
        self._client = client

    def get(
        self, url: str, *, headers: dict[str, str], params: dict[str, str] | None = None
    ) -> dict[str, Any]:
        if self._client is not None:
            response = self._client.get(url, headers=headers, params=params)
            return response.json()
        with httpx.Client(timeout=self._timeout_s) as client:
            response = client.get(url, headers=headers, params=params)
            response.raise_for_status()
            return response.json()


def _datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _clean(value: Any, limit: int = 300) -> str:
    return _normalize_whitespace(str(value or ""))[:limit]


def _parse_graph_item(item: dict[str, Any], *, uid: int, max_body_chars: int) -> FetchedMessage:
    sender = item.get("from") or {}
    address = sender.get("emailAddress") or {}
    recipients = tuple(
        _clean(entry.get("emailAddress", {}).get("address"))
        for entry in (item.get("toRecipients") or [])
        if isinstance(entry, dict)
    )
    raw_body = _clean(item.get("body", {}).get("content"))
    truncated = len(raw_body) > max_body_chars
    body = raw_body[:max_body_chars]
    if "<" in body and ">" in body:  # contingencia: Graph devolvió HTML
        from html.parser import HTMLParser

        class _Text(HTMLParser):
            def __init__(self) -> None:
                super().__init__(convert_charrefs=True)
                self.parts: list[str] = []

            def handle_data(self, data: str) -> None:
                self.parts.append(data)

        parser = _Text()
        parser.feed(body)
        body = _normalize_whitespace(" ".join(parser.parts))
    message_id = str(item.get("id") or "")
    internet_id = _clean(item.get("internetMessageId"), 255) or None
    return FetchedMessage(
        uid=uid,
        provider_message_id=message_id or f"gen-{abs(hash(str(item))):x}",
        message_id_header=internet_id,
        subject=_clean(item.get("subject")) or "(sin asunto)",
        sender_name=_clean(address.get("name")) or _clean(address.get("address")) or "Desconocido",
        sender_email=_clean(address.get("address")),
        recipients=recipients,
        sent_at=_datetime(item.get("sentDateTime")) or _datetime(item.get("receivedDateTime"))
        or datetime.now(),
        received_at=_datetime(item.get("receivedDateTime")),
        body_text=body,
        body_truncated=truncated,
        has_attachments=bool(item.get("hasAttachments")),
        attachment_count=0,
        size_bytes=int(item.get("size") or 0),
        content_hash=hashlib.sha256(body.encode("utf-8")).hexdigest(),
    )


class GraphProvider:
    """Proveedor Graph de solo lectura con Delta Query como mecanismo principal."""

    provider_id = "graph"
    display_name = "Microsoft Graph · solo lectura"
    supported_auth_methods = (MailAuthMethod.OAUTH2,)

    def __init__(
        self,
        *,
        token_provider: Any,
        http: GraphHttp | None = None,
        scopes: tuple[str, ...] = DEFAULT_SCOPES,
        max_body_chars: int = DEFAULT_MAX_BODY_CHARS,
        max_pages: int = 4,
    ) -> None:
        self._token_provider = token_provider
        self._http = http or HttpxGraphHttp()
        self._scopes = tuple(scopes)
        self._max_body_chars = max_body_chars
        self._max_pages = max_pages
        self._payloads: dict[int, dict[str, Any]] = {}
        self._next_uid = 0

    def _headers(self, access_token: str) -> dict[str, str]:
        # El token nunca se loguea ni se expone en el resultado.
        return {
            "Authorization": f"Bearer {access_token}",
            "Prefer": PREFER_TEXT,
            "Accept": "application/json",
        }

    def _token(self) -> str:
        result = self._token_provider()
        token = result.get("access_token", "") if isinstance(result, dict) else str(result or "")
        if not token:
            raise InteractionRequired("interaction_required")
        return str(token)

    def test_connection(self, config: MailAccountConfig) -> MailConnectionStatus:
        started = time.monotonic()
        try:
            token = self._token()
            self._http.get(f"{GRAPH_BASE}/me", headers=self._headers(token))
            return MailConnectionStatus(True, "OK", self._elapsed_ms(started), config.folder)
        except InteractionRequired:
            return MailConnectionStatus(False, "INTERACTION_REQUIRED", self._elapsed_ms(started))
        except Exception:
            return MailConnectionStatus(False, "UNAVAILABLE", self._elapsed_ms(started))

    def list_folders(self, config: MailAccountConfig) -> tuple[str, ...]:
        try:
            payload = self._http.get(
                f"{GRAPH_BASE}/me/mailFolders", headers=self._headers(self._token())
            )
            return tuple(str(item.get("displayName")) for item in payload.get("value", []))
        except Exception:
            return ()

    def fetch_metadata(
        self,
        config: MailAccountConfig,
        *,
        since: date | None = None,  # noqa: ARG002 - Delta Query no usa filtro de fecha
        limit: int = 25,  # noqa: ARG002 - Graph importa el delta completo en un lote
        max_size_bytes: int = 5_000_000,
        cursor: SyncCursor | None = None,
    ) -> MailboxSnapshot:
        """Recorre ``/messages/delta`` siguiendo ``@odata.nextLink``.

        Devuelve todos los cambios del delta en una sola instantánea: recortar
        aquí los mensajes avanzaría el ``deltaLink`` y perdería los restantes.
        El número de páginas está acotado para no bloquear la UI.
        """

        url: str | None = f"{GRAPH_BASE}/me/mailFolders/{config.folder}/messages/delta"
        params: dict[str, str] | None = {"$top": "50"}
        if cursor and cursor.delta_link:
            url = cursor.delta_link
            params = None
        if self._next_uid == 0 and cursor:
            self._next_uid = cursor.last_uid

        headers = self._headers(self._token())
        items: list[dict[str, Any]] = []
        deleted: list[str] = []
        delta_link: str | None = cursor.delta_link if cursor else None
        for _ in range(max(self._max_pages, 1)):
            if url is None:
                break
            payload = self._http.get(url, headers=headers, params=params)
            for item in payload.get("value", []):
                if "@removed" in item:
                    deleted.append(str(item.get("id") or ""))
                else:
                    items.append(item)
            link = payload.get("@odata.deltaLink") or payload.get("@odata.nextLink")
            if payload.get("@odata.deltaLink"):
                delta_link = str(link)
                break
            url = str(link) if link else None
            params = None
            if url is None:
                break

        self._payloads.clear()
        metas: list[MessageMeta] = []
        for item in items:
            self._next_uid += 1
            self._payloads[self._next_uid] = item
            metas.append(
                MessageMeta(
                    uid=self._next_uid,
                    size_bytes=int(item.get("size") or 0)
                    if int(item.get("size") or 0) <= max_size_bytes
                    else 0,
                    internal_date=_datetime(item.get("receivedDateTime")),
                )
            )
        return MailboxSnapshot(
            uidvalidity=config.folder,
            exists=len(items),
            messages=tuple(metas),
            delta_link=delta_link,
            deleted_ids=tuple(deleted),
        )

    def fetch_messages(
        self, config: MailAccountConfig, uids: Sequence[int]
    ) -> tuple[FetchedMessage, ...]:
        return tuple(
            _parse_graph_item(self._payloads[uid], uid=uid, max_body_chars=self._max_body_chars)
            for uid in uids
            if uid in self._payloads
        )

    def close(self) -> None:
        self._payloads.clear()

    @staticmethod
    def _elapsed_ms(started: float) -> int:
        return int((time.monotonic() - started) * 1000)


__all__ = [
    "DEFAULT_SCOPES",
    "GRAPH_BASE",
    "PREFER_TEXT",
    "GraphProvider",
    "HttpxGraphHttp",
    "MsalGraphAuthClient",
]
