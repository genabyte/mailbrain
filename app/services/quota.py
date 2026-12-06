"""Compatibilidad de importaciones: la cuota vive en ``app.domain.quota``.

Módulo puente para no romper código de la Fase 1 que importaba desde aquí.
El módulo canónico es :mod:`app.domain.quota`; la implementación persistente
de la Fase 6 está en :mod:`app.services.quota_service`.
"""

from app.domain.quota import DemoQuotaGate, QuotaExceeded, QuotaGate, QuotaSnapshot
from app.services.quota_service import QuotaService

__all__ = [
    "DemoQuotaGate",
    "QuotaExceeded",
    "QuotaGate",
    "QuotaService",
    "QuotaSnapshot",
]
