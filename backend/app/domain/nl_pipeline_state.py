"""État et validation de la génération de pipelines en langage naturel."""

from __future__ import annotations

from typing import Any, Literal, TypedDict

from app.core.errors import ConfigError
from app.domain.error_suggestions import (
    SuggestedChange,
    build_environment_roadmap,
    classify_error,
    format_suggestions_message,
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


def _section(parent: dict[str, Any], key: str) -> dict[str, Any]:
    section = parent.get(key)
    if not isinstance(section, dict):
        section = {}
        parent[key] = section
    return section


def _option_names(schema) -> set[str]:
    return {field.name for field in schema}


def _relocate_root_source_options(normalized: dict[str, Any]) -> None:
    """Déplace les options source laissées à la racine par l'IA."""
    source = _section(normalized, "source")
    options = _section(source, "options")
    for key in (
        "connection_string",
        "schema",
        "table_names",
        "base_url",
        "endpoints",
        "bucket_url",
        "file_format",
        "table_name",
    ):
        if key in normalized:
            options.setdefault(key, normalized.pop(key))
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


def normalize_extracted_config(candidate: dict[str, Any]) -> dict[str, Any]:
    """Réorganise les champs mal placés par l'IA avant validation."""
    normalized = dict(candidate)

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
    _normalize_misplaced_options(normalized)
    _rescue_misplaced_adapter_fields(normalized)

    return normalized


def _rescue_misplaced_adapter_fields(normalized: dict[str, Any]) -> None:
    """Convertit hash_fields/mask_fields/drop_fields mal placés en adapter anonymize.

    L'IA place parfois ces champs dans source.hints ou à la racine au lieu de
    source.adapters. Ce fallback les récupère automatiquement pour éviter une
    erreur de validation Pydantic (extra_forbidden sur SourceHints).
    """
    _ADAPTER_FIELDS = ("hash_fields", "mask_fields", "drop_fields")

    source = _section(normalized, "source")
    hints = source.get("hints") if isinstance(source.get("hints"), dict) else {}

    # Récupère les champs depuis source.hints
    rescued: dict[str, Any] = {}
    for field in _ADAPTER_FIELDS:
        if field in hints:
            value = hints.pop(field)
            if value:
                rescued[field] = value

    # Récupère aussi depuis la racine de source (autre erreur fréquente)
    for field in _ADAPTER_FIELDS:
        if field in source and field not in rescued:
            value = source.pop(field)
            if value:
                rescued[field] = value

    # Si rien à sauver, on s'arrête
    if not rescued:
        return

    # Fusionne avec un adapter anonymize existant ou en crée un nouveau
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

    require("name", "Quel nom technique donner au pipeline ?", candidate.get("name"))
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
        if yaml:
            suffix = (
                "Une version corrigée est prête dans l'aperçu YAML — testez la connexion "
                "ou précisez d'autres modifications."
            )
            return f"{intro}\n\n{suffix}" if intro else suffix
        if validation_errors:
            details = "\n".join(f"- `{field}` : {msg}" for field, msg in validation_errors.items())
            return f"{intro}\n\nProblèmes détectés dans ma proposition :\n{details}"
        if questions:
            details = "\n".join(f"- {q}" for q in questions)
            return f"{intro}\n\nIl me manque encore :\n{details}"
        return intro

    if yaml:
        return (
            "La configuration est prête et validée par le moteur. "
            "Vous pouvez tester la connexion, enregistrer le pipeline ou le lancer directement. "
            "Dites-moi si vous souhaitez modifier quelque chose."
        )

    if validation_errors:
        details = "\n".join(f"- `{field}` : {msg}" for field, msg in validation_errors.items())
        return (
            "Je n'ai pas pu valider entièrement la configuration. "
            "Pouvez-vous corriger ou préciser les points suivants ?\n\n"
            f"{details}"
        )

    if questions:
        details = "\n".join(f"- {q}" for q in questions)
        return (
            "J'ai besoin de quelques précisions avant de finaliser le pipeline :\n\n"
            f"{details}\n\n"
            "Répondez dans le chat avec les valeurs manquantes."
        )

    return "Décrivez le pipeline que vous souhaitez créer (source, destination, mode de chargement)."
