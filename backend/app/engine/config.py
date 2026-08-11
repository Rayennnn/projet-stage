"""Modèle de configuration unique — exigence F10.

YAML, API Python et interface graphique sont trois façades sur *ces* objets.
C'est la garantie qu'un pipeline créé dans le formulaire est exportable en YAML
et inversement, sans qu'un second modèle divergent apparaisse.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

WriteDisposition = Literal["append", "replace", "merge"]

_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,62}$")


class IncrementalHint(BaseModel):
    """Chargement incrémental : d'où repartir et sur quelle colonne."""

    model_config = ConfigDict(extra="forbid")

    cursor_path: str = Field(description="Colonne ou chemin JSON servant de curseur")
    initial_value: str | None = Field(
        default=None, description="Valeur de départ au premier run"
    )


class SourceHints(BaseModel):
    """Hints portés par la source — jamais par la destination.

    Ce placement n'est pas arbitraire : dans dlt, `write_disposition`,
    `primary_key` et l'incrémental sont des propriétés des resources, donc de
    la source. C'est l'une des raisons pour lesquelles source et destination ne
    sont pas symétriques.
    """

    model_config = ConfigDict(extra="forbid")

    write_disposition: WriteDisposition = "append"
    primary_key: list[str] = Field(default_factory=list)
    incremental: IncrementalHint | None = None

    @field_validator("primary_key", mode="before")
    @classmethod
    def _normalize_primary_key(cls, value: Any) -> Any:
        if value is None:
            return []
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("incremental", mode="before")
    @classmethod
    def _normalize_incremental(cls, value: Any) -> Any:
        # L'IA renvoie parfois false au lieu de null quand l'incrémental est absent.
        if value is False or value is True or value == "":
            return None
        return value


class AdapterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = Field(description="Clé enregistrée dans ADAPTER_REGISTRY (ex: anonymize, filter)")
    params: dict[str, Any] = Field(default_factory=dict)


class SourceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = Field(description="Clé enregistrée dans SOURCE_REGISTRY")
    options: dict[str, Any] = Field(default_factory=dict)
    hints: SourceHints = Field(default_factory=SourceHints)
    adapters: list[AdapterConfig] = Field(default_factory=list)


class DestinationConfig(BaseModel):
    """La destination reste une *donnée de configuration*, pas une hiérarchie.

    C'est ce qui rend la cible interchangeable : passer de `duckdb` à
    `bigquery` ne touche pas la source.
    """

    model_config = ConfigDict(extra="forbid")

    type: str = Field(description="Clé connue du résolveur de destination")
    dataset_name: str = Field(description="Schéma / dataset cible")
    options: dict[str, Any] = Field(default_factory=dict)


class PipelineConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="Identifiant du pipeline, unique")
    description: str = ""
    source: SourceConfig
    destination: DestinationConfig

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        if not _NAME_PATTERN.match(value):
            raise ValueError(
                "doit commencer par une lettre minuscule et ne contenir que "
                "des minuscules, chiffres et underscores (2 à 63 caractères)"
            )
        return value
