"""Déclenchement et suivi des runs."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Query, status

from app.api.deps import RunServiceDep
from app.api.schemas import RunRead
from app.services.run_service import RunService

router = APIRouter(tags=["runs"])


@router.post(
    "/pipelines/{pipeline_id}/runs",
    response_model=RunRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Déclencher un run",
)
def trigger_run(
    pipeline_id: int, background: BackgroundTasks, service: RunServiceDep
) -> RunRead:
    """Crée le run puis rend la main immédiatement (202).

    Un chargement peut durer plusieurs minutes : le faire dans la requête
    ferait expirer le client. Le frontend suit ensuite l'avancement en
    interrogeant `GET /runs/{id}`.
    """
    run = service.enqueue(pipeline_id)
    background.add_task(RunService.execute, run.id)
    return RunRead.model_validate(run)


@router.get(
    "/pipelines/{pipeline_id}/runs",
    response_model=list[RunRead],
    summary="Historique d'un pipeline",
)
def list_pipeline_runs(
    pipeline_id: int,
    service: RunServiceDep,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[RunRead]:
    return [
        RunRead.model_validate(run)
        for run in service.list_for_pipeline(pipeline_id, limit=limit)
    ]


@router.get("/runs", response_model=list[RunRead], summary="Runs récents")
def list_recent_runs(
    service: RunServiceDep, limit: int = Query(default=50, ge=1, le=200)
) -> list[RunRead]:
    return [RunRead.model_validate(run) for run in service.list_recent(limit=limit)]


@router.get("/runs/{run_id}", response_model=RunRead, summary="Détail d'un run")
def read_run(run_id: int, service: RunServiceDep) -> RunRead:
    return RunRead.model_validate(service.get(run_id))
