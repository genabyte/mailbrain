"""Persistencia del historial de análisis."""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Category, Message, MessageAnalysis, utcnow
from app.domain.enums import AIProviderKind, Priority
from app.domain.enums import Category as CategoryEnum
from app.schemas.ai import (
    AnalysisResult,
    DetectedAction,
    EmailAnalysis,
    ExtractedData,
)
from app.services.message_service import MessageNotFound


def new_analysis_id() -> str:
    return f"AN-{uuid4().hex[:16]}"


class AnalysisRepository:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def save(
        self, message_id: str, result: AnalysisResult, *, session: Session | None = None
    ) -> str:
        """Guarda un análisis nuevo y lo marca como vigente en el mensaje.

        Si se pasa una sesión, la operación queda dentro de la transacción del
        llamador (la usada por la cuota para hacer análisis + evento + consumo
        atómicos) y no hace ``commit``.
        """

        if session is not None:
            return self._save_on_session(session, message_id, result)
        with self._sessions() as own_session:
            analysis_id = self._save_on_session(own_session, message_id, result)
            own_session.commit()
            return analysis_id

    @staticmethod
    def _save_on_session(session: Session, message_id: str, result: AnalysisResult) -> str:
        message = session.get(Message, message_id)
        if message is None:
            raise MessageNotFound(message_id)

        slug = result.analysis.category.value
        category = session.scalar(select(Category).where(Category.slug == slug))
        if category is None:
            category = session.scalar(select(Category).where(Category.slug == "otros"))

        usage: dict[str, int] = {}
        if result.input_tokens is not None:
            usage["input_tokens"] = result.input_tokens
        if result.output_tokens is not None:
            usage["output_tokens"] = result.output_tokens

        analysis = MessageAnalysis(
            id=new_analysis_id(),
            message_id=message_id,
            status="analyzed",
            provider_id=result.provider.value,
            is_cloud=result.is_cloud,
            model_name=result.model,
            prompt_version=result.prompt_version,
            summary=result.analysis.summary,
            category_id=category.id if category is not None else None,
            category_raw=result.analysis.category_raw,
            priority=result.analysis.priority.value,
            extracted_json=result.analysis.extracted.model_dump(mode="json"),
            actions_json=[item.model_dump(mode="json") for item in result.analysis.actions],
            external_usage_json=usage,
            duration_ms=result.duration_ms,
            created_at=utcnow(),
        )
        session.add(analysis)
        session.flush()

        message.current_analysis_id = analysis.id
        message.analysis_status = "analyzed"
        message.category_id = category.id if category is not None else message.category_id
        message.priority = result.analysis.priority.value
        message.is_cloud = result.is_cloud
        message.updated_at = utcnow()
        return analysis.id

    def history(self, message_id: str) -> list[MessageAnalysis]:
        with self._sessions() as session:
            return list(
                session.scalars(
                    select(MessageAnalysis)
                    .where(MessageAnalysis.message_id == message_id)
                    .order_by(MessageAnalysis.created_at.desc())
                )
            )


def result_from_row(row: MessageAnalysis | None) -> AnalysisResult | None:
    """Reconstruye el resultado canónico de un análisis ya persistido."""

    if row is None or row.status != "analyzed" or not row.summary:
        return None
    try:
        provider = AIProviderKind(row.provider_id)
    except ValueError:
        provider = AIProviderKind.MOCK
    category_raw = row.category_raw or (row.category.slug if row.category else CategoryEnum.OTROS.value)
    try:
        category = CategoryEnum(category_raw)
    except ValueError:
        category = CategoryEnum.OTROS
    priority = (
        Priority(row.priority) if row.priority in Priority._value2member_map_ else Priority.MEDIA
    )
    usage = {
        key: int(value)
        for key, value in (row.external_usage_json or {}).items()
        if isinstance(value, int)
    }
    return AnalysisResult(
        analysis=EmailAnalysis(
            summary=row.summary,
            category=category,
            category_raw=category_raw,
            priority=priority,
            extracted=ExtractedData.model_validate(row.extracted_json or {}),
            actions=[DetectedAction.model_validate(item) for item in row.actions_json or []],
        ),
        provider=provider,
        model=row.model_name or "",
        prompt_version=row.prompt_version or "",
        is_cloud=bool(row.is_cloud),
        duration_ms=row.duration_ms or 0,
        input_tokens=usage.get("input_tokens"),
        output_tokens=usage.get("output_tokens"),
        external_usage=usage,
    )


__all__ = ["AnalysisRepository", "new_analysis_id", "result_from_row"]
