"""Lógica pura de cuota, independiente de persistencia y proveedores.

La implementación en memoria sigue siendo la usada por la demo mientras la
Fase 6 introduce el ledger en SQLite. Los servicios y las rutas solo conocen
el protocolo ``QuotaGate``, por lo que ese cambio no requiere reescribir el
flujo de análisis.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Protocol, runtime_checkable


class QuotaExceeded(Exception):
    """Se lanza cuando no quedan unidades para el periodo actual."""


@dataclass(frozen=True)
class QuotaSnapshot:
    used: int
    limit: int
    period: str

    @property
    def remaining(self) -> int:
        return max(self.limit - self.used, 0)

    @property
    def exhausted(self) -> bool:
        return self.used >= self.limit

    @property
    def warning(self) -> bool:
        if self.limit <= 0:
            return False
        return self.used / self.limit >= 0.8 and not self.exhausted

    @property
    def percent(self) -> float:
        if self.limit <= 0:
            return 100.0
        return min(self.used / self.limit * 100, 100.0)

    @property
    def reset_day(self) -> int:
        return 1


@runtime_checkable
class QuotaGate(Protocol):
    """Contrato único para cualquier implementación (demo, SQLite, …)."""

    def snapshot(self) -> QuotaSnapshot: ...

    def can_analyze(self, request_id: str | None = None) -> bool: ...

    def consume(self, request_id: str | None = None) -> QuotaSnapshot: ...


class DemoQuotaGate:
    """Implementación en memoria para la demo.

    Respeta las reglas de la Fase 6: consumo solo en éxito, idempotencia por
    ``request_id`` y reinicio automático al cambiar de mes.
    """

    def __init__(self, limit: int, used: int) -> None:
        self._limit = max(limit, 0)
        self._used = min(max(used, 0), self._limit)
        self._period = date.today().strftime("%Y-%m")
        self._seen_request_ids: set[str] = set()

    def _rollover_if_needed(self) -> None:
        current = date.today().strftime("%Y-%m")
        if current != self._period:
            self._period = current
            self._used = 0
            self._seen_request_ids.clear()

    def snapshot(self) -> QuotaSnapshot:
        self._rollover_if_needed()
        return QuotaSnapshot(used=self._used, limit=self._limit, period=self._period)

    def can_analyze(self, request_id: str | None = None) -> bool:
        self._rollover_if_needed()
        if request_id and request_id in self._seen_request_ids:
            return True
        return self._used < self._limit

    def consume(self, request_id: str | None = None) -> QuotaSnapshot:
        self._rollover_if_needed()
        if request_id and request_id in self._seen_request_ids:
            return self.snapshot()
        if self._used >= self._limit:
            raise QuotaExceeded("No quedan análisis disponibles en el periodo actual")
        self._used += 1
        if request_id:
            self._seen_request_ids.add(request_id)
        return self.snapshot()


__all__ = ["DemoQuotaGate", "QuotaExceeded", "QuotaGate", "QuotaSnapshot"]
