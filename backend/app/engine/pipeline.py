"""GenericPipeline — la composition source + destination.

Le cœur du moteur, et le seul endroit où l'exécution est écrite. Un bug de
run se corrige ici, une fois, pour tous les pipelines.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

import dlt

from app.core.errors import PipelineExecutionError
from app.engine.config import PipelineConfig
from app.engine.destinations.resolver import resolve_destination
from app.engine.sources.base import BaseSource
from app.engine.sources.registry import get_source_class


@dataclass
class RunResult:
    """Issue d'une exécution, indépendante de dlt et du HTTP."""

    pipeline_name: str
    succeeded: bool
    started_at: float
    duration_seconds: float
    dataset_name: str
    destination_type: str
    tables: dict[str, int] = field(default_factory=dict)
    error: str | None = None

    @property
    def rows_loaded(self) -> int:
        return sum(self.tables.values())


class GenericPipeline:
    """Compose une source (via le registry) et une destination (via le résolveur)."""

    def __init__(self, config: PipelineConfig) -> None:
        self.config = config
        self._source: BaseSource | None = None

    # -- construction -------------------------------------------------------

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GenericPipeline:
        """Façade programmatique (F6) — même modèle que le YAML et l'interface."""
        return cls(PipelineConfig.model_validate(data))

    @property
    def source(self) -> BaseSource:
        """Instancie la source à la demande, une seule fois."""
        if self._source is None:
            source_cls = get_source_class(self.config.source.type)
            self._source = source_cls(
                options=self.config.source.options,
                hints=self.config.source.hints,
                adapters=getattr(self.config.source, "adapters", []),
            )
        return self._source

    def validate(self) -> None:
        """Valide toute la configuration sans rien exécuter (NF6).

        Appelée avant chaque écriture en base : une configuration invalide
        n'est jamais persistée.
        """
        self.source  # déclenche la validation des options de la source
        from app.engine.destinations.resolver import validate_destination_options

        validate_destination_options(self.config.destination)

    def test_connection(self) -> None:
        """Vérifie l'accès à la source. Lève ConnectionTestError sinon."""
        self.source.test_connection()

    # -- exécution ----------------------------------------------------------

    def run(self) -> RunResult:
        """Extract → Normalize → Load.

        Ne lève pas : un échec est un résultat (`succeeded=False`) pour que
        l'appelant puisse toujours historiser le run. Seule une erreur de
        *configuration* remonte, car elle est détectable avant exécution.
        """
        started_at = time.time()
        destination, load_options = resolve_destination(self.config.destination)

        pipeline = dlt.pipeline(
            pipeline_name=self.config.name,
            destination=destination,
            dataset_name=self.config.destination.dataset_name,
            progress=None,
        )

        try:
            # `build()` est dans le try : certains connecteurs ouvrent la
            # connexion dès la construction. Une source injoignable doit
            # produire un run en échec, historisable, pas une exception.
            pipeline.run(self.source.build(), **load_options)
        except Exception as exc:  # noqa: BLE001 — historisé, pas propagé
            return RunResult(
                pipeline_name=self.config.name,
                succeeded=False,
                started_at=started_at,
                duration_seconds=time.time() - started_at,
                dataset_name=self.config.destination.dataset_name,
                destination_type=self.config.destination.type,
                error=str(exc),
            )

        tables = _row_counts(pipeline)
        if not tables:
            tables = _loaded_duckdb_row_counts(pipeline, self.config)

        return RunResult(
            pipeline_name=self.config.name,
            succeeded=True,
            started_at=started_at,
            duration_seconds=time.time() - started_at,
            dataset_name=self.config.destination.dataset_name,
            destination_type=self.config.destination.type,
            tables=tables,
        )

    def run_or_raise(self) -> RunResult:
        """Variante stricte, pour les scripts et l'orchestrateur."""
        result = self.run()
        if not result.succeeded:
            raise PipelineExecutionError(result.error or "échec inconnu")
        return result


def _row_counts(pipeline: Any) -> dict[str, int]:
    """Nombre de lignes réellement chargées, par table.

    La donnée vient de la trace de normalisation, pas du LoadInfo : ce dernier
    ne porte que des *jobs*, dont le nombre n'a rien à voir avec le nombre de
    lignes. Les tables techniques `_dlt_*` sont écartées.

    Défensif à dessein : la forme de la trace peut évoluer d'une version de dlt
    à l'autre, et une métrique manquante ne doit jamais transformer un run
    réussi en échec.
    """
    try:
        counts = pipeline.last_trace.last_normalize_info.row_counts
    except Exception:  # noqa: BLE001
        return {}

    return {
        table: rows
        for table, rows in dict(counts).items()
        if not table.startswith("_dlt")
    }


def _loaded_duckdb_row_counts(pipeline: Any, config: PipelineConfig) -> dict[str, int]:
    """Compte les tables DuckDB si dlt a seulement rejoué un package en attente.

    Lorsqu'un run termine un package créé par un run précédent, dlt n'exécute
    pas de normalisation dans ce second run. ``row_counts`` est alors vide,
    alors que des données ont bien été chargées. Ce cas est fréquent après un
    redémarrage ou la reprise automatique d'un package.
    """
    if config.destination.type != "duckdb":
        return {}

    try:
        load_info = pipeline.last_trace.last_load_info
        if not load_info.loads_ids:
            return {}

        database_path = config.destination.options.get("database_path")
        table_names = _destination_table_names(config)
        if not database_path or not table_names:
            return {}

        import duckdb

        def identifier(value: str) -> str:
            return '"' + value.replace('"', '""') + '"'

        with duckdb.connect(str(database_path), read_only=True) as connection:
            return {
                table: int(
                    connection.execute(
                        f"SELECT count(*) FROM {identifier(config.destination.dataset_name)}.{identifier(table)}"
                    ).fetchone()[0]
                )
                for table in table_names
            }
    except Exception:  # noqa: BLE001 - un compteur ne doit jamais faire échouer le run
        return {}


def _destination_table_names(config: PipelineConfig) -> list[str]:
    """Noms de tables cible pour les sources dont le mapping est explicite."""
    options = config.source.options
    if config.source.type == "sql":
        return [str(table) for table in options.get("table_names", [])]
    if config.source.type == "filesystem" and options.get("table_name"):
        return [str(options["table_name"])]
    if config.source.type == "rest_api":
        return [str(endpoint).strip("/").split("/")[-1] for endpoint in options.get("endpoints", [])]
    return []
