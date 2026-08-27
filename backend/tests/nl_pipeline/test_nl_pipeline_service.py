from __future__ import annotations

from app.domain.error_suggestions import analyze_run_error, is_auto_analyze_message, is_fix_confirmation
from app.services.nl_pipeline_service import NLPipelineService


def _service(monkeypatch, answer: dict) -> NLPipelineService:
    service = NLPipelineService(api_key="test")
    monkeypatch.setattr(service, "_call_openrouter", lambda _: answer)
    return service


def test_extracts_a_simple_filesystem_pipeline(monkeypatch) -> None:
    answer = {"name": "clients_csv", "source": {"type": "filesystem", "options": {"bucket_url": "file:///exports", "file_format": "csv", "table_name": "clients"}, "hints": {"write_disposition": "append", "primary_key": []}}, "destination": {"type": "duckdb", "dataset_name": "staging", "options": {}}}
    result = _service(monkeypatch, answer).generate("Charge les clients CSV en mode append")
    assert result["config"]["source"]["type"] == "filesystem"
    assert result["missing_fields"] == []


def test_reports_missing_fields_for_merge(monkeypatch) -> None:
    answer = {"name": "clients_sql", "source": {"type": "sql", "options": {"connection_string": "sqlite:///source.db", "table_names": ["clients"]}, "hints": {"write_disposition": "merge", "primary_key": []}}, "destination": {"type": "duckdb", "dataset_name": "staging", "options": {}}}
    result = _service(monkeypatch, answer).generate("Synchronise clients en mode merge")
    assert "source.hints.primary_key" in result["missing_fields"]
    assert result["yaml"] is None


def test_generates_schema_compliant_yaml(monkeypatch) -> None:
    answer = {"name": "clients_sql", "description": "Clients vers DuckDB", "source": {"type": "sql", "options": {"connection_string": "sqlite:///source.db", "table_names": ["clients"]}, "hints": {"write_disposition": "merge", "primary_key": ["id"], "incremental": None}}, "destination": {"type": "duckdb", "dataset_name": "staging", "options": {}}}
    result = _service(monkeypatch, answer).generate("Synchronise clients en mode merge")
    assert result["yaml"] is not None
    assert "pipelines:" in result["yaml"]
    assert "primary_key:" in result["yaml"]


def test_normalizes_llm_hint_sentinels(monkeypatch) -> None:
    answer = {
        "name": "clients_csv",
        "source": {
            "type": "filesystem",
            "options": {"bucket_url": "file:///exports", "file_format": "csv", "table_name": "clients"},
            "hints": {"write_disposition": "append", "primary_key": None, "incremental": False},
        },
        "destination": {"type": "duckdb", "dataset_name": "staging", "options": {}},
    }
    result = _service(monkeypatch, answer).generate("Charge les clients CSV en mode append")
    assert result["validation_errors"] == {}
    assert result["config"]["source"]["hints"]["primary_key"] == []
    assert result["config"]["source"]["hints"]["incremental"] is None
    assert result["yaml"] is not None


def test_strips_connection_string_from_duckdb_destination(monkeypatch) -> None:
    answer = {
        "name": "clients_sql",
        "source": {
            "type": "sql",
            "options": {"connection_string": "sqlite:///source.db", "table_names": ["clients"]},
            "hints": {"write_disposition": "append", "primary_key": []},
        },
        "destination": {
            "type": "duckdb",
            "dataset_name": "staging",
            "options": {"connection_string": "sqlite:///source.db"},
        },
    }
    result = _service(monkeypatch, answer).generate("Synchronise clients en mode append")
    assert result["validation_errors"] == {}
    assert "connection_string" not in result["config"]["destination"]["options"]
    assert result["yaml"] is not None


def test_moves_root_connection_string_under_source(monkeypatch) -> None:
    answer = {
        "name": "clients_sql",
        "connection_string": "sqlite:///source.db",
        "source": {
            "type": "sql",
            "options": {"table_names": ["clients"]},
            "hints": {"write_disposition": "append", "primary_key": []},
        },
        "destination": {"type": "duckdb", "dataset_name": "staging", "options": {}},
    }
    result = _service(monkeypatch, answer).generate("Synchronise clients en mode append")
    assert result["validation_errors"] == {}
    assert result["config"]["source"]["options"]["connection_string"] == "sqlite:///source.db"
    assert result["yaml"] is not None


def test_moves_root_hints_under_source(monkeypatch) -> None:
    answer = {
        "name": "clients_csv",
        "hints": {"write_disposition": "append", "primary_key": [], "incremental": None},
        "source": {
            "type": "filesystem",
            "options": {"bucket_url": "file:///exports", "file_format": "csv", "table_name": "clients"},
        },
        "destination": {"type": "duckdb", "dataset_name": "staging", "options": {}},
    }
    result = _service(monkeypatch, answer).generate("Charge les clients CSV en mode append")
    assert result["validation_errors"] == {}
    assert result["config"]["source"]["hints"]["write_disposition"] == "append"
    assert "hints" not in result["config"]
    assert result["yaml"] is not None


def test_analyze_run_error_suggests_cursor_fix() -> None:
    config = {
        "source": {
            "type": "rest_api",
            "hints": {"incremental": {"cursor_path": "updated_at"}, "write_disposition": "merge", "primary_key": ["id"]},
            "options": {"base_url": "https://api.example.com", "endpoints": ["/users"]},
        },
        "destination": {"type": "duckdb", "dataset_name": "staging"},
    }
    suggestions = analyze_run_error("Column updated_at not found in response", config)
    fields = [item["field"] for item in suggestions]
    assert "source.hints.incremental.cursor_path" in fields


def test_analyze_run_error_suggests_port_fix() -> None:
    config = {
        "source": {
            "type": "sql",
            "options": {"connection_string": "postgresql://user:${PG_PASSWORD}@host:port/base"},
        },
        "destination": {"type": "duckdb", "dataset_name": "staging"},
    }
    suggestions = analyze_run_error("invalid literal for int() with base 10: 'port'", config)
    fields = [item["field"] for item in suggestions]
    assert "source.options.connection_string" in fields


def test_apply_heuristic_fixes_replaces_port_placeholder() -> None:
    from app.domain.error_suggestions import apply_heuristic_fixes
    config = {
        "source": {
            "type": "sql",
            "options": {"connection_string": "postgresql://user:${PG_PASSWORD}@host:port/base"},
        },
        "destination": {"type": "duckdb", "dataset_name": "staging"},
    }
    suggestions = [
        {
            "field": "source.options.connection_string",
            "issue": "port is word port",
            "suggestion": "replace",
        }
    ]
    fixed = apply_heuristic_fixes(config, suggestions)
    assert fixed["source"]["options"]["connection_string"] == "postgresql://user:${PG_PASSWORD}@localhost:5432/base"


def test_analyze_run_error_suggests_host_fix() -> None:
    config = {
        "source": {
            "type": "sql",
            "options": {"connection_string": "postgresql://user:${PG_PASSWORD}@host:5432/base"},
        },
        "destination": {"type": "duckdb", "dataset_name": "staging"},
    }
    suggestions = analyze_run_error("could not translate host name \"host\" to address: Name or service not known", config)
    fields = [item["field"] for item in suggestions]
    assert "source.options.connection_string" in fields


def test_apply_heuristic_fixes_replaces_host_placeholder() -> None:
    from app.domain.error_suggestions import apply_heuristic_fixes
    config = {
        "source": {
            "type": "sql",
            "options": {"connection_string": "postgresql://user:${PG_PASSWORD}@host:5432/base"},
        },
        "destination": {"type": "duckdb", "dataset_name": "staging"},
    }
    suggestions = [
        {
            "field": "source.options.connection_string",
            "issue": "host is placeholder",
            "suggestion": "replace",
        }
    ]
    fixed = apply_heuristic_fixes(config, suggestions)
    assert fixed["source"]["options"]["connection_string"] == "postgresql://user:${PG_PASSWORD}@localhost:5432/base"


def test_analyze_run_error_suggests_encoding_fix() -> None:
    config = {
        "source": {
            "type": "filesystem",
            "options": {"bucket_url": "file:///exports", "file_format": "csv", "table_name": "clients"},
        },
        "destination": {"type": "duckdb", "dataset_name": "staging"},
    }
    suggestions = analyze_run_error("'utf-8' codec can't decode byte 0xe9 in position 103: invalid continuation byte", config)
    fields = [item["field"] for item in suggestions]
    assert "source.options.encoding" in fields


def test_apply_heuristic_fixes_sets_utf8sig() -> None:
    from app.domain.error_suggestions import apply_heuristic_fixes
    config = {
        "source": {
            "type": "filesystem",
            "options": {"bucket_url": "file:///exports", "file_format": "csv", "table_name": "clients"},
        },
        "destination": {"type": "duckdb", "dataset_name": "staging"},
    }
    suggestions = [
        {
            "field": "source.options.encoding",
            "issue": "UnicodeDecodeError",
            "suggestion": "replace",
        }
    ]
    fixed = apply_heuristic_fixes(config, suggestions)
    assert fixed["source"]["options"]["encoding"] == "utf-8-sig"


def test_analyze_run_error_suggests_delimiter_fix() -> None:
    config = {
        "source": {
            "type": "filesystem",
            "options": {"bucket_url": "file:///exports", "file_format": "csv", "table_name": "clients"},
        },
        "destination": {"type": "duckdb", "dataset_name": "staging"},
    }
    suggestions = analyze_run_error("Error tokenizing data. C error: Expected 1 fields in line 419, saw 2", config)
    fields = [item["field"] for item in suggestions]
    assert "source.options.delimiter" in fields


def test_apply_heuristic_fixes_sets_delimiter() -> None:
    from app.domain.error_suggestions import apply_heuristic_fixes
    config = {
        "source": {
            "type": "filesystem",
            "options": {"bucket_url": "file:///exports", "file_format": "csv", "table_name": "clients"},
        },
        "destination": {"type": "duckdb", "dataset_name": "staging"},
    }
    suggestions = [
        {
            "field": "source.options.delimiter",
            "issue": "DelimiterError",
            "suggestion": "replace",
        }
    ]
    fixed = apply_heuristic_fixes(config, suggestions)
    assert fixed["source"]["options"]["delimiter"] == ";"






def test_auto_analyze_skips_llm(monkeypatch) -> None:
    called = {"llm": False}

    def fake_llm(_):
        called["llm"] = True
        return {}

    service = NLPipelineService(api_key="test")
    monkeypatch.setattr(service, "_call_openrouter", fake_llm)
    config = {
        "name": "api_users",
        "source": {
            "type": "rest_api",
            "options": {"base_url": "https://api.example.com", "endpoints": ["/users"]},
            "hints": {"write_disposition": "append", "primary_key": []},
        },
        "destination": {"type": "duckdb", "dataset_name": "staging", "options": {}},
    }
    result = service.chat(
        "__AUTO_ANALYZE__",
        current_config=config,
        run_error="Connection refused to api.example.com",
    )
    assert called["llm"] is False
    assert result["suggested_changes"]
    assert "Connection refused" in result["assistant_message"]
    assert "Souhaitez-vous" in result["assistant_message"]


def test_chat_fix_mode_with_run_error(monkeypatch) -> None:
    current = {
        "name": "api_users",
        "source": {
            "type": "rest_api",
            "options": {"base_url": "https://api.example.com", "endpoints": ["/users"], "paginator": "page_number"},
            "hints": {"write_disposition": "merge", "primary_key": ["updated_at"], "incremental": {"cursor_path": "updated_at"}},
        },
        "destination": {"type": "duckdb", "dataset_name": "staging", "options": {}},
    }
    fixed = {
        "name": "api_users",
        "source": {
            "type": "rest_api",
            "options": {"base_url": "https://api.example.com", "endpoints": ["/users"], "paginator": "offset", "page_size": 100},
            "hints": {"write_disposition": "merge", "primary_key": ["id"], "incremental": {"cursor_path": "updated_at"}},
        },
        "destination": {"type": "duckdb", "dataset_name": "staging", "options": {}},
    }
    result = _service(monkeypatch, fixed).chat(
        "Oui, applique les corrections suggérées",
        current_config=current,
        run_error="primary_key column updated_at missing",
    )
    assert result["yaml"] is not None
    assert result["config"]["source"]["hints"]["primary_key"] == ["id"]


def test_is_fix_confirmation() -> None:
    assert is_fix_confirmation("oui")
    assert is_fix_confirmation("Oui, applique les corrections suggérées")
    assert not is_fix_confirmation("change le curseur en created_at")


def test_is_auto_analyze_message() -> None:
    assert is_auto_analyze_message("__AUTO_ANALYZE__")
    assert not is_auto_analyze_message("analyse l'erreur")


_DB_URL_AS_SOURCE_MESSAGE = (
    "Crée un pipeline pour charger des données depuis un fichier CSV vers PostgreSQL.\n"
    "- Fichier source : file:///C:${DB_PASSWORD}@localhost:5432/postgres\n"
    "- Nom du dataset destination : staging\n"
    "- Nom de la table destination : clients\n"
    "- Mode de chargement : merge\n"
    "- Clé primaire : id"
)


def test_db_url_given_as_source_path_is_not_used_as_bucket_url(monkeypatch) -> None:
    answer = {
        "source": {
            "type": "filesystem",
            "options": {
                "bucket_url": "file:///C:${DB_PASSWORD}@localhost:5432/postgres",
                "file_format": "csv",
                "table_name": "clients",
            },
            "hints": {"write_disposition": "merge", "primary_key": ["id"]},
        },
        "destination": {"type": "postgres", "dataset_name": "staging", "options": {}},
    }
    result = _service(monkeypatch, answer).generate(_DB_URL_AS_SOURCE_MESSAGE)

    bucket_url = result["config"]["source"]["options"].get("bucket_url", "")
    assert "localhost:5432" not in bucket_url
    assert result["missing_fields"] == ["source.options.bucket_url"]
    assert result["yaml"] is None
    assert (
        result["config"]["destination"]["options"]["connection_string"]
        == "postgresql://postgres:${DB_PASSWORD}@localhost:5432/postgres"
    )


def test_looks_like_connection_string_spares_real_paths() -> None:
    from app.domain.nl_pipeline_state import looks_like_connection_string

    assert looks_like_connection_string("file:///C:${DB_PASSWORD}@localhost:5432/postgres")
    assert looks_like_connection_string("postgresql://postgres:pwd@db:5432/app")
    assert not looks_like_connection_string("file:///C:/data/input/clients.csv")
    assert not looks_like_connection_string("s3://mon-bucket/exports/")


def test_missing_csv_is_a_config_error_even_with_secret_reference() -> None:
    from app.domain.error_suggestions import classify_error

    assert (
        classify_error(
            "Aucun fichier ne correspond à **/*.csv dans "
            "file:///C:${DB_PASSWORD}@localhost:5432/postgres."
        )
        == "config"
    )
    assert (
        classify_error(
            "La variable d'environnement 'POSTGRESQL_PASSWORD' est référencée "
            "dans la configuration mais n'est pas définie."
        )
        == "environment"
    )
