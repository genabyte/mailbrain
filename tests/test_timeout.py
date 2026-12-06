"""Regresión: timeout local amplio, configurable y sin consumo de cuota."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.ai.base import AnalysisRequest, ProviderError
from app.ai.mock_provider import MockProvider
from app.ai.ollama_provider import OllamaProvider
from app.i18n import t
from app.schemas.ai import AnalysisResult
from app.services.analysis import AnalysisService
from app.web import deps


class _TimeoutClient:
    def request(self, *_args: Any, **_kwargs: Any) -> Any:
        raise httpx.TimeoutException("local model still loading")


def test_default_timeout_is_180_seconds(client: TestClient) -> None:
    assert AnalysisRequest(message_id="x", email_text="texto").timeout_s == 180.0
    assert OllamaProvider().timeout_s == 180.0
    assert deps.get_settings_dep().ollama_timeout_s == 180.0
    assert deps.get_settings_repository().get("ai.timeout_s") == 180.0
    assert deps.get_provider_service().snapshot().as_dict()["timeout_s"] == 180.0


def test_ollama_timeout_is_normalized(client: TestClient) -> None:
    provider = OllamaProvider(client=_TimeoutClient())  # type: ignore[arg-type]
    with pytest.raises(ProviderError) as excinfo:
        provider.analyze(AnalysisRequest(message_id="MSG-1040", email_text="texto"))
    assert excinfo.value.code == "TIMEOUT"


def test_timeout_does_not_consume_quota(client: TestClient) -> None:
    class TimeoutProvider(MockProvider):
        def analyze(self, request: AnalysisRequest) -> AnalysisResult:  # type: ignore[override]
            raise ProviderError("TIMEOUT")

    quota = deps.get_quota_gate()
    before = quota.snapshot().used
    service = AnalysisService(
        provider=TimeoutProvider({}),
        quota=quota,
        messages=deps.demo_messages(),
        settings=deps.get_settings_repository(),
    )
    with pytest.raises(ProviderError) as excinfo:
        service.analyze("MSG-1040", "timeout-sin-cargo")

    assert excinfo.value.code == "TIMEOUT"
    assert quota.snapshot().used == before
    assert quota.find_event("timeout-sin-cargo") is None
    assert "No se ha descontado cuota" in t("provider.error.TIMEOUT")


def test_timeout_can_be_changed_from_settings(client: TestClient) -> None:
    client.get("/settings")
    token = client.cookies.get("mailbrain_csrf")
    assert token

    saved = client.post(
        "/settings/provider",
        headers={"X-CSRF-Token": token},
        data={
            "provider_id": "ollama",
            "local_model": "qwen2.5:7b-instruct",
            "timeout_s": "240",
        },
    )
    assert saved.status_code == 200
    assert deps.get_settings_repository().get("ai.timeout_s") == 240.0
    page = client.get("/settings")
    assert 'name="timeout_s"' in page.text
    assert 'value="240.0"' in page.text

    invalid = client.post(
        "/settings/provider",
        headers={"X-CSRF-Token": token},
        data={"provider_id": "ollama", "timeout_s": "5"},
    )
    assert invalid.status_code == 400
