"""Servicio Microsoft Graph: consentimiento, refresh y estado de la cuenta.

Todas las operaciones de red se delegan al ``GraphAuthClient`` inyectado. El
servicio no importa ``msal`` y nunca expone tokens: solo vistas con estado.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db.models import (
    ActivityEvent,
    Attachment,
    Message,
    MessageAnalysis,
    QuotaEvent,
    SyncRun,
    utcnow,
)
from app.mail.base import GraphAuthClient, InteractionRequired
from app.mail.graph_provider import DEFAULT_SCOPES
from app.repositories.account_repo import AccountRepository
from app.repositories.oauth_repo import DEFAULT_GRAPH_ACCOUNT_ID, OAuthTokenRepository
from app.schemas.mail import GraphAccountView
from app.security.crypto import decrypt
from app.security.oauth import new_challenge

_EXPIRY_SKEW = timedelta(minutes=2)


class OAuthFlowError(Exception):
    """Fallo de validación del flujo (state, código o interacción requerida)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class GraphService:
    def __init__(
        self,
        *,
        settings: Settings,
        tokens: OAuthTokenRepository,
        accounts: AccountRepository,
        sessions: sessionmaker[Session],
        auth_client: GraphAuthClient,
    ) -> None:
        self._settings = settings
        self._tokens = tokens
        self._accounts = accounts
        self._sessions = sessions
        self._auth = auth_client
        self._scopes = DEFAULT_SCOPES

    @property
    def configured(self) -> bool:
        return bool(self._settings.graph_client_id)

    def begin_login(self) -> tuple[str, str]:
        """Devuelve ``(authorization_url, state)`` y persiste el reto PKCE."""

        if not self.configured:
            raise OAuthFlowError("graph_not_configured")
        challenge = new_challenge()
        self._tokens.save_challenge(challenge)
        url = self._auth.authorization_url(
            state=challenge.state,
            code_challenge=challenge.code_challenge,
            redirect_uri=self._settings.graph_redirect_uri,
        )
        return url, challenge.state

    def complete_login(self, *, code: str, state: str, cookie_state: str) -> GraphAccountView:
        """Valida state de un solo uso, canjea el código y guarda tokens cifrados."""

        challenge = self._tokens.consume_challenge(state=state, cookie_state=cookie_state)
        if challenge is None:
            raise OAuthFlowError("invalid_state")
        if not code:
            raise OAuthFlowError("missing_code")
        try:
            result = self._auth.redeem_code(
                code=code,
                state=state,
                code_verifier=challenge.code_verifier,
                redirect_uri=self._settings.graph_redirect_uri,
            )
        except InteractionRequired:
            self.mark_reconnect()
            raise
        if not result or not result.get("access_token"):
            raise OAuthFlowError("token_exchange_failed")
        # La cuenta debe existir antes: oauth_tokens.account_id tiene FK.
        self._accounts.upsert_graph(
            DEFAULT_GRAPH_ACCOUNT_ID,
            email_address=str(result.get("email") or ""),
            display_name=str(result.get("display_name") or ""),
        )
        self._tokens.save(result)
        return self.view()

    def access_token(self) -> str:
        """Access token vigente; refresh silencioso con InteractionRequired."""

        row = self._tokens.get()
        if row is None or not row.access_token_enc:
            raise InteractionRequired("interaction_required")
        expires_at = row.expires_at
        if expires_at is not None and expires_at > utcnow() + _EXPIRY_SKEW:
            try:
                return str(decrypt(row.access_token_enc))
            except Exception:
                raise InteractionRequired("interaction_required") from None
        try:
            result = self._auth.acquire_silent(
                token_cache=self._tokens.token_cache(),
                scopes=self._scopes,
                account_hint=str(row.tenant_id or ""),
            )
        except InteractionRequired:
            self.mark_reconnect()
            raise
        if not result or not result.get("access_token"):
            self.mark_reconnect()
            raise InteractionRequired("interaction_required")
        self._tokens.save(result)
        return str(result["access_token"])

    def mark_reconnect(self) -> None:
        """Conserva el refresh token pero obliga a reconectar interactivamente."""

        self._tokens.mark_reconnect()
        self._accounts.set_status(DEFAULT_GRAPH_ACCOUNT_ID, "reconnect_required")

    def view(self) -> GraphAccountView:
        account = self._accounts.get(DEFAULT_GRAPH_ACCOUNT_ID)
        status = account.status if account is not None else "disconnected"
        account_view = self._accounts.view(DEFAULT_GRAPH_ACCOUNT_ID)
        return self._tokens.view(
            account_status=status,
            email_address=account_view.email_address if account_view else "",
            display_name=account_view.display_name if account_view else "",
        )

    def disconnect(self) -> GraphAccountView:
        """Borra tokens y caché MSAL; no toca los mensajes ya importados."""

        self._tokens.delete()
        self._accounts.set_status(DEFAULT_GRAPH_ACCOUNT_ID, "disconnected")
        return self.view()

    def delete_local_messages(self) -> int:
        """Borra solo la copia local de Graph (nunca escribe en Microsoft)."""

        deleted = 0
        with self._sessions() as session:
            ids = list(
                session.scalars(
                    select(Message.id).where(Message.account_id == DEFAULT_GRAPH_ACCOUNT_ID)
                )
            )
            deleted = len(ids)
            if ids:
                for model in (MessageAnalysis, Attachment, QuotaEvent):
                    column = model.message_id
                    session.query(model).filter(column.in_(ids)).delete(
                        synchronize_session=False
                    )
            session.query(Message).filter(
                Message.account_id == DEFAULT_GRAPH_ACCOUNT_ID
            ).delete(synchronize_session=False)
            session.query(SyncRun).filter(
                SyncRun.account_id == DEFAULT_GRAPH_ACCOUNT_ID
            ).delete(synchronize_session=False)
            session.query(ActivityEvent).filter(
                ActivityEvent.entity_id == DEFAULT_GRAPH_ACCOUNT_ID
            ).delete(synchronize_session=False)
            session.commit()
        return deleted

    def account_id(self) -> str:
        return DEFAULT_GRAPH_ACCOUNT_ID

    def scopes(self) -> tuple[str, ...]:
        return self._scopes

    def token_result(self) -> dict[str, Any]:
        """Uso interno: devuelve el access token SOLO al proveedor Graph."""

        return {"access_token": self.access_token()}


__all__ = ["GraphService", "OAuthFlowError"]
