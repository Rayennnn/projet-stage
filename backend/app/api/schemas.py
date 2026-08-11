"""DTO de l'API.

Distincts des modèles du moteur : ils portent l'identifiant, les dates et les
secrets masqués. `PipelineConfig` reste le modèle de référence — les DTO
l'enveloppent, ils ne le dupliquent pas.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.domain.models import RunStatus
from app.engine.config import PipelineConfig


class PipelineCreate(PipelineConfig):
    """Création : exactement le modèle du moteur, rien de plus."""


class PipelineRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str
    config: dict[str, Any] = Field(description="Configuration, secrets masqués")
    created_at: datetime
    updated_at: datetime


class PipelineSummary(BaseModel):
    """Vue de liste — évite d'envoyer toute la configuration au tableau."""

    id: int
    name: str
    description: str
    source_type: str
    destination_type: str
    dataset_name: str
    updated_at: datetime
    last_run: "RunRead | None" = None


class RunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    pipeline_id: int
    status: RunStatus
    started_at: datetime
    finished_at: datetime | None
    duration_seconds: float | None
    rows_loaded: int
    tables: dict[str, int]
    error: str | None


class ConnectionTestResult(BaseModel):
    ok: bool
    message: str


class DiscoveryResult(BaseModel):
    """Ce que la source contient, et quelle option ça vient remplir."""

    assets: list[str]
    target: str | None = Field(
        default=None,
        description="Nom de l'option que ces éléments alimentent, si applicable",
    )
    note: str = ""


class EnvStatusRequest(BaseModel):
    names: list[str] = Field(description="Noms de variables d'environnement")


class SecretFinding(BaseModel):
    pipeline: str
    field: str
    level: str
    message: str


class YamlDocument(BaseModel):
    content: str = Field(description="Contenu de pipelines.yml")


class ErrorResponse(BaseModel):
    detail: str
    field_errors: dict[str, str] = Field(default_factory=dict)


PipelineSummary.model_rebuild()
