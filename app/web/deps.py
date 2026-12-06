"""Dependencias de la aplicación: base de datos, proveedores y servicios."""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy.orm import Session, sessionmaker

from app.ai.mock_provider import MockProvider
from app.ai.ollama_provider import OllamaProvider
from app.ai.openai_provider import OpenAIChatProvider
from app.ai.registry import ProviderRegistry
from app.config import Settings, get_settings
from app.data.mock_data import ANALYSIS_FIXTURES
from app.db.base import configure_database, init_db, session_factory
from app.db.migrations import apply_startup_migrations
from app.db.seed import seed_database
from app.domain.quota import QuotaGate
from app.mail.base import GraphAuthClient
from app.mail.graph_provider import GraphProvider, MsalGraphAuthClient
from app.mail.imap_provider import IMAPProvider
from app.repositories.account_repo import AccountRepository
from app.repositories.analysis_repo import AnalysisRepository
from app.repositories.message_repo import SqlMessageRepository
from app.repositories.oauth_repo import OAuthTokenRepository
from app.repositories.provider_secret_repo import ProviderSecretRepository
from app.repositories.settings_repo import SettingsRepository
from app.repositories.sync_repo import SyncRunRepository
from app.repositories.usage_repo import UsageRepository
from app.security.consent import DatabaseConsentGate
from app.services.analysis import AnalysisService
from app.services.batch_analysis import BatchAnalysisService
from app.services.graph_service import GraphService
from app.services.message_service import MessageRepository
from app.services.provider_service import ProviderService, ProviderView
from app.services.quota_service import QuotaService
from app.services.sync_service import SyncService


@lru_cache(maxsize=1)
def demo_settings() -> Settings:
    return get_settings()


@lru_cache(maxsize=1)
def demo_engine():  # type: ignore[no-untyped-def]
    settings = demo_settings()
    return configure_database(settings.database_url, echo=settings.db_echo)


@lru_cache(maxsize=1)
def demo_session_factory() -> sessionmaker[Session]:
    demo_engine()
    return session_factory()


def ensure_database() -> None:
    """Crea el esquema y siembra los datos ficticios la primera vez."""

    engine = demo_engine()
    init_db(engine)
    with demo_session_factory()() as session:
        seed_database(session, settings=demo_settings())


def prepare_database() -> None:
    """Arranque único: decide Alembic, crea FTS y siembra la demo."""

    engine = demo_engine()
    apply_startup_migrations(engine, url=demo_settings().database_url)
    ensure_database()


def recover_sync_runs() -> list[object]:
    """Marca como INTERRUPTED los runs que quedaron en RUNNING al reiniciar."""

    ensure_database()
    return list(get_sync_service().recover_interrupted_runs())


@lru_cache(maxsize=1)
def demo_messages() -> MessageRepository:
    ensure_database()
    return SqlMessageRepository(demo_session_factory(), demo_engine())


@lru_cache(maxsize=1)
def demo_quota() -> QuotaGate:
    """Ledger real de cuota; el nombre histórico se conserva por compatibilidad."""

    ensure_database()
    return QuotaService(
        sessions=demo_session_factory(),
        engine=demo_engine(),
        settings=demo_settings(),
        settings_repo=get_settings_repository(),
        analyses=get_analysis_repository(),
    )


@lru_cache(maxsize=1)
def demo_provider() -> MockProvider:
    """Proveedor simulado independiente; la demo lo usa por defecto."""

    return MockProvider(ANALYSIS_FIXTURES)


@lru_cache(maxsize=1)
def get_consent_gate() -> DatabaseConsentGate:
    ensure_database()
    return DatabaseConsentGate(demo_session_factory())


@lru_cache(maxsize=1)
def get_provider_secrets() -> ProviderSecretRepository:
    ensure_database()
    return ProviderSecretRepository(demo_session_factory())


@lru_cache(maxsize=1)
def get_provider_registry() -> ProviderRegistry:
    """Factories diferidas: no hay red ni lectura de claves en el arranque."""

    ensure_database()
    registry = ProviderRegistry()

    def build_mock() -> MockProvider:
        return MockProvider(ANALYSIS_FIXTURES)

    def build_ollama() -> OllamaProvider:
        model = str(get_settings_repository().get("ai.model", "qwen2.5:7b-instruct"))
        return OllamaProvider(
            model=model,
            timeout_s=demo_settings().ollama_timeout_s,
            keep_alive=demo_settings().ollama_keep_alive,
        )

    def build_openai() -> OpenAIChatProvider:
        model = str(get_settings_repository().get("ai.cloud_model", "gpt-4o-mini"))
        return OpenAIChatProvider(
            api_key=get_provider_secrets().effective_key("openai"),
            model=model,
            consent_granted=lambda: get_consent_gate().is_granted("openai"),
        )

    registry.register("mock", build_mock)
    registry.register("ollama", build_ollama)
    registry.register("openai", build_openai)
    return registry


@lru_cache(maxsize=1)
def get_provider_service() -> ProviderService:
    ensure_database()
    return ProviderService(
        sessions=demo_session_factory(),
        settings=get_settings_repository(),
        registry=get_provider_registry(),
        consent=get_consent_gate(),
        secrets=get_provider_secrets(),
    )


def get_active_provider():  # type: ignore[no-untyped-def]
    return get_provider_service().active_provider()


def get_provider_view() -> dict[str, object]:
    """Contexto seguro para plantillas (sin claves ni contenido de correo)."""

    return get_provider_service().snapshot().as_dict()


def provider_view_for(provider_id: str, *, model: str | None = None) -> dict[str, object]:
    return get_provider_service().view_for(provider_id, model=model).as_dict()


@lru_cache(maxsize=1)
def demo_analysis_service() -> AnalysisService:
    """El proveedor se resuelve en cada análisis desde ``app_settings``."""

    return AnalysisService(
        provider=get_active_provider,
        quota=demo_quota(),
        messages=demo_messages(),
        settings=get_settings_repository(),
        default_timeout_s=demo_settings().ollama_timeout_s,
    )


@lru_cache(maxsize=1)
def get_batch_service() -> BatchAnalysisService:
    """Un único lote activo por proceso; el estado es efímero por diseño."""

    return BatchAnalysisService(demo_analysis_service())


def get_db_session() -> Iterator[Session]:
    """Sesión por petición, para futuras rutas que la necesiten."""

    ensure_database()
    with demo_session_factory()() as session:
        yield session


def get_settings_dep() -> Settings:
    return demo_settings()


def get_message_repository() -> MessageRepository:
    return demo_messages()


def get_quota_gate() -> QuotaGate:
    return demo_quota()


def get_analysis_service() -> AnalysisService:
    return demo_analysis_service()


def get_settings_repository() -> SettingsRepository:
    ensure_database()
    return SettingsRepository(demo_session_factory())


def get_account_repository() -> AccountRepository:
    ensure_database()
    return AccountRepository(demo_session_factory())


def get_analysis_repository() -> AnalysisRepository:
    ensure_database()
    return AnalysisRepository(demo_session_factory())


def get_usage_repository() -> UsageRepository:
    ensure_database()
    return UsageRepository(demo_session_factory())


@lru_cache(maxsize=1)
def get_sync_run_repository() -> SyncRunRepository:
    ensure_database()
    return SyncRunRepository(demo_session_factory())


# ---------- Microsoft Graph (Fase 5) ----------


@lru_cache(maxsize=1)
def get_oauth_token_repository() -> OAuthTokenRepository:
    ensure_database()
    return OAuthTokenRepository(demo_session_factory())


@lru_cache(maxsize=1)
def get_graph_auth_client() -> GraphAuthClient:
    """MSAL se importa de forma diferida dentro del cliente, nunca en web."""

    settings = demo_settings()
    return MsalGraphAuthClient(
        client_id=settings.graph_client_id,
        authority=settings.graph_authority,
    )


@lru_cache(maxsize=1)
def get_graph_service() -> GraphService:
    ensure_database()
    return GraphService(
        settings=demo_settings(),
        tokens=get_oauth_token_repository(),
        accounts=get_account_repository(),
        sessions=demo_session_factory(),
        auth_client=get_graph_auth_client(),
    )


def build_graph_provider() -> GraphProvider:
    """Fábrica diferida: no crea clientes HTTP ni lee tokens en el arranque."""

    return GraphProvider(token_provider=get_graph_service().access_token)


@lru_cache(maxsize=1)
def get_sync_service() -> SyncService:
    ensure_database()
    return SyncService(
        accounts=get_account_repository(),
        runs=get_sync_run_repository(),
        sessions=demo_session_factory(),
        settings=get_settings_repository(),
        provider_factory=IMAPProvider,
        graph_provider_factory=build_graph_provider,
    )


def get_database_engine():  # type: ignore[no-untyped-def]
    return demo_engine()


def reset_demo_state() -> None:
    """Limpia todos los singletons. Útil en pruebas y en recarga local."""

    for function in (
        demo_settings,
        demo_engine,
        demo_session_factory,
        demo_messages,
        demo_quota,
        demo_provider,
        get_consent_gate,
        get_provider_secrets,
        get_provider_registry,
        get_provider_service,
        get_sync_run_repository,
        get_sync_service,
        get_oauth_token_repository,
        get_graph_auth_client,
        get_graph_service,
        demo_analysis_service,
        get_batch_service,
    ):
        function.cache_clear()
    from app.config import get_settings as config_settings

    config_settings.cache_clear()
    from app.db.base import reset_database

    reset_database()


__all__ = [
    "AccountRepository",
    "AnalysisRepository",
    "BatchAnalysisService",
    "GraphAuthClient",
    "GraphService",
    "ProviderSecretRepository",
    "ProviderService",
    "ProviderView",
    "QuotaService",
    "SettingsRepository",
    "UsageRepository",
    "demo_analysis_service",
    "demo_engine",
    "demo_messages",
    "demo_provider",
    "demo_quota",
    "demo_session_factory",
    "demo_settings",
    "ensure_database",
    "get_account_repository",
    "get_active_provider",
    "get_analysis_repository",
    "get_analysis_service",
    "get_batch_service",
    "get_consent_gate",
    "get_database_engine",
    "get_db_session",
    "build_graph_provider",
    "get_graph_auth_client",
    "get_graph_service",
    "get_message_repository",
    "get_oauth_token_repository",
    "get_provider_registry",
    "get_provider_secrets",
    "get_provider_service",
    "get_provider_view",
    "get_quota_gate",
    "get_settings_dep",
    "get_settings_repository",
    "get_sync_run_repository",
    "get_sync_service",
    "get_usage_repository",
    "prepare_database",
    "provider_view_for",
    "recover_sync_runs",
    "reset_demo_state",
]
