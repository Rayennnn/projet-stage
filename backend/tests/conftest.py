"""Fixtures partagées.

Chaque test tourne sur une base et un répertoire dlt jetables : aucun test ne
peut polluer le référentiel de développement.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest


@pytest.fixture
def sqlite_source(tmp_path: Path) -> str:
    """Petite base source, avec de quoi tester merge et incrémental."""
    db_path = tmp_path / "source.db"
    connection = sqlite3.connect(db_path)
    connection.execute(
        "CREATE TABLE clients (id INTEGER PRIMARY KEY, nom TEXT, maj TEXT)"
    )
    connection.executemany(
        "INSERT INTO clients VALUES (?, ?, ?)",
        [
            (1, "Alice", "2026-01-01"),
            (2, "Bob", "2026-02-01"),
            (3, "Chloé", "2026-03-01"),
        ],
    )
    connection.commit()
    connection.close()
    return f"sqlite:///{db_path.as_posix()}"


@pytest.fixture
def pipeline_payload(sqlite_source: str, tmp_path: Path) -> dict:
    return {
        "name": "clients_vers_duckdb",
        "description": "Réplication de démonstration",
        "source": {
            "type": "sql",
            "options": {
                "connection_string": sqlite_source,
                "table_names": ["clients"],
            },
            "hints": {"write_disposition": "merge", "primary_key": ["id"]},
        },
        "destination": {
            "type": "duckdb",
            "dataset_name": "staging",
            "options": {"database_path": str(tmp_path / "warehouse.duckdb")},
        },
    }


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator:
    """TestClient branché sur une base SQLite isolée."""
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.domain.models import Base
    from app.repositories import db as db_module

    engine = create_engine(
        f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(bind=engine)

    # `session_scope` lit SessionFactory sur le module à l'appel : les runs de
    # fond suivent donc le monkeypatch.
    monkeypatch.setattr(db_module, "engine", engine)
    monkeypatch.setattr(db_module, "SessionFactory", factory)

    from app.api.deps import get_session
    from app.main import app

    # En revanche `deps.py` a importé SessionFactory *par valeur* au chargement
    # du module. Sans cette surcharge, les requêtes HTTP taperaient dans la
    # base de développement et les tests se pollueraient entre eux.
    def _test_session() -> Iterator:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_session] = _test_session
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
