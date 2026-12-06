"""Sincronización IMAP por lotes con checkpoints, pausa y reanudo."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, timedelta
from uuid import uuid4

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import ActivityEvent as ActivityRow
from app.db.models import Category as CategoryRow
from app.db.models import Message as MessageRow
from app.db.models import utcnow
from app.domain.enums import MailAuthMethod, MailProviderKind, SyncStatus
from app.mail.base import (
    FetchedMessage,
    InteractionRequired,
    MailAccountConfig,
    MailProvider,
    SyncCursor,
)
from app.repositories.account_repo import AccountRepository
from app.repositories.settings_repo import SettingsRepository
from app.repositories.sync_repo import SyncRunRepository
from app.schemas.mail import SyncRunView

DEFAULT_IMAP_ACCOUNT_ID = "imap-principal"
_DEFAULT_LOOKBACK_DAYS = 90
_DEFAULT_MAX_BATCHES = 4
_DEFAULT_STALE_RUN_MINUTES = 30


class SyncService:
    """Orquesta la capa de correo sin conocer IMAP ni Graph directamente."""

    def __init__(
        self,
        *,
        accounts: AccountRepository,
        runs: SyncRunRepository,
        sessions: sessionmaker[Session],
        settings: SettingsRepository,
        provider_factory: Callable[[], MailProvider],
        graph_provider_factory: Callable[[], MailProvider] | None = None,
    ) -> None:
        self._accounts = accounts
        self._runs = runs
        self._sessions = sessions
        self._settings = settings
        self._provider_factory = provider_factory
        self._graph_provider_factory = graph_provider_factory

    def _provider_for(self, account_id: str) -> MailProvider:
        """Graph usa su propio proveedor; IMAP mantiene el comportamiento Fase 4."""

        account = self._accounts.get(account_id)
        if (
            self._graph_provider_factory is not None
            and account is not None
            and account.type == MailProviderKind.GRAPH.value
        ):
            return self._graph_provider_factory()
        return self._provider_factory()

    def account_view(self, account_id: str = DEFAULT_IMAP_ACCOUNT_ID):  # type: ignore[no-untyped-def]
        return self._accounts.view(account_id)

    def latest_run(self, account_id: str = DEFAULT_IMAP_ACCOUNT_ID) -> SyncRunView | None:
        return self._runs.latest(account_id)

    def get_run(self, run_id: str) -> SyncRunView | None:
        return self._runs.get(run_id)

    def config(self, account_id: str) -> MailAccountConfig | None:
        account = self._accounts.get(account_id)
        if account is None or not account.host or not account.username:
            return None
        try:
            auth_method = MailAuthMethod(account.auth_method)
        except ValueError:
            auth_method = MailAuthMethod.PASSWORD
        return MailAccountConfig(
            id=account.id,
            host=account.host,
            port=account.port or (993 if account.use_ssl else 143),
            use_ssl=bool(account.use_ssl),
            username=account.username,
            secret=self._accounts.secret(account_id),
            folder=account.folder,
            auth_method=auth_method,
        )

    def save_account(
        self,
        *,
        host: str,
        port: int,
        use_ssl: bool,
        username: str,
        auth_method: MailAuthMethod,
        folder: str,
        display_name: str,
        email_address: str,
        secret: str,
        clear_secret: bool,
        account_id: str = DEFAULT_IMAP_ACCOUNT_ID,
    ):  # type: ignore[no-untyped-def]
        if not host.strip() or not username.strip():
            raise ValueError("host_and_username_required")
        if not 1 <= int(port) <= 65535:
            raise ValueError("invalid_port")
        self._accounts.upsert_imap(
            account_id,
            host=host,
            port=port,
            use_ssl=use_ssl,
            username=username,
            auth_method=auth_method,
            folder=folder or "INBOX",
            display_name=display_name,
            email_address=email_address,
            secret=secret,
            clear_secret=clear_secret,
        )
        return self._accounts.view(account_id)

    def _is_postponed_oauth(self, account_id: str) -> bool:
        """IMAP OAuth2 sigue pospuesto; Graph usa OAuth2 legítimamente."""

        account = self._accounts.get(account_id)
        if account is None or account.auth_method != MailAuthMethod.OAUTH2.value:
            return False
        return account.type != MailProviderKind.GRAPH.value

    def test_connection(self, account_id: str = DEFAULT_IMAP_ACCOUNT_ID):  # type: ignore[no-untyped-def]
        from app.mail.base import MailConnectionStatus

        config = self.config(account_id)
        if config is None:
            return MailConnectionStatus(False, "ACCOUNT_NOT_FOUND", 0, "INBOX")
        if self._is_postponed_oauth(account_id):
            return MailConnectionStatus(False, "OAUTH2_POSTPONED", 0, config.folder)
        return self._provider_for(account_id).test_connection(config)

    def prepare_repair(
        self, account_id: str = DEFAULT_IMAP_ACCOUNT_ID
    ) -> tuple[int, SyncRunView | None]:
        """Limpia mensajes mal parseados y prepara una reimportación completa.

        Los correos antiguos guardados con ``BODY[TEXT]`` no tenían cabeceras:
        asunto, remitente y Message-ID son ficticios y el cuerpo contiene MIME
        crudo. Se borran solo esas filas y se crea un run con cursor vacío para
        que ``run_batch`` vuelva a descargar el rango completo.
        """

        config = self.config(account_id)
        if config is None:
            return 0, None
        removed = self._delete_malformed(account_id, config.folder)
        run = self._runs.create(account_id, config.folder, "")
        return removed, run

    def run_repair(self, run_id: str) -> SyncRunView | None:
        """Ejecuta el run de reparación refrescando también las filas válidas."""

        return self.run_batch(run_id, upsert=True)

    def _delete_malformed(self, account_id: str, folder: str) -> int:
        with self._sessions() as session:
            rows = list(
                session.scalars(
                    select(MessageRow)
                    .where(MessageRow.account_id == account_id)
                    .where(MessageRow.folder == folder)
                    .where(
                        or_(
                            MessageRow.message_id_header.is_(None),
                            MessageRow.subject == "(sin asunto)",
                            MessageRow.sender_name == "Desconocido",
                            MessageRow.body_text.contains("Content-Transfer-Encoding:"),
                            MessageRow.body_text.contains("boundary="),
                        )
                    )
                )
            )
            for row in rows:
                session.delete(row)
            session.commit()
            return len(rows)

    def recover_interrupted_runs(self) -> list[SyncRunView]:
        """Recupera los runs huérfanos de un reinicio sin contactar al proveedor."""

        minutes = max(
            self._settings.get_int("sync.stale_run_minutes", _DEFAULT_STALE_RUN_MINUTES), 1
        )
        runs = self._runs.interrupt_stale(utcnow() - timedelta(minutes=minutes))
        for run in runs:
            self._accounts.update_sync_state(
                run.account_id, status=SyncStatus.INTERRUPTED.value
            )
        return runs

    def prepare_sync(
        self,
        account_id: str = DEFAULT_IMAP_ACCOUNT_ID,
        *,
        force: bool = False,
    ) -> SyncRunView | None:
        """Crea el run y el checkpoint inicial sin tocar la red."""

        config = self.config(account_id)
        if config is None:
            return None
        if self._is_postponed_oauth(account_id):
            run = self._runs.create(account_id, config.folder, "")
            return self._runs.update(
                run.id,
                status=SyncStatus.FAILED,
                error_code="OAUTH2_POSTPONED",
                finished=True,
            )

        resumable = self._runs.resumable(account_id)
        if resumable is not None:
            return resumable

        if not force and self._recently_synced(account_id):
            return self._runs.latest(account_id)

        latest = self._runs.latest(account_id)
        return self._runs.create(account_id, config.folder, latest.cursor_after if latest else "")

    def start_sync(
        self,
        account_id: str = DEFAULT_IMAP_ACCOUNT_ID,
        *,
        force: bool = False,
    ) -> SyncRunView | None:
        """Versión síncrona para pruebas y tareas en segundo plano."""

        run = self.prepare_sync(account_id, force=force)
        return self.run_batch(run.id) if run is not None else None

    def run_batch(
        self,
        run_id: str,
        *,
        batch_size: int | None = None,
        max_batches: int | None = None,
        upsert: bool = False,
    ) -> SyncRunView | None:
        run = self._runs.get(run_id)
        if run is None or run.status not in (SyncStatus.RUNNING, SyncStatus.INTERRUPTED):
            return run
        if run.status is SyncStatus.INTERRUPTED:
            resumed = self._runs.update(run.id, status=SyncStatus.RUNNING)
            if resumed is None:
                return run
            run = resumed
        config = self.config(run.account_id)
        if config is None:
            return self._runs.update(
                run_id,
                status=SyncStatus.FAILED,
                error_code="ACCOUNT_NOT_FOUND",
                finished=True,
            )

        size = batch_size or max(int(self._settings.get_int("sync.batch_size", 25)), 1)
        rounds = max_batches or _DEFAULT_MAX_BATCHES
        cursor = SyncCursor.decode(run.cursor_after) or SyncCursor("0", 0)
        provider = self._provider_for(run.account_id)
        provider_id = str(getattr(provider, "provider_id", "imap"))
        since = date.today() - timedelta(days=_DEFAULT_LOOKBACK_DAYS)
        # IMAP filtra por UID en el servicio; Graph recorre todas las páginas
        # del delta y se importa completo para no perder mensajes.
        fetch_limit = 0
        is_graph = provider_id == "graph"

        try:
            for _ in range(max(rounds, 0)):
                current = self._runs.get(run_id)
                if current is None or current.status is not SyncStatus.RUNNING:
                    break
                snapshot = provider.fetch_metadata(
                    config,
                    since=since,
                    limit=fetch_limit,
                    max_size_bytes=5_000_000,
                    cursor=cursor,
                )
                if snapshot.uidvalidity != cursor.uidvalidity:
                    # Cambio de buzón: se reinicia el UID, pero el deltaLink se conserva.
                    cursor = SyncCursor(
                        snapshot.uidvalidity, 0, snapshot.delta_link or cursor.delta_link
                    )
                candidates = [item for item in snapshot.messages if item.uid > cursor.last_uid]
                batch = candidates if is_graph else candidates[:size]
                if snapshot.deleted_ids:
                    self._delete_messages(run.account_id, run.folder, snapshot.deleted_ids)
                inserted, duplicates = 0, 0
                if batch:
                    fetched = provider.fetch_messages(config, [item.uid for item in batch])
                    inserted, duplicates = self._persist(
                        run.account_id,
                        run.folder,
                        run_id,
                        fetched,
                        provider_id=provider_id,
                        upsert=upsert or bool(snapshot.delta_link),
                    )
                next_uid = cursor.last_uid
                for item in batch:
                    next_uid = max(next_uid, item.uid)
                cursor = SyncCursor(
                    snapshot.uidvalidity,
                    next_uid,
                    snapshot.delta_link or cursor.delta_link,
                )
                current = self._runs.update(
                    run_id,
                    cursor_after=cursor.encode(),
                    processed=current.processed + len(batch),
                    inserted=current.inserted + inserted,
                    duplicates=current.duplicates + duplicates,
                )
                if current is None or is_graph or len(batch) < size:
                    break
        except InteractionRequired:
            self._accounts.update_sync_state(
                run.account_id, status=SyncStatus.FAILED.value, last_sync_at=utcnow()
            )
            return self._runs.update(
                run_id,
                status=SyncStatus.FAILED,
                error_code="INTERACTION_REQUIRED",
                finished=True,
            )

        final_status = SyncStatus.COMPLETED
        current = self._runs.get(run_id)
        if current is not None and current.status is not SyncStatus.RUNNING:
            final_status = current.status
        result = self._runs.update(run_id, status=final_status, finished=True)
        self._accounts.update_sync_state(
            run.account_id,
            status=final_status.value,
            last_sync_at=utcnow(),
        )
        return result

    def pause(self, run_id: str) -> SyncRunView | None:
        result = self._runs.update(run_id, status=SyncStatus.PAUSED)
        if result is not None:
            self._accounts.update_sync_state(result.account_id, status=SyncStatus.PAUSED.value)
        return result

    def resume(self, run_id: str) -> SyncRunView | None:
        current = self._runs.get(run_id)
        if current is None or current.status not in (SyncStatus.PAUSED, SyncStatus.INTERRUPTED):
            return current
        self._runs.update(run_id, status=SyncStatus.RUNNING)
        return self.run_batch(run_id)

    def _recently_synced(self, account_id: str) -> bool:
        account = self._accounts.get(account_id)
        if account is None or account.last_sync_at is None:
            return False
        minutes = max(int(self._settings.get_int("sync.min_interval_minutes", 15)), 0)
        if minutes == 0:
            return False
        return (utcnow() - account.last_sync_at).total_seconds() < minutes * 60

    def _delete_messages(
        self, account_id: str, folder: str, provider_ids: tuple[str, ...]
    ) -> None:
        """Aplica bajas detectadas por Delta Query solo en la BD local."""

        ids = tuple(item for item in provider_ids if item)
        if not ids:
            return
        with self._sessions() as session:
            rows = session.scalars(
                select(MessageRow)
                .where(MessageRow.account_id == account_id)
                .where(MessageRow.folder == folder)
                .where(MessageRow.provider_message_id.in_(ids))
            ).all()
            for row in rows:
                session.delete(row)
            session.commit()

    def _persist(
        self,
        account_id: str,
        folder: str,
        run_id: str,
        messages: tuple[FetchedMessage, ...],
        *,
        provider_id: str = "imap",
        upsert: bool = False,
    ) -> tuple[int, int]:
        inserted = 0
        duplicates = 0
        seen: set[str] = set()
        with self._sessions() as session:
            category_id = session.scalar(
                select(CategoryRow.id).where(CategoryRow.slug == "informativo")
            )
            if category_id is None:
                category_id = 1
            for item in messages:
                key = item.provider_message_id or f"gen-{uuid4().hex[:24]}"
                if key in seen:
                    duplicates += 1
                    continue
                seen.add(key)
                existing = session.scalar(
                    select(MessageRow)
                    .where(MessageRow.account_id == account_id)
                    .where(MessageRow.folder == folder)
                    .where(MessageRow.provider_message_id == key)
                    .limit(1)
                )
                if existing is not None:
                    if upsert:
                        existing.body_text = item.body_text
                        existing.body_truncated = item.body_truncated
                        existing.content_hash = item.content_hash
                        existing.subject = item.subject
                        existing.sender_name = item.sender_name[:200]
                        existing.sender_email = item.sender_email[:255]
                        existing.recipients_json = list(item.recipients)
                        existing.message_id_header = item.message_id_header
                        existing.has_attachments = item.has_attachments
                        existing.attachment_count = item.attachment_count
                        existing.size_bytes = item.size_bytes
                        existing.sent_at = item.sent_at
                        existing.received_at = item.received_at
                        existing.sync_run_id = run_id
                        existing.synced_at = utcnow()
                        existing.updated_at = utcnow()
                        duplicates += 1
                    else:
                        duplicates += 1
                    continue
                session.add(
                    MessageRow(
                        id=f"MSG-{uuid4().hex[:16]}",
                        account_id=account_id,
                        provider=provider_id,
                        provider_message_id=key,
                        folder=folder,
                        message_id_header=item.message_id_header,
                        content_hash=item.content_hash,
                        sender_name=item.sender_name[:200],
                        sender_email=item.sender_email[:255],
                        recipients_json=list(item.recipients),
                        subject=item.subject,
                        sent_at=item.sent_at,
                        received_at=item.received_at,
                        body_text=item.body_text,
                        body_html=None,
                        body_truncated=item.body_truncated,
                        has_attachments=item.has_attachments,
                        attachment_count=item.attachment_count,
                        size_bytes=item.size_bytes,
                        sync_run_id=run_id,
                        synced_at=utcnow(),
                        analysis_status="pending",
                        category_id=category_id,
                        priority="media",
                        is_cloud=False,
                        created_at=utcnow(),
                        updated_at=utcnow(),
                    )
                )
                inserted += 1
                session.add(
                    ActivityRow(
                        id=f"EV-{uuid4().hex[:16]}",
                        event_type="sync",
                        entity_type="mail_account",
                        entity_id=account_id,
                        message="activity.event.sync",
                        level="info",
                        created_at=utcnow(),
                    )
                )
            session.commit()
        return inserted, duplicates


__all__ = ["DEFAULT_IMAP_ACCOUNT_ID", "SyncService"]
