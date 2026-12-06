"""Registro de proveedores de IA.

Los factories se construyen en tiempo de ejecución a partir de ``app_settings``.
Añadir un proveedor futuro no requiere tocar servicios, rutas ni plantillas.
"""

from __future__ import annotations

from collections.abc import Callable

from app.domain.enums import AIProviderKind

Factory = Callable[[], object]

DEFAULT_PROVIDER = AIProviderKind.OLLAMA.value


class ProviderRegistry:
    """Diccionario ``provider_id -> factory`` con un proveedor por defecto."""

    def __init__(self, default_provider: str = DEFAULT_PROVIDER) -> None:
        self._factories: dict[str, Factory] = {}
        self.default_provider = default_provider

    def register(self, provider_id: str | AIProviderKind, factory: Factory) -> None:
        key = provider_id.value if isinstance(provider_id, AIProviderKind) else provider_id
        self._factories[key] = factory

    def build(self, provider_id: str | AIProviderKind | None = None) -> object:
        key = (
            provider_id.value
            if isinstance(provider_id, AIProviderKind)
            else (provider_id or self.default_provider)
        )
        factory = self._factories.get(key)
        if factory is None:
            raise KeyError(f"unknown_provider:{key}")
        return factory()

    def available(self) -> tuple[str, ...]:
        return tuple(sorted(self._factories))

    def knows(self, provider_id: str) -> bool:
        return provider_id in self._factories


__all__ = ["DEFAULT_PROVIDER", "ProviderRegistry"]
