"""Fixtures compartidas: cliente HTTP con base de datos SQLite en memoria."""

from __future__ import annotations

import os

# Debe establecerse antes de importar la app: todas las pruebas usan una BD
# aislada por test y nunca tocan el archivo mailbrain.db de la demo.
os.environ.setdefault("MAILBRAIN_DATABASE_URL", "sqlite:///:memory:")

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.web import deps


@pytest.fixture()
def client() -> TestClient:
    """Cliente con esquema, seed y singletons reiniciados para cada prueba."""

    deps.reset_demo_state()
    with TestClient(app) as test_client:
        yield test_client
    deps.reset_demo_state()
