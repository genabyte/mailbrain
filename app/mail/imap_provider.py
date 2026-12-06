"""Adaptador IMAP de solo lectura.

Reglas críticas (§4 de la propuesta): ``select_folder(readonly=True)``,
``BODY.PEEK[]`` para descargar el mensaje RFC822 completo (cabeceras incluidas)
y **ninguna** llamada ``STORE``/``APPEND``/``COPY``/``EXPUNGE``. OAuth2 queda
reservado: se devuelve ``OAUTH2_POSTPONED`` antes de crear cualquier cliente.
"""

from __future__ import annotations

import ssl
import time
from collections.abc import Sequence
from contextlib import suppress
from datetime import date, datetime
from typing import Any

from imapclient.exceptions import IMAPClientError, LoginError

from app.domain.enums import MailAuthMethod
from app.mail.base import (
    ClientFactory,
    FetchedMessage,
    MailAccountConfig,
    MailboxSnapshot,
    MailConnectionStatus,
    MessageMeta,
)
from app.mail.parsing import DEFAULT_MAX_BODY_CHARS, parse_message

_DEFAULT_TIMEOUT_S = 10.0
_FETCH_DATA = ("UID", "RFC822.SIZE", "INTERNALDATE", "FLAGS")
# El mensaje completo, no solo BODY[TEXT]: sin cabeceras no hay Subject, From,
# Date ni Message-ID y el parseo MIME recibe el multipart en crudo.
_BODY_FETCH_DATA = ("BODY.PEEK[]", *_FETCH_DATA)
_OK_CODES = {"OK"}


def _default_client_factory(**kwargs: Any) -> Any:
    """Importación diferida del cliente IMAP; nunca se conecta al importar."""

    from imapclient import IMAPClient

    return IMAPClient(**kwargs)


def _folder_names(items: Sequence[Any]) -> set[str]:
    names: set[str] = set()
    for item in items:
        if isinstance(item, (tuple, list)) and len(item) >= 3:
            names.add(str(item[-1]))
        elif isinstance(item, bytes):
            names.add(item.decode("utf-8", errors="replace"))
        else:
            names.add(str(item))
    return names


def _value(data: dict[Any, Any], *keys: str) -> Any:
    for key in keys:
        if key in data:
            return data[key]
        encoded = key.encode()
        if encoded in data:
            return data[encoded]
    return None


def _fetch_item(raw_items: dict[Any, Any], uid: int) -> dict[Any, Any] | None:
    """IMAPClient devuelve claves ``int``; toleramos también ``str`` en dobles."""

    item = raw_items.get(uid)
    if item is None:
        item = raw_items.get(str(uid))
    return item if isinstance(item, dict) else None


def _error_code(exc: BaseException) -> str:
    if isinstance(exc, LoginError):
        return "AUTH_FAILED"
    if isinstance(exc, TimeoutError):
        return "TIMEOUT"
    if isinstance(exc, ssl.SSLError):
        return "TLS_ERROR"
    name = exc.__class__.__name__.lower()
    if "timeout" in name:
        return "TIMEOUT"
    if "ssl" in name or "tls" in name:
        return "TLS_ERROR"
    if isinstance(exc, IMAPClientError):
        return "UNAVAILABLE"
    return "UNAVAILABLE"


class IMAPProvider:
    """Proveedor IMAP desacoplado de rutas y de la base de datos."""

    provider_id = "imap"
    display_name = "IMAP · solo lectura"
    supported_auth_methods = (
        MailAuthMethod.PASSWORD,
        MailAuthMethod.APP_PASSWORD,
    )

    def __init__(
        self,
        *,
        client_factory: ClientFactory | None = None,
        timeout_s: float = _DEFAULT_TIMEOUT_S,
        max_body_chars: int = DEFAULT_MAX_BODY_CHARS,
    ) -> None:
        self._factory = client_factory or _default_client_factory
        self._timeout_s = timeout_s
        self._max_body_chars = max_body_chars

    def _auth_guard(self, config: MailAccountConfig) -> str | None:
        if config.auth_method is MailAuthMethod.OAUTH2:
            return "OAUTH2_POSTPONED"
        if config.auth_method not in self.supported_auth_methods:
            return "AUTH_METHOD_UNSUPPORTED"
        if not config.secret:
            return "AUTH_FAILED"
        return None

    def _client(self, config: MailAccountConfig) -> Any:
        use_ssl = bool(config.use_ssl)
        kwargs: dict[str, Any] = {
            "host": config.host,
            "port": config.port,
            "use_uid": True,
            "ssl": use_ssl,
            "timeout": self._timeout_s,
        }
        if use_ssl:
            kwargs["ssl_context"] = ssl.create_default_context()
        client = self._factory(**kwargs)
        if not use_ssl:
            client.starttls(ssl_context=ssl.create_default_context())
        client.login(config.username, config.secret or "")
        return client

    def test_connection(self, config: MailAccountConfig) -> MailConnectionStatus:
        started = time.monotonic()
        blocked = self._auth_guard(config)
        if blocked:
            return MailConnectionStatus(False, blocked, 0, config.folder)
        client: Any | None = None
        try:
            client = self._client(config)
            folders = _folder_names(client.list_folders())
            if config.folder not in folders:
                return MailConnectionStatus(
                    False,
                    "FOLDER_NOT_FOUND",
                    self._elapsed_ms(started),
                    config.folder,
                )
            client.select_folder(config.folder, readonly=True)
            client.noop()
            return MailConnectionStatus(True, "OK", self._elapsed_ms(started), config.folder)
        except Exception as exc:  # normalize; nunca se expone str(exc)
            return MailConnectionStatus(False, _error_code(exc), self._elapsed_ms(started), config.folder)
        finally:
            if client is not None:
                with suppress(Exception):
                    client.logout()

    def list_folders(self, config: MailAccountConfig) -> tuple[str, ...]:
        blocked = self._auth_guard(config)
        if blocked:
            return ()
        client = self._client(config)
        try:
            return tuple(sorted(_folder_names(client.list_folders())))
        finally:
            with suppress(Exception):
                client.logout()

    def fetch_metadata(
        self,
        config: MailAccountConfig,
        *,
        since: date | None = None,
        limit: int = 25,
        max_size_bytes: int = 5_000_000,
        cursor: object = None,  # noqa: ARG002 - IMAP usa solo (UIDVALIDITY, last_uid)
    ) -> MailboxSnapshot:
        blocked = self._auth_guard(config)
        if blocked:
            return MailboxSnapshot("0", 0, ())
        client = self._client(config)
        try:
            select_result = client.select_folder(config.folder, readonly=True) or {}
            uidvalidity = str(_value(select_result, "UIDVALIDITY") or "0")
            exists = int(_value(select_result, "EXISTS") or 0)
            criteria: Any = "ALL"
            if since is not None:
                criteria = ["SINCE", since.strftime("%d-%b-%Y")]
            uids = [int(uid) for uid in client.search(criteria)]
            uids.sort()
            if limit > 0:
                # UID SEARCH devuelve ascendente (antiguos primero): con un
                # tope había que coger los ÚLTIMOS, no los primeros.
                uids = uids[-int(limit) :]
            if not uids:
                return MailboxSnapshot(uidvalidity, exists, ())
            # Pedimos primero los más recientes para que, si el proveedor o un
            # cliente limita la respuesta, sobrevivan los correos nuevos.
            newest_first = list(reversed(uids))
            raw_items = client.fetch(newest_first, list(_FETCH_DATA)) or {}
            messages: list[MessageMeta] = []
            # El snapshot se devuelve ascendente: el checkpoint de IMAP es un
            # UID máximo (high-water mark) y requiere procesar en ese orden.
            for uid in uids:
                data = _fetch_item(raw_items, uid)
                if data is None:
                    continue
                size = int(_value(data, "RFC822.SIZE") or 0)
                if size > max_size_bytes:
                    continue
                raw_date = _value(data, "INTERNALDATE")
                internal_date = raw_date if isinstance(raw_date, datetime) else None
                flags_raw = _value(data, "FLAGS") or ()
                flags = tuple(str(flag) for flag in flags_raw)
                messages.append(
                    MessageMeta(
                        uid=int(uid),
                        size_bytes=size,
                        internal_date=internal_date,
                        flags=flags,
                    )
                )
            return MailboxSnapshot(uidvalidity, exists, tuple(messages))
        finally:
            with suppress(Exception):
                client.logout()

    def fetch_messages(
        self, config: MailAccountConfig, uids: Sequence[int]
    ) -> tuple[FetchedMessage, ...]:
        """Descarga el RFC822 completo con PEEK; jamás envía STORE ni modifica flags."""

        blocked = self._auth_guard(config)
        if blocked or not uids:
            return ()
        client = self._client(config)
        try:
            client.select_folder(config.folder, readonly=True)
            ordered = [int(uid) for uid in uids]
            raw_items = client.fetch(ordered, list(_BODY_FETCH_DATA)) or {}
            parsed: list[FetchedMessage] = []
            for uid in ordered:
                data = _fetch_item(raw_items, uid)
                if data is None:
                    continue
                raw_body = _value(data, "BODY[]", "BODY.PEEK[]", "RFC822") or b""
                if isinstance(raw_body, str):
                    raw_body = raw_body.encode("utf-8", errors="replace")
                size = int(_value(data, "RFC822.SIZE") or len(raw_body))
                internal = _value(data, "INTERNALDATE")
                internal_date = internal if isinstance(internal, datetime) else None
                parsed.append(
                    parse_message(
                        bytes(raw_body),
                        uid=uid,
                        size_bytes=size,
                        internal_date=internal_date,
                        max_body_chars=self._max_body_chars,
                    )
                )
            return tuple(parsed)
        finally:
            with suppress(Exception):
                client.logout()

    def close(self) -> None:
        """Sin estado persistente: cada operación abre y cierra su sesión."""

        return None

    @staticmethod
    def _elapsed_ms(started: float) -> int:
        return int((time.monotonic() - started) * 1000)


__all__ = ["IMAPProvider", "_OK_CODES"]
