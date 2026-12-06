"""Adaptador Ollama: llama al servidor local, nunca a Internet."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

from app.ai.base import (
    AIProvider,
    AnalysisRequest,
    ProviderError,
    elapsed_ms,
)
from app.ai.parser import parse_analysis
from app.ai.prompts import OLLAMA_JSON_SCHEMA, build_messages, repair_prompt
from app.domain.enums import AIProviderKind
from app.schemas.ai import AnalysisResult, ModelInfo, ProviderStatus

DEFAULT_OLLAMA_MODEL = "qwen2.5:7b-instruct"
DEFAULT_BASE_URL = "http://127.0.0.1:11434"
# Mantener el modelo cargado entre análisis evita el cold-start que agotaba
# el timeout en el primer correo de un lote.
DEFAULT_KEEP_ALIVE = "30m"


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value >= 0:
        return value
    return None


class OllamaProvider:
    """Proveedor local por defecto del Registry.

    El cliente ``httpx`` se crea bajo demanda: importarlo o instanciarlo en el
    arranque haría innecesaria una dependencia de red. Se puede inyectar un
    cliente con ``MockTransport`` en las pruebas.
    """

    provider_id = AIProviderKind.OLLAMA
    display_name = "Ollama · local"
    is_cloud = False
    requires_api_key = False

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        model: str = DEFAULT_OLLAMA_MODEL,
        timeout_s: float = 180.0,
        keep_alive: str = DEFAULT_KEEP_ALIVE,
        client: Any | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s
        self.keep_alive = keep_alive
        self._client = client

    def _client_for(self, timeout_s: float) -> tuple[Any, bool]:
        if self._client is not None:
            return self._client, False
        import httpx

        return httpx.Client(base_url=self.base_url, timeout=timeout_s), True

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None,
        timeout_s: float,
    ) -> dict[str, Any]:
        client, owns_client = self._client_for(timeout_s)
        try:
            import httpx

            try:
                response = client.request(method, f"{self.base_url}{path}", json=body)
            except httpx.TimeoutException:
                raise ProviderError("TIMEOUT") from None
            except httpx.HTTPError:
                raise ProviderError("UNAVAILABLE") from None

            if response.status_code == 404:
                raise ProviderError("MODEL_NOT_FOUND")
            if response.status_code == 401:
                raise ProviderError("AUTH_INVALID")
            if response.status_code == 429:
                raise ProviderError("RATE_LIMITED")
            if response.status_code >= 500:
                raise ProviderError("UNAVAILABLE")
            if response.status_code >= 400:
                raise ProviderError("INVALID_RESPONSE")

            try:
                payload = response.json()
            except ValueError:
                raise ProviderError("INVALID_RESPONSE") from None
            if not isinstance(payload, dict):
                raise ProviderError("INVALID_RESPONSE")
            return payload
        finally:
            if owns_client:
                client.close()

    def check_availability(self) -> ProviderStatus:
        started = datetime.now(UTC)
        perf_started = time.perf_counter()
        try:
            payload = self._request("GET", "/api/tags", body=None, timeout_s=5.0)
        except ProviderError as exc:
            return ProviderStatus(
                available=False,
                error_code=exc.code,
                latency_ms=elapsed_ms(perf_started),
                checked_at=started,
            )
        models = [
            ModelInfo(id=str(item.get("name") or item.get("model") or ""), is_default=False)
            for item in payload.get("models", [])
            if isinstance(item, dict) and (item.get("name") or item.get("model"))
        ]
        if not any(model.id == self.model for model in models):
            models.insert(0, ModelInfo(id=self.model, is_default=True))
        return ProviderStatus(
            available=True,
            models=models,
            latency_ms=elapsed_ms(perf_started),
            checked_at=started,
        )

    def list_models(self) -> list[ModelInfo]:
        return self.check_availability().models

    def _generate(
        self,
        *,
        model: str,
        system: str,
        user: str,
        temperature: float,
        timeout_s: float,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/api/generate",
            body={
                "model": model,
                "system": system,
                "prompt": user,
                "format": OLLAMA_JSON_SCHEMA,
                "stream": False,
                "keep_alive": self.keep_alive,
                "options": {"temperature": temperature},
            },
            timeout_s=timeout_s,
        )

    def warmup(self) -> ProviderStatus:
        """Precarga el modelo en memoria para el primer análisis real.

        ``/api/generate`` con un prompt vacío obliga a Ollama a cargar los
        pesos. Es una acción explícita de la UI: puede tardar decenas de
        segundos y no consume cuota porque no analiza ningún correo.
        """

        started = datetime.now(UTC)
        perf_started = time.perf_counter()
        try:
            self._request(
                "POST",
                "/api/generate",
                body={
                    "model": self.model,
                    "prompt": "",
                    "stream": False,
                    "keep_alive": self.keep_alive,
                },
                timeout_s=self.timeout_s,
            )
        except ProviderError as exc:
            return ProviderStatus(
                available=False,
                error_code=exc.code,
                latency_ms=elapsed_ms(perf_started),
                checked_at=started,
            )
        return ProviderStatus(
            available=True,
            models=[ModelInfo(id=self.model, is_default=True)],
            latency_ms=elapsed_ms(perf_started),
            checked_at=started,
        )

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        started = time.perf_counter()
        model = request.model or self.model
        system, user = build_messages(request)
        payload = self._generate(
            model=model,
            system=system,
            user=user,
            temperature=request.temperature,
            timeout_s=request.timeout_s or self.timeout_s,
        )
        raw = payload.get("response")
        if not isinstance(raw, str):
            raise ProviderError("INVALID_RESPONSE")

        def repair(errors: str) -> str:
            repair_user = f"{user}\n\n{repair_prompt(errors)}"
            repaired = self._generate(
                model=model,
                system=system,
                user=repair_user,
                temperature=request.temperature,
                timeout_s=request.timeout_s or self.timeout_s,
            )
            value = repaired.get("response")
            if not isinstance(value, str):
                raise ProviderError("INVALID_RESPONSE")
            return value

        analysis, _attempts = parse_analysis(raw, repair=repair)
        input_tokens = _int_or_none(payload.get("prompt_eval_count"))
        output_tokens = _int_or_none(payload.get("eval_count"))
        usage = {
            key: value
            for key, value in (("input_tokens", input_tokens), ("output_tokens", output_tokens))
            if value is not None
        }
        return AnalysisResult(
            analysis=analysis,
            provider=self.provider_id,
            model=model,
            prompt_version=request.prompt_version,
            is_cloud=False,
            duration_ms=elapsed_ms(started),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            external_usage=usage,
        )


_: AIProvider = OllamaProvider()  # type: ignore[assignment]

__all__ = [
    "DEFAULT_BASE_URL",
    "DEFAULT_KEEP_ALIVE",
    "DEFAULT_OLLAMA_MODEL",
    "OllamaProvider",
]
