"""Injection de dépendances.

Les routers reçoivent des services, jamais une session. C'est ce qui permet de
tester un service avec un faux repository sans démarrer FastAPI.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from app.repositories.db import SessionFactory
from app.repositories.pipeline_repository import PipelineRepository
from app.repositories.run_repository import RunRepository
from app.services.pipeline_service import PipelineService
from app.services.run_service import RunService


def get_session() -> Iterator[Session]:
    session = SessionFactory()
    try:
        yield session
    finally:
        session.close()


SessionDep = Annotated[Session, Depends(get_session)]


def get_pipeline_service(session: SessionDep) -> PipelineService:
    return PipelineService(PipelineRepository(session))


def get_run_service(session: SessionDep) -> RunService:
    return RunService(RunRepository(session), PipelineRepository(session))


PipelineServiceDep = Annotated[PipelineService, Depends(get_pipeline_service)]
RunServiceDep = Annotated[RunService, Depends(get_run_service)]
