"""Analyse heuristique des erreurs de run pour suggérer des corrections de config."""

from __future__ import annotations

import json
import re
from typing import Any, Literal, TypedDict


class SuggestedChange(TypedDict):
    field: str
    issue: str
    suggestion: str


_AUTO_ANALYZE_MESSAGE = "__AUTO_ANALYZE__"


def is_auto_analyze_message(message: str) -> bool:
    return message.strip() == _AUTO_ANALYZE_MESSAGE


def is_fix_confirmation(message: str) -> bool:
    """Détecte une confirmation utilisateur pour appliquer les corrections."""
    normalized = message.strip().lower()
    confirmations = (
        "oui",
        "oui, applique",
        "oui, applique les corrections",
        "oui, applique les corrections suggérées",
        "applique les corrections",
        "applique les corrections suggérées",
        "corrige",
        "corrige automatiquement",
        "ok",
        "d'accord",
        "vas-y",
        "go",
    )
    return normalized in confirmations or normalized.startswith("oui,")


def _config_path(config: dict[str, Any] | None, *keys: str, default: Any = None) -> Any:
    if not config:
        return default
    node: Any = config
    for key in keys:
        if not isinstance(node, dict):
            return default
        node = node.get(key)
    return node if node is not None else default


def _hint(config: dict[str, Any] | None, key: str, default: Any = None) -> Any:
    return _config_path(config, "source", "hints", key, default=default)


def _source_option(config: dict[str, Any] | None, key: str, default: Any = None) -> Any:
    return _config_path(config, "source", "options", key, default=default)


def analyze_run_error(
    run_error: str,
    config: dict[str, Any] | None = None,
) -> list[SuggestedChange]:
    """Propose des corrections de configuration à partir d'une erreur d'exécution."""
    if not run_error.strip():
        return []

    error = run_error.strip()
    lower = error.lower()
    suggestions: list[SuggestedChange] = []
    seen_fields: set[str] = set()

    def add(field: str, issue: str, suggestion: str) -> None:
        if field in seen_fields:
            return
        seen_fields.add(field)
        suggestions.append({"field": field, "issue": issue, "suggestion": suggestion})

    cursor_path = _hint(config, "incremental", {}).get("cursor_path") if isinstance(_hint(config, "incremental"), dict) else None
    primary_key = _hint(config, "primary_key", [])
    write_disposition = _hint(config, "write_disposition")
    source_type = _config_path(config, "source", "type")

    # --- Curseur incrémental ---
    if any(
        token in lower
        for token in (
            "cursor",
            "incremental",
            "updated_at",
            "created_at",
            "modified_at",
            "last_modified",
        )
    ) and any(token in lower for token in ("not found", "missing", "unknown", "invalid", "introuvable", "inexistant")):
        add(
            "source.hints.incremental.cursor_path",
            "La colonne curseur semble absente ou incorrecte dans les données source.",
            "Utilisez une colonne réellement présente (ex. `id`, `updated_at`, `created_at`) "
            "ou passez en mode append sans incrémental.",
        )

    column_match = re.search(r"(?:column|field|champ)\s+[`'\"]?(\w+)[`'\"]?\s+(?:not found|unknown|missing|introuvable)", lower)
    if column_match:
        col = column_match.group(1)
        if cursor_path and col.lower() == str(cursor_path).lower():
            add(
                "source.hints.incremental.cursor_path",
                f"La colonne « {col} » utilisée comme curseur n'existe pas.",
                "Choisissez une autre colonne date ou identifiant stable, ou désactivez l'incrémental.",
            )
        elif isinstance(primary_key, list) and col in primary_key:
            add(
                "source.hints.primary_key",
                f"La clé primaire « {col} » est absente des données.",
                "Indiquez une clé présente dans la source (ex. `id`) ou passez en append.",
            )
        else:
            add(
                "source.options",
                f"La colonne « {col} » est référencée mais introuvable.",
                "Vérifiez le schéma source, les endpoints ou les filtres de la requête.",
            )

    # --- Clé primaire / merge ---
    if any(token in lower for token in ("primary key", "primary_key", "merge", "duplicate", "duplicat", "unique constraint")):
        pk_display = ", ".join(primary_key) if isinstance(primary_key, list) and primary_key else "non définie"
        add(
            "source.hints.primary_key",
            "Le mode merge ou la contrainte d'unicité pose problème.",
            f"Clé actuelle : {pk_display}. Utilisez un identifiant unique stable (ex. `id`) "
            "distinct du curseur incrémental.",
        )

    if write_disposition == "merge" and not primary_key:
        add(
            "source.hints.primary_key",
            "Le mode merge exige une clé primaire.",
            "Ajoutez une clé unique (ex. `[\"id\"]`) ou passez en append/replace.",
        )

    # --- Format de connexion invalide (dlt ConnectionStringCredentials) ---
    if "connectionstringcredentials" in lower and "cannot parse" in lower:
        field = "destination.options.connection_string" if "destination" in lower else "source.options.connection_string"
        add(
            field,
            "La chaîne de connexion ne respecte pas le format attendu par dlt.",
            "Le format doit être : `driver://username:password@host:port/database`. Vérifiez qu'il n'y a pas de caractères spéciaux non encodés dans le mot de passe.",
        )

    # --- Variable d'environnement manquante (détection par message FR du moteur) ---
    if "variable d'environnement" in lower and "n'est pas définie" in lower:
        var_match = re.search(r"'([A-Za-z_][A-Za-z0-9_]*)'", run_error)
        var_name = var_match.group(1) if var_match else "<NOM_VARIABLE>"
        add(
            "destination.options.connection_string" if "destination" in lower or source_type != "sql" else "source.options.connection_string",
            f"La variable d'environnement `{var_name}` n'est pas définie sur le serveur.",
            f"Ajoutez `{var_name}=votre_valeur` dans le fichier `backend/.env` puis redémarrez le serveur.",
        )

    # --- Connexion source ---
    if "invalid literal for int()" in lower and "port" in lower:
        add(
            "source.options.connection_string",
            "Le port dans la chaîne de connexion est invalide ou contient le mot littéral 'port'.",
            "Remplacez ':port' par un numéro de port réel (ex: ':5432' pour Postgres, ':3306' pour MySQL, ':1433' pour SQL Server) dans la chaîne de connexion.",
        )
    elif "could not translate host name" in lower or "name or service not known" in lower:
        conn_str = _source_option(config, "connection_string")
        if isinstance(conn_str, str) and ("@host:" in conn_str or "@host/" in conn_str):
            add(
                "source.options.connection_string",
                "Le nom d'hôte 'host' dans la chaîne de connexion est un espace réservé (placeholder) non configuré.",
                "Remplacez 'host' par l'adresse ou IP réelle de votre serveur de base de données (ex: 'localhost' ou '127.0.0.1' en local) dans la chaîne de connexion.",
            )
        else:
            add(
                "source.options.connection_string" if source_type == "sql" else "source.options.base_url",
                "Le nom d'hôte de la source est introuvable ou mal résolu (DNS).",
                "Vérifiez l'adresse/IP saisie et assurez-vous que la machine est accessible sur le réseau.",
            )
    elif any(token in lower for token in ("connection refused", "could not connect", "timeout", "timed out", "unreachable", "network", "host", "connexion", "getaddrinfo failed")):
        add(
            "source.options.connection_string" if source_type == "sql" else "source.options.base_url",
            "La source est injoignable ou le délai est dépassé.",
            "Vérifiez l'URL/hôte, le port, le pare-feu et que le service source est démarré.",
        )

    # --- Authentification ---
    if any(token in lower for token in ("401", "403", "unauthorized", "forbidden", "authentication", "authentification", "invalid credentials", "access denied")):
        if source_type == "rest_api":
            add(
                "source.options.headers",
                "L'API refuse l'authentification.",
                "Vérifiez le token ou les en-têtes (`Authorization`, clé API) via `${VAR}`.",
            )
        else:
            add(
                "source.options.connection_string",
                "Identifiants source invalides ou permissions insuffisantes.",
                "Contrôlez utilisateur, mot de passe et droits d'accès (${VAR}).",
            )

    # --- Endpoint REST ---
    if any(token in lower for token in ("404", "not found", "endpoint", "route")) and source_type == "rest_api":
        endpoints = _source_option(config, "endpoints", [])
        add(
            "source.options.endpoints",
            "L'endpoint REST semble incorrect ou introuvable.",
            f"Vérifiez le chemin (actuel : {endpoints}) et `base_url`.",
        )

    # --- Pagination REST ---
    if any(token in lower for token in ("pagination", "paginator", "page_size", "offset", "limit", "page")):
        add(
            "source.options.paginator",
            "La pagination ne correspond pas à l'API.",
            "Ajustez `paginator` (offset, page_number, cursor…) et `page_size` selon la doc API.",
        )

    # --- Fichiers ---
    if ("utf-8" in lower or "codec" in lower) and ("codec can't decode" in lower or "invalid continuation byte" in lower or "unicodedecodeerror" in lower):
        if source_type == "filesystem":
            detected = _detect_encoding_from_config(config)
            if detected:
                add(
                    "source.options.encoding",
                    f"Erreur d'encodage UTF-8. Encodage détecté automatiquement : {detected}.",
                    f"L'encodage '{detected}' a été détecté dans le fichier source. "
                    f"Il sera appliqué automatiquement.",
                )
            else:
                add(
                    "source.options.encoding",
                    "Erreur d'encodage UTF-8 (certains caractères ne peuvent pas être décodés).",
                    "Spécifiez un encodage qui supporte les accents français (ex: 'latin-1' ou 'cp1252') dans les options de la source.",
                )
        else:
            add(
                "source.options.connection_string",
                "Erreur d'authentification ou d'encodage du serveur SQL.",
                "Vérifiez que la mot de passe et la chaîne de connexion sont corrects, et que les variables d'environnement (${POSTGRESQL_PASSWORD}) sont bien définies.",
            )
    elif "tokenizing data" in lower or ("expected" in lower and "fields" in lower and "line" in lower):
        if source_type == "filesystem":
            add(
                "source.options.delimiter",
                "Erreur de lecture du fichier CSV (nombre de colonnes inattendu ou problème de délimiteur).",
                "Spécifiez le bon délimiteur de colonnes (ex: ';' au lieu de ',' par défaut) dans les options de la source.",
            )
    elif source_type == "filesystem" and any(
        token in lower
        for token in ("file not found", "no such file", "bucket", "path", "fichier", "file_glob")
    ):
        bucket_url = str(_source_option(config, "bucket_url") or "")
        from app.engine.sources.filesystem_source import (
            find_local_source_file,
            normalize_filesystem_bucket_url,
        )

        fixed_url = normalize_filesystem_bucket_url(bucket_url) if bucket_url else bucket_url
        matched = find_local_source_file(
            bucket_url,
            file_glob=str(_source_option(config, "file_glob") or "") or None,
            table_name=str(_source_option(config, "table_name") or "") or None,
            file_format=str(_source_option(config, "file_format") or "csv"),
        )
        if "aucun fichier ne correspond" in lower or matched is not None:
            if matched is not None:
                add(
                    "source.options.file_glob",
                    f"Le fichier « {matched.name} » est bien dans le dossier, mais le motif de fichiers ne le visait pas.",
                    f"Utilisez `file_glob: **/{matched.name}`.",
                )
            else:
                add(
                    "source.options.file_glob",
                    "Le motif de fichiers ne correspond à aucun fichier du dossier (le dossier lui-même est peut-être correct).",
                    "Vérifiez `file_glob` (ex. `**/clients_test_utf8.csv` ou `**/*.csv`) plutôt que de changer le dossier.",
                )
        if bucket_url and fixed_url != bucket_url:
            add(
                "source.options.bucket_url",
                "L'URL locale Windows est mal formée (file://C:/ au lieu de file:///C:/).",
                f"Utilisez trois slashs : `{fixed_url}`.",
            )
        elif "aucun fichier ne correspond" not in lower and matched is None:
            add(
                "source.options.bucket_url",
                "Le chemin ou le bucket source est introuvable.",
                "Vérifiez `bucket_url`, les droits d'accès et le format (`file:///C:/...` sur Windows, `s3://`…).",
            )

    # --- Destination ---
    if any(token in lower for token in ("dataset", "schema", "destination", "duckdb", "postgres", "bigquery", "snowflake")):
        if "permission" in lower or "denied" in lower or "access" in lower:
            add(
                "destination.options",
                "Accès refusé à la destination.",
                "Vérifiez les credentials destination et les droits sur le dataset/c schéma.",
            )

    dataset = _config_path(config, "destination", "dataset_name")
    if dataset and "already exists" in lower:
        add(
            "destination.dataset_name",
            "Conflit sur le dataset cible.",
            f"Renommez le dataset « {dataset} » ou nettoyez la destination.",
        )

    if not suggestions:
        add(
            "configuration",
            "Erreur non reconnue automatiquement.",
            "Décrivez ce que vous souhaitez modifier (source, destination, clés, pagination…) "
            "ou répondez « oui » pour que j'essaie une correction automatique.",
        )

    return suggestions


def _detect_encoding_from_config(config: dict[str, Any] | None) -> str | None:
    if not config:
        return None
    try:
        from app.engine.encoding_detector import detect_encoding_for_config
        return detect_encoding_for_config(config)
    except Exception:
        return None


def _ensure_section(parent: dict[str, Any], key: str) -> dict[str, Any]:
    section = parent.get(key)
    if not isinstance(section, dict):
        section = {}
        parent[key] = section
    return section

def apply_heuristic_fixes(
    config: dict[str, Any] | None,
    suggestions: list[SuggestedChange],
) -> dict[str, Any]:
    """Applique automatiquement les corrections heuristiques à la configuration."""
    if not config:
        return {}

    fixed = json.loads(json.dumps(config))
    source = _ensure_section(fixed, "source")
    source_options = _ensure_section(source, "options")
    hints = _ensure_section(source, "hints")
    destination = _ensure_section(fixed, "destination")

    for sug in suggestions:
        field = sug["field"]
        if field == "source.hints.primary_key":
            if not hints.get("primary_key"):
                hints["primary_key"] = ["id"]
        elif field == "source.hints.incremental.cursor_path":
            if isinstance(hints.get("incremental"), dict):
                hints["incremental"]["cursor_path"] = "updated_at"
            else:
                hints["incremental"] = {"cursor_path": "updated_at"}
        elif field == "source.options.paginator":
            source_options["paginator"] = "offset"
            if "page_size" not in source_options:
                source_options["page_size"] = 100
        elif field == "source.hints.write_disposition":
            if hints.get("write_disposition") == "merge" and not hints.get("primary_key"):
                hints["primary_key"] = ["id"]
        elif field == "source.options.connection_string":
            conn_str = source_options.get("connection_string")
            if isinstance(conn_str, str):
                # Fix literal 'port' placeholder
                if ":port" in conn_str:
                    if conn_str.startswith("postgresql"):
                        conn_str = conn_str.replace(":port", ":5432")
                    elif conn_str.startswith("mysql"):
                        conn_str = conn_str.replace(":port", ":3306")
                    elif conn_str.startswith("mssql"):
                        conn_str = conn_str.replace(":port", ":1433")
                    else:
                        conn_str = conn_str.replace(":port", ":5432")
                # Fix literal 'host' placeholder
                if "@host:" in conn_str:
                    conn_str = conn_str.replace("@host:", "@localhost:")
                elif "@host/" in conn_str:
                    conn_str = conn_str.replace("@host/", "@localhost/")
                # Fix literal 'database' placeholder
                if "/database" in conn_str and not conn_str.endswith("/database"):
                    pass  # Keep it if it looks like a real name
                elif conn_str.endswith("/database"):
                    conn_str = conn_str[:-9] + "/mydb"
                source_options["connection_string"] = conn_str
        elif field == "source.options.encoding":
            detected = _detect_encoding_from_config(fixed)
            source_options["encoding"] = detected or "utf-8-sig"
        elif field == "source.options.delimiter":
            source_options["delimiter"] = ";"
        elif field == "source.options.bucket_url":
            url = source_options.get("bucket_url")
            if isinstance(url, str) and url.strip():
                from app.engine.sources.filesystem_source import normalize_filesystem_bucket_url

                source_options["bucket_url"] = normalize_filesystem_bucket_url(url)
        elif field == "source.options.file_glob":
            from app.engine.sources.filesystem_source import find_local_source_file, resolve_filesystem_file_glob

            match = find_local_source_file(
                str(source_options.get("bucket_url") or ""),
                file_glob=str(source_options.get("file_glob") or "") or None,
                table_name=str(source_options.get("table_name") or "") or None,
                file_format=str(source_options.get("file_format") or "csv"),
            )
            if match is not None:
                source_options["file_glob"] = f"**/{match.name}"
            else:
                source_options["file_glob"] = resolve_filesystem_file_glob(source_options)

    # Nettoyer les options spécifiques aux fichiers si la source n'est pas filesystem
    if source.get("type") != "filesystem":
        for key in ("encoding", "delimiter", "file_glob", "file_format", "bucket_url"):
            source_options.pop(key, None)

    from app.domain.nl_pipeline_state import normalize_extracted_config

    return normalize_extracted_config(fixed)



def format_suggestions_message(suggestions: list[SuggestedChange]) -> str:
    if not suggestions:
        return ""
    lines = ["💡 **Modifications recommandées par l'assistant :**"]
    for item in suggestions:
        lines.append(f"- **`{item['field']}`** — {item['issue']}")
        lines.append(f"  → *Suggestion* : {item['suggestion']}")
    lines.append("")
    lines.append(
        "❓ **Souhaitez-vous ajuster la configuration pour corriger ce problème et éviter d'autres erreurs ?**\n\n"
        "Répondez **\u00ab Oui \u00bb** ou cliquez sur **\u00ab Oui, corriger automatiquement \u00bb** pour appliquer ces ajustements."
    )
    return "\n".join(lines)


# ── Classification erreur : config vs environnement ────────────────────────

_ENV_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Modules Python manquants
    (re.compile(r"no module named ['\"]?(\S+)['\"]?", re.I), "missing_module"),
    (re.compile(r"modulenotfounderror", re.I), "missing_module"),
    (re.compile(r"importerror", re.I), "missing_module"),
    # Drivers ODBC / base de données système
    (re.compile(r"odbc driver", re.I), "missing_driver"),
    (re.compile(r"no odbc drivers", re.I), "missing_driver"),
    (re.compile(r"driver not found", re.I), "missing_driver"),
    (re.compile(r"pyodbc", re.I), "missing_driver"),
    # Variables d'environnement manquantes
    (re.compile(r"\$\{\w+\}", re.I), "missing_env"),
    (re.compile(r"environment variable.+not (set|defined|found)|variable d'environnement.+n'est pas (définie|définie|set|trouvée)", re.I), "missing_env"),
    (re.compile(r"keyerror.*[A-Z_]{3,}", re.I), "missing_env"),
    # SSL / certificats
    (re.compile(r"ssl", re.I), "ssl_error"),
    (re.compile(r"certificate", re.I), "ssl_error"),
    # Problèmes d'espace disque / permissions système
    (re.compile(r"permission denied", re.I), "permission_error"),
    (re.compile(r"no space left", re.I), "disk_error"),
    (re.compile(r"disk (full|quota)", re.I), "disk_error"),
]


_CONFIG_PATTERNS: list[re.Pattern[str]] = [
    # Motif de fichiers qui n'attrape rien : c'est le bucket_url ou le glob qui
    # est faux, même quand le chemin fautif contient une référence ${VAR}.
    re.compile(r"aucun fichier ne correspond|no files? (found|match)", re.I),
    re.compile(r"file not found|no such file", re.I),
]


def classify_error(run_error: str, config: dict[str, Any] | None = None) -> Literal["config", "environment"]:
    """Détermine si l'erreur est corrigeable par l'IA (config) ou nécessite une action manuelle (environnement)."""
    for pattern in _CONFIG_PATTERNS:
        if pattern.search(run_error):
            return "config"
    for pattern, _ in _ENV_PATTERNS:
        if pattern.search(run_error):
            return "environment"
    return "config"


def build_environment_roadmap(run_error: str) -> str:
    """Construit un guide étape par étape adapté à l'erreur d'environnement détectée."""
    error = run_error.strip()
    lower = error.lower()

    # --- Module Python manquant ---
    module_match = re.search(r"no module named ['\"]?([\w.]+)['\"]?", lower)
    if module_match or "modulenotfounderror" in lower or "importerror" in lower:
        pkg = module_match.group(1).split(".")[0] if module_match else "<package>"
        # Correspondances connues entre module et package pip
        pip_name = {
            "pyodbc": "pyodbc",
            "cx_oracle": "cx_Oracle",
            "psycopg2": "psycopg2-binary",
            "pymysql": "pymysql",
            "google": "google-cloud-bigquery",
            "snowflake": "snowflake-connector-python",
            "boto3": "boto3",
        }.get(pkg, pkg)
        return (
            f"🔧 **Librairie Python manquante : `{pkg}`**\n\n"
            "Cette erreur ne peut pas être corrigée automatiquement — elle nécessite une action sur le serveur.\n\n"
            "**Étapes à suivre :**\n"
            f"1. Ouvre un terminal dans le dossier `backend/`\n"
            f"2. Active le virtualenv : `.venv\\Scripts\\activate` (Windows) ou `source .venv/bin/activate` (Linux/Mac)\n"
            f"3. Installe le package : `pip install {pip_name}`\n"
            f"4. Redémarre le serveur FastAPI\n"
            f"5. Relance le pipeline"
        )

    # --- Driver ODBC manquant ---
    if any(t in lower for t in ("odbc", "pyodbc", "driver not found", "no odbc")):
        return (
            "🔧 **Driver ODBC manquant ou introuvable**\n\n"
            "L'accès à SQL Server via `mssql+pyodbc` nécessite deux composants système.\n\n"
            "**Étapes à suivre :**\n"
            "1. Vérifie que `pyodbc` est installé : `pip install pyodbc`\n"
            "2. Télécharge **ODBC Driver 17 ou 18 for SQL Server** depuis [Microsoft](https://learn.microsoft.com/fr-fr/sql/connect/odbc/download-odbc-driver-for-sql-server)\n"
            "3. Exécute l'installateur en tant qu'administrateur\n"
            "4. Redémarre le serveur FastAPI\n"
            "5. Ajuste la chaîne de connexion si le driver a changé : `driver=ODBC+Driver+18+for+SQL+Server`"
        )

    # --- Variable d'environnement manquante ---
    if re.search(r"\$\{\w+\}|environment variable|keyerror|variable d'environnement", lower):
        var_match = re.search(r"\$\{(\w+)\}|keyerror[^']*'([\w]+)'|variable d'environnement\s+'([^']+)'", error, re.I)
        var_name = ""
        if var_match:
            var_name = var_match.group(1) or var_match.group(2) or var_match.group(3) or ""
        if not var_name:
            var_name = "<NOM_VARIABLE>"
        return (
            f"🔧 **Variable d'environnement manquante : `{var_name}`**\n\n"
            "Cette erreur indique qu'un secret référencé dans la config (`${...}`) n'est pas défini sur le serveur.\n\n"
            "**Étapes à suivre :**\n"
            f"1. Ouvre le fichier `backend/.env`\n"
            f"2. Ajoute la ligne : `{var_name}=ta_valeur_ici`\n"
            f"3. Sauvegarde et redémarre le serveur FastAPI\n"
            f"4. Vérifie dans la page **YAML** que l'audit des secrets ne signale plus d'erreur"
        )

    # --- SSL ---
    if "ssl" in lower or "certificate" in lower:
        return (
            "🔧 **Problème de certificat SSL**\n\n"
            "La connexion à la source ou la destination est rejetée à cause du certificat TLS.\n\n"
            "**Étapes à suivre :**\n"
            "1. Si la source utilise un certificat auto-signé, ajoute `?sslmode=disable` (PostgreSQL) ou `TrustServerCertificate=yes` (SQL Server) dans la chaîne de connexion\n"
            "2. Ou fournis le chemin du fichier CA : option `ssl_ca_cert` selon le connecteur\n"
            "3. Ne désactive jamais SSL en production sans raison validée par ton équipe sécurité"
        )

    # --- Permission système ---
    if "permission denied" in lower:
        return (
            "🔧 **Permission refusée (système de fichiers ou base de données)**\n\n"
            "**Étapes à suivre :**\n"
            "1. Vérifie que l'utilisateur qui exécute le serveur a les droits en écriture sur le dossier de la base DuckDB ou du dataset\n"
            "2. Pour une base distante (PostgreSQL, BigQuery…), contrôle que le rôle ou le compte de service a les privilèges `INSERT`/`CREATE TABLE`\n"
            "3. Relance le pipeline après correction"
        )

    # --- Cas générique ---
    return (
        "🔧 **Erreur d'environnement détectée**\n\n"
        f"Message : `{error[:300]}`\n\n"
        "Cette erreur ne semble pas liée à la configuration du pipeline. "
        "L'agent ne peut pas la corriger automatiquement.\n\n"
        "**Étapes génériques :**\n"
        "1. Identifie le composant manquant ou mal configuré dans le message d'erreur\n"
        "2. Installe ou configure ce composant sur le serveur\n"
        "3. Redémarre le serveur FastAPI\n"
        "4. Relance le pipeline"
    )
