"""Tests du moteur : registry, résolveur, validation, hints, exécution.

Le moteur est la seule partie qui doit être couverte (NF5) : un pipeline
déclaré en YAML n'a pas à l'être, puisqu'il ne contient pas de code.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.errors import ConfigError, UnknownDestinationType, UnknownSourceType
from app.engine.destinations.resolver import (
    available_destination_types,
    resolve_destination,
)
from app.engine.config import DestinationConfig, PipelineConfig
from app.engine.loader import dump_pipelines, parse_pipelines
from app.engine.options import OptionField, mask_secrets, merge_secrets, validate_options
from app.engine.pipeline import GenericPipeline, _loaded_duckdb_row_counts
from app.engine.sources.registry import available_source_types, get_source_class


class TestRegistry:
    def test_les_trois_sources_v1_sont_enregistrees(self) -> None:
        assert set(available_source_types()) == {"sql", "rest_api", "filesystem"}

    def test_type_inconnu_donne_un_message_utile(self) -> None:
        with pytest.raises(UnknownSourceType) as exc:
            get_source_class("kafka")
        # Le message liste les types valides : c'est ce qui rend l'erreur
        # actionnable dans le formulaire comme en CLI.
        assert "sql" in str(exc.value)

    def test_enregistrer_un_connecteur_le_rend_disponible(self) -> None:
        """Le cœur de la promesse d'extensibilité (F7)."""
        from app.engine.sources.base import BaseSource
        from app.engine.sources.registry import register_source, source_catalog

        class KafkaSource(BaseSource):
            type_name = "kafka_test"
            label = "Kafka"

            @classmethod
            def option_schema(cls):
                return (OptionField(name="brokers", label="Brokers", required=True),)

            def _build(self, options):  # pragma: no cover - non exécuté
                raise NotImplementedError

        register_source(KafkaSource)
        try:
            assert get_source_class("kafka_test") is KafkaSource
            # ... et il apparaît dans le catalogue, donc dans l'interface,
            # sans qu'une ligne de frontend ait changé.
            assert any(entry["type"] == "kafka_test" for entry in source_catalog())
        finally:
            from app.engine.sources.registry import _REGISTRY

            _REGISTRY.pop("kafka_test", None)


class TestDestinationResolver:
    def test_les_cibles_attendues_sont_disponibles(self) -> None:
        assert {"duckdb", "postgres", "bigquery", "snowflake"} <= set(
            available_destination_types()
        )

    def test_type_inconnu(self) -> None:
        with pytest.raises(UnknownDestinationType):
            resolve_destination(
                DestinationConfig(type="oracle", dataset_name="x", options={})
            )

    def test_resolution_duckdb(self, tmp_path: Path) -> None:
        destination, load_options = resolve_destination(
            DestinationConfig(
                type="duckdb",
                dataset_name="staging",
                options={"database_path": str(tmp_path / "w.duckdb")},
            )
        )
        assert destination is not None
        assert load_options == {}

    def test_loader_file_format_va_dans_les_options_de_run(self) -> None:
        """Cette option se passe à run(), pas à la fabrique — d'où la séparation."""
        _, load_options = resolve_destination(
            DestinationConfig(
                type="duckdb",
                dataset_name="staging",
                options={"loader_file_format": "parquet"},
            )
        )
        assert load_options == {"loader_file_format": "parquet"}

    def test_option_obligatoire_manquante(self) -> None:
        with pytest.raises(ConfigError) as exc:
            resolve_destination(
                DestinationConfig(type="postgres", dataset_name="x", options={})
            )
        assert "connection_string" in exc.value.field_errors


class TestOptionValidation:
    schema = (
        OptionField(name="host", label="Hôte", required=True),
        OptionField(name="port", label="Port", type="integer", default=5432),
        OptionField(name="ssl", label="SSL", type="boolean", default=False),
        OptionField(name="tables", label="Tables", type="list"),
        OptionField(name="password", label="Mot de passe", secret=True),
    )

    def test_les_defauts_sont_appliques(self) -> None:
        cleaned = validate_options(self.schema, {"host": "db"})
        assert cleaned == {"host": "db", "port": 5432, "ssl": False}

    def test_toutes_les_erreurs_remontent_ensemble(self) -> None:
        """Un formulaire doit pouvoir annoter tous ses champs d'un coup."""
        with pytest.raises(ConfigError) as exc:
            validate_options(self.schema, {"port": "abc", "inconnu": 1})

        assert set(exc.value.field_errors) == {"host", "port", "inconnu"}

    def test_conversion_depuis_le_formulaire(self) -> None:
        cleaned = validate_options(
            self.schema, {"host": "db", "port": "6543", "ssl": "true", "tables": "a, b"}
        )
        assert cleaned["port"] == 6543
        assert cleaned["ssl"] is True
        assert cleaned["tables"] == ["a", "b"]

    def test_les_secrets_sont_masques_en_sortie(self) -> None:
        masked = mask_secrets(self.schema, {"host": "db", "password": "s3cret"})
        assert masked["host"] == "db"
        assert "s3cret" not in masked["password"]

    def test_editer_sans_ressaisir_le_secret_ne_l_efface_pas(self) -> None:
        """Régression : le masque renvoyé par l'interface écrasait le mot de passe."""
        masked = mask_secrets(self.schema, {"host": "db", "password": "s3cret"})
        merged = merge_secrets(self.schema, masked, {"password": "s3cret"})
        assert merged["password"] == "s3cret"


class TestSecretResolution:
    def test_reference_env_resolue(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from app.engine.secrets import resolve_options

        monkeypatch.setenv("MA_BASE_PWD", "motdepasse")
        assert resolve_options({"pwd": "${MA_BASE_PWD}"}) == {"pwd": "motdepasse"}

    def test_variable_absente_echoue_clairement(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.engine.secrets import resolve_options

        monkeypatch.delenv("VAR_ABSENTE", raising=False)
        with pytest.raises(ConfigError, match="VAR_ABSENTE"):
            resolve_options({"pwd": "${VAR_ABSENTE}"})


class TestYamlRoundTrip:
    def test_export_puis_import_redonne_la_meme_config(
        self, pipeline_payload: dict
    ) -> None:
        """Exigence F10 — sans cette égalité, YAML et interface divergeraient."""
        import yaml

        original = PipelineConfig.model_validate(pipeline_payload)
        restored = parse_pipelines(yaml.safe_load(dump_pipelines([original])))
        assert restored == [original]

    def test_noms_en_double_refuses(self, pipeline_payload: dict) -> None:
        with pytest.raises(ConfigError, match="double"):
            parse_pipelines({"pipelines": [pipeline_payload, dict(pipeline_payload)]})

    def test_cle_racine_manquante(self) -> None:
        with pytest.raises(ConfigError, match="pipelines"):
            parse_pipelines({"autre_chose": []})

    def test_nom_invalide_rejete(self, pipeline_payload: dict) -> None:
        pipeline_payload["name"] = "Mon Pipeline!"
        with pytest.raises(ConfigError):
            parse_pipelines({"pipelines": [pipeline_payload]})


class TestExecution:
    def test_reprise_package_duckdb_compte_les_lignes_chargees(self, tmp_path: Path) -> None:
        """Un package repris n'a pas de métrique de normalisation dlt."""
        import duckdb

        database_path = tmp_path / "warehouse.duckdb"
        with duckdb.connect(str(database_path)) as connection:
            connection.execute("CREATE SCHEMA staging")
            connection.execute("CREATE TABLE staging.clients AS SELECT * FROM range(3)")

        config = PipelineConfig.model_validate(
            {
                "name": "clients_reprise",
                "source": {
                    "type": "sql",
                    "options": {"connection_string": "sqlite:///source.db", "table_names": ["clients"]},
                },
                "destination": {
                    "type": "duckdb",
                    "dataset_name": "staging",
                    "options": {"database_path": str(database_path)},
                },
            }
        )

        class LoadInfo:
            loads_ids = ["load-repris"]

        class Trace:
            last_load_info = LoadInfo()

        class Pipeline:
            last_trace = Trace()

        assert _loaded_duckdb_row_counts(Pipeline(), config) == {"clients": 3}

    def test_run_de_bout_en_bout(self, pipeline_payload: dict) -> None:
        pipeline = GenericPipeline.from_dict(pipeline_payload)
        pipeline.validate()
        pipeline.test_connection()

        result = pipeline.run()

        assert result.succeeded, result.error
        assert result.tables == {"clients": 3}
        assert result.rows_loaded == 3

    def test_les_tables_techniques_dlt_sont_exclues(self, pipeline_payload: dict) -> None:
        result = GenericPipeline.from_dict(pipeline_payload).run()
        assert not any(name.startswith("_dlt") for name in result.tables)

    def test_changer_de_destination_ne_touche_pas_la_source(
        self, pipeline_payload: dict, tmp_path: Path
    ) -> None:
        """La cible est interchangeable par configuration — objectif O6."""
        source_before = PipelineConfig.model_validate(pipeline_payload).source

        pipeline_payload["destination"] = {
            "type": "filesystem",
            "dataset_name": "staging",
            "options": {"bucket_url": (tmp_path / "export").as_uri()},
        }
        pipeline = GenericPipeline.from_dict(pipeline_payload)
        pipeline.validate()

        assert pipeline.config.source == source_before
        assert pipeline.run().succeeded

    def test_un_echec_est_un_resultat_pas_une_exception(
        self, pipeline_payload: dict
    ) -> None:
        """Un run raté doit rester historisable, donc ne pas remonter en exception."""
        pipeline_payload["source"]["options"]["connection_string"] = (
            "sqlite:///chemin/inexistant.db"
        )
        pipeline_payload["source"]["options"]["table_names"] = ["absente"]

        result = GenericPipeline.from_dict(pipeline_payload).run()

        assert result.succeeded is False
        assert result.error

    def test_configuration_invalide_echoue_avant_le_run(
        self, pipeline_payload: dict
    ) -> None:
        """NF6 : on échoue à la construction, pas au milieu du chargement."""
        del pipeline_payload["source"]["options"]["connection_string"]

        with pytest.raises(ConfigError) as exc:
            GenericPipeline.from_dict(pipeline_payload).validate()

        assert "connection_string" in exc.value.field_errors
