"""Résolveur de destination : `config → factory dlt`.

Volontairement *pas* un miroir de `BaseSource`. dlt fournit déjà une
abstraction homogène de destination (`dlt.destinations.duckdb(...)`,
`.bigquery(...)`, ...) : toutes s'instancient avec des credentials et quelques
options. Construire une hiérarchie de classes par-dessus n'ajouterait aucun
comportement — seulement de l'indirection.

Une destination est donc décrite par une **donnée** (`DestinationSpec`) :
un libellé, un schéma d'options, et la fabrique dlt correspondante. C'est ce
qui rend la cible interchangeable : changer `destination.type` suffit.

Le jour où une cible exigera un comportement propre, on introduira une classe
pour *celle-là*. Pas avant, et pas par souci de symétrie.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

import dlt.destinations as dlt_destinations

from app.core.errors import UnknownDestinationType
from app.engine.config import DestinationConfig
from app.engine.options import OptionField, OptionSchema, validate_options
from app.engine.secrets import resolve_options

_LOADER_FILE_FORMATS = ("", "jsonl", "parquet", "csv", "insert_values")


@dataclass(frozen=True)
class DestinationSpec:
    """Description déclarative d'une cible."""

    type_name: str
    label: str
    description: str
    options: OptionSchema
    factory: Callable[[dict[str, Any]], Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "type": self.type_name,
            "label": self.label,
            "description": self.description,
            "options": [field.as_dict() for field in self.options],
        }


# -- fabriques ------------------------------------------------------------
# Chacune traduit un dict d'options validées en objet destination dlt.


def _duckdb(options: dict[str, Any]) -> Any:
    return dlt_destinations.duckdb(credentials=options.get("database_path") or None)


def _postgres(options: dict[str, Any]) -> Any:
    conn_str = options["connection_string"]
    if isinstance(conn_str, str) and conn_str.startswith("postgres") and "client_encoding" not in conn_str.lower():
        sep = "&" if "?" in conn_str else "?"
        conn_str = f"{conn_str}{sep}client_encoding=utf8"
    return dlt_destinations.postgres(credentials=conn_str)


def _bigquery(options: dict[str, Any]) -> Any:
    return dlt_destinations.bigquery(
        credentials={
            "project_id": options["project_id"],
            "private_key": options["private_key"],
            "client_email": options["client_email"],
        },
        location=options.get("location") or "US",
    )


def _snowflake(options: dict[str, Any]) -> Any:
    return dlt_destinations.snowflake(credentials=options["connection_string"])


def _filesystem(options: dict[str, Any]) -> Any:
    return dlt_destinations.filesystem(bucket_url=options["bucket_url"])


_SPECS: dict[str, DestinationSpec] = {
    spec.type_name: spec
    for spec in (
        DestinationSpec(
            type_name="duckdb",
            label="DuckDB",
            description="Cible locale. Référence en développement.",
            options=(
                OptionField(
                    name="database_path",
                    label="Fichier de base",
                    type="string",
                    help="Vide = fichier géré automatiquement par dlt.",
                    placeholder="./data/warehouse.duckdb",
                ),
            ),
            factory=_duckdb,
        ),
        DestinationSpec(
            type_name="postgres",
            label="PostgreSQL",
            description="Entrepôt Postgres.",
            options=(
                OptionField(
                    name="connection_string",
                    label="Chaîne de connexion",
                    type="string",
                    required=True,
                    secret=True,
                    placeholder="postgresql://user:${PG_PASSWORD}@host:5432/warehouse",
                ),
            ),
            factory=_postgres,
        ),
        DestinationSpec(
            type_name="bigquery",
            label="BigQuery",
            description="Entrepôt Google BigQuery.",
            options=(
                OptionField(name="project_id", label="Projet GCP", required=True),
                OptionField(
                    name="client_email", label="Compte de service", required=True
                ),
                OptionField(
                    name="private_key",
                    label="Clé privée",
                    type="text",
                    required=True,
                    secret=True,
                    placeholder="${GCP_PRIVATE_KEY}",
                ),
                OptionField(name="location", label="Localisation", default="US"),
            ),
            factory=_bigquery,
        ),
        DestinationSpec(
            type_name="snowflake",
            label="Snowflake",
            description="Entrepôt Snowflake.",
            options=(
                OptionField(
                    name="connection_string",
                    label="Chaîne de connexion",
                    type="string",
                    required=True,
                    secret=True,
                    placeholder="snowflake://user:${SNOWFLAKE_PASSWORD}@account/db/schema?warehouse=wh",
                ),
            ),
            factory=_snowflake,
        ),
        DestinationSpec(
            type_name="filesystem",
            label="Fichiers",
            description="Export vers S3, GCS ou disque local.",
            options=(
                OptionField(
                    name="bucket_url",
                    label="URL du bucket",
                    type="string",
                    required=True,
                    placeholder="s3://mon-bucket/warehouse/",
                ),
            ),
            factory=_filesystem,
        ),
    )
}

# Options communes à toutes les cibles — le « noyau commun » du contrat.
_SHARED_OPTIONS: OptionSchema = (
    OptionField(
        name="loader_file_format",
        label="Format de chargement",
        type="select",
        default="",
        choices=_LOADER_FILE_FORMATS,
        help="Vide = format par défaut de la destination.",
    ),
)


def get_destination_spec(type_name: str) -> DestinationSpec:
    try:
        return _SPECS[type_name]
    except KeyError:
        raise UnknownDestinationType(type_name, list(_SPECS)) from None


def destination_option_schema(type_name: str) -> OptionSchema:
    """Options spécifiques à la cible + options communes."""
    return get_destination_spec(type_name).options + _SHARED_OPTIONS


def available_destination_types() -> list[str]:
    return sorted(_SPECS)


def destination_catalog() -> list[dict[str, Any]]:
    """Catalogue consommé par le frontend, options communes incluses."""
    catalog = []
    for _, spec in sorted(_SPECS.items()):
        entry = spec.as_dict()
        entry["options"] += [field.as_dict() for field in _SHARED_OPTIONS]
        catalog.append(entry)
    return catalog


def validate_destination_options(config: DestinationConfig) -> dict[str, Any]:
    """Valide les options sans instancier la destination (NF6)."""
    return validate_options(destination_option_schema(config.type), config.options)


def resolve_destination(config: DestinationConfig) -> tuple[Any, dict[str, Any]]:
    """Retourne `(destination dlt, options de chargement)`.

    Les options de chargement sont séparées car elles se passent à `run()`, pas
    à la fabrique — encore une asymétrie avec les sources.
    """
    spec = get_destination_spec(config.type)
    validated = validate_destination_options(config)
    resolved = resolve_options(validated)

    load_options: dict[str, Any] = {}
    if resolved.get("loader_file_format"):
        load_options["loader_file_format"] = resolved["loader_file_format"]

    specific = {key: value for key, value in resolved.items() if key != "loader_file_format"}
    return spec.factory(specific), load_options
