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
            # Nettoyage des packages en attente d'un run précédent échoué :
            if hasattr(pipeline, "abort_packages"):
                pipeline.abort_packages()
            else:
                pipeline.drop_pending_packages()

            pipeline.run(self.source.build(), **load_options)
        except Exception as exc:  # noqa: BLE001 — historisé, pas propagé
            err_msg = str(exc)
            healed = False

            # Auto-healing 1 : UnboundColumnException ou NOT NULL constraint sur primary_key
            if ("UnboundColumnException" in err_msg or "NOT NULL constraint failed" in err_msg) and self.config.source.type == "filesystem":
                try:
                    if hasattr(pipeline, "abort_packages"):
                        pipeline.abort_packages()
                    bucket_url = self.config.source.options.get("bucket_url", "")
                    file_glob = self.config.source.options.get("file_glob")
                    encoding = self.config.source.options.get("encoding", "utf-8")
                    delimiter = self.config.source.options.get("delimiter")

                    from app.engine.encoding_detector import inspect_csv_headers
                    detected_sep, headers = inspect_csv_headers(bucket_url, file_glob, encoding=encoding, delimiter=delimiter)

                    if detected_sep and self.config.source.options.get("delimiter") != detected_sep:
                        self.config.source.options["delimiter"] = detected_sep

                    current_pks = self.config.source.hints.primary_key
                    valid_pks = [pk for pk in current_pks if any(pk.lower() == h.lower() for h in headers)]

                    if valid_pks:
                        self.config.source.hints.primary_key = valid_pks
                    else:
                        matched_pk = next((h for h in headers if any(term in h.lower() for term in ("id", "code", "num"))), None)
                        if matched_pk:
                            self.config.source.hints.primary_key = [matched_pk]
                        else:
                            self.config.source.hints.write_disposition = "replace"
                            self.config.source.hints.load_strategy = "truncate_and_insert"
                            self.config.source.hints.primary_key = []

                    self._source = None  # Force re-instantiation of source with updated hints

                    try:
                        pipeline.drop()
                    except Exception:  # noqa: BLE001
                        pass

                    pipeline.run(self.source.build(), **load_options)
                    healed = True
                    exc = None
                except Exception as heal_exc:  # noqa: BLE001
                    exc = heal_exc

            # Auto-healing 2 : Error tokenizing data (délimiteur CSV incorrect)
            elif "Error tokenizing data" in err_msg and self.config.source.type == "filesystem":
                try:
                    if hasattr(pipeline, "abort_packages"):
                        pipeline.abort_packages()
                    bucket_url = self.config.source.options.get("bucket_url", "")
                    file_glob = self.config.source.options.get("file_glob")
                    encoding = self.config.source.options.get("encoding", "utf-8")

                    from app.engine.encoding_detector import detect_csv_delimiter
                    sep = detect_csv_delimiter(bucket_url, file_glob, encoding=encoding)
                    self.config.source.options["delimiter"] = sep
                    self._source = None  # Force re-instantiation

                    pipeline.run(self.source.build(), **load_options)
                    healed = True
                    exc = None
                except Exception as heal_exc:  # noqa: BLE001
                    exc = heal_exc

            # Auto-healing 3 : UnicodeDecodeError ou step=sync
            elif any(term in err_msg for term in ("UnicodeDecodeError", "can't decode byte", "codec can't decode", "invalid continuation byte", "step=sync", "step=`sync`")) and not healed:
                try:
                    if hasattr(pipeline, "abort_packages"):
                        pipeline.abort_packages()
                    if self.config.source.type == "filesystem":
                        bucket_url = self.config.source.options.get("bucket_url", "")
                        file_glob = self.config.source.options.get("file_glob")
                        from app.engine.encoding_detector import detect_file_encoding

                        enc = detect_file_encoding(bucket_url, file_glob)
                        if enc:
                            self.config.source.options["encoding"] = enc
                    self._source = None  # Force re-instantiation
                    try:
                        pipeline.drop()
                    except Exception:  # noqa: BLE001
                        pass
                    pipeline.run(self.source.build(), **load_options)
                    healed = True
                    exc = None
                except Exception as retry_exc:  # noqa: BLE001
                    exc = retry_exc

            if exc is not None:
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
        if not tables or sum(tables.values()) == 0:
            tables = _loaded_destination_row_counts(pipeline, self.config)

        # Avertissement si 0 lignes chargées (table source probablement vide)
        warning = None
        if not tables or sum(tables.values()) == 0:
            table_names = _destination_table_names(self.config)
            table_list = ", ".join(table_names) if table_names else "inconnue(s)"
            warning = (
                f"Le pipeline s'est exécuté sans erreur mais aucune ligne n'a été chargée. "
                f"La table source ({table_list}) est probablement vide. "
                f"Vérifiez que des données existent dans la source avant de relancer."
            )

        return RunResult(
            pipeline_name=self.config.name,
            succeeded=True,
            started_at=started_at,
            duration_seconds=time.time() - started_at,
            dataset_name=self.config.destination.dataset_name,
            destination_type=self.config.destination.type,
            tables=tables,
            error=warning,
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


def _loaded_destination_row_counts(pipeline: Any, config: PipelineConfig) -> dict[str, int]:
    """Compte les tables dans la destination (DuckDB ou PostgreSQL) si dlt n'a pas retourné de row_counts."""
    dest_type = config.destination.type
    table_names = _destination_table_names(config)
    if not table_names:
        return {}

    def identifier(value: str) -> str:
        return '"' + value.replace('"', '""') + '"'

    # DuckDB
    if dest_type == "duckdb":
        try:
            database_path = config.destination.options.get("database_path")
            if not database_path:
                return {}
            import duckdb

            with duckdb.connect(str(database_path), read_only=True) as connection:
                counts = {}
                dataset = config.destination.dataset_name or "public"
                for table in table_names:
                    try:
                        res = connection.execute(
                            f"SELECT count(*) FROM {identifier(dataset)}.{identifier(table)}"
                        ).fetchone()
                        if res:
                            counts[table] = int(res[0])
                    except Exception:  # noqa: BLE001
                        pass
                return counts
        except Exception:  # noqa: BLE001
            return {}

    # PostgreSQL
    if dest_type == "postgres":
        try:
            conn_str = config.destination.options.get("connection_string")
            if not conn_str:
                return {}
            from app.engine.secrets import resolve_value
            from sqlalchemy import create_engine, text

            resolved_conn = resolve_value(conn_str)
            if isinstance(resolved_conn, str) and resolved_conn.startswith("postgres") and "client_encoding" not in resolved_conn.lower():
                sep = "&" if "?" in resolved_conn else "?"
                resolved_conn = f"{resolved_conn}{sep}client_encoding=utf8"

            engine = create_engine(resolved_conn)
            counts = {}
            dataset = config.destination.dataset_name or "public"
            with engine.connect() as connection:
                for table in table_names:
                    try:
                        res = connection.execute(
                            text(f"SELECT count(*) FROM {identifier(dataset)}.{identifier(table)}")
                        ).fetchone()
                        if res:
                            counts[table] = int(res[0])
                    except Exception:  # noqa: BLE001
                        pass
            engine.dispose()
            return counts
        except Exception:  # noqa: BLE001
            return {}

    return {}


# Alias de compatibilité pour les tests unitaires
_loaded_duckdb_row_counts = _loaded_destination_row_counts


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
