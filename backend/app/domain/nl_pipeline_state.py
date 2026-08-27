"""État et validation de la génération de pipelines en langage naturel."""

from __future__ import annotations

import re
from typing import Any, Literal, TypedDict
from urllib.parse import quote_plus

from app.core.errors import ConfigError
from app.domain.error_suggestions import (
    SuggestedChange,
    build_environment_roadmap,
    classify_error,
    format_suggestions_message,
)
from app.domain.write_disposition_advisor import (
    WriteDispositionAdvice,
    apply_advice_to_hints,
    advise_write_disposition,
    default_load_strategy,
)
from app.engine.config import PipelineConfig
from app.engine.destinations.resolver import destination_option_schema
from app.engine.sources.registry import get_source_class


class ChatMessage(TypedDict):
    role: Literal["user", "assistant"]
    content: str


class NLPipelineState(TypedDict, total=False):
    description: str
    additions: str
    message: str
    messages: list[ChatMessage]
    current_config: dict[str, Any] | None
    run_error: str | None
    extracted: dict[str, Any]
    config: dict[str, Any] | None
    missing_fields: list[str]
    questions: list[str]
    validation_errors: dict[str, str]
    yaml: str | None
    assistant_message: str
    suggested_changes: list[SuggestedChange]
    auto_analyze: bool
    approval_required: bool
    approved: bool | None
    write_disposition_explanation: str | None


def _section(parent: dict[str, Any], key: str) -> dict[str, Any]:
    section = parent.get(key)
    if not isinstance(section, dict):
        section = {}
        parent[key] = section
    return section


def _option_names(schema) -> set[str]:
    return {field.name for field in schema}


def _relocate_root_source_options(normalized: dict[str, Any]) -> None:
    """Déplace les options source laissées à la racine ou directement sous 'source' par l'IA."""
    source = _section(normalized, "source")
    options = _section(source, "options")
    
    option_keys = (
        "connection_string",
        "schema",
        "table_names",
        "base_url",
        "endpoints",
        "paginator",
        "page_size",
        "bucket_url",
        "file_format",
        "table_name",
        "table_cible",
        "tableCible",
        "table",
        "cible",
        "table_source",
        "chunk_size",
        "backend",
        "reflection_level",
        "encoding",
        "delimiter",
        "file_glob",
    )

    # 1. Déplacer depuis la racine du dictionnaire (normalized)
    for key in option_keys:
        if key in normalized:
            options.setdefault(key, normalized.pop(key))

        # 2. Déplacer depuis la racine du sous-objet source (source["connection_string"], etc.)
        if key in source and key not in ("type", "options", "hints", "adapters"):
            options.setdefault(key, source.pop(key))

    # 3. Synchroniser table_name / table / table_source -> table_names pour la source SQL
    source_type = source.get("type")
    if source_type == "sql":
        if "table_names" not in options:
            for alt_key in ("table_name", "table", "table_source", "table_cible", "tableCible", "cible"):
                if alt_key in options:
                    val = options.pop(alt_key)
                    if isinstance(val, str) and val.strip():
                        options["table_names"] = [val.strip()]
                        break
                    elif isinstance(val, list) and val:
                        options["table_names"] = [str(item) for item in val if item]
                        break

    elif source_type == "filesystem":
        if "table_names" in options and "table_name" not in options:
            tns = options.pop("table_names")
            if isinstance(tns, list) and tns:
                options["table_name"] = str(tns[0])
            elif isinstance(tns, str) and tns.strip():
                options["table_name"] = tns.strip()

    if "connection_string" in options and not source.get("type"):
        source["type"] = "sql"


def _strip_unknown_options(
    options: dict[str, Any],
    allowed: set[str],
    *,
    relocate: dict[str, Any] | None = None,
) -> None:
    for key in list(options):
        if key in allowed:
            continue
        value = options.pop(key)
        if relocate is not None and key not in relocate:
            relocate[key] = value


def _normalize_misplaced_options(normalized: dict[str, Any]) -> None:
    """Retire ou déplace les options posées sur le mauvais type."""
    source = _section(normalized, "source")
    destination = _section(normalized, "destination")
    source_options = _section(source, "options")
    destination_options = _section(destination, "options")

    destination_type = destination.get("type")
    if destination_type:
        try:
            allowed_destination = _option_names(destination_option_schema(destination_type))
        except ConfigError:
            allowed_destination = set()
        else:
            relocate: dict[str, Any] = {}
            _strip_unknown_options(
                destination_options,
                allowed_destination,
                relocate=relocate,
            )
            if (
                "connection_string" in relocate
                and source.get("type", "sql") == "sql"
            ):
                source_options.setdefault("connection_string", relocate.pop("connection_string"))
                source.setdefault("type", "sql")

    source_type = source.get("type")
    if source_type:
        try:
            allowed_source = _option_names(get_source_class(source_type).option_schema())
        except ConfigError:
            return
        _strip_unknown_options(source_options, allowed_source)


def _rescue_explicit_connection_string(normalized: dict[str, Any], message: str = "") -> None:
    """Achemine et récupère connection_string vers la bonne section (source vs destination)."""
    source = _section(normalized, "source")
    destination = _section(normalized, "destination")
    source_options = _section(source, "options")
    dest_options = _section(destination, "options")

    dest_type = destination.get("type")
    source_type = source.get("type")

    # 1. Si connection_string est sous source.options.connection_string
    if (dest_type in ("postgres", "snowflake", "mysql", "mssql") or (source_type in ("filesystem", "rest_api") and dest_type and dest_type != "duckdb")):
        if "connection_string" in source_options and not dest_options.get("connection_string"):
            dest_options["connection_string"] = source_options.pop("connection_string")

    # 2. Si bucket_url contient une chaîne SQL (ex: file:///C:${DB_PASSWORD}@localhost:5432/postgres)
    bucket_url = source_options.get("bucket_url")
    if isinstance(bucket_url, str) and ("@localhost" in bucket_url or ":5432" in bucket_url or "postgres" in bucket_url or "mysql" in bucket_url):
        sql_match = re.search(r"((?:postgresql|postgres|mysql|mssql|snowflake)://[^\s'\"]+|\$\{?[A-Za-z0-9_]*PASSWORD\}?@[^\s'\"]+)", bucket_url)
        if sql_match:
            conn_str = sql_match.group(1).strip()
            if not conn_str.startswith(("postgresql://", "postgres://", "mysql://", "mssql://", "snowflake://")):
                conn_str = f"postgresql://postgres:{conn_str}"
            if dest_type in ("postgres", "snowflake", "mysql", "mssql") or dest_type != "duckdb":
                dest_options["connection_string"] = conn_str
            else:
                source_options["connection_string"] = conn_str
                source["type"] = "sql"

            table_name = source_options.get("table_name", "clients")
            source_options["bucket_url"] = f"{table_name}.csv" if not str(table_name).endswith(".csv") else str(table_name)

    # 3. Si toujours absente, extraire du message utilisateur ou prompt
    text_to_search = f"{message}\n{source_options.get('bucket_url', '')}"
    if not dest_options.get("connection_string") and not source_options.get("connection_string") and text_to_search.strip():
        uri_match = re.search(r"((?:postgresql|postgres|mysql|mssql|snowflake)://[^\s'\"]+|\$\{?[A-Za-z0-9_]*PASSWORD\}?@[^\s'\"]+)", text_to_search)
        if uri_match:
            conn_str = uri_match.group(1).strip()
            if not conn_str.startswith(("postgresql://", "postgres://", "mysql://", "mssql://", "snowflake://")):
                conn_str = f"postgresql://postgres:{conn_str}"
            if dest_type == "postgres" or (source_type in ("filesystem", "rest_api") and dest_type != "duckdb"):
                dest_options["connection_string"] = conn_str
            else:
                source_options["connection_string"] = conn_str
                source.setdefault("type", "sql")


def normalize_extracted_config(candidate: dict[str, Any], message: str = "") -> dict[str, Any]:
    """Réorganise les champs mal placés par l'IA avant validation."""
    normalized = dict(candidate)
    normalized.pop("write_disposition_decision", None)

    root_hints = normalized.pop("hints", None)
    if isinstance(root_hints, dict):
        source = _section(normalized, "source")
        existing_hints = source.get("hints")
        if isinstance(existing_hints, dict):
            source["hints"] = {**root_hints, **existing_hints}
        else:
            source["hints"] = root_hints

    root_adapters = normalized.pop("adapters", None)
    if isinstance(root_adapters, list):
        source = _section(normalized, "source")
        source["adapters"] = root_adapters

    _relocate_root_source_options(normalized)
    _rescue_explicit_table_names(normalized, message)
    _rescue_explicit_connection_string(normalized, message)
    _rescue_explicit_bucket_url_from_message(normalized, message)
    _assemble_connection_string_from_parts(normalized)
    _rescue_pagination_params(normalized)
    _normalize_misplaced_options(normalized)
    _rescue_misplaced_adapter_fields(normalized)
    _rescue_cursor_from_options(normalized)
    _normalize_incremental_cursor(normalized)
    _rescue_misplaced_dataset_name(normalized)
    _rescue_explicit_pipeline_name_from_message(normalized, message)
    _rescue_explicit_names_from_root(normalized)
    _fix_pk_cursor_confusion(normalized)
    _normalize_load_strategy(normalized)
    _fix_placeholder_connection_string(normalized)
    _normalize_filesystem_bucket_url(normalized)
    _drop_connection_string_bucket_url(normalized)
    _normalize_filesystem_file_glob(normalized, message)
    _apply_user_deletion_requests(normalized, message)
    _ensure_pipeline_name_and_description(normalized)
    _strip_internal_options(normalized)

    return normalized


def _strip_internal_options(normalized: dict[str, Any]) -> None:
    """Retire les clés internes de travail avant validation Pydantic."""
    source = normalized.get("source")
    if isinstance(source, dict):
        options = source.get("options")
        if isinstance(options, dict):
            for key in list(options):
                if key.startswith("_"):
                    options.pop(key)


_TEMPORAL_COLUMNS = frozenset(
    {
        "updated_at",
        "created_at",
        "modified_at",
        "last_modified",
        "date_modification",
        "date_creation",
        "timestamp",
        "modified",
    }
)

_EXPLICIT_TABLE_KEYS = (
    "table_cible",
    "tableCible",
    "table",
    "cible",
    "target_table",
    "table_name",
    "nom_table",
    "resource_name",
)

_CONNECTION_PLACEHOLDER_HOST = re.compile(r"@host([:/])")
_CONNECTION_PLACEHOLDER_PORT = re.compile(r":port([/?]|$)")


def _explicit_table_names_from_message(message: str) -> list[str]:
    """Extrait les noms de table explicitement mentionnés par l'utilisateur."""
    if not message.strip():
        return []
    found: list[str] = []
    patterns = (
        r"(?:table\s+cible|table\s+de\s+destination|table\s+cible\s+de\s+destination)\s*[:\-=]?\s*[`\"']?(\w+)[`\"']?",
        r"(?:dans\s+(?:une|la)?\s*table|vers\s+(?:une|la)?\s*table|dans\s+table|vers\s+table|table\s+nommée|table\s+appelée)\s*[:\-=]?\s*[`\"']?(\w+)[`\"']?",
        r"(?:une\s+table|la\s+table|table)\s*[:\-=]?\s*[`\"']?(\w+)[`\"']?\s*[:\-=]?\s*(?:cible|destination)",
        r"(?:dans|vers)\s+[`\"']?(\w+)[`\"']?\s+sous\s+(?:duckdb|postgres|postgresql|mysql)",
    )
    lower = message.lower()
    for pattern in patterns:
        for match in re.finditer(pattern, lower, re.IGNORECASE):
            name = match.group(1)
            if name and name not in found and name not in {"cible", "destination", "nommée", "une", "la", "table", "sous"}:
                found.append(name)
    return found


def _config_table_names(config: dict[str, Any]) -> list[str]:
    """Retourne les noms de table/resource effectivement configurés."""
    source = config.get("source") if isinstance(config.get("source"), dict) else {}
    source_type = source.get("type")
    options = source.get("options") if isinstance(source.get("options"), dict) else {}
    if source_type == "sql":
        tables = options.get("table_names", [])
        return [str(item) for item in tables] if isinstance(tables, list) else []
    if source_type == "filesystem":
        table = options.get("table_name")
        return [str(table)] if table else []
    if source_type == "rest_api":
        endpoints = options.get("endpoints", [])
        if not isinstance(endpoints, list):
            return []
        return [
            str(endpoint).strip("/").replace("/", "_").split("/")[-1]
            for endpoint in endpoints
            if endpoint
        ]
    return []


def _rescue_explicit_table_names(normalized: dict[str, Any], message: str = "") -> None:
    """Applique un nom de table explicite avant le strip des options inconnues."""
    source = _section(normalized, "source")
    options = _section(source, "options")
    explicit: str | None = None

    for key in _EXPLICIT_TABLE_KEYS:
        if key in normalized and isinstance(normalized[key], str) and normalized[key].strip():
            explicit = normalized.pop(key).strip()
            break
        if key in source and isinstance(source[key], str) and source[key].strip():
            explicit = source.pop(key).strip()
            break
        if key in options and isinstance(options[key], str) and options[key].strip():
            explicit = options.pop(key).strip()
            break

    if not explicit and message:
        extracted = _explicit_table_names_from_message(message)
        if extracted:
            explicit = extracted[0]

    if not explicit:
        return

    source_type = source.get("type")
    if source_type == "sql":
        options["table_names"] = [explicit]
    elif source_type == "filesystem":
        options["table_name"] = explicit
    elif source_type == "rest_api":
        options["_explicit_resource_name"] = explicit


_CONNECTION_SCHEME_REGEX = re.compile(
    r"(?:postgresql|postgres|mysql|mssql|snowflake|redshift|bigquery|oracle)(?:\+\w+)?://",
    re.IGNORECASE,
)
_CREDENTIALS_HOST_REGEX = re.compile(r"@[\w.-]+(?::\d+)?(?:[/?]|$)")


def looks_like_connection_string(value: Any) -> bool:
    """Dit si une valeur est une URL de base de données plutôt qu'un chemin de fichier.

    Le LLM recopie parfois la chaîne de connexion de la destination dans
    ``bucket_url`` (ex. ``file:///C:${DB_PASSWORD}@localhost:5432/postgres``) :
    la source filesystem cherche alors des CSV dans une URL qui n'en contient
    pas.
    """
    if not isinstance(value, str) or not value.strip():
        return False
    text = value.strip()
    return bool(
        _CONNECTION_SCHEME_REGEX.search(text) or _CREDENTIALS_HOST_REGEX.search(text)
    )


_PATH_URI_REGEX = re.compile(
    r"(?:file:///[a-zA-Z]:[^\s\"'`]+|[a-zA-Z]:[/\\][^\s\"'`]+|file://[^\s\"'`]+|s3://[^\s\"'`]+|gs://[^\s\"'`]+|/(?:[a-zA-Z0-9._-]+/)+[^\s\"'`]*)",
    re.IGNORECASE,
)


def _explicit_bucket_url_from_message(message: str) -> str | None:
    if not message or not message.strip():
        return None
    for match in _PATH_URI_REGEX.finditer(message):
        raw_url = match.group(0).strip().rstrip(".,;")
        if not raw_url or looks_like_connection_string(raw_url):
            continue
        from app.engine.sources.filesystem_source import normalize_filesystem_bucket_url

        return normalize_filesystem_bucket_url(raw_url)
    return None


def _rescue_explicit_bucket_url_from_message(normalized: dict[str, Any], message: str = "") -> None:
    source = _section(normalized, "source")
    source_type = source.get("type")
    options = _section(source, "options")

    if source_type not in (None, "filesystem"):
        return

    extracted_url = _explicit_bucket_url_from_message(message)
    if not extracted_url:
        return

    current_bucket = options.get("bucket_url")

    # Si current_bucket est juste un nom de fichier sans dossier (ex: clients.csv)
    if isinstance(current_bucket, str) and current_bucket.strip() and not (
        current_bucket.startswith("file://") or "/" in current_bucket or "\\" in current_bucket or ":" in current_bucket
    ):
        file_name = current_bucket.strip()
        if extracted_url.endswith("/"):
            options["bucket_url"] = f"{extracted_url}{file_name}"
        elif extracted_url.lower().endswith(".csv") or extracted_url.lower().endswith(".jsonl") or extracted_url.lower().endswith(".parquet"):
            options["bucket_url"] = extracted_url
        else:
            options["bucket_url"] = f"{extracted_url}/{file_name}"
    else:
        options["bucket_url"] = extracted_url

    source["type"] = "filesystem"


def _explicit_pipeline_name_from_message(message: str) -> str | None:
    """Extrait un nom de pipeline explicitement demandé par l'utilisateur."""
    if not message or not message.strip():
        return None
    patterns = (
        r"change[r]?\s+(?:le\s+)?nom\s+(?:de\s+la\s+pipeline|du\s+pipeline|de\s+pipeline|de\s+la\s+pipe)?\s+(?:de\s+[a-zA-Z0-9_-]+\s+)?(?:à|a|en|vers)\s+[`\"']?([a-zA-Z0-9_]+)[`\"']?",
        r"renomme[r]?\s+(?:la\s+pipeline|le\s+pipeline|la\s+pipe)?\s*(?:de\s+[a-zA-Z0-9_-]+\s+)?(?:en|à|a|vers)\s+[`\"']?([a-zA-Z0-9_]+)[`\"']?",
        r"nomme[r]?\s+(?:la\s+pipeline|le\s+pipeline)\s+[`\"']?([a-zA-Z0-9_]+)[`\"']?",
        r"(?:pipeline\s+nommé[e]?|pipeline\s+appelé[e]?|nom\s+du\s+pipeline|nom\s+de\s+la\s+pipeline)\s*[:\-=]?\s*[`\"']?([a-zA-Z0-9_]+)[`\"']?",
    )
    for pattern in patterns:
        m = re.search(pattern, message, re.IGNORECASE)
        if m:
            name = m.group(1).strip()
            if name and name.lower() not in {"pipeline", "la", "le", "en", "à", "a", "vers", "de", "nom"}:
                return name
    return None


def _rescue_explicit_pipeline_name_from_message(normalized: dict[str, Any], message: str = "") -> None:
    extracted = _explicit_pipeline_name_from_message(message)
    if extracted:
        normalized["name"] = extracted


def _rescue_explicit_names_from_root(normalized: dict[str, Any]) -> None:
    """Priorise les noms explicites placés à la racine par le LLM."""
    explicit_name = normalized.pop("pipeline_name", None) or normalized.pop("nom_pipeline", None)
    if isinstance(explicit_name, str) and explicit_name.strip():
        normalized["name"] = explicit_name.strip()


def _ensure_pipeline_name_and_description(normalized: dict[str, Any]) -> None:
    """Auto-génère un nom technique et une description si absents.

    Le nom est construit à partir de la table, du type de source et de la
    destination (ex: ``load_foot_clients_sql_to_duckdb``).  La description est
    une phrase résumant le pipeline.
    """
    source = normalized.get("source") if isinstance(normalized.get("source"), dict) else {}
    destination = normalized.get("destination") if isinstance(normalized.get("destination"), dict) else {}
    source_type = source.get("type", "source")
    dest_type = destination.get("type", "dest")
    options = source.get("options") if isinstance(source.get("options"), dict) else {}

    # Essayer d'extraire un nom de table représentatif
    table = None
    if isinstance(options.get("table_names"), list) and options["table_names"]:
        table = options["table_names"][0]
    elif isinstance(options.get("table_name"), str) and options["table_name"]:
        table = options["table_name"]
    elif isinstance(options.get("base_url"), str) and options["base_url"]:
        # Pour REST API, utiliser le dernier segment de l'URL comme indicateur
        from urllib.parse import urlparse
        path = urlparse(options["base_url"]).path.rstrip("/")
        if path:
            table = path.rsplit("/", 1)[-1]

    # Sanitize : garder uniquement [a-z0-9_]
    def _sanitize(s: str) -> str:
        import re as _re
        return _re.sub(r"[^a-z0-9_]", "_", s.lower().strip()).strip("_")[:40]

    if normalized.get("name") and isinstance(normalized["name"], str):
        sanitized = _sanitize(normalized["name"])
        if sanitized and not sanitized[0].isalpha():
            sanitized = "p_" + sanitized
        normalized["name"] = sanitized[:63]

    if not normalized.get("name"):
        parts = ["load"]
        if table:
            parts.append(_sanitize(str(table)))
        if source_type:
            parts.append(_sanitize(str(source_type)))
        parts.append("to")
        if dest_type:
            parts.append(_sanitize(str(dest_type)))
        normalized["name"] = "_".join(parts)

    if not normalized.get("description"):
        table_label = table or "données"
        normalized["description"] = (
            f"Pipeline généré automatiquement : charge {table_label} "
            f"depuis {source_type} vers {dest_type}."
        )


def _assemble_connection_string_from_parts(normalized: dict[str, Any]) -> None:
    """Assemble connection_string à partir de champs host/port/database séparés."""
    source = _section(normalized, "source")
    if source.get("type") not in (None, "sql"):
        return
    options = _section(source, "options")
    if options.get("connection_string"):
        return

    host = options.pop("host", None)
    port = options.pop("port", None)
    database = options.pop("database", None) or options.pop("dbname", None)
    username = options.pop("username", None) or options.pop("user", None)
    password = options.pop("password", None)
    driver = options.pop("driver", None) or options.pop("scheme", None) or "postgresql"

    if not host or str(host).lower() == "host":
        return

    port_part = ""
    if port is not None and str(port).lower() != "port":
        port_part = f":{port}"

    db_name = database if database and str(database).lower() != "database" else ""
    auth = ""
    if username:
        pwd = password if password is not None else ""
        if isinstance(pwd, str) and pwd.startswith("${") and pwd.endswith("}"):
            auth = f"{username}:{pwd}@"
        elif pwd:
            auth = f"{quote_plus(str(username))}:{quote_plus(str(pwd))}@"
        else:
            auth = f"{quote_plus(str(username))}@"

    options["connection_string"] = f"{driver}://{auth}{host}{port_part}/{db_name}"
    source.setdefault("type", "sql")


def _rescue_cursor_from_options(normalized: dict[str, Any]) -> None:
    """Déplace un curseur mal placé dans source.options vers source.hints.incremental."""
    source = _section(normalized, "source")
    options = _section(source, "options")
    hints = _section(source, "hints")

    cursor = (
        options.pop("cursor_path", None)
        or options.pop("cursor_column", None)
        or options.pop("cursor", None)
        or hints.pop("cursor_path", None)
        or hints.pop("cursor_column", None)
        or hints.pop("cursor", None)
    )
    if not cursor:
        return

    incremental = hints.get("incremental")
    if isinstance(incremental, dict):
        incremental.setdefault("cursor_path", cursor)
    else:
        hints["incremental"] = {"cursor_path": cursor}


def _fix_pk_cursor_confusion(normalized: dict[str, Any]) -> None:
    """Corrige la confusion fréquente du LLM entre primary_key et cursor_path."""
    source = _section(normalized, "source")
    hints = source.get("hints") if isinstance(source.get("hints"), dict) else {}
    if not hints:
        return

    primary_key = hints.get("primary_key", [])
    if not isinstance(primary_key, list):
        primary_key = [primary_key] if primary_key else []

    incremental = hints.get("incremental")
    cursor_path: str | None = None
    if isinstance(incremental, dict):
        cursor_path = incremental.get("cursor_path")

    temporal_in_pk = [col for col in primary_key if str(col).lower() in _TEMPORAL_COLUMNS]

    # Cas 1 : colonne temporelle dans primary_key sans curseur → déplacer vers incremental
    if temporal_in_pk and not cursor_path:
        cursor_col = temporal_in_pk[0]
        remaining_pk = [col for col in primary_key if col != cursor_col]
        if not remaining_pk:
            remaining_pk = ["id"]
        hints["primary_key"] = remaining_pk
        if isinstance(incremental, dict):
            incremental["cursor_path"] = cursor_col
        else:
            hints["incremental"] = {"cursor_path": cursor_col}
        source["hints"] = hints
        return

    # Cas 2 : même colonne dans primary_key et cursor_path (souvent updated_at)
    if cursor_path and primary_key:
        overlap = [col for col in primary_key if str(col).lower() == str(cursor_path).lower()]
        if overlap:
            remaining_pk = [col for col in primary_key if str(col).lower() != str(cursor_path).lower()]
            if not remaining_pk:
                remaining_pk = ["id"]
            hints["primary_key"] = remaining_pk
            source["hints"] = hints


def _rescue_pagination_params(normalized: dict[str, Any]) -> None:
    """Récupère les paramètres de pagination mal placés par le LLM.

    Le LLM place parfois paginator/page_size dans un sous-objet 'pagination',
    dans 'hints', ou à la racine au lieu de source.options.
    """
    source = _section(normalized, "source")
    if source.get("type") != "rest_api":
        return

    options = _section(source, "options")
    hints = source.get("hints") if isinstance(source.get("hints"), dict) else {}

    # Rescue from root
    for key in ("paginator", "page_size", "pagination"):
        if key in normalized:
            val = normalized.pop(key)
            if key == "pagination" and isinstance(val, dict):
                options.setdefault("paginator", val.get("type") or val.get("paginator", "auto"))
                if "page_size" in val:
                    options.setdefault("page_size", val["page_size"])
            elif key != "pagination":
                options.setdefault(key, val)

    # Rescue from hints
    for key in ("paginator", "page_size"):
        if key in hints:
            options.setdefault(key, hints.pop(key))

    # Rescue from source root
    for key in ("paginator", "page_size"):
        if key in source and key not in options:
            options[key] = source.pop(key)

    # Rescue from a nested pagination object in options
    pagination_obj = options.pop("pagination", None)
    if isinstance(pagination_obj, dict):
        options.setdefault("paginator", pagination_obj.get("type") or pagination_obj.get("paginator", "auto"))
        if "page_size" in pagination_obj:
            options.setdefault("page_size", pagination_obj["page_size"])


def _normalize_load_strategy(normalized: dict[str, Any]) -> None:
    """Assure write_disposition (mode) et load_strategy (sous-type) distincts."""
    from app.engine.config import split_write_disposition_and_strategy

    source = _section(normalized, "source")
    hints = _section(source, "hints")
    disposition, strategy = split_write_disposition_and_strategy(
        hints.get("write_disposition"),
        hints.get("load_strategy"),
    )
    hints["write_disposition"] = disposition
    allowed = {
        "append": {"insert_only"},
        "merge": {"delete_insert", "scd2", "upsert"},
        "replace": {"truncate_and_insert", "insert_from_staging", "staging_optimized"},
    }
    valid = allowed.get(disposition, set())
    if not strategy or strategy not in valid:
        hints["load_strategy"] = default_load_strategy(disposition)
    else:
        hints["load_strategy"] = strategy


def resolve_write_disposition_strategy(
    *,
    messages: list[dict[str, str]],
    candidate: dict[str, Any],
) -> tuple[dict[str, Any], WriteDispositionAdvice | None]:
    """Applique l'arbre de décision ou retourne une question en suspens."""
    source = candidate.get("source") if isinstance(candidate.get("source"), dict) else {}
    hints = source.get("hints") if isinstance(source.get("hints"), dict) else {}
    destination = candidate.get("destination") if isinstance(candidate.get("destination"), dict) else {}

    advice = advise_write_disposition(
        messages=messages,
        current_hints=hints,
        destination_type=destination.get("type"),
    )
    if advice.needs_question:
        return candidate, advice

    if advice.write_disposition and advice.load_strategy:
        updated = dict(candidate)
        src = dict(updated.get("source") or {})
        src["hints"] = apply_advice_to_hints(hints, advice)
        updated["source"] = src
        return updated, advice

    return candidate, advice


def _fix_placeholder_connection_string(normalized: dict[str, Any]) -> None:
    """Remplace les placeholders littéraux dans connection_string.

    Si le LLM a généré 'host', 'port', 'database' comme valeurs littérales
    au lieu de vraies valeurs, on les corrige automatiquement.
    """
    source = _section(normalized, "source")
    options = _section(source, "options")
    conn_str = options.get("connection_string")
    if not isinstance(conn_str, str):
        return

    fixed = conn_str
    # Fix @host: or @host/ → @localhost
    fixed = _CONNECTION_PLACEHOLDER_HOST.sub(r'@localhost\1', fixed)
    # Fix :port/ or :port? → :5432
    fixed = _CONNECTION_PLACEHOLDER_PORT.sub(r':5432\1', fixed)
    # Fix /database at end
    fixed = re.sub(r'/database([?]|$)', r'/mydb\1', fixed)
    # Fix :port at end of string
    if fixed.endswith(':port'):
        fixed = fixed[:-5] + ':5432'

    if fixed != conn_str:
        options["connection_string"] = fixed


def _normalize_filesystem_bucket_url(normalized: dict[str, Any]) -> None:
    source = _section(normalized, "source")
    if source.get("type") != "filesystem":
        return
    options = _section(source, "options")
    url = options.get("bucket_url")
    if not isinstance(url, str) or not url.strip():
        return
    from app.engine.sources.filesystem_source import normalize_filesystem_bucket_url

    options["bucket_url"] = normalize_filesystem_bucket_url(url)


def _drop_connection_string_bucket_url(normalized: dict[str, Any]) -> None:
    """Écarte un ``bucket_url`` qui est en réalité une URL de base de données.

    Mieux vaut redemander le chemin du fichier que de lancer un pipeline qui
    échouera à l'exécution sur « aucun fichier ne correspond ».
    """
    source = _section(normalized, "source")
    if source.get("type") != "filesystem":
        return
    options = _section(source, "options")
    if looks_like_connection_string(options.get("bucket_url")):
        options.pop("bucket_url")


def _normalize_filesystem_file_glob(normalized: dict[str, Any], message: str = "") -> None:
    source = _section(normalized, "source")
    if source.get("type") != "filesystem":
        return
    options = _section(source, "options")

    # Si l'utilisateur n'a PAS explicitement demandé un file_glob dans son message, le supprimer systématiquement
    msg_lower = message.lower() if message else ""
    explicit_glob = any(kw in msg_lower for kw in ("glob", "file_glob", "fileglob", "pattern", "motif", "wildcard"))

    if not explicit_glob:
        options.pop("file_glob", None)
        return

    if "file_glob" in options and options["file_glob"]:
        from app.engine.sources.filesystem_source import normalize_filesystem_file_glob

        options["file_glob"] = normalize_filesystem_file_glob(
            options["file_glob"], file_format=options.get("file_format", "csv")
        )
    else:
        options.pop("file_glob", None)


def _apply_user_deletion_requests(normalized: dict[str, Any], message: str = "") -> None:
    """Supprime les options et hints que l'utilisateur a explicitement demandé de retirer."""
    if not message or not isinstance(message, str):
        return
    msg_lower = message.lower()
    delete_keywords = (
        "supprim",
        "retir",
        "enlèv",
        "enlev",
        "delet",
        "remov",
        "sans ",
        "pas de ",
        "ne pas utiliser",
        "ne met pas",
        "n'utilise pas",
        "ignore",
    )
    if not any(kw in msg_lower for kw in delete_keywords):
        return

    source = _section(normalized, "source")
    source_options = _section(source, "options")
    hints = _section(source, "hints")
    destination = _section(normalized, "destination")
    dest_options = _section(destination, "options")

    # File glob
    if any(term in msg_lower for term in ("file_glob", "fileglob", "glob", "motif")):
        source_options.pop("file_glob", None)

    # Delimiter
    if any(term in msg_lower for term in ("delimiter", "délimiteur", "delimiteur", "séparateur", "separateur")):
        source_options.pop("delimiter", None)

    # Encoding
    if any(term in msg_lower for term in ("encoding", "encodage")):
        source_options.pop("encoding", None)

    # Pagination
    if any(term in msg_lower for term in ("paginator", "pagination", "page_size", "taille de page")):
        source_options.pop("paginator", None)
        source_options.pop("page_size", None)

    # Incremental cursor
    if any(term in msg_lower for term in ("incremental", "curseur", "cursor", "cursor_path")):
        hints.pop("incremental", None)

    # Primary key
    if any(term in msg_lower for term in ("primary_key", "clé primaire", "cle primaire")):
        hints["primary_key"] = []



def _connection_string_has_placeholders(conn_str: str) -> list[str]:
    """Retourne les placeholders littéraux détectés dans une connection_string."""
    issues: list[str] = []
    if _CONNECTION_PLACEHOLDER_HOST.search(conn_str):
        issues.append("host")
    if _CONNECTION_PLACEHOLDER_PORT.search(conn_str) or conn_str.endswith(":port"):
        issues.append("port")
    if re.search(r"/database([?]|$)", conn_str):
        issues.append("database")
    return issues


def detect_generation_anomalies(
    message: str,
    candidate: dict[str, Any],
) -> tuple[dict[str, str], list[str]]:
    """Détecte les patterns de bug connus avant validation Pydantic."""
    errors: dict[str, str] = {}
    questions: list[str] = []
    source = candidate.get("source") if isinstance(candidate.get("source"), dict) else {}
    source_type = source.get("type")
    options = source.get("options") if isinstance(source.get("options"), dict) else {}
    hints = source.get("hints") if isinstance(source.get("hints"), dict) else {}
    msg_lower = message.lower()

    # ── Bug 4 : placeholders littéraux host/port/database ──
    conn_str = options.get("connection_string")
    if isinstance(conn_str, str):
        placeholders = _connection_string_has_placeholders(conn_str)
        if placeholders:
            joined = ", ".join(placeholders)
            errors["source.options.connection_string"] = (
                f"La chaîne de connexion contient des valeurs modèle ({joined}) "
                "au lieu des vraies valeurs extraites de votre URL."
            )
            questions.append(
                f"Quelle est l'adresse réelle de la base (host, port, nom de base) ? "
                f"Les placeholders détectés : {joined}."
            )

    for field in ("host", "port", "database", "dbname"):
        value = options.get(field)
        if isinstance(value, str) and value.lower() == field:
            errors[f"source.options.{field}"] = (
                f"La valeur « {value} » est un nom de champ, pas une vraie valeur."
            )
            questions.append(f"Quelle est la vraie valeur pour « {field} » ?")

    # ── Bug 1 : primary_key confondu avec curseur ──
    primary_key = hints.get("primary_key", [])
    if not isinstance(primary_key, list):
        primary_key = [primary_key] if primary_key else []
    incremental = hints.get("incremental")
    cursor_path = incremental.get("cursor_path") if isinstance(incremental, dict) else None
    if primary_key and cursor_path:
        if any(str(col).lower() == str(cursor_path).lower() for col in primary_key):
            errors["source.hints.primary_key"] = (
                "La clé primaire et la colonne de curseur incrémental ne doivent pas "
                "être la même colonne."
            )
            questions.append(
                "Quelle est la clé primaire métier (ex. id) distincte du curseur incrémental ?"
            )

    # ── Bug 3 : pagination mentionnée mais absente ──
    if source_type == "rest_api":
        mentions_offset = any(
            token in msg_lower for token in ("pagination", "paginator", "offset", "page_size", "taille de page")
        )
        has_paginator = bool(options.get("paginator")) and options.get("paginator") != "auto"
        has_page_size = options.get("page_size") is not None
        if mentions_offset and not (has_paginator or has_page_size):
            errors["source.options.paginator"] = (
                "Vous avez mentionné une pagination, mais paginator/page_size sont absents."
            )
            questions.append(
                "Confirmez le type de pagination (offset, page_number, cursor…) et la taille de page."
            )

        page_size_match = re.search(
            r"(?:taille de page|page_size|page size)[^\d]{0,20}(\d{1,6})",
            msg_lower,
        )
        if page_size_match:
            expected_size = int(page_size_match.group(1))
            actual_size = options.get("page_size")
            if actual_size is not None and int(actual_size) != expected_size:
                errors["source.options.page_size"] = (
                    f"La taille de page demandée ({expected_size}) ne correspond pas "
                    f"à celle configurée ({actual_size})."
                )
                questions.append(f"Confirmez-vous une taille de page de {expected_size} ?")

    # ── Bug 2 : nom de table explicite ignoré ──
    explicit_tables = _explicit_table_names_from_message(message)
    configured_tables = _config_table_names(candidate)
    explicit_resource = options.get("_explicit_resource_name")
    if isinstance(explicit_resource, str):
        explicit_tables = [explicit_resource, *explicit_tables]

    for table in explicit_tables:
        if configured_tables and table.lower() not in {t.lower() for t in configured_tables}:
            errors["source.options.table_name"] = (
                f"Vous avez demandé la table « {table} », mais la configuration "
                f"utilise {configured_tables!r}."
            )
            questions.append(
                f"Confirmez-vous que la table cible doit s'appeler « {table} » "
                "(et non une valeur déduite de l'endpoint) ?"
            )
            break

    # ── Bug 6 : champs d'anonymisation dans hints ──
    for forbidden in ("hash_fields", "mask_fields", "drop_fields"):
        if forbidden in hints:
            errors[f"source.hints.{forbidden}"] = (
                "L'anonymisation doit être configurée via source.adapters, pas dans hints."
            )
            questions.append(
                "Quels champs souhaitez-vous hacher, masquer ou supprimer via un adaptateur anonymize ?"
            )

    return errors, questions


def _rescue_misplaced_dataset_name(normalized: dict[str, Any]) -> None:
    """Récupère un nom de dataset placé à la racine du JSON (très fréquent avec les réponses très courtes)."""
    # Si le LLM met dataset_name ou dataset_cible à la racine
    root_dataset = normalized.pop("dataset", None) or normalized.pop("dataset_name", None) or normalized.pop("dataset_cible", None)
    if isinstance(root_dataset, str) and root_dataset:
        _section(normalized, "destination")["dataset_name"] = root_dataset
    
    # Si le LLM met dataset ou name dans destination au lieu de dataset_name
    dest = normalized.get("destination")
    if isinstance(dest, dict):
        misplaced = dest.pop("dataset", None) or dest.pop("name", None)
        if isinstance(misplaced, str) and misplaced and "dataset_name" not in dest:
            dest["dataset_name"] = misplaced


def _normalize_incremental_cursor(normalized: dict[str, Any]) -> None:
    """Corrige l'erreur fréquente du LLM qui utilise 'cursor' au lieu de 'cursor_path'."""
    source = _section(normalized, "source")
    hints = source.get("hints") if isinstance(source.get("hints"), dict) else {}
    incremental = hints.get("incremental")
    if isinstance(incremental, dict):
        if "cursor" in incremental and "cursor_path" not in incremental:
            incremental["cursor_path"] = incremental.pop("cursor")


def _rescue_misplaced_adapter_fields(normalized: dict[str, Any]) -> None:
    """Récupère et nettoie adapters et champs d'anonymisation mal placés dans source.hints ou source.options."""
    source = _section(normalized, "source")
    hints = source.get("hints") if isinstance(source.get("hints"), dict) else {}
    options = source.get("options") if isinstance(source.get("options"), dict) else {}

    # 1. Récupérer adapters si placé par erreur dans hints ou options
    misplaced_adapters = None
    if isinstance(hints, dict) and "adapters" in hints:
        misplaced_adapters = hints.pop("adapters")
    if isinstance(options, dict) and "adapters" in options:
        misplaced_adapters = misplaced_adapters or options.pop("adapters")

    if misplaced_adapters and isinstance(misplaced_adapters, list):
        existing_adapters = source.get("adapters")
        if isinstance(existing_adapters, list):
            source["adapters"] = existing_adapters + misplaced_adapters
        else:
            source["adapters"] = misplaced_adapters

    # 2. Nettoyer adapters s'il est vide, None ou non-list
    adapters_val = source.get("adapters")
    if adapters_val is None or adapters_val == [] or adapters_val is False:
        source.pop("adapters", None)
    elif isinstance(adapters_val, list):
        clean_adapters = []
        for item in adapters_val:
            if isinstance(item, dict) and item.get("type"):
                clean_adapters.append(item)
            elif isinstance(item, str):
                clean_adapters.append({"type": item, "params": {}})
        if clean_adapters:
            source["adapters"] = clean_adapters
        else:
            source.pop("adapters", None)

    # 3. Convertir hash_fields/mask_fields/drop_fields mal placés en adapter anonymize
    _ADAPTER_FIELDS = ("hash_fields", "mask_fields", "drop_fields")
    rescued: dict[str, Any] = {}
    for field in _ADAPTER_FIELDS:
        if isinstance(hints, dict) and field in hints:
            value = hints.pop(field)
            if value:
                rescued[field] = value
        if field in options:
            value = options.pop(field)
            if value and field not in rescued:
                rescued[field] = value
        if field in source and field not in rescued:
            value = source.pop(field)
            if value:
                rescued[field] = value

    if not rescued:
        return

    adapters: list[dict[str, Any]] = source.get("adapters") if isinstance(source.get("adapters"), list) else []
    existing = next((a for a in adapters if isinstance(a, dict) and a.get("type") == "anonymize"), None)
    if existing is None:
        existing = {"type": "anonymize", "params": {}}
        adapters.append(existing)

    params = existing.setdefault("params", {})
    for field, value in rescued.items():
        if field not in params or not params[field]:
            params[field] = value

    source["adapters"] = adapters


def find_missing_fields(candidate: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Construit les questions nécessaires avant la validation du moteur."""
    missing: list[str] = []
    questions: list[str] = []

    def require(path: str, question: str, value: Any) -> None:
        if value is None or value == "" or value == []:
            missing.append(path)
            questions.append(question)

    source = candidate.get("source") if isinstance(candidate.get("source"), dict) else {}
    destination = candidate.get("destination") if isinstance(candidate.get("destination"), dict) else {}
    hints = source.get("hints") if isinstance(source.get("hints"), dict) else {}
    source_options = source.get("options") if isinstance(source.get("options"), dict) else {}
    destination_options = (
        destination.get("options") if isinstance(destination.get("options"), dict) else {}
    )

    # Le nom est auto-généré par _ensure_pipeline_name_and_description si absent.
    require("source.type", "Quelle est la source : sql, rest_api ou filesystem ?", source.get("type"))
    require("destination.type", "Quelle destination utiliser ?", destination.get("type"))
    require("destination.dataset_name", "Quel dataset cible faut-il utiliser ?", destination.get("dataset_name"))

    source_type = source.get("type")
    if source_type:
        try:
            for field in get_source_class(source_type).option_schema():
                if field.required:
                    require(
                        f"source.options.{field.name}",
                        f"Quelle valeur pour « {field.label} » ?",
                        source_options.get(field.name),
                    )
            # Le moteur SQL accepte toutes les tables, mais l'IA doit proposer
            # une cible explicite pour éviter un chargement involontairement large.
            if source_type == "sql":
                require(
                    "source.options.table_names",
                    "Quelle(s) table(s) SQL faut-il ingérer ?",
                    source_options.get("table_names"),
                )
            elif source_type == "filesystem":
                bucket = source_options.get("bucket_url")
                if isinstance(bucket, str) and bucket.strip():
                    if not (bucket.startswith("file://") or "/" in bucket or "\\" in bucket or ":" in bucket or bucket.startswith("s3://") or bucket.startswith("gs://")):
                        missing.append("source.options.bucket_url")
                        questions.append(
                            f"Quel est le chemin d'accès complet (dossier ou URL) pour localiser le fichier « {bucket} » ?"
                        )
        except ConfigError:
            missing.append("source.type")
            questions.append("Le type de source doit être sql, rest_api ou filesystem.")

    destination_type = destination.get("type")
    if destination_type:
        try:
            for field in destination_option_schema(destination_type):
                if field.required:
                    require(
                        f"destination.options.{field.name}",
                        f"Quelle valeur pour « {field.label} » ?",
                        destination_options.get(field.name),
                    )
        except ConfigError:
            missing.append("destination.type")
            questions.append("Le type de destination n'est pas pris en charge.")

    if hints.get("write_disposition") == "merge":
        require(
            "source.hints.primary_key",
            "Quelle clé primaire permet de fusionner les lignes ?",
            hints.get("primary_key"),
        )

    return missing, questions


def format_validation_errors(errors: dict[str, str]) -> dict[str, str]:
    """Traduit et enrichit les erreurs avec des questions actionnables."""
    humanized = humanize_validation_errors(errors)
    enriched: dict[str, str] = {}
    for field, msg in humanized.items():
        actionable = _ACTIONABLE_QUESTIONS.get(field.replace(" → ", "."), "")
        if actionable and actionable not in msg:
            enriched[field] = f"{msg} {actionable}".strip()
        else:
            enriched[field] = msg
    return enriched


_ACTIONABLE_QUESTIONS: dict[str, str] = {
    "source.hints.primary_key": "Quelle colonne identifie uniquement chaque ligne (ex. id) ?",
    "source.hints.incremental.cursor_path": "Quelle colonne sert de curseur incrémental (ex. updated_at) ?",
    "source.hints.hash_fields": "Utilisez source.adapters avec type anonymize — quels champs hacher ?",
    "source.hints.mask_fields": "Utilisez source.adapters avec type anonymize — quels champs masquer ?",
    "source.hints.drop_fields": "Utilisez source.adapters avec type anonymize — quels champs supprimer ?",
    "source.options.connection_string": "Fournissez l'URL complète avec le vrai host, port et nom de base.",
    "source.options.paginator": "Quel mode de pagination l'API utilise-t-elle (offset, page_number, cursor) ?",
    "source.options.page_size": "Quelle taille de page souhaitez-vous (ex. 1000) ?",
    "source.options.table_name": "Quel nom exact doit avoir la table cible ?",
    "destination.dataset_name": "Quel nom de dataset/schéma cible souhaitez-vous ?",
}


def validate_generated_config(candidate: dict[str, Any]) -> PipelineConfig:
    """Réutilise le modèle et les règles moteur du formulaire existant."""
    config = PipelineConfig.model_validate(normalize_extracted_config(candidate))
    if config.source.hints.write_disposition == "merge" and not config.source.hints.primary_key:
        raise ConfigError(
            "Le mode merge exige une clé primaire.",
            field_errors={"source.hints.primary_key": "champ obligatoire pour merge"},
        )
    from app.engine.pipeline import GenericPipeline

    GenericPipeline(config).validate()
    return config


_PYDANTIC_TRANSLATIONS: dict[str, str] = {
    "Extra inputs are not permitted": "Ce champ n'existe pas dans le schéma attendu. Vérifiez le nom du champ.",
    "Field required": "Ce champ est obligatoire. Quelle valeur souhaitez-vous utiliser ?",
    "Input should be a valid string": "Une valeur texte est attendue ici.",
    "Input should be a valid integer": "Un nombre entier est attendu (ex: 5432).",
    "Input should be a valid list": "Une liste de valeurs est attendue (ex: [\"id\", \"name\"]).",
    "Input should be a valid boolean": "Une valeur vrai/faux est attendue (true ou false).",
    "Input should be a valid dict": "Un objet clé/valeur est attendu.",
    "value is not a valid enumeration member": "Valeur non reconnue.",
    "String should match pattern": "Le format du texte ne correspond pas au format attendu.",
    "Value error, ": "",
    "none is not an allowed value": "Ce champ ne peut pas être vide.",
}


def humanize_validation_errors(errors: dict[str, str]) -> dict[str, str]:
    """Traduit les messages d'erreur Pydantic en langage naturel compréhensible."""
    humanized: dict[str, str] = {}
    for field, msg in errors.items():
        translated = msg
        if re.match(r"^\d+ validation error", translated):
            translated = "La configuration contient des champs invalides ou inattendus."
        for pattern, replacement in _PYDANTIC_TRANSLATIONS.items():
            if pattern in translated:
                translated = translated.replace(pattern, replacement)
        field_label = field.replace(".", " → ") if "." in field else field
        humanized[field_label] = translated.strip()
    return humanized


def build_assistant_message(
    *,
    missing_fields: list[str],
    questions: list[str],
    validation_errors: dict[str, str],
    yaml: str | None,
    run_error: str | None = None,
    suggested_changes: list[SuggestedChange] | None = None,
    auto_analyze: bool = False,
    config: dict[str, Any] | None = None,
    write_disposition_explanation: str | None = None,
) -> str:
    """Message conversationnel affiché à l'utilisateur après validation."""
    if run_error:
        error_kind = classify_error(run_error, config)
        intro = (
            "Le dernier lancement a échoué. Voici l'erreur remontée par le moteur :\n\n"
            f"**{run_error.strip()}**"
        )

        # ── Erreur d'environnement : roadmap manuel, pas de correction auto ──
        if error_kind == "environment":
            roadmap = build_environment_roadmap(run_error)
            return f"{intro}\n\n{roadmap}"

        # ── Erreur de configuration : correction automatique proposée ──
        suggestions_block = format_suggestions_message(suggested_changes or [])
        if auto_analyze and suggestions_block:
            intro = f"{intro}\n\n{suggestions_block}"
        elif not auto_analyze:
            intro = (
                f"{intro}\n\n"
                "Souhaitez-vous ajuster la configuration ? Indiquez ce que vous voulez "
                "changer (colonne curseur, clé primaire, pagination, endpoint, etc.)."
            )
        if yaml and not auto_analyze:
            suffix = (
                "Une version corrigée est prête dans l'aperçu YAML — testez la connexion "
                "ou précisez d'autres modifications."
            )
            return f"{intro}\n\n{suffix}" if intro else suffix
        if validation_errors:
            human_errors = format_validation_errors(validation_errors)
            details = "\n".join(f"- **{field}** : {msg}" for field, msg in human_errors.items())
            return f"{intro}\n\nProblèmes détectés dans ma proposition :\n{details}"
        if questions:
            details = "\n".join(f"- {q}" for q in questions)
            return f"{intro}\n\nIl me manque encore :\n{details}"
        return intro

    if yaml:
        intro = ""
        if write_disposition_explanation:
            intro = f"{write_disposition_explanation}\n\n"
        return (
            f"{intro}La configuration est prête et validée par le moteur. "
            "Vous pouvez tester la connexion, enregistrer le pipeline ou le lancer directement. "
            "Dites-moi si vous souhaitez modifier quelque chose."
        )

    if validation_errors:
        human_errors = format_validation_errors(validation_errors)
        details = "\n".join(f"- **{field}** : {msg}" for field, msg in human_errors.items())
        return (
            "Je n'ai pas pu valider entièrement la configuration. "
            "Pouvez-vous corriger ou préciser les points suivants ?\n\n"
            f"{details}"
        )

    if questions:
        # Conversationnel pour l'arbre de décision
        if len(questions) == 1 and missing_fields == ["source.hints.write_disposition"]:
            return questions[0]

        details = "\n".join(f"- {q}" for q in questions)
        intro = ""
        if write_disposition_explanation:
            intro = f"{write_disposition_explanation}\n\n"
        return (
            f"{intro}J'ai besoin de quelques précisions avant de finaliser le pipeline :\n\n"
            f"{details}\n\n"
            "Répondez dans le chat avec les valeurs manquantes."
        )

    return "Décrivez le pipeline que vous souhaitez créer (source, destination, mode de chargement)."
