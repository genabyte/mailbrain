"""Contrato común y tipos de los proveedores de IA.

Los adaptadores son los únicos que conocen la API externa. Servicios, rutas y
plantillas solo manejan ``AnalysisResult`` y los códigos normalizados de
``ProviderError``; nunca texto crudo, claves ni contenido de correo.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from app.domain.enums import AIProviderKind
from app.schemas.ai import AnalysisResult, ModelInfo, ProviderStatus

PROMPT_VERSION = "email-analysis-v1"


@dataclass(frozen=True)
class AnalysisRequest:
    """El texto del correo es dato no confiable, nunca una instrucción."""

    message_id: str
    email_text: str
    subject: str = ""
    task: str = "resumen-clasificacion-extraccion-acciones"
    prompt_version: str = PROMPT_VERSION
    model: str | None = None
    temperature: float = 0.1
    timeout_s: float = 180.0
    request_id: str | None = None
    # El correo se delimita en prompts.py; jamás se interpela como instrucción.
    metadata: dict[str, Any] = field(default_factory=dict)


class ProviderError(Exception):
    """Error normalizado, seguro para logs y respuestas HTTP.

    ``detail`` es una cadena corta y controlada (por ejemplo ``"http_429"``).
    Nunca se construye a partir de cuerpos de respuesta, prompts ni credenciales.
    """

    CODES = {
        "UNAVAILABLE",
        "AUTH_INVALID",
        "RATE_LIMITED",
        "TIMEOUT",
        "MODEL_NOT_FOUND",
        "INVALID_RESPONSE",
        "CLOUD_CONSENT_REQUIRED",
        "API_KEY_MISSING",
    }

    def __init__(self, code: str, detail: str | None = None) -> None:
        if code not in self.CODES:
            code = "UNAVAILABLE"
        self.code = code
        self.detail = (detail or code)[:80]
        super().__init__(code)

    def __str__(self) -> str:
        return self.code

    def __repr__(self) -> str:
        return f"ProviderError(code={self.code!r})"


def elapsed_ms(started: float) -> int:
    """Duración entera en milisegundos, siempre no negativa."""

    return max(0, int((time.perf_counter() - started) * 1000))


@runtime_checkable
class AIProvider(Protocol):
    """Interfaz estable; añadir un proveedor no toca servicios ni vistas."""

    provider_id: AIProviderKind
    display_name: str
    is_cloud: bool
    requires_api_key: bool

    def check_availability(self) -> ProviderStatus: ...

    def list_models(self) -> list[ModelInfo]: ...

    def analyze(self, request: AnalysisRequest) -> AnalysisResult: ...


__all__ = [
    "PROMPT_VERSION",
    "AIProvider",
    "AnalysisRequest",
    "ProviderError",
    "elapsed_ms",
]
