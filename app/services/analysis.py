"""Orquestación del análisis: proveedor + cuota, sin acoplamiento entre ambos.

El proveedor se resuelve en cada llamada desde la configuración persistida, de
modo que cambiar de proveedor en la UI no requiere reiniciar el proceso. Con el
ledger de la Fase 6, análisis + evento + consumo se escriben en una transacción;
con la compuerta en memoria de pruebas se mantiene el camino anterior.
"""

from __future__ import annotations

from collections.abc import Callable

from app.ai.base import PROMPT_VERSION, AIProvider, AnalysisRequest
from app.domain.quota import QuotaExceeded, QuotaGate
from app.repositories.settings_repo import SettingsRepository
from app.schemas.ai import AnalysisResult
from app.services.message_service import MessageNotFound, MessageRepository

ProviderSource = AIProvider | Callable[[], AIProvider]


class AnalysisService:
    """Punto único de entrada al flujo de análisis."""

    def __init__(
        self,
        provider: ProviderSource,
        quota: QuotaGate,
        messages: MessageRepository,
        settings: SettingsRepository | None = None,
        default_timeout_s: float = 180.0,
    ) -> None:
        self._provider_source = provider
        self._quota = quota
        self._messages = messages
        self._settings = settings
        self._default_timeout_s = default_timeout_s

    @property
    def provider(self) -> AIProvider:
        if callable(self._provider_source):
            return self._provider_source()
        return self._provider_source

    def analyze(self, message_id: str, request_id: str | None = None) -> AnalysisResult:
        message = self._messages.get(message_id)
        if message is None:
            raise MessageNotFound(message_id)

        # Un reintento del mismo clic devuelve el análisis ya guardado: no
        # vuelve a llamar al proveedor ni consume una segunda unidad.
        existing_result = getattr(self._quota, "existing_result", None)
        if request_id and existing_result is not None:
            previous = existing_result(request_id)
            if previous is not None:
                return previous

        if not self._quota.can_analyze(request_id):
            raise QuotaExceeded(message_id)

        provider = self.provider
        request = AnalysisRequest(
            message_id=message.id,
            email_text=message.body_text,
            subject=message.subject,
            prompt_version=self._setting("ai.prompt_version", PROMPT_VERSION),
            model=self._setting(
                "ai.cloud_model" if provider.is_cloud else "ai.model",
                "gpt-4o-mini" if provider.is_cloud else "qwen2.5:7b-instruct",
            ),
            temperature=self._float_setting("ai.temperature", 0.1),
            timeout_s=self._float_setting("ai.timeout_s", self._default_timeout_s),
            request_id=request_id,
        )
        # Si el proveedor falla, la excepción se propaga y no se consume cuota.
        result = provider.analyze(request)
        commit = getattr(self._quota, "commit_analysis", None)
        if commit is not None:
            # Transacción única: análisis + evento + contador, o nada.
            commit(message.id, result, request_id)
            # Si otro hilo ganó la carrera con el mismo request_id, devolvemos
            # el análisis que quedó persistido, no este resultado descartado.
            if request_id and existing_result is not None:
                stored = existing_result(request_id)
                if stored is not None:
                    return stored
        else:
            self._quota.consume(request_id)
            self._messages.store_analysis(message.id, result)
        return result

    def _setting(self, key: str, default: str) -> str:
        if self._settings is None:
            return default
        value = self._settings.get(key, default)
        return str(value) if value is not None else default

    def _float_setting(self, key: str, default: float) -> float:
        if self._settings is None:
            return default
        try:
            return float(self._settings.get(key, default))
        except (TypeError, ValueError):
            return default


__all__ = ["AnalysisService", "QuotaExceeded"]
