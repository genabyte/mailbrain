"""Adaptador OpenAI opcional.

La librería HTTP se importa bajo demanda y el proveedor se bloquea antes de
crear cualquier petición si no hay consentimiento vigente. La API Key se pasa
desde la configuración y nunca aparece en errores, logs ni respuestas.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from app.ai.base import AIProvider, AnalysisRequest, ProviderError, elapsed_ms
from app.ai.parser import parse_analysis
from app.ai.prompts import JSON_SCHEMA, build_messages, repair_prompt
from app.domain.enums import AIProviderKind
from app.schemas.ai import AnalysisResult, ModelInfo, ProviderStatus

DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
DEFAULT_BASE_URL = "https://api.openai.com/v1"


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value >= 0:
        return value
    return None


class OpenAIChatProvider:
    """Proveedor cloud; requiere consentimiento explícito y clave efectiva."""

    provider_id = AIProviderKind.OPENAI
    display_name = "OpenAI · cloud"
    is_cloud = True
    requires_api_key = True

    def __init__(
        self,
        *,
        api_key: str | None,
        model: str = DEFAULT_OPENAI_MODEL,
        base_url: str = DEFAULT_BASE_URL,
        timeout_s: float = 30.0,
        client: Any | None = None,
        consent_granted: Callable[[], bool] | None = None,
    ) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self._api_key = api_key or ""
        self._client = client
        self._consent_granted = consent_granted

    def _ensure_allowed(self) -> None:
        if self._consent_granted is not None and not self._consent_granted():
            raise ProviderError("CLOUD_CONSENT_REQUIRED")
        if not self._api_key:
            raise ProviderError("API_KEY_MISSING")

    def _client_for(self, timeout_s: float) -> tuple[Any, bool]:
        if self._client is not None:
            return self._client, False
        import httpx

        client = httpx.Client(
            base_url=self.base_url,
            timeout=timeout_s,
            headers={"Authorization": f"Bearer {self._api_key}"},
        )
        return client, True

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None,
        timeout_s: float,
    ) -> dict[str, Any]:
        self._ensure_allowed()
        client, owns_client = self._client_for(timeout_s)
        try:
            import httpx

            try:
                response = client.request(method, f"{self.base_url}{path}", json=body)
            except httpx.TimeoutException:
                raise ProviderError("TIMEOUT") from None
            except httpx.HTTPError:
                raise ProviderError("UNAVAILABLE") from None

            if response.status_code == 401 or response.status_code == 403:
                raise ProviderError("AUTH_INVALID", "http_401")
            if response.status_code == 404:
                raise ProviderError("MODEL_NOT_FOUND", "http_404")
            if response.status_code == 429:
                raise ProviderError("RATE_LIMITED", "http_429")
            if response.status_code >= 500:
                raise ProviderError("UNAVAILABLE", f"http_{response.status_code}")
            if response.status_code >= 400:
                raise ProviderError("INVALID_RESPONSE", f"http_{response.status_code}")

            try:
                payload = response.json()
            except ValueError:
                raise ProviderError("INVALID_RESPONSE", "json_invalido") from None
            if not isinstance(payload, dict):
                raise ProviderError("INVALID_RESPONSE", "json_invalido")
            return payload
        finally:
            if owns_client:
                client.close()

    def check_availability(self) -> ProviderStatus:
        checked_at = datetime.now(UTC)
        perf_started = time.perf_counter()
        try:
            payload = self._request("GET", "/models", body=None, timeout_s=5.0)
        except ProviderError as exc:
            return ProviderStatus(
                available=False,
                error_code=exc.code,
                latency_ms=elapsed_ms(perf_started),
                checked_at=checked_at,
            )
        models = [
            ModelInfo(id=str(item.get("id") or ""), is_default=False)
            for item in payload.get("data", [])
            if isinstance(item, dict) and item.get("id")
        ]
        return ProviderStatus(
            available=True,
            models=models,
            latency_ms=elapsed_ms(perf_started),
            checked_at=checked_at,
        )

    def list_models(self) -> list[ModelInfo]:
        return self.check_availability().models

    def _chat(
        self,
        *,
        model: str,
        system: str,
        user: str,
        temperature: float,
        response_format: dict[str, Any],
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/chat/completions",
            body={
                "model": model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "temperature": temperature,
                "response_format": response_format,
            },
            timeout_s=self.timeout_s,
        )

    def _content(self, payload: dict[str, Any]) -> str:
        try:
            content = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ProviderError("INVALID_RESPONSE", "sin_contenido") from None
        if not isinstance(content, str):
            raise ProviderError("INVALID_RESPONSE", "sin_contenido")
        return content

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        perf_started = time.perf_counter()
        model = request.model or self.model
        system, user = build_messages(request)
        strict_format = {"type": "json_schema", "json_schema": JSON_SCHEMA}
        try:
            payload = self._chat(
                model=model,
                system=system,
                user=user,
                temperature=request.temperature,
                response_format=strict_format,
            )
        except ProviderError as exc:
            if exc.code != "INVALID_RESPONSE" or exc.detail != "http_400":
                raise
            # Modelos antiguos no aceptan json_schema estricto: un único fallback.
            payload = self._chat(
                model=model,
                system=system,
                user=user,
                temperature=request.temperature,
                response_format={"type": "json_object"},
            )

        def repair(errors: str) -> str:
            repair_user = f"{user}\n\n{repair_prompt(errors)}"
            repaired = self._chat(
                model=model,
                system=system,
                user=repair_user,
                temperature=request.temperature,
                response_format=strict_format,
            )
            return self._content(repaired)

        analysis, _attempts = parse_analysis(self._content(payload), repair=repair)
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        input_tokens = _int_or_none(usage.get("prompt_tokens"))
        output_tokens = _int_or_none(usage.get("completion_tokens"))
        external_usage = {
            key: value
            for key, value in (("input_tokens", input_tokens), ("output_tokens", output_tokens))
            if value is not None
        }
        return AnalysisResult(
            analysis=analysis,
            provider=self.provider_id,
            model=model,
            prompt_version=request.prompt_version,
            is_cloud=True,
            duration_ms=elapsed_ms(perf_started),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            external_usage=external_usage,
        )


_: AIProvider = OpenAIChatProvider(api_key=None)  # type: ignore[assignment]

__all__ = ["DEFAULT_BASE_URL", "DEFAULT_OPENAI_MODEL", "OpenAIChatProvider"]
