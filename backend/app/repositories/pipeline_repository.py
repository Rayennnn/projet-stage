"""Repository des pipelines.

Seule couche qui connaît SQLAlchemy. Les services manipulent des entités, pas
des requêtes — ce qui permet de remplacer le stockage (fichier YAML versionné,
Postgres, autre) sans toucher à la logique métier.
"""

from __future__ import annotations

from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.models import PipelineRecord


class PipelineRepositoryProtocol(Protocol):
    def list(self) -> list[PipelineRecord]: ...
    def get(self, pipeline_id: int) -> PipelineRecord | None: ...
    def get_by_name(self, name: str) -> PipelineRecord | None: ...
    def add(self, record: PipelineRecord) -> PipelineRecord: ...
    def update(self, record: PipelineRecord) -> PipelineRecord: ...
    def delete(self, record: PipelineRecord) -> None: ...


class PipelineRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def list(self) -> list[PipelineRecord]:
        statement = select(PipelineRecord).order_by(PipelineRecord.name)
        return list(self._session.scalars(statement))

    def get(self, pipeline_id: int) -> PipelineRecord | None:
        return self._session.get(PipelineRecord, pipeline_id)

    def get_by_name(self, name: str) -> PipelineRecord | None:
        statement = select(PipelineRecord).where(PipelineRecord.name == name)
        return self._session.scalars(statement).first()

    def add(self, record: PipelineRecord) -> PipelineRecord:
        self._session.add(record)
        self._session.commit()
        self._session.refresh(record)
        return record

    def update(self, record: PipelineRecord) -> PipelineRecord:
        self._session.commit()
        self._session.refresh(record)
        return record

    def delete(self, record: PipelineRecord) -> None:
        self._session.delete(record)
        self._session.commit()

    def replace_all(self, records: list[dict[str, Any]]) -> list[PipelineRecord]:
        """Remplace tout le référentiel — utilisé par l'import YAML.

        Opération volontairement atomique : un import partiel laisserait le
        référentiel dans un état que ni le YAML ni l'interface ne décrivent.
        """
        for existing in self.list():
            self._session.delete(existing)
        self._session.flush()

        created = [
            PipelineRecord(
                name=item["name"],
                description=item.get("description", ""),
                config=item,
            )
            for item in records
        ]
        self._session.add_all(created)
        self._session.commit()
        return created
