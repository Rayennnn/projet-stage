"""Test de validation humaine (Human-in-the-Loop) et persistance SQLite dans LangGraph."""

from __future__ import annotations

import sqlite3
from langgraph.checkpoint.sqlite import SqliteSaver

from app.services.nl_pipeline_service import NLPipelineService


def test_human_in_the_loop_interrupt_and_sqlite_checkpoint(monkeypatch) -> None:
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    checkpointer = SqliteSaver(conn)

    valid_extracted = {
        "name": "clients_sql",
        "description": "Pipeline clients",
        "source": {
            "type": "sql",
            "options": {"connection_string": "sqlite:///demo_source.db", "table_names": ["clients"]},
            "hints": {"write_disposition": "append"},
        },
        "destination": {"type": "duckdb", "dataset_name": "staging"},
    }

    service = NLPipelineService(api_key="test", checkpointer=checkpointer)
    monkeypatch.setattr(service, "_call_openrouter", lambda _: valid_extracted)

    thread_id = "test_hil_thread_1"

    # Premier passage : l'extraction et la validation se déroulent, puis le noeud human_approval déclenche l'interruption
    res1 = service.chat("Ingérer les clients SQLite vers DuckDB en mode append", thread_id=thread_id)

    # Vérification que le graphe est interrompu pour validation humaine
    assert "__interrupt__" in res1
    interrupt_info = res1["__interrupt__"][0].value
    assert interrupt_info["type"] == "human_approval_required"
    assert interrupt_info["pipeline"] == "clients_sql"

    # Deuxième passage : reprise avec approbation humaine (Command(resume="approve"))
    res2 = service.resume_approval(thread_id=thread_id, decision="approve")

    # Le graphe reprend son exécution et valide l'approbation
    assert res2.get("approval_required") is True
    assert res2.get("approved") is True
