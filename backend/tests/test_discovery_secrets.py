"""Découverte du contenu d'une source, et contrôle des secrets."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.engine.pipeline import GenericPipeline
from app.engine.secrets import env_status, reference_name


class TestDiscovery:
    def test_les_tables_sql_sont_listees(self, pipeline_payload: dict) -> None:
        """Le fixture crée une table `clients` : elle doit ressortir."""
        discovery = GenericPipeline.from_dict(pipeline_payload).source.discover()

        assert discovery.assets == ["clients"]
        # `target` dit au formulaire quelle option ces noms remplissent.
        assert discovery.target == "table_names"

    def test_une_source_sans_decouverte_le_dit(self) -> None:
        from app.engine.sources.rest import RestAPISource

        discovery = RestAPISource(
            options={"base_url": "https://api.exemple.com/", "endpoints": ["x"]}
        ).discover()

        assert discovery.assets == []
        assert discovery.note

    def test_les_fichiers_correspondants_sont_listes(self, tmp_path: Path) -> None:
        from app.engine.sources.filesystem_source import FilesystemSource

        directory = tmp_path / "in"
        directory.mkdir()
        (directory / "a.csv").write_text("id\n1\n", encoding="utf-8")
        (directory / "b.csv").write_text("id\n2\n", encoding="utf-8")
        (directory / "note.txt").write_text("ignoré", encoding="utf-8")

        discovery = FilesystemSource(
            options={
                "bucket_url": directory.as_uri(),
                "file_format": "csv",
                "table_name": "t",
            }
        ).discover()

        assert len(discovery.assets) == 2
        # Aucune option à remplir : la découverte est ici informative.
        assert discovery.target is None

    def test_source_injoignable(self, pipeline_payload: dict) -> None:
        from app.core.errors import ConnectionTestError

        pipeline_payload["source"]["options"]["connection_string"] = (
            "postgresql://x:y@127.0.0.1:1/absent"
        )
        with pytest.raises(ConnectionTestError):
            GenericPipeline.from_dict(pipeline_payload).source.discover()


class TestEnvStatus:
    def test_reference_reconnue(self) -> None:
        assert reference_name("${PG_PASSWORD}") == "PG_PASSWORD"
        assert reference_name("motdepasse_en_clair") is None

    def test_statut_sans_divulguer_la_valeur(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEFINIE", "valeur-sensible")
        monkeypatch.delenv("ABSENTE", raising=False)

        status = env_status(["DEFINIE", "ABSENTE"])

        assert status == {"DEFINIE": True, "ABSENTE": False}
        # La valeur ne doit jamais transiter.
        assert "valeur-sensible" not in str(status)


class TestDiscoveryApi:
    def test_endpoint_de_decouverte(self, client, pipeline_payload: dict) -> None:
        response = client.post("/api/pipelines/discover", json=pipeline_payload)

        assert response.status_code == 200
        body = response.json()
        assert body["assets"] == ["clients"]
        assert body["target"] == "table_names"

    def test_endpoint_env_status(
        self, client, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MA_VAR", "x")
        response = client.post(
            "/api/catalog/env-status", json={"names": ["MA_VAR", "AUTRE_VAR"]}
        )
        assert response.json() == {"MA_VAR": True, "AUTRE_VAR": False}

    def test_le_catalogue_annonce_la_capacite_de_decouverte(self, client) -> None:
        catalog = client.get("/api/catalog").json()

        sql = next(e for e in catalog["sources"] if e["type"] == "sql")
        rest = next(e for e in catalog["sources"] if e["type"] == "rest_api")

        assert sql["discovery"]["supported"] is True
        assert sql["discovery"]["target"] == "table_names"
        assert rest["discovery"]["supported"] is False


class TestSecretAudit:
    def test_un_secret_en_clair_est_signale(
        self, client, pipeline_payload: dict
    ) -> None:
        """Il finirait dans l'export YAML : c'est ce qu'on veut voir venir."""
        client.post("/api/pipelines", json=pipeline_payload)

        findings = client.get("/api/pipelines/secrets/audit").json()

        assert any(
            f["field"] == "source.connection_string" and f["level"] == "warning"
            for f in findings
        )

    def test_une_reference_non_definie_est_une_erreur(
        self, client, pipeline_payload: dict, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("SECRET_ABSENT", raising=False)
        pipeline_payload["source"]["options"]["connection_string"] = (
            "${SECRET_ABSENT}"
        )
        client.post("/api/pipelines", json=pipeline_payload)

        findings = client.get("/api/pipelines/secrets/audit").json()

        assert any(f["level"] == "error" and "SECRET_ABSENT" in f["message"] for f in findings)

    def test_une_reference_definie_ne_declenche_rien(
        self, client, pipeline_payload: dict, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("SECRET_PRESENT", "sqlite:///demo.db")
        pipeline_payload["source"]["options"]["connection_string"] = (
            "${SECRET_PRESENT}"
        )
        client.post("/api/pipelines", json=pipeline_payload)

        findings = client.get("/api/pipelines/secrets/audit").json()

        assert findings == []
