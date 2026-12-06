"""Pruebas del catálogo de textos y del helper ``t()``."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.i18n import available_locales, t

_SETTINGS_AI_KEY = re.compile(r"settings\.ai\.[A-Za-z0-9_.]+")
_SETTINGS_MAIL_KEY = re.compile(r"settings\.mail\.[A-Za-z0-9_.]+")
_PAGES = (
    "/dashboard",
    "/inbox",
    "/messages/MSG-1039",
    "/categories",
    "/activity",
    "/settings",
    "/preflight",
)


def test_known_key() -> None:
    assert t("app.name") == "MailBrain"


def test_placeholder_formatting() -> None:
    assert t("inbox.selected", count=3) == "3 seleccionados"
    assert t("quota.used", used=75, limit=100) == "75 / 100 análisis utilizados este mes"


def test_missing_key_falls_back_to_key() -> None:
    assert t("clave.inexistente") == "clave.inexistente"


def test_bad_placeholders_return_raw_value() -> None:
    assert t("inbox.selected", incorrecto=1) == "{count} seleccionados"


def test_spanish_catalog_is_discovered() -> None:
    assert "es" in available_locales()


def test_all_referenced_settings_ai_keys_are_resolved(client: TestClient) -> None:
    """Ninguna etiqueta/botón debe mostrar la clave interna sin traducir."""

    app_root = Path(__file__).resolve().parents[1] / "app"
    catalog = json.loads((app_root / "i18n" / "es.json").read_text(encoding="utf-8"))
    referenced: set[str] = set()
    for path in app_root.rglob("*"):
        if path.suffix not in {".py", ".html"}:
            continue
        referenced.update(_SETTINGS_AI_KEY.findall(path.read_text(encoding="utf-8")))

    assert referenced, "no se han encontrado referencias a claves settings.ai.*"
    for key in sorted(referenced):
        assert key in catalog, f"falta la clave {key} en es.json"
        assert catalog[key] != key, f"la clave {key} no está traducida"
        assert key not in catalog[key], f"la traducción de {key} contiene la clave"

    for path in _PAGES:
        response = client.get(path)
        assert response.status_code == 200
        assert "settings.ai." not in response.text, f"clave sin resolver en {path}"

    client.get("/settings")
    token = client.cookies.get("mailbrain_csrf")
    assert token
    partial = client.post(
        "/settings/provider/test",
        headers={"X-CSRF-Token": token},
        data={"provider_id": "mock"},
    )
    assert partial.status_code == 200
    assert "settings.ai." not in partial.text


def test_all_referenced_settings_mail_keys_are_resolved(client: TestClient) -> None:
    """Las claves estáticas de correo deben estar traducidas y sin fugas."""

    app_root = Path(__file__).resolve().parents[1] / "app"
    catalog = json.loads((app_root / "i18n" / "es.json").read_text(encoding="utf-8"))
    referenced: set[str] = set()
    for path in app_root.rglob("*"):
        if path.suffix not in {".py", ".html"}:
            continue
        referenced.update(_SETTINGS_MAIL_KEY.findall(path.read_text(encoding="utf-8")))

    # Los prefijos dinámicos (p. ej. ``settings.mail.test.``) se construyen con
    # un código normalizado; se validan por separado en el render de la respuesta.
    static_keys = {key for key in referenced if not key.endswith(".")}
    assert static_keys
    for key in sorted(static_keys):
        assert key in catalog, f"falta la clave {key} en es.json"
        assert catalog[key] != key, f"la clave {key} no está traducida"
        assert key not in catalog[key], f"la traducción de {key} contiene la clave"

    for path in _PAGES:
        response = client.get(path)
        assert response.status_code == 200
        assert "settings.mail." not in response.text, f"clave sin resolver en {path}"

    client.get("/settings")
    token = client.cookies.get("mailbrain_csrf")
    assert token
    partial = client.post("/settings/mail/test", headers={"X-CSRF-Token": token})
    assert partial.status_code == 200
    assert "settings.mail." not in partial.text


@pytest.mark.parametrize("key", [
    "settings.ai.source.env",
    "settings.ai.source.db",
    "settings.ai.source.none",
])
def test_provider_source_labels_come_from_catalog(key: str) -> None:
    assert t(key) != key


@pytest.mark.parametrize("key", [
    "activity.event.api_key",
    "activity.event.consent_granted",
    "activity.event.consent_revoked",
    "nav.preflight",
    "preflight.title",
    "preflight.check.python",
    "preflight.check.database",
    "preflight.check.schema",
    "preflight.check.migrations",
    "preflight.check.crypto",
    "preflight.check.ollama",
    "preflight.check.model",
    "preflight.check.graph",
    "preflight.check.openai",
    "preflight.check.security",
    "preflight.status.ok",
    "preflight.status.optional",
    "preflight.status.missing",
])
def test_phase7_keys_are_translated(key: str) -> None:
    assert t(key) != key
    assert not key.startswith(t(key))


def test_spanish_catalog_has_no_duplicate_keys() -> None:
    app_root = Path(__file__).resolve().parents[1] / "app"
    text = (app_root / "i18n" / "es.json").read_text(encoding="utf-8")
    keys = re.findall(r'^\s*"([^"]+)"\s*:', text, flags=re.MULTILINE)
    assert len(keys) == len(set(keys)), "hay claves duplicadas en es.json"
