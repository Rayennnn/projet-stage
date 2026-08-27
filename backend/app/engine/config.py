"""Modèle de configuration unique — exigence F10.

YAML, API Python et interface graphique sont trois façades sur *ces* objets.
C'est la garantie qu'un pipeline créé dans le formulaire est exportable en YAML
et inversement, sans qu'un second modèle divergent apparaisse.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

WriteDisposition = Literal["append", "replace", "merge"]

AppendLoadStrategy = Literal["insert_only"]
MergeLoadStrategy = Literal["delete_insert", "scd2", "upsert"]
ReplaceLoadStrategy = Literal["truncate_and_insert", "insert_from_staging", "staging_optimized"]
LoadStrategy = AppendLoadStrategy | MergeLoadStrategy | ReplaceLoadStrategy

_LOAD_STRATEGY_BY_DISPOSITION: dict[WriteDisposition, tuple[str, ...]] = {
    "append": ("insert_only",),
    "merge": ("delete_insert", "scd2", "upsert"),
    "replace": ("truncate_and_insert", "insert_from_staging", "staging_optimized"),
}

_STRATEGY_TO_DISPOSITION: dict[str, WriteDisposition] = {
    "insert_only": "append",
    "delete_insert": "merge",
    "scd2": "merge",
    "upsert": "merge",
    "truncate_and_insert": "replace",
    "insert_from_staging": "replace",
    "staging_optimized": "replace",
}

_DEFAULT_LOAD_STRATEGY: dict[WriteDisposition, LoadStrategy] = {
    "append": "insert_only",
    "merge": "delete_insert",
    "replace": "truncate_and_insert",
}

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

    write_disposition: WriteDisposition = Field(
        default="append",
        description="Mode d'écriture dlt : append, merge ou replace. Jamais un sous-type.",
    )
    load_strategy: LoadStrategy = Field(
        default="insert_only",
        description=(
            "Sous-type de chargement. Complète write_disposition, ne le remplace pas "
            "(ex. replace + truncate_and_insert)."
        ),
    )
    primary_key: list[str] = Field(default_factory=list)
    incremental: IncrementalHint | None = None

    @model_validator(mode="before")
    @classmethod
    def _split_fused_disposition(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        disposition, strategy = split_write_disposition_and_strategy(
            data.get("write_disposition"),
            data.get("load_strategy"),
        )
        data = dict(data)
        data["write_disposition"] = disposition
        if strategy:
            data["load_strategy"] = strategy
        return data

    @model_validator(mode="after")
    def _validate_load_strategy(self) -> SourceHints:
        allowed = _LOAD_STRATEGY_BY_DISPOSITION.get(self.write_disposition, ())
        if self.load_strategy not in allowed:
            object.__setattr__(self, "load_strategy", _DEFAULT_LOAD_STRATEGY[self.write_disposition])
        return self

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


def split_write_disposition_and_strategy(
    write_disposition: Any,
    load_strategy: Any = None,
) -> tuple[WriteDisposition, LoadStrategy | None]:
    """Sépare mode d'écriture et sous-type si le LLM les a fusionnés.

    Exemples :
    - write_disposition="truncate_and_insert" → ("replace", "truncate_and_insert")
    - write_disposition={"disposition": "replace", "strategy": "truncate-and-insert"}
      → ("replace", "truncate_and_insert")
    """
    if isinstance(write_disposition, dict):
        disposition = write_disposition.get("disposition") or write_disposition.get("write_disposition")
        strategy = write_disposition.get("strategy") or write_disposition.get("load_strategy")
        if isinstance(strategy, str):
            strategy = strategy.replace("-", "_")
        if disposition in _LOAD_STRATEGY_BY_DISPOSITION:
            return disposition, strategy or load_strategy
        write_disposition = disposition

    if isinstance(write_disposition, str):
        normalized = write_disposition.replace("-", "_")
        if normalized in _STRATEGY_TO_DISPOSITION:
            return _STRATEGY_TO_DISPOSITION[normalized], normalized

    if isinstance(load_strategy, str):
        load_strategy = load_strategy.replace("-", "_")

    if write_disposition in _LOAD_STRATEGY_BY_DISPOSITION:
        return write_disposition, load_strategy
    return "append", load_strategy


def dlt_write_disposition(hints: SourceHints) -> str | dict[str, str]:
    """Traduit les deux champs YAML vers le hint dlt (runtime uniquement).

    Le YAML conserve toujours :
      write_disposition: replace
      load_strategy: truncate_and_insert
    dlt attend un seul objet ``write_disposition`` au moment du run.
    """
    if hints.write_disposition == "append":
        return "append"
    strategy = str(hints.load_strategy).replace("_", "-")
    if hints.write_disposition == "merge":
        if strategy == "upsert" or strategy not in ("delete-insert", "scd2"):
            strategy = "delete-insert"
    return {"disposition": hints.write_disposition, "strategy": strategy}
