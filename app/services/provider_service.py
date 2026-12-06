"""Configuración de proveedores, consentimiento y vistas para la UI."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session, sessionmaker

from app.ai.base import AIProvider, ProviderError
from app.ai.registry import ProviderRegistry
from app.db.models import ActivityEvent as ActivityRow
from app.db.models import utcnow
from app.domain.enums import AIProviderKind
from app.i18n import t
from app.repositories.provider_secret_repo import ProviderSecretRepository
from app.repositories.settings_repo import SettingsRepository
from app.schemas.ai import ProviderStatus
from app.security.consent import CLOUD_PROVIDERS, ConsentGate

LABEL_KEYS = {
    AIProviderKind.MOCK.value: "provider.mock",
    AIProviderKind.OLLAMA.value: "provider.local",
    AIProviderKind.OPENAI.value: "provider.cloud",
    AIProviderKind.ANTHROPIC.value: "provider.cloud",
}
STATIC_MODELS = {
    AIProviderKind.MOCK.value: ("qwen2.5:7b-instruct",),
    AIProviderKind.OLLAMA.value: ("qwen2.5:7b-instruct", "llama3.1:8b"),
    AIProviderKind.OPENAI.value: ("gpt-4o-mini", "gpt-4o"),
    AIProviderKind.ANTHROPIC.value: ("claude-3-5-haiku-latest",),
}
SOURCE_LABEL_KEYS = {
    "env": "settings.ai.source.env",
    "db": "settings.ai.source.db",
    "none": "settings.ai.source.none",
}


@dataclass(frozen=True)
class ProviderView:
    """Datos seguros para plantillas: nunca contiene la clave completa."""

    id: str
    label: str
    is_cloud: bool
    requires_api_key: bool
    model: str
    models: tuple[str, ...]
    api_key_source: str
    api_key_source_label: str
    api_key_masked: str
    api_key_configured: bool
    consent_granted: bool
    consent_version: str
    consent_text: str
    status: str
    error_code: str | None = None
    timeout_s: float = 180.0
    available_providers: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "is_cloud": self.is_cloud,
            "requires_api_key": self.requires_api_key,
            "model": self.model,
            "models": self.models,
            "api_key_source": self.api_key_source,
            "api_key_source_label": self.api_key_source_label,
            "api_key_masked": self.api_key_masked,
            "api_key_configured": self.api_key_configured,
            "consent_granted": self.consent_granted,
            "consent_version": self.consent_version,
            "consent_text": self.consent_text,
            "status": self.status,
            "error_code": self.error_code,
            "timeout_s": self.timeout_s,
            "available_providers": self.available_providers,
        }


class ProviderService:
    """Único punto de configuración; no realiza red en el arranque."""

    def __init__(
        self,
        sessions: sessionmaker[Session],
        settings: SettingsRepository,
        registry: ProviderRegistry,
        consent: ConsentGate,
        secrets: ProviderSecretRepository,
    ) -> None:
        self._sessions = sessions
        self._settings = settings
        self._registry = registry
        self._consent = consent
        self._secrets = secrets

    def knows(self, provider_id: str) -> bool:
        return self._registry.knows(provider_id)

    def timeout_s(self) -> float:
        """Timeout configurable de IA; 180 s cubre el cold-start local."""

        try:
            return float(self._settings.get("ai.timeout_s", 180.0))
        except (TypeError, ValueError):
            return 180.0

    def selected_provider_id(self) -> str:
        selected = str(self._settings.get("ai.provider", "mock") or "mock")
        if not self._registry.knows(selected):
            return "mock"
        return selected

    def active_provider(self) -> AIProvider:
        return self.build(self.selected_provider_id())

    def build(self, provider_id: str) -> AIProvider:
        return self._registry.build(provider_id)  # type: ignore[return-value]

    def snapshot(self, *, status: str = "not_tested", error_code: str | None = None) -> ProviderView:
        provider_id = self.selected_provider_id()
        kind = AIProviderKind(provider_id)
        model_key = "ai.cloud_model" if kind is AIProviderKind.OPENAI else "ai.model"
        default_model = (
            "gpt-4o-mini" if kind is AIProviderKind.OPENAI else "qwen2.5:7b-instruct"
        )
        source = self._secrets.source(provider_id) if kind is AIProviderKind.OPENAI else "none"
        return ProviderView(
            id=provider_id,
            label=t(LABEL_KEYS.get(kind, "provider.mock")),
            is_cloud=kind is AIProviderKind.OPENAI,
            requires_api_key=kind is AIProviderKind.OPENAI,
            model=str(self._settings.get(model_key, default_model) or default_model),
            models=STATIC_MODELS.get(provider_id, (default_model,)),
            api_key_source=source,
            api_key_source_label=t(SOURCE_LABEL_KEYS[source]),
            api_key_masked=self._secrets.masked(provider_id) if kind is AIProviderKind.OPENAI else "",
            api_key_configured=source != "none",
            consent_granted=(
                self._consent.is_granted(provider_id) if provider_id in CLOUD_PROVIDERS else False
            ),
            consent_version=self._consent.version,
            consent_text=self._consent.text,
            status=status,
            error_code=error_code,
            timeout_s=self.timeout_s(),
            available_providers=tuple(
                item
                for item in self._registry.available()
                if item
                in {
                    AIProviderKind.MOCK.value,
                    AIProviderKind.OLLAMA.value,
                    AIProviderKind.OPENAI.value,
                }
            ),
        )

    def view_for(self, provider_id: AIProviderKind | str, *, model: str | None = None) -> ProviderView:
        """Vista mínima para mostrar el sello del proveedor de un análisis."""

        key = provider_id.value if isinstance(provider_id, AIProviderKind) else provider_id
        base = self.snapshot()
        kind = AIProviderKind(key) if key in AIProviderKind._value2member_map_ else AIProviderKind.MOCK
        return ProviderView(
            id=kind.value,
            label=t(LABEL_KEYS.get(kind, "provider.mock")),
            is_cloud=kind is AIProviderKind.OPENAI,
            requires_api_key=kind is AIProviderKind.OPENAI,
            model=model or base.model,
            models=STATIC_MODELS.get(kind.value, (model or base.model,)),
            api_key_source=base.api_key_source,
            api_key_source_label=base.api_key_source_label,
            api_key_masked="",
            api_key_configured=base.api_key_configured,
            consent_granted=base.consent_granted,
            consent_version=base.consent_version,
            consent_text=base.consent_text,
            status=base.status,
            timeout_s=base.timeout_s,
            available_providers=base.available_providers,
        )

    def save(
        self,
        provider_id: str,
        model: str,
        api_key: str,
        *,
        consent_given: bool = False,
        clear_key: bool = False,
        ui_locale: str = "es",
        timeout_s: float | None = None,
    ) -> ProviderView:
        """Guarda proveedor/modelo/clave/consentimiento sin filtrar secretos."""

        if not self._registry.knows(provider_id):
            raise KeyError(f"unknown_provider:{provider_id}")
        if timeout_s is not None and not 30 <= timeout_s <= 600:
            raise ValueError("invalid_timeout")

        kind = AIProviderKind(provider_id) if provider_id in AIProviderKind._value2member_map_ else None
        self._settings.set("ai.provider", provider_id)
        if timeout_s is not None:
            self._settings.set("ai.timeout_s", timeout_s)
        if kind is AIProviderKind.OPENAI:
            self._settings.set("ai.cloud_model", model or "gpt-4o-mini")
            if clear_key:
                self._secrets.delete("openai")
                self._log("activity.event.api_key")
            elif api_key and self._secrets.env_key("openai") is None:
                self._secrets.set("openai", api_key.strip())
                self._log("activity.event.api_key")
            if consent_given:
                self._consent.grant("openai", ui_locale=ui_locale)
                self._log("activity.event.consent_granted")
            else:
                self._consent.revoke("openai")
                self._log("activity.event.consent_revoked")
        else:
            self._settings.set("ai.model", model or "qwen2.5:7b-instruct")
            # Cambiar de proveedor invalida cualquier consentimiento cloud previo.
            self._consent.revoke_all_cloud()
            self._log("activity.event.provider")

        return self.snapshot()

    def revoke_cloud(self, provider_id: str = "openai") -> ProviderView:
        self._consent.revoke(provider_id)
        self._log("activity.event.consent_revoked")
        return self.snapshot()

    def test_connection(self, provider_id: str) -> ProviderStatus:
        """Solo se llama desde el botón explícito «Probar conexión»."""

        provider = self.build(provider_id)
        try:
            return provider.check_availability()
        except ProviderError as exc:
            status = ProviderStatus(
                available=False,
                error_code=exc.code,
                checked_at=datetime.now(UTC),
            )
            self._log("activity.event.provider")
            return status

    def prewarm(self, provider_id: str) -> ProviderStatus:
        """Carga el modelo local en memoria; nunca analiza ni consume cuota."""

        provider = self.build(provider_id)
        warmup = getattr(provider, "warmup", None)
        if not callable(warmup):
            return ProviderStatus(
                available=False,
                error_code="NOT_SUPPORTED",
                checked_at=datetime.now(UTC),
            )
        try:
            return warmup()
        except ProviderError as exc:
            return ProviderStatus(
                available=False,
                error_code=exc.code,
                checked_at=datetime.now(UTC),
            )

    def _log(self, title_key: str) -> None:
        with self._sessions() as session:
            session.add(
                ActivityRow(
                    id=f"EV-{uuid4().hex[:16]}",
                    event_type="provider",
                    entity_type="settings",
                    entity_id=None,
                    message=title_key,
                    level="info",
                    created_at=utcnow(),
                )
            )
            session.commit()


__all__ = ["ProviderService", "ProviderView"]
