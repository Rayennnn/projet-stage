"""Accès base : moteur SQLAlchemy et fabrique de sessions."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.domain.models import Base

_settings = get_settings()

# `check_same_thread=False` : les runs s'exécutent dans un thread de fond,
# distinct de celui qui a servi la requête HTTP.
_connect_args = (
    {"check_same_thread": False} if _settings.database_url.startswith("sqlite") else {}
)

engine = create_engine(
    _settings.database_url,
    connect_args=_connect_args,
    pool_pre_ping=True,
    future=True,
)

SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def init_db() -> None:
    """Crée le schéma s'il n'existe pas.

    Suffisant pour ce stade ; une vraie mise en production passera par Alembic
    dès que le schéma devra évoluer sans perdre de données.
    """
    Base.metadata.create_all(bind=engine)


@contextmanager
def session_scope() -> Iterator[Session]:
    """Session transactionnelle, pour le code hors requête HTTP (runs de fond)."""
    session = SessionFactory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
