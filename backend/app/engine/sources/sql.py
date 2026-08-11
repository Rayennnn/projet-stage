"""SQLSource — Postgres, MySQL, SQLite. Enveloppe `sql_database()`."""

from __future__ import annotations

from typing import Any

from dlt.extract.source import DltSource
from dlt.sources.sql_database import sql_database

from app.engine.options import OptionField, OptionSchema
from app.engine.sources.base import BaseSource, Discovery
from app.engine.sources.registry import register_source


@register_source
class SQLSource(BaseSource):
    type_name = "sql"
    label = "Base SQL"
    description = "Réplique des tables depuis Postgres, MySQL ou SQLite."

    supports_discovery = True
    discovery_target = "table_names"
    discovery_label = "Lister les tables"

    @classmethod
    def option_schema(cls) -> OptionSchema:
        return (
            OptionField(
                name="connection_string",
                label="Chaîne de connexion",
                type="string",
                required=True,
                secret=True,
                placeholder="postgresql://user:${PG_PASSWORD}@host:5432/base",
                help=(
                    "Format SQLAlchemy. Ne jamais écrire le mot de passe en "
                    "clair : utiliser une référence ${VARIABLE}."
                ),
            ),
            OptionField(
                name="schema",
                label="Schéma",
                type="string",
                help="Schéma à réfléchir. Vide = schéma par défaut.",
            ),
            OptionField(
                name="table_names",
                label="Tables",
                type="list",
                help="Liste de tables. Vide = toutes les tables du schéma.",
                placeholder="clients, commandes",
            ),
            OptionField(
                name="chunk_size",
                label="Taille de lot",
                type="integer",
                default=50_000,
                help="Nombre de lignes lues par itération.",
            ),
            OptionField(
                name="backend",
                label="Backend de lecture",
                type="select",
                default="sqlalchemy",
                choices=("sqlalchemy", "pyarrow", "pandas", "connectorx"),
                help="pyarrow est nettement plus rapide sur les gros volumes.",
            ),
            OptionField(
                name="reflection_level",
                label="Niveau de réflexion du schéma",
                type="select",
                default="full",
                choices=("minimal", "full", "full_with_precision"),
            ),
            OptionField(
                name="include_views",
                label="Inclure les vues",
                type="boolean",
                default=False,
            ),
        )

    def _build(self, options: dict[str, Any]) -> DltSource:
        kwargs: dict[str, Any] = {
            "credentials": options["connection_string"],
            "chunk_size": options.get("chunk_size", 50_000),
            "backend": options.get("backend", "sqlalchemy"),
            "reflection_level": options.get("reflection_level", "full"),
            "include_views": options.get("include_views", False),
        }
        # `schema=None` et `table_names=None` ont un sens pour dlt (tout
        # réfléchir), mais seulement si la clé est absente de l'appel.
        if options.get("schema"):
            kwargs["schema"] = options["schema"]
        if options.get("table_names"):
            kwargs["table_names"] = list(options["table_names"])

        return sql_database(**kwargs)

    def _check_connection(self, options: dict[str, Any]) -> None:
        """Ouvre réellement la connexion plutôt que de se fier au build.

        `sql_database()` diffère la réflexion : construire l'objet ne prouve
        pas que les credentials sont bons.
        """
        from sqlalchemy import create_engine, text

        engine = create_engine(options["connection_string"])
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        finally:
            engine.dispose()

    def _discover(self, options: dict[str, Any]) -> Discovery:
        """Réfléchit le schéma pour proposer les tables réellement présentes."""
        from sqlalchemy import create_engine, inspect

        engine = create_engine(options["connection_string"])
        try:
            inspector = inspect(engine)
            schema = options.get("schema") or None
            names = sorted(inspector.get_table_names(schema=schema))
            if options.get("include_views"):
                names = sorted(names + inspector.get_view_names(schema=schema))
        finally:
            engine.dispose()

        return Discovery(
            assets=names,
            target=self.discovery_target,
            note=f"{len(names)} table(s) dans {schema or 'le schéma par défaut'}.",
        )
