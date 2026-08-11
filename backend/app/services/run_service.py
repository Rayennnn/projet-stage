"""Service d'exécution et d'historisation des runs.

Un run est déclenché par l'API mais exécuté hors du cycle requête/réponse : un
chargement dure des minutes, une requête HTTP ne doit pas les attendre. L'appel
crée donc un run en base et retourne immédiatement son identifiant ; le
frontend suit l'avancement par polling.

Limite assumée à ce stade : l'exécution vit dans le processus API. Le jour où
plusieurs workers seront nécessaires, c'est ce fichier — et lui seul — qui
basculera vers une file (Celery, RQ, ou l'orchestrateur retenu).
"""

from __future__ import annotations

from datetime import timezone

from app.core.errors import NotFoundError
from app.domain.models import RunRecord, RunStatus, utcnow
from app.engine.config import PipelineConfig
from app.engine.pipeline import GenericPipeline, RunResult
from app.repositories.db import session_scope
from app.repositories.pipeline_repository import PipelineRepository
from app.repositories.run_repository import RunRepository


class RunService:
    def __init__(self, runs: RunRepository, pipelines: PipelineRepository) -> None:
        self._runs = runs
        self._pipelines = pipelines

    # -- lecture ------------------------------------------------------------

    def get(self, run_id: int) -> RunRecord:
        record = self._runs.get(run_id)
        if record is None:
            raise NotFoundError("Run", run_id)
        return record

    def list_for_pipeline(self, pipeline_id: int, limit: int = 50) -> list[RunRecord]:
        return self._runs.list_for_pipeline(pipeline_id, limit=limit)

    def list_recent(self, limit: int = 50) -> list[RunRecord]:
        return self._runs.list_recent(limit=limit)

    # -- déclenchement ------------------------------------------------------

    def enqueue(self, pipeline_id: int) -> RunRecord:
        """Crée le run en base et retourne aussitôt.

        L'exécution proprement dite est confiée à `execute` par la couche API
        (BackgroundTasks).
        """
        pipeline = self._pipelines.get(pipeline_id)
        if pipeline is None:
            raise NotFoundError("Pipeline", pipeline_id)
        return self._runs.create(pipeline_id, status=RunStatus.PENDING)

    @staticmethod
    def execute(run_id: int) -> None:
        """Exécute le run dans sa propre session.

        Fonction statique et session dédiée à dessein : elle tourne dans un
        thread de fond, où la session de la requête HTTP n'existe plus.
        """
        with session_scope() as session:
            runs = RunRepository(session)
            pipelines = PipelineRepository(session)

            run = runs.get(run_id)
            if run is None:
                return

            pipeline_record = pipelines.get(run.pipeline_id)
            if pipeline_record is None:
                RunService._mark_failed(runs, run, "Pipeline supprimé avant l'exécution.")
                return

            run.status = RunStatus.RUNNING
            run.started_at = utcnow()
            runs.save(run)

            try:
                config = PipelineConfig.model_validate(pipeline_record.config)
                result = GenericPipeline(config).run()
            except Exception as exc:  # noqa: BLE001 — config devenue invalide
                RunService._mark_failed(runs, run, str(exc))
                return

            RunService._apply_result(runs, run, result)

    # -- interne ------------------------------------------------------------

    @staticmethod
    def _apply_result(runs: RunRepository, run: RunRecord, result: RunResult) -> None:
        run.status = RunStatus.SUCCEEDED if result.succeeded else RunStatus.FAILED
        run.finished_at = utcnow()
        run.duration_seconds = result.duration_seconds
        run.tables = result.tables
        run.rows_loaded = result.rows_loaded
        run.error = result.error
        runs.save(run)

    @staticmethod
    def _mark_failed(runs: RunRepository, run: RunRecord, message: str) -> None:
        finished = utcnow()
        started = run.started_at
        if started is not None and started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)

        run.status = RunStatus.FAILED
        run.finished_at = finished
        run.duration_seconds = (finished - started).total_seconds() if started else 0.0
        run.error = message
        runs.save(run)
