"""Comprobación mínima de salud local (sin acceso a servicios externos)."""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter()


@router.get("/health", name="health", include_in_schema=False)
def health() -> dict[str, str]:
    return {"status": "ok", "phase": "7", "mode": "demo-local"}
