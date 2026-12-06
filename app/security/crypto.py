"""Cifrado local de secretos con Fernet.

La clave se lee de ``MAILBRAIN_SECRET_KEY`` si existe; si no, se genera y se
guarda en un fichero local con permisos restringidos. Ninguna función devuelve
la clave ni la incluye en errores.
"""

from __future__ import annotations

import base64
import hashlib
import os
from contextlib import suppress
from functools import lru_cache
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

DEFAULT_KEY_FILE = "mailbrain.key"
_ENV_KEY = "MAILBRAIN_SECRET_KEY"
_ENV_KEY_FILE = "MAILBRAIN_SECRET_KEY_FILE"


class SecretStoreError(Exception):
    """Error seguro: nunca contiene claves ni datos cifrados."""

    def __str__(self) -> str:
        return "secret_store_error"


def _key_path() -> Path:
    configured = os.environ.get(_ENV_KEY_FILE)
    return Path(configured) if configured else Path.cwd() / DEFAULT_KEY_FILE


def _derive_key(value: str) -> bytes:
    """Acepta una Fernet key válida o una frase cualquiera."""

    raw = value.strip().encode("utf-8")
    try:
        Fernet(raw)
        return raw
    except (ValueError, TypeError):
        return base64.urlsafe_b64encode(hashlib.sha256(raw).digest())


def _load_or_create_key() -> bytes:
    env_key = os.environ.get(_ENV_KEY)
    if env_key:
        return _derive_key(env_key)

    path = _key_path()
    if path.exists():
        key = path.read_bytes().strip()
        Fernet(key)  # valida; lanza ValueError si está corrupta
        return key

    key = Fernet.generate_key()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(key)
    # En Windows el chmod puede no aplicarse; el fichero sigue siendo local.
    with suppress(OSError):
        path.chmod(0o600)
    return key


@lru_cache(maxsize=1)
def _fernet() -> Fernet:
    try:
        return Fernet(_load_or_create_key())
    except (OSError, ValueError, TypeError):
        raise SecretStoreError() from None


def encrypt(secret: str) -> str:
    """Cifra un secreto y devuelve un token ASCII."""

    if not isinstance(secret, str) or not secret:
        raise SecretStoreError()
    try:
        return _fernet().encrypt(secret.encode("utf-8")).decode("ascii")
    except SecretStoreError:
        raise
    except Exception:
        raise SecretStoreError() from None


def decrypt(token: str) -> str:
    """Descifra un token; lanza un error sin contenido si falla."""

    if not isinstance(token, str) or not token:
        raise SecretStoreError()
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeError, ValueError, SecretStoreError):
        raise SecretStoreError() from None
    except Exception:
        raise SecretStoreError() from None


def key_source() -> str:
    """Devuelve ``env``, ``file`` o ``none`` sin crear ni devolver la clave."""

    if os.environ.get(_ENV_KEY, "").strip():
        return "env"
    if _key_path().exists():
        return "file"
    return "none"


def mask_secret(secret: str | None) -> str:
    """Devuelve solo los últimos 4 caracteres, con el formato de la UI."""

    if not secret:
        return ""
    suffix = secret[-4:]
    return f"sk-••••{suffix}" if secret.startswith("sk-") else f"••••{suffix}"


def reset_crypto_cache() -> None:
    """Utilidad para pruebas: fuerza releer la clave configurada."""

    _fernet.cache_clear()


__all__ = [
    "SecretStoreError",
    "decrypt",
    "encrypt",
    "key_source",
    "mask_secret",
    "reset_crypto_cache",
]
