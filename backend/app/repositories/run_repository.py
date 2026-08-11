"""Repository de l'historique des runs (observabilité, NF3)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.models import RunRecord, RunStatus


class RunRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, run_id: int) -> RunRecord | None:
        return self._session.get(RunRecord, run_id)

    def list_for_pipeline(self, pipeline_id: int, limit: int = 50) -> list[RunRecord]:
        statement = (
            select(RunRecord)
            .where(RunRecord.pipeline_id == pipeline_id)
            .order_by(RunRecord.started_at.desc())
            .limit(limit)
        )
        return list(self._session.scalars(statement))

    def list_recent(self, limit: int = 50) -> list[RunRecord]:
        statement = (
            select(RunRecord).order_by(RunRecord.started_at.desc()).limit(limit)
        )
        return list(self._session.scalars(statement))

    def create(self, pipeline_id: int, status: RunStatus = RunStatus.PENDING) -> RunRecord:
        record = RunRecord(pipeline_id=pipeline_id, status=status)
        self._session.add(record)
        self._session.commit()
        self._session.refresh(record)
        return record

    def save(self, record: RunRecord) -> RunRecord:
        self._session.commit()
        self._session.refresh(record)
        return record
