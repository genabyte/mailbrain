"""Prueba real de `alembic upgrade head` y `downgrade base` sobre SQLite."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def alembic(db_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["MAILBRAIN_DATABASE_URL"] = f"sqlite:///{db_path.resolve().as_posix()}"
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )


def tables(db_path: Path) -> set[str]:
    with sqlite3.connect(db_path) as connection:
        return {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }


def test_upgrade_and_downgrade_roundtrip(tmp_path: Path) -> None:
    db_path = tmp_path / "migration.db"
    expected = {
        "activity_events",
        "app_settings",
        "attachments",
        "categories",
        "consent_events",
        "mail_accounts",
        "message_analyses",
        "messages",
        "oauth_tokens",
        "provider_secrets",
        "quota_events",
        "quota_usage",
        "sync_runs",
    }

    alembic(db_path, "upgrade", "head")
    after_upgrade = tables(db_path)
    assert expected <= after_upgrade
    assert "messages_fts" in after_upgrade

    with sqlite3.connect(db_path) as connection:
        indexes = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='index'")
        }
    # SQLite materializa UNIQUE como índice automático; el resto son índices
    # explícitos definidos en el modelo.
    assert "sqlite_autoindex_messages_1" in indexes
    assert any(name.startswith("ix_messages_") for name in indexes)

    alembic(db_path, "downgrade", "base")
    assert "messages" not in tables(db_path)
    assert "messages_fts" not in tables(db_path)

    alembic(db_path, "upgrade", "head")
    assert expected <= tables(db_path)
