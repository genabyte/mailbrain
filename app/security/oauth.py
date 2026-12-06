"""State y PKCE para el flujo de Microsoft Graph.

El `state` es de un solo uso y caduca a los 5 minutos. Se guarda en
``app_settings`` (una fila con TTL) y su valor público viaja en una cookie
``HttpOnly; SameSite=Strict``; el `code_verifier` nunca sale del servidor.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.db.models import utcnow

STATE_TTL_MINUTES = 5
STATE_COOKIE = "mailbrain_oauth_state"
STATE_KEY_PREFIX = "oauth.pending."


@dataclass(frozen=True)
class OAuthChallenge:
    """Datos efímeros de un inicio de sesión OAuth2."""

    state: str
    code_verifier: str
    code_challenge: str
    created_at: datetime

    def as_row(self) -> dict[str, str]:
        return {
            "code_verifier": self.code_verifier,
            "code_challenge": self.code_challenge,
            "created_at": self.created_at.isoformat(),
        }


def new_challenge() -> OAuthChallenge:
    """Genera un par PKCE (S256) y un `state` imprevisible."""

    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return OAuthChallenge(
        state=secrets.token_urlsafe(32),
        code_verifier=verifier,
        code_challenge=challenge,
        created_at=utcnow(),
    )


def state_key(state: str) -> str:
    """Clave de ``app_settings`` derivada del state (nunca se guarda en claro)."""

    digest = hashlib.sha256(state.encode("utf-8")).hexdigest()[:32]
    return f"{STATE_KEY_PREFIX}{digest}"


def is_fresh(created_at: str, *, now: datetime | None = None) -> bool:
    """Comprueba el TTL de 5 minutos sin depender de la hora local."""

    try:
        created = datetime.fromisoformat(created_at)
    except (TypeError, ValueError):
        return False
    reference = now or utcnow()
    if created.tzinfo is not None:
        created = created.replace(tzinfo=None)
    return created <= reference <= created + timedelta(minutes=STATE_TTL_MINUTES)


__all__ = [
    "STATE_COOKIE",
    "STATE_KEY_PREFIX",
    "STATE_TTL_MINUTES",
    "OAuthChallenge",
    "is_fresh",
    "new_challenge",
    "state_key",
]
