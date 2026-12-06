"""Validación del JSON de los proveedores contra ``EmailAnalysis``.

Solo se permite **un** reintento de reparación y los errores que se devuelven
están saneados: nunca se incluye el correo, el JSON crudo ni credenciales.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable

from pydantic import ValidationError

from app.ai.base import ProviderError
from app.schemas.ai import EmailAnalysis

_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", flags=re.IGNORECASE)


def _clean_raw(raw: str) -> str:
    text = (raw or "").strip()
    text = _FENCE.sub("", text).strip()
    first = text.find("{")
    last = text.rfind("}")
    if first >= 0 and last > first:
        return text[first : last + 1]
    return text


def _safe_validation_message(exc: ValidationError) -> str:
    parts: list[str] = []
    for item in exc.errors()[:6]:
        location = ".".join(str(piece) for piece in item.get("loc", ()) if piece != "extracted") or "root"
        parts.append(f"{location}:{item.get('type', 'invalid')}")
    return "; ".join(parts) or "validacion_invalida"


def _normalize(payload: object) -> object:
    if not isinstance(payload, dict):
        return payload
    data = dict(payload)
    category = data.get("category")
    if "category_raw" not in data and isinstance(category, str):
        data["category_raw"] = category
    data.setdefault("extracted", {})
    data.setdefault("actions", [])
    summary = data.get("summary")
    if isinstance(summary, str):
        data["summary"] = summary.strip()
    return data


def parse_analysis(
    raw: str,
    *,
    repair: Callable[[str], str] | None = None,
) -> tuple[EmailAnalysis, int]:
    """Parsea y valida. Devuelve ``(analysis, intentos)``.

    ``repair`` recibe un resumen seguro de errores y devuelve un nuevo texto
    crudo. Se invoca como máximo una vez.
    """

    attempts = 0
    current = raw
    while attempts < 2:
        attempts += 1
        try:
            payload = json.loads(_clean_raw(current))
        except (TypeError, ValueError):
            payload = None
        if payload is not None:
            try:
                analysis = EmailAnalysis.model_validate(_normalize(payload))
                if analysis.summary:
                    return analysis, attempts
                safe_errors = "resumen_vacio"
            except ValidationError as exc:
                safe_errors = _safe_validation_message(exc)
        else:
            safe_errors = "json_invalido"

        if attempts == 1 and repair is not None:
            try:
                current = repair(safe_errors)
            except Exception:
                raise ProviderError("INVALID_RESPONSE", "reparacion_fallida") from None
            continue
        break

    raise ProviderError("INVALID_RESPONSE", "esquema_invalido")


__all__ = ["parse_analysis"]
