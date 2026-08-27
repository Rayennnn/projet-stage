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

    def _resolve_connection_string(self, conn_str: str) -> str:
        from app.engine.secrets import resolve_value

        resolved = resolve_value(conn_str)
        if isinstance(resolved, str) and resolved.startswith("postgres") and "client_encoding" not in resolved.lower():
            sep = "&" if "?" in resolved else "?"
            resolved = f"{resolved}{sep}client_encoding=utf8"
        return resolved

    def _build(self, options: dict[str, Any]) -> DltSource:
        conn_str = self._resolve_connection_string(options["connection_string"])
        kwargs: dict[str, Any] = {
            "credentials": conn_str,
            "chunk_size": options.get("chunk_size", 50_000),
            "backend": options.get("backend", "sqlalchemy"),
            "reflection_level": options.get("reflection_level", "full"),
            "include_views": options.get("include_views", False),
        }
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
        from app.core.errors import ConfigError

        conn_str = self._resolve_connection_string(options["connection_string"])
        engine = create_engine(conn_str)
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except ConfigError:
            raise
        except Exception as exc:  # noqa: BLE001
            err_msg = str(exc)
            if "UnicodeDecodeError" in err_msg or "codec can't decode" in err_msg or "invalid continuation byte" in err_msg:
                raise ConfigError(
                    "Échec de connexion SQL (erreur d'authentification ou d'encodage du serveur). "
                    "Vérifiez les identifiants et le mot de passe dans la chaîne de connexion."
                ) from exc
            raise ConfigError(f"Échec de connexion SQL : {exc}") from exc
        finally:
            engine.dispose()

    def _discover(self, options: dict[str, Any]) -> Discovery:
        """Réfléchit le schéma pour proposer les tables réellement présentes."""
        from sqlalchemy import create_engine, inspect
        from app.core.errors import ConfigError

        conn_str = self._resolve_connection_string(options["connection_string"])
        engine = create_engine(conn_str)
        try:
            inspector = inspect(engine)
            schema = options.get("schema") or None
            names = sorted(inspector.get_table_names(schema=schema))
            if options.get("include_views"):
                names = sorted(names + inspector.get_view_names(schema=schema))
        except ConfigError:
            raise
        except Exception as exc:  # noqa: BLE001
            err_msg = str(exc)
            if "UnicodeDecodeError" in err_msg or "codec can't decode" in err_msg or "invalid continuation byte" in err_msg:
                raise ConfigError(
                    "Échec de découverte des tables SQL (erreur d'authentification ou d'encodage). "
                    "Vérifiez les identifiants et le mot de passe."
                ) from exc
            raise ConfigError(f"Échec de découverte SQL : {exc}") from exc
        finally:
            engine.dispose()

        return Discovery(
            assets=names,
            target=self.discovery_target,
            note=f"{len(names)} table(s) dans {schema or 'le schéma par défaut'}.",
        )
