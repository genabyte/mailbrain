"""Repositorio de cuentas de correo, con secreto cifrado en BD."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import MailAccount, utcnow
from app.domain.enums import MailAuthMethod, MailProviderKind
from app.schemas.mail import MailAccountView
from app.security.crypto import decrypt, encrypt, mask_secret

DEMO_ACCOUNT_ID = "demo-local"


class AccountRepository:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def get(self, account_id: str) -> MailAccount | None:
        with self._sessions() as session:
            return session.get(MailAccount, account_id)

    def ensure_demo(self) -> MailAccount:
        """Devuelve (y crea si falta) la cuenta ficticia de la demo."""

        with self._sessions() as session:
            account = session.get(MailAccount, DEMO_ACCOUNT_ID)
            if account is None:
                account = MailAccount(
                    id=DEMO_ACCOUNT_ID,
                    type=MailProviderKind.DEMO.value,
                    display_name="Buzón de demostración",
                    email_address="equipo@genabyte.com",
                    folder="INBOX",
                    sync_enabled=False,
                    status="disconnected",
                    created_at=utcnow(),
                    updated_at=utcnow(),
                )
                session.add(account)
                session.commit()
                session.refresh(account)
            return account

    def list(self) -> list[MailAccount]:
        with self._sessions() as session:
            return list(session.scalars(select(MailAccount).order_by(MailAccount.id)))

    def list_imap(self) -> list[MailAccount]:
        with self._sessions() as session:
            return list(
                session.scalars(
                    select(MailAccount)
                    .where(MailAccount.type != MailProviderKind.DEMO.value)
                    .order_by(MailAccount.id)
                )
            )

    def secret(self, account_id: str) -> str | None:
        """Descifra el secreto solo para uso en memoria durante la conexión."""

        with self._sessions() as session:
            account = session.get(MailAccount, account_id)
            if account is None or not account.secret_enc:
                return None
            try:
                return decrypt(account.secret_enc)
            except Exception:
                return None

    def upsert_imap(
        self,
        account_id: str,
        *,
        host: str,
        port: int,
        use_ssl: bool,
        username: str,
        auth_method: MailAuthMethod,
        folder: str,
        display_name: str | None = None,
        email_address: str | None = None,
        secret: str | None = None,
        clear_secret: bool = False,
    ) -> None:
        """Crea/actualiza una cuenta IMAP sin exponer el secreto."""

        with self._sessions() as session:
            account = session.get(MailAccount, account_id)
            if account is None:
                account = MailAccount(
                    id=account_id,
                    type=MailProviderKind.IMAP.value,
                    created_at=utcnow(),
                )
                session.add(account)
            account.type = MailProviderKind.IMAP.value
            account.display_name = (display_name or "Buzón IMAP").strip()[:120]
            account.email_address = (email_address or username).strip()[:255] or None
            account.host = host.strip()[:255]
            account.port = int(port)
            account.use_ssl = bool(use_ssl)
            account.auth_method = auth_method.value
            account.username = username.strip()[:255]
            account.folder = (folder or "INBOX").strip()[:120]
            account.sync_enabled = True
            if clear_secret:
                account.secret_enc = None
            elif secret:
                account.secret_enc = encrypt(secret)
            account.updated_at = utcnow()
            session.commit()

    def upsert_graph(
        self,
        account_id: str,
        *,
        email_address: str,
        display_name: str = "",
        tenant_id: str = "",
        status: str = "connected",
        folder: str = "inbox",
    ) -> None:
        """Crea/actualiza la cuenta Graph sin guardar tokens en esta fila."""

        with self._sessions() as session:
            account = session.get(MailAccount, account_id)
            if account is None:
                account = MailAccount(
                    id=account_id,
                    type=MailProviderKind.GRAPH.value,
                    created_at=utcnow(),
                )
                session.add(account)
            account.type = MailProviderKind.GRAPH.value
            account.display_name = (display_name or "Cuenta Microsoft").strip()[:120]
            account.email_address = email_address.strip()[:255] or None
            account.host = "graph.microsoft.com"
            account.port = 443
            account.use_ssl = True
            account.auth_method = MailAuthMethod.OAUTH2.value
            account.username = email_address.strip()[:255]
            account.folder = folder
            account.sync_enabled = True
            account.status = status
            account.updated_at = utcnow()
            session.commit()

    def set_status(self, account_id: str, status: str) -> None:
        with self._sessions() as session:
            account = session.get(MailAccount, account_id)
            if account is not None:
                account.status = status
                account.updated_at = utcnow()
                session.commit()

    def update_sync_state(
        self,
        account_id: str,
        *,
        status: str,
        last_sync_at: object = None,
    ) -> None:
        with self._sessions() as session:
            account = session.get(MailAccount, account_id)
            if account is None:
                return
            account.status = status
            if last_sync_at is not None:
                account.last_sync_at = last_sync_at  # type: ignore[assignment]
            account.updated_at = utcnow()
            session.commit()

    def view(self, account_id: str) -> MailAccountView | None:
        account = self.get(account_id)
        if account is None:
            return None
        secret = self.secret(account_id)
        try:
            auth_method = MailAuthMethod(account.auth_method)
        except ValueError:
            auth_method = MailAuthMethod.PASSWORD
        return MailAccountView(
            id=account.id,
            display_name=account.display_name,
            email_address=account.email_address or "",
            host=account.host or "",
            port=account.port or (993 if account.use_ssl else 143),
            use_ssl=bool(account.use_ssl),
            auth_method=auth_method,
            username=account.username or "",
            folder=account.folder,
            sync_enabled=bool(account.sync_enabled),
            status=account.status,
            last_sync_at=account.last_sync_at,
            secret_masked=mask_secret(secret),
            has_secret=bool(secret),
        )


__all__ = ["AccountRepository", "DEMO_ACCOUNT_ID"]
