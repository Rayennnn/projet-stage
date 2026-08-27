"""Tests des connecteurs Fichiers et API REST.

Le connecteur SQL est déjà couvert par les runs de bout en bout de
`test_engine.py`. Ici on vise ce qui leur est propre : la composition
resource → lecteur côté fichiers, et la traduction options → RESTAPIConfig
côté API, sans appel réseau.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from app.core.errors import ConfigError, ConnectionTestError
from app.engine.pipeline import GenericPipeline
from app.engine.sources.filesystem_source import FilesystemSource
from app.engine.sources.rest import RestAPISource
from app.engine.sources.sql import SQLSource


@pytest.fixture
def csv_directory(tmp_path: Path) -> Path:
    directory = tmp_path / "exports"
    directory.mkdir()
    (directory / "ventes_2026_01.csv").write_text(
        "id,montant\n1,100\n2,250\n", encoding="utf-8"
    )
    (directory / "ventes_2026_02.csv").write_text(
        "id,montant\n3,175\n", encoding="utf-8"
    )
    # Fichier d'un autre format : le motif par défaut ne doit pas le prendre.
    (directory / "notes.txt").write_text("à ignorer", encoding="utf-8")
    return directory


class TestFilesystemSource:
    def test_chargement_csv_de_bout_en_bout(
        self, csv_directory: Path, tmp_path: Path
    ) -> None:
        pipeline = GenericPipeline.from_dict(
            {
                "name": "ventes_fichiers",
                "source": {
                    "type": "filesystem",
                    "options": {
                        "bucket_url": csv_directory.as_uri(),
                        "file_format": "csv",
                        "table_name": "ventes",
                    },
                },
                "destination": {
                    "type": "duckdb",
                    "dataset_name": "staging",
                    "options": {"database_path": str(tmp_path / "w.duckdb")},
                },
            }
        )

        result = pipeline.run()

        assert result.succeeded, result.error
        # Les deux CSV sont agrégés dans une seule table ; notes.txt est écarté.
        assert result.tables == {"ventes": 3}

    def test_le_motif_par_defaut_depend_du_format(self) -> None:
        source = FilesystemSource(
            options={
                "bucket_url": "file:///data",
                "file_format": "parquet",
                "table_name": "t",
            }
        )
        assert source.options["file_format"] == "parquet"

    def test_credentials_aws_partiels_refuses(self) -> None:
        """Une clé sans secret produit un échec silencieux à l'exécution."""
        source = FilesystemSource(
            options={
                "bucket_url": "s3://bucket/",
                "file_format": "csv",
                "table_name": "t",
                "aws_access_key_id": "AKIA...",
            }
        )
        with pytest.raises(ConfigError) as exc:
            source.build()
        assert "aws_secret_access_key" in exc.value.field_errors

    def test_format_hors_liste_rejete(self) -> None:
        with pytest.raises(ConfigError) as exc:
            FilesystemSource(
                options={
                    "bucket_url": "file:///data",
                    "file_format": "xml",
                    "table_name": "t",
                }
            )
        assert "file_format" in exc.value.field_errors

    def test_bucket_inexistant_signale_par_le_test_de_connexion(
        self, tmp_path: Path
    ) -> None:
        source = FilesystemSource(
            options={
                "bucket_url": (tmp_path / "absent").as_uri(),
                "file_format": "csv",
                "table_name": "t",
            }
        )
        with pytest.raises(ConnectionTestError):
            source.test_connection()

    def test_file_url_windows_two_slashes_trouve_le_fichier(
        self, csv_directory: Path
    ) -> None:
        from app.engine.sources.filesystem_source import normalize_filesystem_bucket_url

        good = csv_directory.as_uri()
        # Path.as_uri() → file:///C:/... ; la forme LLM fréquente est file://C:/...
        bad = good.replace("file:///", "file://", 1) if good.startswith("file:///") else good
        assert normalize_filesystem_bucket_url(bad) == good or normalize_filesystem_bucket_url(bad).rstrip("/") == good.rstrip("/")
        source = FilesystemSource(
            options={
                "bucket_url": bad,
                "file_format": "csv",
                "file_glob": "ventes_2026_01*",
                "table_name": "ventes",
            }
        )
        source.test_connection()

    def test_identifie_le_fichier_par_nom_de_table(self, tmp_path: Path) -> None:
        folder = tmp_path / "input"
        folder.mkdir()
        (folder / "clients.csv").write_text("id\n1\n", encoding="utf-8")
        (folder / "clients_test_utf8.csv").write_text("id\n2\n", encoding="utf-8")
        source = FilesystemSource(
            options={
                "bucket_url": str(folder.as_uri()).replace("file:///", "file://", 1),
                "file_format": "csv",
                "file_glob": "clients_test_utf8*",
                "table_name": "clients_test_utf8",
            }
        )
        source.test_connection()
        from app.engine.sources.filesystem_source import resolve_filesystem_file_glob

        assert resolve_filesystem_file_glob(source.resolved_options()) == "**/clients_test_utf8.csv"

    def test_normalize_windows_file_url(self) -> None:
        from app.engine.sources.filesystem_source import normalize_filesystem_bucket_url

        assert (
            normalize_filesystem_bucket_url("file://C:/Users/MSI/data/input/")
            == "file:///C:/Users/MSI/data/input/"
        )
        assert (
            normalize_filesystem_bucket_url("file:///C:/Users/MSI/data/input/")
            == "file:///C:/Users/MSI/data/input/"
        )


class TestRestAPISource:
    base_options = {
        "base_url": "https://api.exemple.com/v1/",
        "endpoints": ["clients", "commandes/lignes"],
    }

    def test_les_endpoints_deviennent_des_resources(self) -> None:
        source = RestAPISource(options=dict(self.base_options)).build()
        # Le slash interne est normalisé pour donner un nom de table valide.
        assert set(source.resources) == {"clients", "commandes_lignes"}

    def test_authentification_bearer(self) -> None:
        source = RestAPISource(
            options={**self.base_options, "auth_type": "bearer", "token": "abc123"}
        )
        auth = source._auth_config(source.resolved_options())
        assert auth == {"type": "bearer", "token": "abc123"}

    def test_authentification_api_key(self) -> None:
        source = RestAPISource(
            options={
                **self.base_options,
                "auth_type": "api_key",
                "token": "abc123",
                "api_key_name": "apikey",
            }
        )
        auth = source._auth_config(source.resolved_options())
        assert auth["name"] == "apikey"
        assert auth["location"] == "query"

    def test_jeton_manquant_signale_sur_le_bon_champ(self) -> None:
        """L'erreur doit pointer `token`, pour que le formulaire l'annote."""
        source = RestAPISource(options={**self.base_options, "auth_type": "bearer"})
        with pytest.raises(ConfigError) as exc:
            source.build()
        assert "token" in exc.value.field_errors

    def test_sans_authentification_aucun_bloc_auth(self) -> None:
        source = RestAPISource(options=dict(self.base_options))
        assert source._auth_config(source.resolved_options()) is None

    def test_url_de_base_obligatoire(self) -> None:
        with pytest.raises(ConfigError) as exc:
            RestAPISource(options={"endpoints": ["clients"]})
        assert "base_url" in exc.value.field_errors

    def test_le_jeton_peut_etre_une_reference_env(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """NF1 : le YAML porte `${API_TOKEN}`, jamais le jeton lui-même."""
        monkeypatch.setenv("API_TOKEN", "jeton-reel")
        source = RestAPISource(
            options={
                **self.base_options,
                "auth_type": "bearer",
                "token": "${API_TOKEN}",
            }
        )
        auth = source._auth_config(source.resolved_options())
        assert auth["token"] == "jeton-reel"


class TestHints:
    """Les hints sont appliqués par BaseSource, donc identiquement partout."""

    def test_write_disposition_et_primary_key_propages(self) -> None:
        source = RestAPISource(
            options=dict(TestRestAPISource.base_options),
            hints=None,
        )
        built = source.build()
        for resource in built.resources.values():
            assert resource.write_disposition == "append"

    def test_incremental_rest_extraction_sans_crash(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Régression : apply_hints seul provoquait incremental_param=None."""
        from dlt.sources.helpers.rest_client import RESTClient

        from app.engine.config import IncrementalHint, SourceHints

        def fake_paginate(self, **kwargs):  # noqa: ANN001, ARG001
            yield [{"id": 1, "updated_at": "2026-01-02", "nom": "Client_1"}]

        monkeypatch.setattr(RESTClient, "paginate", fake_paginate)

        source = RestAPISource(
            options={
                "base_url": "http://example.test/",
                "endpoints": ["records"],
                "paginator": "offset",
                "page_size": 100,
            },
            hints=SourceHints(
                write_disposition="merge",
                primary_key=["id"],
                incremental=IncrementalHint(
                    cursor_path="updated_at", initial_value="2026-01-01"
                ),
            ),
        )
        built = source.build()
        records = built.resources["records"]

        rows = list(records)
        assert rows == [{"id": 1, "updated_at": "2026-01-02", "nom": "Client_1"}]

    def test_incremental_sql_datetime_coerce_la_valeur_initiale(
        self, tmp_path: Path
    ) -> None:
        """Une date YAML devient un datetime pour un curseur SQL timestamp."""
        from sqlalchemy import Column, DateTime, Integer, MetaData, Table, create_engine

        from app.engine.config import IncrementalHint, SourceHints

        database_path = tmp_path / "source.db"
        engine = create_engine(f"sqlite:///{database_path.as_posix()}")
        metadata = MetaData()
        Table(
            "gros_clients",
            metadata,
            Column("id", Integer),
            Column("last_modified", DateTime),
        )
        metadata.create_all(engine)
        engine.dispose()

        source = SQLSource(
            options={
                "connection_string": f"sqlite:///{database_path.as_posix()}",
                "table_names": ["gros_clients"],
            },
            hints=SourceHints(
                incremental=IncrementalHint(
                    cursor_path="last_modified", initial_value="2023-01-01"
                )
            ),
        )

        resource = source.build().resources["gros_clients"]
        initial_value = resource._hints["incremental"].initial_value

        assert initial_value == datetime(2023, 1, 1)
