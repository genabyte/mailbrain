"""Pruebas de persistencia, repositorios, dedup y búsqueda FTS/LIKE."""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.ai.base import AnalysisRequest
from app.ai.mock_provider import MockProvider
from app.data.mock_data import ANALYSIS_FIXTURES
from app.db.models import Category, Message, MessageAnalysis, QuotaUsage
from app.domain.enums import AnalysisStatus, Priority
from app.domain.enums import Category as CategoryEnum
from app.repositories.analysis_repo import AnalysisRepository
from app.repositories.message_repo import SqlMessageRepository
from app.repositories.search import MessageSearch
from app.repositories.settings_repo import SettingsRepository
from app.repositories.usage_repo import UsageRepository
from app.services.message_service import InboxFilters
from app.web import deps


@pytest.fixture()
def database(client):  # type: ignore[no-untyped-def]
    return deps.demo_engine(), deps.demo_session_factory()


def count_rows(sessions, model) -> int:  # type: ignore[no-untyped-def]
    with sessions() as session:
        return int(session.scalar(select(func.count()).select_from(model)) or 0)


def test_schema_is_seeded_from_sqlite(database) -> None:  # type: ignore[no-untyped-def]
    _engine, sessions = database
    assert count_rows(sessions, Category) == 11
    assert count_rows(sessions, Message) == 18
    assert count_rows(sessions, MessageAnalysis) == 12
    assert count_rows(sessions, QuotaUsage) == 0

    settings = SettingsRepository(sessions)
    assert settings.get_int("monthly_quota", 0) == 100
    assert settings.get_int("mocked_quota_used", 0) == 75
    settings.set("prueba.clave", {"valor": 7})
    assert settings.get("prueba.clave") == {"valor": 7}
    assert UsageRepository(sessions).snapshot() is None


def test_sql_repository_matches_phase1_ui(database) -> None:  # type: ignore[no-untyped-def]
    engine, sessions = database
    repo = SqlMessageRepository(sessions, engine)

    stats = repo.stats()
    assert (stats.total, stats.analyzed, stats.pending, stats.priority) == (18, 12, 6, 5)
    assert sum(item.count for item in stats.category_counts) == 18

    page = repo.list(InboxFilters(category=CategoryEnum.FACTURA.value))
    assert page.total == 2
    assert all(item.category is CategoryEnum.FACTURA for item in page.items)

    detail = repo.get("MSG-1042")
    assert detail is not None
    assert detail.status is AnalysisStatus.ANALYZED
    assert detail.analysis is not None
    assert detail.analysis.summary == ANALYSIS_FIXTURES["MSG-1042"].analysis.summary
    assert detail.model == "qwen2.5:7b-instruct"

    pending = repo.get("MSG-1039")
    assert pending is not None
    assert pending.status is AnalysisStatus.PENDING
    assert pending.analysis is None

    assert len(repo.activity(6)) == 6


def test_search_supports_fts5_and_like_fallback(database) -> None:  # type: ignore[no-untyped-def]
    engine, sessions = database
    search = MessageSearch(engine)
    assert search.mode == "fts5"

    with engine.connect() as connection:
        objects = {
            row[0]
            for row in connection.execute(
                text("SELECT name FROM sqlite_master WHERE type IN ('table', 'trigger')")
            )
        }
    assert "messages_fts" in objects
    assert {"messages_fts_ai", "messages_fts_ad", "messages_fts_au"} <= objects

    fts_repo = SqlMessageRepository(sessions, engine, search_mode="fts5")
    like_repo = SqlMessageRepository(sessions, engine, search_mode="like")
    query = InboxFilters(q="factura")
    assert [item.id for item in fts_repo.list(query).items] == [
        item.id for item in like_repo.list(query).items
    ]
    assert fts_repo.list(InboxFilters(q="factura")).total == 2
    assert like_repo.list(InboxFilters(q="no-existe")).total == 0


def test_message_dedup_constraint(database) -> None:  # type: ignore[no-untyped-def]
    _engine, sessions = database
    with sessions() as session:
        category_id = int(
            session.scalar(select(Category.id).where(Category.slug == "otros")) or 0
        )
        session.add(
            Message(
                id="DUP-1",
                account_id="demo-local",
                provider="imap",
                provider_message_id="uid-77",
                folder="INBOX",
                sender_name="Prueba",
                sender_email="prueba@example.com",
                subject="Duplicado",
                sent_at=datetime(2026, 11, 21),
                body_text="cuerpo",
                category_id=category_id,
            )
        )
        session.commit()

    with sessions() as session, pytest.raises(IntegrityError):
        session.add(
            Message(
                id="DUP-2",
                account_id="demo-local",
                provider="imap",
                provider_message_id="uid-77",
                folder="INBOX",
                sender_name="Prueba",
                sender_email="prueba@example.com",
                subject="Duplicado",
                sent_at=datetime(2026, 11, 21),
                body_text="cuerpo",
                category_id=category_id,
            )
        )
        session.commit()


def test_analysis_history_is_persisted(database) -> None:  # type: ignore[no-untyped-def]
    engine, sessions = database
    repo = SqlMessageRepository(sessions, engine)
    analyses = AnalysisRepository(sessions)
    result = MockProvider({}).analyze(
        AnalysisRequest(message_id="MSG-1039", email_text="cuerpo", subject="Asunto")
    )

    first = analyses.save("MSG-1039", result)
    second = analyses.save("MSG-1039", result)

    detail = repo.get("MSG-1039")
    assert detail is not None
    assert detail.status is AnalysisStatus.ANALYZED
    assert detail.analysis is not None
    assert detail.provider is not None and detail.provider.value == "mock"
    assert detail.priority is Priority.MEDIA
    assert analyses.history("MSG-1039")[0].id == second
    assert analyses.history("MSG-1039")[-1].id == first
    with sessions() as session:
        assert session.get(Message, "MSG-1039").current_analysis_id == second
