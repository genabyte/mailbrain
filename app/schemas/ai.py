"""Contrato canónico de resultados y estado de proveedores de IA.

Todos los proveedores (simulado, Ollama, OpenAI y futuros) producen el mismo
``EmailAnalysis``. Las vistas y la base de datos consumen estos campos, de modo
que el cambio de proveedor no altera la UI ni el esquema.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.domain.enums import AIProviderKind, Category, Priority


class ExtractedData(BaseModel):
    """Datos extraídos cuando existen; todos opcionales."""

    name: str | None = None
    company: str | None = None
    phone: str | None = None
    email: str | None = None
    order_number: str | None = None
    invoice_number: str | None = None
    date: str | None = None
    amount: str | None = None
    references: list[str] = Field(default_factory=list)
    deadlines: list[str] = Field(default_factory=list)
    requested_actions: list[str] = Field(default_factory=list)


class DetectedAction(BaseModel):
    """Acción identificada. Nunca ejecutada por MailBrain."""

    kind: str
    label: str
    detail: str | None = None


class EmailAnalysis(BaseModel):
    """Salida canónica y estable entre proveedores."""

    summary: str
    category: Category
    category_raw: str
    priority: Priority
    extracted: ExtractedData
    actions: list[DetectedAction] = Field(default_factory=list)


class AnalysisResult(BaseModel):
    """Metadatos de ejecución + resultado canónico."""

    analysis: EmailAnalysis
    provider: AIProviderKind
    model: str
    prompt_version: str
    is_cloud: bool = False
    duration_ms: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    # Solo recuentos. Nunca prompts, respuestas crudas ni contenido de correo.
    external_usage: dict[str, int] = Field(default_factory=dict)


class ModelInfo(BaseModel):
    """Modelo expuesto por un proveedor."""

    id: str
    display_name: str | None = None
    is_default: bool = False


class ProviderStatus(BaseModel):
    """Resultado de ``check_availability``; nunca incluye secretos ni correos."""

    available: bool
    models: list[ModelInfo] = Field(default_factory=list)
    error_code: str | None = None
    latency_ms: int = 0
    checked_at: datetime


__all__ = [
    "AnalysisResult",
    "DetectedAction",
    "EmailAnalysis",
    "ExtractedData",
    "ModelInfo",
    "ProviderStatus",
]
