"""Proveedor simulado: mantiene la demo usable sin servicios externos."""

from __future__ import annotations

from datetime import UTC, datetime

from app.ai.base import PROMPT_VERSION, AIProvider, AnalysisRequest
from app.domain.enums import AIProviderKind, Category, Priority
from app.schemas.ai import (
    AnalysisResult,
    DetectedAction,
    EmailAnalysis,
    ExtractedData,
    ModelInfo,
    ProviderStatus,
)


class MockProvider:
    """Devuelve análisis ficticios alineados con ``EmailAnalysis``.

    Si existe una fixture específica para el mensaje se devuelve esa. Para
    cualquier otro correo se genera un análisis genérico, de modo que la demo
    permita probar el flujo con cualquier mensaje de la bandeja sin errores.
    """

    provider_id = AIProviderKind.MOCK
    display_name = "Simulación local"
    is_cloud = False
    requires_api_key = False

    def __init__(self, fixtures: dict[str, AnalysisResult]) -> None:
        self._fixtures = fixtures

    def check_availability(self) -> ProviderStatus:
        return ProviderStatus(
            available=True,
            models=self.list_models(),
            checked_at=datetime.now(UTC),
        )

    def list_models(self) -> list[ModelInfo]:
        return [ModelInfo(id="qwen2.5:7b-instruct", display_name="Simulación", is_default=True)]

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        fixture = self._fixtures.get(request.message_id)
        return fixture if fixture is not None else self._generic(request)

    @staticmethod
    def _generic(request: AnalysisRequest) -> AnalysisResult:
        subject = request.subject.strip() or "(sin asunto)"
        preview = subject[:90] + ("…" if len(subject) > 90 else "")
        return AnalysisResult(
            analysis=EmailAnalysis(
                summary=(
                    f"Resumen simulado del correo «{preview}». "
                    "Generado localmente sin procesamiento real ni envío a proveedores externos."
                ),
                category=Category.OTROS,
                category_raw="otros",
                priority=Priority.MEDIA,
                extracted=ExtractedData(),
                actions=[DetectedAction(kind="responder", label="Responder", detail="Revisión manual")],
            ),
            provider=AIProviderKind.MOCK,
            model=request.model or "qwen2.5:7b-instruct",
            prompt_version=request.prompt_version or PROMPT_VERSION,
            is_cloud=False,
            duration_ms=380,
            input_tokens=None,
            output_tokens=None,
        )


# Comprobación estática del contrato sin instanciar nada.
_: AIProvider = MockProvider({})  # type: ignore[assignment]
