from __future__ import annotations

import pytest

from app.domain.write_disposition_advisor import (
    advise_write_disposition,
    is_strategy_followup,
    _STEP_QUESTIONS,
)
from app.engine.config import SourceHints, dlt_write_disposition


def test_asks_first_load_when_strategy_is_unknown() -> None:
    advice = advise_write_disposition(
        messages=[{"role": "user", "content": "Charge un CSV vers DuckDB"}],
    )
    assert advice.needs_question is True
    assert advice.step == "first_load"
    assert advice.question is not None


def test_immutable_logs_resolve_to_append() -> None:
    advice = advise_write_disposition(
        messages=[
            {"role": "user", "content": "Charge des logs immuables, première charge de la table"},
        ],
    )
    assert advice.needs_question is False
    assert advice.write_disposition == "append"
    assert advice.load_strategy == "insert_only"


def test_history_requirement_resolves_to_scd2() -> None:
    advice = advise_write_disposition(
        messages=[
            {
                "role": "user",
                "content": (
                    "Pas la première charge. Les lignes sont modifiables. "
                    "J'ai besoin de l'historique complet pour l'audit."
                ),
            }
        ],
    )
    assert advice.write_disposition == "merge"
    assert advice.load_strategy == "scd2"


def test_primary_key_without_updated_at_is_delete_insert() -> None:
    advice = advise_write_disposition(
        messages=[
            {
                "role": "user",
                "content": (
                    "Table déjà chargée, données modifiables, état actuel seulement, "
                    "clé primaire id, pas de colonne de modification."
                ),
            }
        ],
    )
    assert advice.write_disposition == "merge"
    assert advice.load_strategy == "delete_insert"


def test_upsert_when_updated_at_present() -> None:
    advice = advise_write_disposition(
        messages=[
            {
                "role": "user",
                "content": (
                    "Déjà chargé, lignes modifiables, pas d'historique, "
                    "clé primaire id, curseur updated_at."
                ),
            }
        ],
    )
    assert advice.write_disposition == "merge"
    assert advice.load_strategy == "upsert"
    assert advice.incremental_cursor == "updated_at"


def test_no_primary_key_small_volume_is_truncate() -> None:
    advice = advise_write_disposition(
        messages=[
            {
                "role": "user",
                "content": (
                    "Déjà chargé, données modifiables, état actuel, "
                    "pas de clé primaire, petit volume, indisponibilité OK."
                ),
            }
        ],
    )
    assert advice.write_disposition == "replace"
    assert advice.load_strategy == "truncate_and_insert"


def test_explicit_append_skips_tree() -> None:
    advice = advise_write_disposition(
        messages=[{"role": "user", "content": "Charge le CSV en mode append"}],
    )
    assert advice.needs_question is False
    assert advice.write_disposition == "append"
    assert advice.load_strategy == "insert_only"


def test_second_yes_advances_to_history_not_first_load() -> None:
    first = _STEP_QUESTIONS["first_load"]
    second = _STEP_QUESTIONS["mutable"]
    advice = advise_write_disposition(
        messages=[
            {"role": "user", "content": "Charge un CSV vers DuckDB"},
            {"role": "assistant", "content": first},
            {"role": "user", "content": "oui"},
            {"role": "assistant", "content": second},
            {"role": "user", "content": "oui"},
        ],
    )
    assert advice.needs_question is True
    assert advice.step == "history"
    assert advice.question == _STEP_QUESTIONS["history"]
    assert is_strategy_followup(
        [
            {"role": "user", "content": "Charge un CSV vers DuckDB"},
            {"role": "assistant", "content": first},
            {"role": "user", "content": "oui"},
            {"role": "assistant", "content": second},
            {"role": "user", "content": "oui"},
        ]
    )


def test_original_pipeline_prompt_skips_yes_no() -> None:
    from app.domain.write_disposition_advisor import original_pipeline_prompt

    assert (
        original_pipeline_prompt(
            [
                {"role": "user", "content": "Charge les CSV de file:///exports vers DuckDB"},
                {"role": "assistant", "content": _STEP_QUESTIONS["first_load"]},
                {"role": "user", "content": "oui"},
                {"role": "assistant", "content": _STEP_QUESTIONS["mutable"]},
                {"role": "user", "content": "oui"},
            ]
        )
        == "Charge les CSV de file:///exports vers DuckDB"
    )


def test_one_question_at_a_time_after_first_answer() -> None:
    advice = advise_write_disposition(
        messages=[
            {"role": "user", "content": "Charge une table SQL vers DuckDB"},
            {
                "role": "assistant",
                "content": (
                    "Est-ce la première fois que vous chargez cette table dans la destination "
                    "(aucune donnée existante) ?"
                ),
            },
            {"role": "user", "content": "non"},
        ],
    )
    assert advice.needs_question is True
    assert advice.step == "mutable"


def test_nl_generate_asks_strategy_question(monkeypatch) -> None:
    pytest.importorskip("dlt")
    from app.services.nl_pipeline_service import NLPipelineService

    answer = {
        "name": "clients_csv",
        "source": {
            "type": "filesystem",
            "options": {
                "bucket_url": "file:///exports",
                "file_format": "csv",
                "table_name": "clients",
            },
            "hints": {"write_disposition": "append", "primary_key": []},
        },
        "destination": {"type": "duckdb", "dataset_name": "staging", "options": {}},
    }
    service = NLPipelineService(api_key="test")
    monkeypatch.setattr(service, "_call_openrouter", lambda _: answer)
    result = service.generate("Charge les clients CSV")
    assert result["yaml"] is None
    assert result["missing_fields"] == ["source.hints.write_disposition"]
    assert "première fois" in result["questions"][0].lower()


def test_fused_write_disposition_is_split() -> None:
    hints = SourceHints(write_disposition="truncate_and_insert")
    assert hints.write_disposition == "replace"
    assert hints.load_strategy == "truncate_and_insert"


def test_dlt_nested_write_disposition_is_split() -> None:
    hints = SourceHints(
        write_disposition={"disposition": "replace", "strategy": "insert-from-staging"}
    )
    assert hints.write_disposition == "replace"
    assert hints.load_strategy == "insert_from_staging"
    hints = SourceHints(write_disposition="replace", load_strategy="staging_optimized")
    assert dlt_write_disposition(hints) == {
        "disposition": "replace",
        "strategy": "staging-optimized",
    }


def test_dlt_write_disposition_maps_merge_scd2() -> None:
    hints = SourceHints(write_disposition="merge", load_strategy="scd2")
    assert dlt_write_disposition(hints) == {"disposition": "merge", "strategy": "scd2"}


def _filesystem_extract() -> dict:
    return {
        "name": "clients_csv",
        "source": {
            "type": "filesystem",
            "options": {
                "bucket_url": "file:///exports",
                "file_format": "csv",
                "table_name": "clients",
            },
            "hints": {"write_disposition": "append", "primary_key": []},
        },
        "destination": {"type": "duckdb", "dataset_name": "staging", "options": {}},
    }


def test_strategy_followups_keep_original_source_without_frontend_config(monkeypatch) -> None:
    pytest.importorskip("dlt")
    import sqlite3

    from langgraph.checkpoint.sqlite import SqliteSaver

    from app.services.nl_pipeline_service import NLPipelineService

    conn = sqlite3.connect(":memory:", check_same_thread=False)
    service = NLPipelineService(api_key="test", checkpointer=SqliteSaver(conn))
    calls: list[list] = []

    def fake_llm(msgs):
        calls.append(msgs)
        return _filesystem_extract()

    monkeypatch.setattr(service, "_call_openrouter", fake_llm)
    thread_id = "keep-original-source"
    first = service.chat(
        "Charge les CSV de file:///exports vers DuckDB",
        thread_id=thread_id,
    )
    assert first["config"]["source"]["options"]["bucket_url"] == "file:///exports"
    assert first["questions"]

    second = service.chat(
        "oui",
        messages=first["messages"],
        current_config=None,
        thread_id=thread_id,
    )
    assert len(calls) == 1
    assert second["config"]["source"]["options"]["bucket_url"] == "file:///exports"
    assert second["questions"]
    assert "première fois" not in second["questions"][0].lower()


def test_strategy_tree_completion_keeps_original_pipeline(monkeypatch) -> None:
    pytest.importorskip("dlt")
    import sqlite3

    from langgraph.checkpoint.sqlite import SqliteSaver

    from app.services.nl_pipeline_service import NLPipelineService

    conn = sqlite3.connect(":memory:", check_same_thread=False)
    service = NLPipelineService(api_key="test", checkpointer=SqliteSaver(conn))
    monkeypatch.setattr(service, "_call_openrouter", lambda _: _filesystem_extract())
    thread_id = "finish-strategy-tree"
    result = service.chat(
        "Charge les CSV de file:///exports vers DuckDB",
        thread_id=thread_id,
    )
    replies = {
        "première fois": "oui",
        "modifiés ou supprimés": "oui",
        "historique complet": "non, seulement l'état actuel",
        "clé primaire stable": "oui",
        "dernière modification": "non",
        "clé primaire pour le merge": "id",
    }
    for _ in range(8):
        if not result.get("missing_fields"):
            break
        question = (result.get("questions") or [""])[0].lower()
        reply = next(value for key, value in replies.items() if key in question)
        result = service.chat(
            reply,
            messages=result["messages"],
            current_config=result.get("config"),
            thread_id=thread_id,
        )
    assert result["config"]["source"]["options"]["bucket_url"] == "file:///exports"
    assert result["config"]["source"]["options"]["table_name"] == "clients"
    assert result["config"]["destination"]["dataset_name"] == "staging"
    assert result.get("missing_fields") == [] or result.get("yaml")
