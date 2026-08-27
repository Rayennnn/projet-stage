"""Tests de l'API : CRUD, validation, masquage des secrets, runs, YAML."""

from __future__ import annotations

import time


class TestCatalogue:
    def test_le_catalogue_decrit_les_types_et_leurs_options(self, client) -> None:
        catalog = client.get("/api/catalog").json()

        types = {entry["type"] for entry in catalog["sources"]}
        assert types == {"sql", "rest_api", "filesystem"}
        assert catalog["write_dispositions"] == ["append", "replace", "merge"]
        assert [item["value"] for item in catalog["load_strategies"]["append"]] == ["insert_only"]
        assert [item["value"] for item in catalog["load_strategies"]["merge"]] == [
            "delete_insert",
            "scd2",
            "upsert",
        ]
        assert [item["value"] for item in catalog["load_strategies"]["replace"]] == [
            "truncate_and_insert",
            "insert_from_staging",
            "staging_optimized",
        ]

        sql = next(e for e in catalog["sources"] if e["type"] == "sql")
        connection = next(o for o in sql["options"] if o["name"] == "connection_string")
        # Ces trois attributs suffisent au frontend pour rendre le champ :
        # c'est ce qui évite d'écrire un formulaire par connecteur (NF7).
        assert connection["required"] is True
        assert connection["secret"] is True
        assert connection["type"] == "string"

    def test_les_destinations_exposent_les_options_communes(self, client) -> None:
        catalog = client.get("/api/catalog").json()
        duckdb = next(e for e in catalog["destinations"] if e["type"] == "duckdb")
        assert "loader_file_format" in {o["name"] for o in duckdb["options"]}


class TestCrudPipelines:
    def test_creation_et_lecture(self, client, pipeline_payload: dict) -> None:
        created = client.post("/api/pipelines", json=pipeline_payload)
        assert created.status_code == 201, created.text

        pipeline_id = created.json()["id"]
        read = client.get(f"/api/pipelines/{pipeline_id}").json()
        assert read["name"] == "clients_vers_duckdb"
        assert read["config"]["source"]["type"] == "sql"

    def test_les_secrets_ne_ressortent_jamais(self, client, pipeline_payload: dict) -> None:
        """NF8 : saisissable, jamais réaffiché."""
        secret = pipeline_payload["source"]["options"]["connection_string"]
        created = client.post("/api/pipelines", json=pipeline_payload).json()

        options = created["config"]["source"]["options"]
        assert options["connection_string"] != secret
        assert secret not in client.get(f"/api/pipelines/{created['id']}").text

    def test_editer_sans_retoucher_le_secret_le_conserve(
        self, client, pipeline_payload: dict
    ) -> None:
        """Le formulaire renvoie le masque ; le mot de passe doit survivre."""
        created = client.post("/api/pipelines", json=pipeline_payload).json()
        pipeline_id = created["id"]

        edited = created["config"]  # contient le masque, pas le secret
        edited["description"] = "Description modifiée"

        updated = client.put(f"/api/pipelines/{pipeline_id}", json=edited)
        assert updated.status_code == 200, updated.text
        assert updated.json()["description"] == "Description modifiée"

        # Le pipeline reste exécutable : le secret n'a pas été écrasé.
        run = client.post(f"/api/pipelines/{pipeline_id}/runs")
        assert run.status_code == 202
        assert _wait_for(client, run.json()["id"])["status"] == "succeeded"

    def test_nom_en_double_rejete(self, client, pipeline_payload: dict) -> None:
        client.post("/api/pipelines", json=pipeline_payload)
        second = client.post("/api/pipelines", json=pipeline_payload)
        assert second.status_code == 409

    def test_configuration_invalide_annote_les_champs(
        self, client, pipeline_payload: dict
    ) -> None:
        del pipeline_payload["source"]["options"]["connection_string"]
        response = client.post("/api/pipelines", json=pipeline_payload)

        assert response.status_code == 422
        assert "connection_string" in response.json()["field_errors"]

    def test_type_de_source_inconnu(self, client, pipeline_payload: dict) -> None:
        pipeline_payload["source"]["type"] = "kafka"
        response = client.post("/api/pipelines", json=pipeline_payload)
        assert response.status_code == 422
        assert "kafka" in response.json()["detail"]

    def test_pipeline_absent(self, client) -> None:
        assert client.get("/api/pipelines/999").status_code == 404

    def test_suppression(self, client, pipeline_payload: dict) -> None:
        pipeline_id = client.post("/api/pipelines", json=pipeline_payload).json()["id"]
        assert client.delete(f"/api/pipelines/{pipeline_id}").status_code == 204
        assert client.get(f"/api/pipelines/{pipeline_id}").status_code == 404

    def test_liste_resumee(self, client, pipeline_payload: dict) -> None:
        client.post("/api/pipelines", json=pipeline_payload)
        rows = client.get("/api/pipelines").json()
        assert len(rows) == 1
        assert rows[0]["source_type"] == "sql"
        assert rows[0]["destination_type"] == "duckdb"
        assert rows[0]["last_run"] is None


class TestConnexion:
    def test_test_de_connexion_avant_enregistrement(
        self, client, pipeline_payload: dict
    ) -> None:
        response = client.post("/api/pipelines/test-connection", json=pipeline_payload)
        assert response.status_code == 200
        assert response.json()["ok"] is True

    def test_connexion_impossible_renvoie_un_message(
        self, client, pipeline_payload: dict
    ) -> None:
        pipeline_payload["source"]["options"]["connection_string"] = (
            "postgresql://x:y@127.0.0.1:1/absent"
        )
        body = client.post("/api/pipelines/test-connection", json=pipeline_payload).json()
        assert body["ok"] is False
        assert body["message"]


class TestRuns:
    def test_declenchement_et_historique(self, client, pipeline_payload: dict) -> None:
        pipeline_id = client.post("/api/pipelines", json=pipeline_payload).json()["id"]

        triggered = client.post(f"/api/pipelines/{pipeline_id}/runs")
        assert triggered.status_code == 202  # accepté, pas terminé

        run = _wait_for(client, triggered.json()["id"])
        assert run["status"] == "succeeded", run["error"]
        assert run["rows_loaded"] == 3
        assert run["tables"] == {"clients": 3}
        assert run["duration_seconds"] > 0

        history = client.get(f"/api/pipelines/{pipeline_id}/runs").json()
        assert len(history) == 1

    def test_le_dernier_run_apparait_dans_la_liste(
        self, client, pipeline_payload: dict
    ) -> None:
        pipeline_id = client.post("/api/pipelines", json=pipeline_payload).json()["id"]
        run_id = client.post(f"/api/pipelines/{pipeline_id}/runs").json()["id"]
        _wait_for(client, run_id)

        assert client.get("/api/pipelines").json()[0]["last_run"]["status"] == "succeeded"

    def test_un_echec_est_historise_et_non_perdu(
        self, client, pipeline_payload: dict
    ) -> None:
        pipeline_payload["source"]["options"]["table_names"] = ["table_absente"]
        pipeline_id = client.post("/api/pipelines", json=pipeline_payload).json()["id"]

        run_id = client.post(f"/api/pipelines/{pipeline_id}/runs").json()["id"]
        run = _wait_for(client, run_id)

        assert run["status"] == "failed"
        assert run["error"]

    def test_run_sur_pipeline_absent(self, client) -> None:
        assert client.post("/api/pipelines/999/runs").status_code == 404


class TestYaml:
    def test_export_import_conserve_les_pipelines(
        self, client, pipeline_payload: dict
    ) -> None:
        """F10 vue depuis l'API : les deux façades restent interchangeables."""
        client.post("/api/pipelines", json=pipeline_payload)

        exported = client.get("/api/pipelines/export/yaml").json()["content"]
        assert "clients_vers_duckdb" in exported

        reimported = client.post(
            "/api/pipelines/import/yaml", json={"content": exported}
        )
        assert reimported.status_code == 200
        assert [row["name"] for row in reimported.json()] == ["clients_vers_duckdb"]

    def test_import_invalide_ne_touche_pas_le_referentiel(
        self, client, pipeline_payload: dict
    ) -> None:
        client.post("/api/pipelines", json=pipeline_payload)

        response = client.post(
            "/api/pipelines/import/yaml",
            json={"content": "pipelines:\n  - name: sans_source\n"},
        )

        assert response.status_code == 422
        # Le pipeline d'origine est intact : l'import est tout ou rien.
        assert len(client.get("/api/pipelines").json()) == 1


class TestNLPipelineApproval:
    """Tests d'intégration pour la route POST /nl-pipelines/approve (HIL)."""

    # Résultat simulé après une approbation : le graphe a terminé, plus d'interruption.
    # Le service retourne approved=True dans le dict mais __interrupt__ est absent.
    _APPROVED_RESULT = {
        "config": {
            "name": "clients_sql",
            "description": "Pipeline clients",
            "source": {
                "type": "sql",
                "options": {"connection_string": "sqlite:///demo.db", "table_names": ["clients"]},
                "hints": {"write_disposition": "append", "primary_key": [], "incremental": None},
            },
            "destination": {"type": "duckdb", "dataset_name": "staging", "options": {}},
        },
        "yaml": "name: clients_sql\n",
        "missing_fields": [],
        "questions": [],
        "validation_errors": {},
        "assistant_message": "Configuration approuvée.",
        "messages": [],
        "suggested_changes": [],
        # Le service retourne approved=True ; approval_required sera False (plus d'interrupt)
        "approved": True,
    }

    _REJECTED_RESULT = {
        "config": None,
        "yaml": None,
        "missing_fields": [],
        "questions": [],
        "validation_errors": {},
        "assistant_message": "Configuration rejetée.",
        "messages": [],
        "suggested_changes": [],
        "approved": False,
    }

    def test_approve_retourne_approved_true(self, client, monkeypatch) -> None:
        """POST /approve avec decision=approve doit renvoyer approved=True.

        Après approbation, le graphe a terminé son exécution :
        - approved = True
        - approval_required = False (plus d'interruption active)
        """
        monkeypatch.setattr(
            "app.services.nl_pipeline_service.NLPipelineService.resume_approval",
            lambda self, thread_id, decision: dict(TestNLPipelineApproval._APPROVED_RESULT),
        )

        response = client.post(
            "/api/nl-pipelines/approve",
            json={"thread_id": "test_thread", "decision": "approve"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["approved"] is True
        assert body["approval_required"] is False

    def test_reject_retourne_approved_false(self, client, monkeypatch) -> None:
        """POST /approve avec decision=reject doit renvoyer approved=False."""
        monkeypatch.setattr(
            "app.services.nl_pipeline_service.NLPipelineService.resume_approval",
            lambda self, thread_id, decision: TestNLPipelineApproval._REJECTED_RESULT,
        )

        response = client.post(
            "/api/nl-pipelines/approve",
            json={"thread_id": "test_thread", "decision": "reject"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["approved"] is False
        assert body["approval_required"] is False

    def test_decision_invalide_est_rejetee(self, client) -> None:
        """Une valeur de 'decision' hors des valeurs autorisées doit retourner 422."""
        response = client.post(
            "/api/nl-pipelines/approve",
            json={"thread_id": "test_thread", "decision": "maybe"},
        )
        assert response.status_code == 422

    def test_thread_id_trop_long_est_rejete(self, client) -> None:
        """Un thread_id de plus de 256 caractères doit retourner 422."""
        response = client.post(
            "/api/nl-pipelines/approve",
            json={"thread_id": "x" * 257, "decision": "approve"},
        )
        assert response.status_code == 422


def _wait_for(client, run_id: int, timeout: float = 60.0) -> dict:
    """Attend la fin d'un run déclenché en tâche de fond."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] in {"succeeded", "failed"}:
            return run
        time.sleep(0.2)
    raise AssertionError(f"Le run {run_id} n'est pas terminé après {timeout}s")
