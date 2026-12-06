"""Pruebas unitarias de la compuerta de cuota y el repositorio simulado."""

from __future__ import annotations

import pytest

from app.domain.enums import AnalysisStatus, Category, Priority
from app.services.message_service import InboxFilters, MockMessageRepository
from app.services.quota import DemoQuotaGate, QuotaExceeded


def test_quota_snapshot_properties() -> None:
    gate = DemoQuotaGate(limit=100, used=75)
    snapshot = gate.snapshot()
    assert snapshot.used == 75
    assert snapshot.remaining == 25
    assert snapshot.percent == 75.0
    assert snapshot.warning is False
    assert snapshot.exhausted is False
    assert snapshot.reset_day == 1


def test_quota_warning_and_exhausted() -> None:
    assert DemoQuotaGate(limit=10, used=8).snapshot().warning is True
    assert DemoQuotaGate(limit=10, used=10).snapshot().exhausted is True
    assert DemoQuotaGate(limit=10, used=10).snapshot().remaining == 0


def test_quota_consumption_and_idempotency() -> None:
    gate = DemoQuotaGate(limit=2, used=0)
    gate.consume("abc")
    gate.consume("abc")
    assert gate.snapshot().used == 1
    gate.consume("def")
    assert gate.snapshot().used == 2
    with pytest.raises(QuotaExceeded):
        gate.consume("ghi")


def test_quota_limit_zero_is_never_available() -> None:
    gate = DemoQuotaGate(limit=0, used=5)
    assert gate.snapshot().used == 0
    assert gate.can_analyze() is False
    with pytest.raises(QuotaExceeded):
        gate.consume()


def test_repository_stats() -> None:
    stats = MockMessageRepository().stats()
    assert stats.total == 18
    assert stats.analyzed == 12
    assert stats.pending == stats.total - stats.analyzed
    assert stats.priority == 5
    assert sum(item.count for item in stats.category_counts) == stats.total


def test_repository_filters_and_sorting() -> None:
    repo = MockMessageRepository()
    page = repo.list(InboxFilters(priority=Priority.ALTA.value, sort="priority", size=5))
    assert page.total == 5
    assert all(item.priority is Priority.ALTA for item in page.items[:5])

    cat = repo.list(InboxFilters(category=Category.FACTURA.value))
    assert cat.total == 2


def test_repository_stores_analysis_without_mutating_fixtures() -> None:
    repo = MockMessageRepository()
    message = repo.get("MSG-1039")
    assert message is not None
    assert message.status is AnalysisStatus.PENDING

    result = MockProviderResultFactory.make()
    repo.store_analysis("MSG-1039", result)

    updated = repo.get("MSG-1039")
    assert updated is not None
    assert updated.status is AnalysisStatus.ANALYZED
    assert updated.category is Category.OTROS
    assert updated.analysis is not None


class MockProviderResultFactory:
    """Genera un resultado canónico sin depender del proveedor simulado."""

    @staticmethod
    def make():  # type: ignore[no-untyped-def]
        from app.ai.base import AnalysisRequest
        from app.ai.mock_provider import MockProvider

        return MockProvider({}).analyze(
            AnalysisRequest(message_id="MSG-1039", email_text="", subject="Prueba")
        )
