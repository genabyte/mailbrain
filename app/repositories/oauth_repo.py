"""Repositorio de tokens OAuth y de retos PKCE pendientes.

Access token, refresh token y la caché de MSAL se guardan cifrados con
Fernet. Ningún método devuelve su contenido a la capa web; solo vistas con
indicadores booleanos y una máscara.
"""

from __future__ import annotations

import json
import secrets
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import AppSetting, utcnow
from app.db.models import OAuthToken as OAuthTokenRow
from app.schemas.mail import GraphAccountView
from app.security.crypto import decrypt, encrypt
from app.security.oauth import OAuthChallenge, is_fresh, state_key

DEFAULT_GRAPH_ACCOUNT_ID = "graph-principal"


class OAuthTokenRepository:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def get(self, account_id: str = DEFAULT_GRAPH_ACCOUNT_ID) -> OAuthTokenRow | None:
        with self._sessions() as session:
            return session.scalar(
                select(OAuthTokenRow).where(OAuthTokenRow.account_id == account_id)
            )

    def save(
        self,
        result: dict[str, object],
        *,
        account_id: str = DEFAULT_GRAPH_ACCOUNT_ID,
    ) -> None:
        """Persista el resultado de MSAL; solo se descifra dentro de este método."""

        access = str(result.get("access_token") or "")
        refresh = str(result.get("refresh_token") or "")
        cache = result.get("token_cache") or {}
        expires_in = int(result.get("expires_in", 0) or 0)
        scopes = list(result.get("scopes") or [])
        tenant_id = str(result.get("tenant_id") or "")
        with self._sessions() as session:
            row = session.scalar(
                select(OAuthTokenRow).where(OAuthTokenRow.account_id == account_id)
            )
            if row is None:
                row = OAuthTokenRow(id=f"OAUTH-{secrets.token_hex(8)}", account_id=account_id)
                session.add(row)
            row.access_token_enc = encrypt(access) if access else None
            if refresh:
                row.refresh_token_enc = encrypt(refresh)
            row.expires_at = utcnow() + timedelta(seconds=expires_in) if expires_in else None
            row.scopes_json = scopes
            if tenant_id:
                row.tenant_id = tenant_id
            if cache:
                row.token_cache_enc = encrypt(json.dumps(cache, ensure_ascii=False))
            session.commit()

    def mark_reconnect(self, account_id: str = DEFAULT_GRAPH_ACCOUNT_ID) -> None:
        """No borra tokens: solo fuerza un nuevo consentimiento interactivo."""

        with self._sessions() as session:
            row = session.scalar(
                select(OAuthTokenRow).where(OAuthTokenRow.account_id == account_id)
            )
            if row is not None:
                row.access_token_enc = None
                session.commit()

    def delete(self, account_id: str = DEFAULT_GRAPH_ACCOUNT_ID) -> bool:
        with self._sessions() as session:
            row = session.scalar(
                select(OAuthTokenRow).where(OAuthTokenRow.account_id == account_id)
            )
            if row is None:
                return False
            session.delete(row)
            session.commit()
            return True

    def secret(self, account_id: str = DEFAULT_GRAPH_ACCOUNT_ID) -> str | None:
        """Devuelve el access token en claro SOLO para uso en memoria."""

        row = self.get(account_id)
        if row is None or not row.access_token_enc:
            return None
        try:
            return decrypt(row.access_token_enc)
        except Exception:
            return None

    def token_cache(self, account_id: str = DEFAULT_GRAPH_ACCOUNT_ID) -> dict[str, object]:
        row = self.get(account_id)
        if row is None or not row.token_cache_enc:
            return {}
        try:
            loaded = json.loads(decrypt(row.token_cache_enc))
            return loaded if isinstance(loaded, dict) else {}
        except Exception:
            return {}

    def view(
        self,
        account_id: str = DEFAULT_GRAPH_ACCOUNT_ID,
        *,
        account_status: str = "disconnected",
        email_address: str = "",
        display_name: str = "",
    ) -> GraphAccountView:
        row = self.get(account_id)
        status = account_status
        if row is not None and status == "connected" and not row.access_token_enc:
            status = "reconnect_required"
        if row is None:
            status = "disconnected"
        return GraphAccountView(
            account_id=account_id,
            email_address=email_address,
            display_name=display_name,
            tenant_id=str(row.tenant_id) if row else "",
            scopes=tuple(row.scopes_json) if row else (),
            expires_at=row.expires_at if row else None,
            status=status,
            has_refresh_token=bool(row and row.refresh_token_enc),
            has_token_cache=bool(row and row.token_cache_enc),
        )

    # ---------- reto PKCE pendiente (fila con TTL en app_settings) ----------

    def save_challenge(self, challenge: OAuthChallenge) -> None:
        with self._sessions() as session:
            key = state_key(challenge.state)
            row = session.get(AppSetting, key)
            if row is None:
                row = AppSetting(key=key, value_json=challenge.as_row())
                session.add(row)
            else:
                row.value_json = challenge.as_row()
            session.commit()

    def consume_challenge(
        self, *, state: str, cookie_state: str
    ) -> OAuthChallenge | None:
        """State de un solo uso: se compara con la cookie y se borra siempre."""

        if not state or not cookie_state or not secrets.compare_digest(state, cookie_state):
            return None
        key = state_key(state)
        with self._sessions() as session:
            row = session.get(AppSetting, key)
            payload = row.value_json if row is not None else None
            if row is not None:
                session.delete(row)
            session.commit()
        if not isinstance(payload, dict):
            return None
        created = str(payload.get("created_at") or "")
        if not is_fresh(created):
            return None
        return OAuthChallenge(
            state=state,
            code_verifier=str(payload.get("code_verifier") or ""),
            code_challenge=str(payload.get("code_challenge") or ""),
            created_at=utcnow(),
        )


__all__ = ["DEFAULT_GRAPH_ACCOUNT_ID", "OAuthTokenRepository"]
