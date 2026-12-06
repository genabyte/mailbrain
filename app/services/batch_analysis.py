"""Análisis en bloque secuencial, con progreso, parada y control de cuota.

El estado vive en memoria porque un lote es una operación de la interfaz: no
necesita sobrevivir a un reinicio y así no se añaden tablas nuevas. La cola se
procesa de una en una: cada correo pasa por el mismo ``AnalysisService`` que el
análisis individual, por lo que la cuota, la idempotencia y los errores del
proveedor se comportan igual.

El lote se ejecuta en el threadpool de ``BackgroundTasks``. La UI consulta el
estado con HTMX; no se bloquea ninguna petición HTTP durante minutos.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from threading import Lock
from uuid import uuid4

from app.ai.base import ProviderError
from app.db.models import utcnow
from app.domain.quota import QuotaExceeded
from app.services.analysis import AnalysisService
from app.services.message_service import MessageNotFound

logger = logging.getLogger(__name__)

ACTIVE_STATUSES = frozenset({"running", "cancelling"})
FINISHED_STATUSES = frozenset({"completed", "cancelled", "quota_exhausted", "failed"})
# Si el proveedor no responde, seguir con el resto solo multiplica la espera.
_STOP_ON = frozenset({"UNAVAILABLE", "TIMEOUT"})


class BatchBusy(Exception):
    """Ya hay un lote activo; no se permite encadenar dos en paralelo."""

    def __init__(self, job: BatchJobView) -> None:
        self.job = job
        super().__init__(job.id)


@dataclass(frozen=True)
class BatchJobView:
    """Instantánea segura para plantillas y para la salida del CLI."""

    id: str
    mode: str
    status: str
    total: int
    processed: int
    analyzed: int
    failed: int
    skipped: int
    current: int
    cloud: bool
    error_code: str | None
    started_at: datetime
    finished_at: datetime | None

    @property
    def running(self) -> bool:
        return self.status in ACTIVE_STATUSES

    @property
    def percent(self) -> int:
        if self.total <= 0:
            return 0
        return min(max(round(self.processed * 100 / self.total), 0), 100)


@dataclass
class _BatchJob:
    id: str
    mode: str
    message_ids: tuple[str, ...]
    cloud: bool
    status: str = "running"
    analyzed: int = 0
    failed: int = 0
    current: int = 0
    error_code: str | None = None
    cancel_requested: bool = False
    started_at: datetime = field(default_factory=utcnow)
    finished_at: datetime | None = None


class BatchAnalysisService:
    """Ejecuta lotes de uno en uno y expone su estado de forma segura."""

    def __init__(self, analysis: AnalysisService, *, history: int = 20) -> None:
        self._analysis = analysis
        self._jobs: dict[str, _BatchJob] = {}
        self._lock = Lock()
        self._history = max(history, 1)

    # ---------- API para rutas y CLI ----------

    def start(self, message_ids: list[str] | tuple[str, ...], *, mode: str, cloud: bool) -> BatchJobView:
        ids = tuple(dict.fromkeys(str(item) for item in message_ids if item))
        if not ids:
            raise ValueError("empty_batch")

        with self._lock:
            active = self._active_locked()
            if active is not None:
                raise BatchBusy(self._view(active))
            job = _BatchJob(
                id=f"BATCH-{uuid4().hex[:12]}",
                mode=mode,
                message_ids=ids,
                cloud=cloud,
            )
            self._jobs[job.id] = job
            self._prune_locked()
            return self._view(job)

    def get(self, job_id: str) -> BatchJobView | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return self._view(job) if job is not None else None

    def latest(self) -> BatchJobView | None:
        with self._lock:
            if not self._jobs:
                return None
            job = max(self._jobs.values(), key=lambda item: item.started_at)
            return self._view(job)

    def active(self) -> BatchJobView | None:
        with self._lock:
            job = self._active_locked()
            return self._view(job) if job is not None else None

    def cancel(self, job_id: str) -> BatchJobView | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if job.status == "running":
                job.cancel_requested = True
                job.status = "cancelling"
            return self._view(job)

    def run(self, job_id: str) -> BatchJobView | None:
        """Procesa el lote; se invoca como tarea en segundo plano o desde el CLI."""

        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            ids = job.message_ids

        for index, message_id in enumerate(ids, start=1):
            with self._lock:
                job = self._jobs.get(job_id)
                if job is None:
                    return None
                if job.cancel_requested:
                    return self._finish_locked(job, "cancelled")
                job.current = index

            try:
                self._analysis.analyze(message_id, request_id=f"{job_id}:{message_id}")
            except QuotaExceeded:
                with self._lock:
                    return self._finish_locked(self._jobs[job_id], "quota_exhausted")
            except MessageNotFound:
                with self._lock:
                    job = self._jobs[job_id]
                    job.failed += 1
            except ProviderError as exc:
                with self._lock:
                    job = self._jobs[job_id]
                    job.failed += 1
                    if exc.code in _STOP_ON:
                        job.error_code = exc.code
                        return self._finish_locked(job, "failed")
            except Exception as exc:  # noqa: BLE001 - una tarea de fondo no debe morir en silencio
                # Solo el tipo de excepción; nunca el contenido del correo.
                logger.warning(
                    "batch_item_failed job=%s message=%s error=%s",
                    job_id,
                    message_id,
                    type(exc).__name__,
                )
                with self._lock:
                    self._jobs[job_id].failed += 1
            else:
                with self._lock:
                    self._jobs[job_id].analyzed += 1

        with self._lock:
            job = self._jobs[job_id]
            if job.cancel_requested:
                return self._finish_locked(job, "cancelled")
            return self._finish_locked(job, "completed")

    # ---------- helpers ----------

    def _active_locked(self) -> _BatchJob | None:
        for job in self._jobs.values():
            if job.status in ACTIVE_STATUSES:
                return job
        return None

    def _finish_locked(self, job: _BatchJob, status: str) -> BatchJobView:
        job.status = status
        job.finished_at = utcnow()
        job.current = min(job.current, len(job.message_ids))
        return self._view(job)

    def _view(self, job: _BatchJob) -> BatchJobView:
        processed = min(job.analyzed + job.failed, len(job.message_ids))
        skipped = (
            max(len(job.message_ids) - processed, 0) if job.status in FINISHED_STATUSES else 0
        )
        return BatchJobView(
            id=job.id,
            mode=job.mode,
            status=job.status,
            total=len(job.message_ids),
            processed=processed,
            analyzed=job.analyzed,
            failed=job.failed,
            skipped=skipped,
            current=job.current,
            cloud=job.cloud,
            error_code=job.error_code,
            started_at=job.started_at,
            finished_at=job.finished_at,
        )

    def _prune_locked(self) -> None:
        """Conserva solo los últimos trabajos terminados para no crecer sin límite."""

        finished = [job for job in self._jobs.values() if job.status in FINISHED_STATUSES]
        if len(finished) <= self._history:
            return
        finished.sort(key=lambda item: item.started_at)
        for job in finished[: len(finished) - self._history]:
            self._jobs.pop(job.id, None)


__all__ = [
    "ACTIVE_STATUSES",
    "BatchAnalysisService",
    "BatchBusy",
    "BatchJobView",
    "FINISHED_STATUSES",
]
