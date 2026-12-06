"""Fase 6: cuota mensual persistida, atómica, idempotente e independiente del IA."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.ai.base import AnalysisRequest, ProviderError
from app.ai.mock_provider import MockProvider
from app.domain.enums import AIProviderKind, MailAuthMethod
from app.domain.quota import QuotaExceeded
from app.i18n import t
from app.mail.base import MailAccountConfig, MailboxSnapshot, MailConnectionStatus
from app.repositories.account_repo import AccountRepository
from app.repositories.analysis_repo import AnalysisRepository
from app.repositories.settings_repo import SettingsRepository
from app.repositories.sync_repo import SyncRunRepository
from app.schemas.ai import AnalysisResult
from app.services.analysis import AnalysisService
from app.services.quota_service import QuotaService
from app.services.sync_service import DEFAULT_IMAP_ACCOUNT_ID, SyncService
from app.web import deps


@pytest.fixture()
def quota_db(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Base de datos en archivo: permite escritores concurrentes de verdad."""

    monkeypatch.setenv("MAILBRAIN_DATABASE_URL", f"sqlite:///{tmp_path / 'quota.db'}")
    monkeypatch.delenv("MAILBRAIN_MONTHLY_QUOTA", raising=False)
    deps.reset_demo_state()
    deps.ensure_database()
    yield
    deps.reset_demo_state()


def _quota(
    *,
    limit: int = 3,
    used: int = 0,
    period_for: Callable[[], str] | None = None,
) -> QuotaService:
    repo = SettingsRepository(deps.demo_session_factory())
    repo.set("monthly_quota", str(limit))
    repo.set("mocked_quota_used", str(used))
    return QuotaService(
        sessions=deps.demo_session_factory(),
        engine=deps.demo_engine(),
        settings=deps.demo_settings(),
        settings_repo=repo,
        analyses=AnalysisRepository(deps.demo_session_factory()),
        period_for=period_for,
    )


def _result(*, provider: AIProviderKind = AIProviderKind.MOCK) -> AnalysisResult:
    result = MockProvider({}).analyze(
        AnalysisRequest(message_id="MSG-1040", email_text="texto", subject="asunto")
    )
    return result if provider is AIProviderKind.MOCK else result.model_copy(update={"provider": provider})


def _count(model: Any, **where: Any) -> int:
    with deps.demo_session_factory()() as session:
        statement = select(func.count()).select_from(model)
        for key, value in where.items():
            statement = statement.where(getattr(model, key) == value)
        return int(session.scalar(statement) or 0)


def csrf_headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get("mailbrain_csrf")
    assert token
    return {"X-CSRF-Token": token}


# ---------- consumo atómico ----------


def test_concurrent_writers_never_exceed_the_limit(quota_db: None) -> None:
    quota = _quota(limit=3, used=0)

    def consume(index: int) -> str:
        try:
            quota.commit_analysis("MSG-1040", _result(), f"concurrente-{index}")
            return "ok"
        except QuotaExceeded:
            return "excedida"

    with ThreadPoolExecutor(max_workers=10) as pool:
        outcomes = list(pool.map(consume, range(10)))

    assert outcomes.count("ok") == 3
    assert outcomes.count("excedida") == 7
    snapshot = quota.snapshot()
    assert snapshot.used == 3 and snapshot.limit == 3 and snapshot.exhausted
    assert _count(_quota_event_model()) == 3
    assert _usage_value() == 3


def test_double_click_with_same_request_id_charges_once(quota_db: None) -> None:
    quota = _quota(limit=5, used=0)
    baseline_analyses = _count(_analysis_model(), message_id="MSG-1040")

    def consume(_index: int) -> None:
        quota.commit_analysis("MSG-1040", _result(), "doble-clic")

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(consume, range(6)))

    assert _usage_value() == 1
    assert _count(_quota_event_model(), request_id="doble-clic") == 1
    assert _count(_analysis_model(), message_id="MSG-1040") == baseline_analyses + 1
    assert quota.existing_result("doble-clic") is not None


def test_exact_limit_and_no_charge_after_exhaustion(quota_db: None) -> None:
    quota = _quota(limit=2, used=0)
    quota.commit_analysis("MSG-1040", _result(), "uno")
    quota.commit_analysis("MSG-1040", _result(), "dos")
    assert quota.snapshot().remaining == 0

    with pytest.raises(QuotaExceeded):
        quota.commit_analysis("MSG-1040", _result(), "tres")
    with pytest.raises(QuotaExceeded):
        quota.consume("cuatro")

    assert _usage_value() == 2
    assert _count(_quota_event_model()) == 2
    assert quota.can_analyze("uno") is True
    assert quota.can_analyze("tres") is False


# ---------- reglas de negocio ----------


def test_provider_failure_does_not_consume(quota_db: None) -> None:
    quota = _quota(limit=5, used=0)

    class FailingProvider(MockProvider):
        def analyze(self, request: AnalysisRequest) -> AnalysisResult:  # type: ignore[override]
            raise ProviderError("RATE_LIMITED")

    service = AnalysisService(
        provider=FailingProvider({}),
        quota=quota,
        messages=deps.demo_messages(),
        settings=deps.get_settings_repository(),
    )
    with pytest.raises(ProviderError) as excinfo:
        service.analyze("MSG-1040", "fallo-proveedor")

    assert excinfo.value.code == "RATE_LIMITED"
    assert quota.snapshot().used == 0
    assert _count(_quota_event_model(), request_id="fallo-proveedor") == 0


def test_sync_does_not_consume(quota_db: None) -> None:
    quota = _quota(limit=5, used=0)

    class EmptyProvider:
        provider_id = "imap"
        display_name = "Vacío"
        supported_auth_methods = (MailAuthMethod.PASSWORD,)

        def test_connection(self, config: MailAccountConfig) -> MailConnectionStatus:
            return MailConnectionStatus(True, "OK")

        def list_folders(self, config: MailAccountConfig) -> tuple[str, ...]:
            return ("INBOX",)

        def fetch_metadata(
            self,
            config: MailAccountConfig,
            *,
            since: Any = None,
            limit: int = 25,
            max_size_bytes: int = 5_000_000,
            cursor: Any = None,
        ) -> MailboxSnapshot:
            return MailboxSnapshot(config.folder, 0, ())

        def fetch_messages(
            self, config: MailAccountConfig, uids: Any
        ) -> tuple[Any, ...]:
            return ()

        def close(self) -> None:
            return None

    sessions = deps.demo_session_factory()
    accounts = AccountRepository(sessions)
    accounts.upsert_imap(
        DEFAULT_IMAP_ACCOUNT_ID,
        host="imap.ejemplo.com",
        port=993,
        use_ssl=True,
        username="usuario",
        auth_method=MailAuthMethod.PASSWORD,
        folder="INBOX",
    )
    sync = SyncService(
        accounts=accounts,
        runs=SyncRunRepository(sessions),
        sessions=sessions,
        settings=SettingsRepository(sessions),
        provider_factory=lambda: EmptyProvider(),  # type: ignore[arg-type,return-value]
    )
    run = sync.start_sync(force=True)
    assert run is not None and run.status.value == "completed"
    assert quota.snapshot().used == 0
    assert _count(_quota_event_model()) == 0


def test_monthly_period_resets_even_with_demo_seed(quota_db: None) -> None:
    holder = {"period": "2026-01"}
    quota = _quota(limit=5, used=3, period_for=lambda: holder["period"])
    assert quota.snapshot().used == 3
    quota.consume("enero")
    assert quota.snapshot().period == "2026-01" and quota.snapshot().used == 4

    holder["period"] = "2026-02"
    february = quota.snapshot()
    assert february.period == "2026-02" and february.used == 0
    quota.consume("febrero")
    assert quota.snapshot().used == 1
    assert _count(_quota_event_model(), period="2026-01") == 1
    assert _count(_quota_event_model(), period="2026-02") == 1


def test_provider_change_uses_the_same_counter(quota_db: None) -> None:
    quota = _quota(limit=10, used=0)
    settings = SettingsRepository(deps.demo_session_factory())

    quota.commit_analysis("MSG-1040", _result(), "mock")
    settings.set("ai.provider", "ollama")
    quota.commit_analysis("MSG-1041", _result(provider=AIProviderKind.OLLAMA), "ollama")
    settings.set("ai.provider", "openai")
    quota.commit_analysis("MSG-1042", _result(provider=AIProviderKind.OPENAI), "openai")

    assert quota.snapshot().used == 3
    with deps.demo_session_factory()() as session:
        rows = list(session.scalars(select(_quota_event_model())))
    assert {row.provider_id for row in rows} == {"mock", "ollama", "openai"}
    with deps.demo_session_factory()() as session:
        assert len(list(session.scalars(select(_usage_model())))) == 1


# ---------- UI ----------


def test_six_pages_still_render_and_banner_appears_when_exhausted(client: TestClient) -> None:
    for path in (
        "/dashboard",
        "/inbox",
        "/messages/MSG-1039",
        "/categories",
        "/activity",
        "/settings",
    ):
        assert client.get(path).status_code == 200

    deps.get_settings_repository().set("mocked_quota_used", "100")
    page = client.get("/messages/MSG-1039")
    assert page.status_code == 200
    assert t("quota.banner_exhausted") in page.text
    assert f"disabled title=\"{t('quota.exhausted')}\"" in page.text
    assert "/auth/graph/login" in client.get("/settings").text

    before = deps.get_quota_gate().snapshot().used
    blocked = client.post(
        "/messages/MSG-1039/analyze",
        headers=csrf_headers(client),
        data={"request_id": "ui-agotada"},
    )
    assert blocked.status_code == 200
    assert t("toast.quota_title") in blocked.text
    assert deps.get_quota_gate().snapshot().used == before


def _quota_event_model() -> Any:
    from app.db.models import QuotaEvent

    return QuotaEvent


def _usage_model() -> Any:
    from app.db.models import QuotaUsage

    return QuotaUsage


def _analysis_model() -> Any:
    from app.db.models import MessageAnalysis

    return MessageAnalysis


def _usage_value() -> int:
    with deps.demo_session_factory()() as session:
        rows = list(session.scalars(select(_usage_model())))
    return sum(row.used for row in rows)
