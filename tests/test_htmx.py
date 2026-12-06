"""Regresión: los atributos HTMX deben usar la sintaxis de la v2."""

from __future__ import annotations

import re
from pathlib import Path

_TEMPLATES = Path(__file__).resolve().parents[1] / "app" / "web" / "templates"
# En HTMX v2 los selectores extendidos van con espacio: ``find button``.
# La forma con paréntesis (``find('button')``) se pasa a querySelectorAll y
# provoca un SyntaxError al enviar cualquier formulario.
_LEGACY_SELECTOR = re.compile(r"\b(?:find|closest|next|previous)\s*\(")
_HX_ATTR = re.compile(r'\bhx-[a-z-]+="([^"]*)"')


def _html_files() -> list[Path]:
    return sorted(_TEMPLATES.rglob("*.html"))


def test_no_legacy_extended_selectors_in_templates() -> None:
    offenders: list[str] = []
    for path in _html_files():
        text = path.read_text(encoding="utf-8")
        for match in _LEGACY_SELECTOR.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            offenders.append(f"{path.name}:{line}: {match.group(0)}")
    assert not offenders, f"Selectores HTMX antiguos: {offenders}"


def test_hx_attributes_have_valid_selector_values() -> None:
    checked = 0
    for path in _html_files():
        for value in _HX_ATTR.findall(path.read_text(encoding="utf-8")):
            assert "(" not in value, f"{path.name}: valor HTMX inválido {value!r}"
            assert value.strip(), f"{path.name}: valor HTMX vacío"
            checked += 1
    assert checked >= 30


def test_disabled_elements_are_scoped_to_their_button() -> None:
    values: set[str] = set()
    for path in _html_files():
        for value in re.findall(r'\bhx-disabled-elt="([^"]*)"', path.read_text(encoding="utf-8")):
            values.add(value)
    assert values == {"find button", "this"}, values
