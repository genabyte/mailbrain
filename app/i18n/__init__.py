"""Catálogo de textos de la interfaz.

En Fase 1 solo existe ``es``. La estructura (catálogo por idioma + helper
``t()``) permite añadir más idiomas sin tocar las plantillas.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any

_LOCALE_DIR = Path(__file__).parent
_DEFAULT_LOCALE = "es"


@cache
def _catalog(locale: str) -> dict[str, str]:
    path = _LOCALE_DIR / f"{locale}.json"
    if not path.exists():
        path = _LOCALE_DIR / f"{_DEFAULT_LOCALE}.json"
    with path.open("r", encoding="utf-8") as handle:
        loaded: dict[str, str] = json.load(handle)
    return loaded


def t(key: str, locale: str = _DEFAULT_LOCALE, **kwargs: Any) -> str:
    """Devuelve el texto traducido; si falta, devuelve la propia clave."""

    value = _catalog(locale).get(key, key)
    if kwargs:
        try:
            return value.format(**kwargs)
        except (KeyError, ValueError):
            return value
    return value


def available_locales() -> list[str]:
    """Idiomas disponibles, usado solo por la configuración futura."""

    return sorted(path.stem for path in _LOCALE_DIR.glob("*.json"))


__all__ = ["available_locales", "t"]
