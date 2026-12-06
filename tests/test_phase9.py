"""Pruebas de la Fase 9: lote secuencial, CLI local y guardas de privacidad."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import cli
from app.ai.base import ProviderError
from app.ai.mock_provider import MockProvider
from app.data.mock_data import ANALYSIS_FIXTURES
from app.domain.enums import AIProviderKind, AnalysisStatus
from app.domain.quota import DemoQuotaGate
from app.i18n import t
from app.services.analysis import AnalysisService
from app.services.batch_analysis import BatchAnalysisService, BatchBusy
from app.services.message_service import MockMessageRepository
from app.web import deps


def _batch(
    *,
    limit: int = 100,
    used: int = 0,
    provider: Any | None = None,
) -> tuple[BatchAnalysisService, MockMessageRepository, DemoQuotaGate]:
    messages = MockMessageRepository()
    quota = DemoQuotaGate(limit, used)
    analysis = AnalysisService(
        provider=provider or MockProvider(ANALYSIS_FIXTURES),
        quota=quota,
        messages=messages,
    )
    return BatchAnalysisService(analysis), messages, quota


class _TimeoutProvider:
    provider_id = AIProviderKind.MOCK
    display_name = "timeout"
    is_cloud = False
    requires_api_key = False

    def analyze(self, _request: Any) -> Any:
        raise ProviderError("TIMEOUT")


def csrf_headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get("mailbrain_csrf")
    assert token, "la petición GET previa debe fijar la cookie CSRF"
    return {"X-CSRF-Token": token}


# ---------- Servicio de lote ----------


def test_batch_processes_each_pending_message() -> None:
    service, messages, quota = _batch()
    pending = messages.pending_ids(limit=3)
    assert len(pending) == 3

    job = service.start(pending, mode="pending", cloud=False)
    result = service.run(job.id)

    assert result is not None
    assert result.status == "completed"
    assert result.total == 3
    assert result.processed == 3
    assert result.analyzed == 3
    assert result.failed == 0
    assert result.skipped == 0
    assert quota.snapshot().used == 3
    assert all(messages.get(message_id).status is AnalysisStatus.ANALYZED for message_id in pending)


def test_batch_stops_when_quota_is_exhausted() -> None:
    service, messages, quota = _batch(limit=2)
    pending = messages.pending_ids(limit=3)
    assert len(pending) == 3

    job = service.start(pending, mode="pending", cloud=False)
    result = service.run(job.id)

    assert result is not None
    assert result.status == "quota_exhausted"
    assert result.analyzed == 2
    assert result.processed == 2
    assert result.skipped == 1
    assert quota.snapshot().used == 2
    assert messages.get(pending[2]).status is AnalysisStatus.PENDING


def test_batch_stops_on_provider_timeout() -> None:
    service, messages, _quota = _batch(provider=_TimeoutProvider())
    pending = messages.pending_ids(limit=3)

    job = service.start(pending, mode="pending", cloud=False)
    result = service.run(job.id)

    assert result is not None
    assert result.status == "failed"
    assert result.error_code == "TIMEOUT"
    assert result.analyzed == 0
    assert result.failed == 1
    assert result.skipped == 2


def test_batch_can_be_cancelled_before_processing() -> None:
    service, messages, quota = _batch()
    pending = messages.pending_ids(limit=2)

    job = service.start(pending, mode="pending", cloud=False)
    service.cancel(job.id)
    result = service.run(job.id)

    assert result is not None
    assert result.status == "cancelled"
    assert result.analyzed == 0
    assert result.skipped == 2
    assert quota.snapshot().used == 0


def test_only_one_batch_can_run_at_a_time() -> None:
    service, messages, _quota = _batch()
    pending = messages.pending_ids(limit=2)

    job = service.start([pending[0]], mode="selected", cloud=False)
    with pytest.raises(BatchBusy) as excinfo:
        service.start([pending[1]], mode="selected", cloud=False)

    assert excinfo.value.job.id == job.id


# ---------- Rutas HTMX ----------


def test_batch_route_requires_csrf(client: TestClient) -> None:
    client.get("/inbox")
    response = client.post(
        "/messages/analyze-batch",
        data={"scope": "selected", "message_id": "MSG-1039"},
    )
    assert response.status_code == 403


def test_batch_route_analyzes_selected_message(client: TestClient) -> None:
    client.get("/inbox")
    before = deps.get_quota_gate().snapshot().used

    response = client.post(
        "/messages/analyze-batch",
        data={"scope": "selected", "message_id": "MSG-1039"},
        headers=csrf_headers(client),
    )

    assert response.status_code == 200
    assert t("batch.title") in response.text
    assert deps.get_message_repository().get("MSG-1039").status is AnalysisStatus.ANALYZED
    assert deps.get_quota_gate().snapshot().used == before + 1


def test_batch_route_rejects_empty_selection(client: TestClient) -> None:
    client.get("/inbox")
    response = client.post(
        "/messages/analyze-batch",
        data={"scope": "selected"},
        headers=csrf_headers(client),
    )
    assert response.status_code == 200
    assert t("batch.error.no_selection") in response.text


def test_batch_route_analyses_pending_messages(client: TestClient) -> None:
    client.get("/inbox")
    before = deps.get_message_repository().stats().pending

    response = client.post(
        "/messages/analyze-batch",
        data={"scope": "pending"},
        headers=csrf_headers(client),
    )

    assert response.status_code == 200
    assert deps.get_message_repository().stats().pending < before


def test_inbox_renders_batch_controls(client: TestClient) -> None:
    response = client.get("/inbox")

    assert "data-analyze-selected" in response.text
    assert "data-select-all" in response.text
    assert 'class="js-select"' in response.text
    assert 'name="message_id"' in response.text


def test_cloud_batch_buttons_render_valid_confirmation(client: TestClient) -> None:
    client.get("/inbox")
    deps.get_provider_service().save("openai", "gpt-4o-mini", "", consent_given=False)

    response = client.get("/inbox")

    assert "hx-confirm=" in response.text
    assert '"scope": "selected", "confirm_cloud": true' in response.text
    assert '"scope": "pending", "confirm_cloud": true' in response.text


def test_cloud_batch_needs_explicit_confirmation(client: TestClient) -> None:
    client.get("/inbox")
    deps.get_provider_service().save("openai", "gpt-4o-mini", "", consent_given=False)
    before = deps.get_quota_gate().snapshot().used

    response = client.post(
        "/messages/analyze-batch",
        data={"scope": "selected", "message_id": "MSG-1039"},
        headers=csrf_headers(client),
    )

    assert response.status_code == 200
    assert t("batch.error.cloud_confirm") in response.text
    assert deps.get_message_repository().get("MSG-1039").status is AnalysisStatus.PENDING
    assert deps.get_quota_gate().snapshot().used == before


def test_prewarm_is_explicit_and_unsupported_for_mock(client: TestClient) -> None:
    client.get("/settings")
    response = client.post(
        "/settings/provider/prewarm",
        data={"provider_id": "mock"},
        headers=csrf_headers(client),
    )

    assert response.status_code == 200
    assert t("settings.ai.prewarm_unsupported") in response.text


# ---------- CLI ----------


def test_cli_analyze_pending_uses_local_provider(
    client: TestClient, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(["analyze", "--json", "--limit", "2"])
    output = capsys.readouterr().out
    payload = json.loads(output)

    assert code == 0
    assert payload["ok"] is True
    assert payload["analysis"]["status"] == "completed"
    assert payload["analysis"]["analyzed"] == 2
    assert payload["analysis"]["provider"]["is_cloud"] is False
    assert payload["quota"]["used"] == 77


def test_cli_sync_without_real_accounts_is_clean(
    client: TestClient, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(["sync", "--json"])
    payload = json.loads(capsys.readouterr().out)

    assert code == 0
    assert payload["sync"]["accounts"] == []
    assert payload["sync"]["failed"] is False


def test_cli_run_never_uses_cloud_provider(
    client: TestClient, capsys: pytest.CaptureFixture[str]
) -> None:
    deps.get_provider_service().save("openai", "gpt-4o-mini", "", consent_given=False)

    code = cli.main(["run", "--json"])
    payload = json.loads(capsys.readouterr().out)

    assert code == 1
    assert payload["analysis"]["status"] == "cloud_blocked"
    assert payload["analysis"]["error_code"] == "CLOUD_NOT_ALLOWED_IN_CLI"
    assert payload["analysis"]["analyzed"] == 0


def test_cli_rejects_unknown_pending_account(
    client: TestClient, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(["analyze", "--account", "does-not-exist", "--json"])
    payload = json.loads(capsys.readouterr().out)

    assert code == 2
    assert payload["error_code"] == "account_not_found"
