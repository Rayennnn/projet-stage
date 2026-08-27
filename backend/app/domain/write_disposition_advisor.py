"""Arbre de décision pour write_disposition et load_strategy."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

WriteDisposition = Literal["append", "replace", "merge"]
LoadStrategy = Literal[
    "insert_only",
    "delete_insert",
    "scd2",
    "upsert",
    "truncate_and_insert",
    "insert_from_staging",
    "staging_optimized",
]

_STAGING_DESTINATIONS = frozenset({"duckdb", "bigquery", "snowflake"})

_STEP_QUESTIONS: dict[str, str] = {
    "first_load": (
        "Est-ce la première fois que vous chargez cette table dans la destination "
        "(aucune donnée existante) ?"
    ),
    "mutable": (
        "Les enregistrements source peuvent-ils être modifiés ou supprimés après "
        "leur création (ex. mise à jour de statut, correction) ?"
    ),
    "history": (
        "Avez-vous besoin de conserver l'historique complet de chaque changement "
        "(audit, conformité, analyse temporelle), ou seulement l'état actuel de chaque ligne ?"
    ),
    "primary_key": (
        "Existe-t-il une clé primaire stable et fiable pour identifier chaque ligne "
        "de façon unique (ex. id, code client) ?"
    ),
    "replace_volume": (
        "Quel est le volume approximatif de données, et une indisponibilité temporaire "
        "de la table pendant le chargement est-elle acceptable ? "
        "(répondez par ex. « petit volume, indisponibilité OK » ou « gros volume, minimiser l'indisponibilité »)"
    ),
    "merge_modified_column": (
        "Existe-t-il une colonne indiquant la dernière modification de chaque ligne "
        "(ex. updated_at, date_modification) ?"
    ),
    "upsert_cursor": (
        "Quelle colonne doit servir de curseur incrémental pour l'upsert "
        "(ex. updated_at) ?"
    ),
    "merge_primary_key": (
        "Quelle(s) colonne(s) constituent la clé primaire pour le merge (ex. id) ?"
    ),
}

_EXPLICIT_DISPOSITION = re.compile(
    r"\b(?:mode|write_disposition|stratégie|strategy)\s*(?:de\s+)?(?:chargement|écriture)?\s*[:=]?\s*"
    r"(append|merge|replace|insert\s*only|upsert|scd2?)\b",
    re.I,
)


@dataclass
class WriteDispositionAdvice:
    """Résultat de l'arbre de décision."""

    needs_question: bool = False
    question: str | None = None
    step: str | None = None
    write_disposition: WriteDisposition | None = None
    load_strategy: LoadStrategy | None = None
    primary_key: list[str] = field(default_factory=list)
    incremental_cursor: str | None = None
    explanation: str | None = None
    explicit_override: bool = False
    contradiction_warning: str | None = None


def default_load_strategy(write_disposition: WriteDisposition) -> LoadStrategy:
    defaults: dict[WriteDisposition, LoadStrategy] = {
        "append": "insert_only",
        "merge": "delete_insert",
        "replace": "truncate_and_insert",
    }
    return defaults[write_disposition]


def load_strategies_for(write_disposition: WriteDisposition) -> list[LoadStrategy]:
    mapping: dict[WriteDisposition, list[LoadStrategy]] = {
        "append": ["insert_only"],
        "merge": ["delete_insert", "scd2", "upsert"],
        "replace": ["truncate_and_insert", "insert_from_staging", "staging_optimized"],
    }
    return mapping[write_disposition]


def load_strategy_catalog() -> dict[str, list[dict[str, str]]]:
    """Métadonnées pour le frontend."""
    return {
        "append": [
            {
                "value": "insert_only",
                "label": "Insert only",
                "description": "Ajout pur, sans mise à jour ni suppression (logs, événements).",
            },
        ],
        "merge": [
            {
                "value": "delete_insert",
                "label": "Delete-insert",
                "description": "Clé primaire stable, état le plus récent uniquement, sans colonne de modification.",
            },
            {
                "value": "scd2",
                "label": "SCD2",
                "description": "Historique complet de chaque changement (audit, conformité).",
            },
            {
                "value": "upsert",
                "label": "Upsert",
                "description": "Clé primaire + colonne de dernière modification pour un chargement incrémental.",
            },
        ],
        "replace": [
            {
                "value": "truncate_and_insert",
                "label": "Truncate & insert",
                "description": "Petit volume, refresh complet, indisponibilité temporaire tolérée.",
            },
            {
                "value": "insert_from_staging",
                "label": "Insert from staging",
                "description": "Volume moyen à grand, minimise le temps d'indisponibilité.",
            },
            {
                "value": "staging_optimized",
                "label": "Staging optimisé",
                "description": "Très gros volume, swap atomique (BigQuery, Snowflake, DuckDB).",
            },
        ],
    }


def advise_write_disposition(
    *,
    messages: list[dict[str, str]],
    current_hints: dict[str, Any] | None = None,
    destination_type: str | None = None,
) -> WriteDispositionAdvice:
    """Détermine write_disposition / load_strategy ou pose une question."""
    current_hints = current_hints or {}
    user_texts = [m["content"] for m in messages if m.get("role") == "user"]
    assistant_texts = [m["content"] for m in messages if m.get("role") == "assistant"]
    full_user = "\n".join(user_texts)
    latest_user = user_texts[-1].strip() if user_texts else ""
    last_assistant = assistant_texts[-1] if assistant_texts else ""

    explicit = _detect_explicit_disposition(full_user)

    existing_wd = current_hints.get("write_disposition")
    existing_ls = current_hints.get("load_strategy")
    if (
        existing_wd
        and existing_ls
        and assistant_texts
        and not _is_strategy_question(last_assistant)
    ):
        return WriteDispositionAdvice(
            write_disposition=existing_wd,
            load_strategy=existing_ls,
            primary_key=_as_list(current_hints.get("primary_key")),
            incremental_cursor=_cursor_from_hints(current_hints),
            explanation=_build_explanation(existing_wd, existing_ls),
        )

    if explicit == "append" and not _is_strategy_question(last_assistant):
        return _determined(
            "append",
            "insert_only",
            "Mode append demandé : chargement insert only, sans mise à jour des lignes existantes.",
        )
    if explicit == "merge" and not _is_strategy_question(last_assistant):
        strategy: LoadStrategy = "delete_insert"
        cursor = None
        if re.search(r"\bscd\s*2\b|\bhistorique\b", full_user, re.I):
            strategy = "scd2"
        elif re.search(r"\bupsert\b|updated_at|curseur", full_user, re.I):
            strategy = "upsert"
            cursor = "updated_at" if "updated_at" in full_user.lower() else None
        return WriteDispositionAdvice(
            write_disposition="merge",
            load_strategy=strategy,
            incremental_cursor=cursor,
            explanation=_build_explanation("merge", strategy),
        )
    if explicit == "replace" and not _is_strategy_question(last_assistant):
        strategy = "truncate_and_insert"
        if re.search(r"staging\s+optim|très gros|swap", full_user, re.I):
            strategy = "staging_optimized"
        elif re.search(r"insert\s+from\s+staging|indisponibilit|volume moyen", full_user, re.I):
            strategy = "insert_from_staging"
        return _determined("replace", strategy, _replace_explanation(strategy))
    answers = _infer_answers(messages, full_user, latest_user)

    # ── Étape 1 : première charge ──
    if answers.first_load is None:
        return _ask("first_load")

    if answers.first_load and answers.immutable_data:
        return _determined(
            "append",
            "insert_only",
            "Données immuables ou première charge : append (insert only) est le plus adapté.",
        )

    # ── Étape 2 : mutabilité ──
    if answers.mutable is None:
        return _ask("mutable")

    if not answers.mutable:
        return _determined(
            "append",
            "insert_only",
            "Données figées après création (type logs/événements) : append (insert only).",
        )

    # ── Étape 3 : historique ──
    if answers.needs_history is None:
        return _ask("history")

    if answers.needs_history:
        advice = _determined(
            "merge",
            "scd2",
            "Historique complet requis : merge en stratégie SCD2.",
        )
        return _apply_explicit_override(advice, explicit, full_user)

    # ── Étape 4 : clé primaire ──
    if answers.has_primary_key is None:
        return _ask("primary_key")

    if not answers.has_primary_key:
        # Branche replace → 5a
        if answers.replace_volume is None:
            return _ask("replace_volume")
        strategy = _pick_replace_strategy(answers.replace_volume, destination_type)
        advice = _determined(
            "replace",
            strategy,
            _replace_explanation(strategy),
        )
        return _apply_explicit_override(advice, explicit, full_user)

    # Branche merge → 5b
    if answers.has_modified_column is None:
        return _ask("merge_modified_column")

    if answers.has_modified_column:
        cursor = answers.cursor_column
        if not cursor:
            if _looks_like_cursor_answer(latest_user):
                cursor = _extract_column_name(latest_user)
            else:
                return _ask("upsert_cursor")
        pk = answers.primary_key_columns or ["id"]
        advice = WriteDispositionAdvice(
            write_disposition="merge",
            load_strategy="upsert",
            primary_key=pk,
            incremental_cursor=cursor,
            explanation=(
                f"Clé primaire + colonne de modification ({cursor}) : merge upsert "
                "avec chargement incrémental."
            ),
        )
        return _apply_explicit_override(advice, explicit, full_user)

    pk = answers.primary_key_columns
    if not pk:
        if _looks_like_pk_answer(latest_user):
            pk = _extract_column_list(latest_user)
        else:
            return _ask("merge_primary_key")
    advice = _determined(
        "merge",
        "delete_insert",
        "Clé primaire sans colonne de modification : merge delete-insert (état le plus récent).",
        primary_key=pk,
    )
    return _apply_explicit_override(advice, explicit, full_user)


@dataclass
class _InferredAnswers:
    first_load: bool | None = None
    immutable_data: bool = False
    mutable: bool | None = None
    needs_history: bool | None = None
    has_primary_key: bool | None = None
    primary_key_columns: list[str] | None = None
    has_modified_column: bool | None = None
    cursor_column: str | None = None
    replace_volume: str | None = None  # small | medium | large


def _infer_answers(
    messages: list[dict[str, str]],
    full_user: str,
    latest_user: str,
) -> _InferredAnswers:
    text = full_user.lower()
    answers = _InferredAnswers()

    # Inférences depuis le message initial
    if re.search(r"première\s+(fois|charge)|first\s+load|jamais\s+charg|table\s+vide", text):
        answers.first_load = True
    if re.search(r"déjà\s+charg|deja\s+charg|already\s+loaded|pas\s+la\s+première", text):
        answers.first_load = False

    if re.search(r"\b(logs?|événements|events?|immuables?|append\s*only|insert\s*only)\b", text):
        answers.immutable_data = True
        answers.mutable = False

    if re.search(r"\b(modifiables?|mises?\s+à\s+jour|supprim|updat|mutable)\b", text):
        answers.mutable = True
    if re.search(r"\b(figées?|immuables?|jamais\s+modifi)\b", text):
        answers.mutable = False

    if re.search(r"\b(historique|audit|scd\s*2|conformité|traçabilité)\b", text):
        answers.needs_history = True
    if re.search(
        r"\b(état\s+actuel|sans\s+historique|pas\s+d['']historique|dernière\s+version\s+seulement)\b",
        text,
    ):
        answers.needs_history = False

    if re.search(r"\b(clé\s+primaire|primary\s+key|\bid\b\s+comme\s+clé)\b", text):
        answers.has_primary_key = True
    if re.search(r"\b(pas\s+de\s+clé|sans\s+clé\s+primaire|no\s+primary\s+key)\b", text):
        answers.has_primary_key = False

    pk_match = re.search(r"(?:clé\s+primaire|primary\s+key)\s*[:=]?\s*[`\"']?(\w+)[`\"']?", text)
    if pk_match:
        answers.primary_key_columns = [pk_match.group(1)]

    if re.search(r"\b(updated_at|modified_at|date_modification|dernière\s+modification)\b", text):
        answers.has_modified_column = True
        cursor_match = re.search(
            r"(?:curseur|cursor|updated_at|modified_at|date_modification)\s*[:=]?\s*[`\"']?(\w+)[`\"']?",
            text,
        )
        if cursor_match:
            answers.cursor_column = cursor_match.group(1)
        elif "updated_at" in text:
            answers.cursor_column = "updated_at"
        elif "modified_at" in text:
            answers.cursor_column = "modified_at"
    if re.search(
        r"pas de colonne de modification|sans colonne de modification|aucune colonne de modification",
        text,
    ):
        answers.has_modified_column = False

    if re.search(r"\b(petit\s+volume|small\s+volume|truncate)\b", text):
        answers.replace_volume = "small"
    if re.search(r"\b(gros\s+volume|very\s+large|staging\s+optim|swap\s+atomique)\b", text):
        answers.replace_volume = "large"
    if re.search(r"\b(volume\s+moyen|minimiser.*indisponibilit|insert\s+from\s+staging)\b", text):
        answers.replace_volume = "medium"

    # Rejouer TOUTES les paires question assistant → réponse utilisateur
    # (pas seulement la dernière), sinon un « oui » à l'étape 2 fait oublier l'étape 1.
    for question, reply in _strategy_qa_pairs(messages):
        _apply_reply_to_step(answers, question, reply)

    if latest_user and messages:
        last_assistant = next(
            (m["content"] for m in reversed(messages) if m.get("role") == "assistant"),
            "",
        )
        if last_assistant:
            _apply_reply_to_step(answers, last_assistant, latest_user)

    return answers


def _strategy_qa_pairs(messages: list[dict[str, str]]) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    pending_question: str | None = None
    for item in messages:
        role = item.get("role")
        content = (item.get("content") or "").strip()
        if role == "assistant" and _is_strategy_question(content):
            pending_question = content
        elif role == "user" and pending_question:
            pairs.append((pending_question, content))
            pending_question = None
    return pairs


def is_strategy_followup(messages: list[dict[str, str]]) -> bool:
    """True si le dernier message assistant est une question de l'arbre de décision."""
    for item in reversed(messages):
        if item.get("role") == "assistant":
            return _is_strategy_question(item.get("content") or "")
    return False


_SHORT_REPLIES = frozenset({"oui", "non", "yes", "no", "o", "n", "y"})


def original_pipeline_prompt(messages: list[dict[str, str]]) -> str:
    """Premier message utilisateur décrivant le pipeline (pas un oui/non)."""
    for item in messages:
        if item.get("role") != "user":
            continue
        content = (item.get("content") or "").strip()
        if not content:
            continue
        lowered = content.lower()
        if lowered in _SHORT_REPLIES or lowered.startswith("oui,") or lowered.startswith("non,"):
            continue
        return content
    return ""


def config_has_pipeline_shape(config: dict[str, Any] | None) -> bool:
    """True si source.type et destination.type sont présents."""
    if not isinstance(config, dict):
        return False
    source = config.get("source") if isinstance(config.get("source"), dict) else {}
    destination = config.get("destination") if isinstance(config.get("destination"), dict) else {}
    return bool(source.get("type") and destination.get("type"))


def _step_from_question(question: str) -> str | None:
    """Identifie l'étape unique (la question la plus longue qui matche)."""
    lower = question.lower()
    matched: str | None = None
    matched_len = 0
    for step, text in _STEP_QUESTIONS.items():
        if text.lower() in lower and len(text) > matched_len:
            matched = step
            matched_len = len(text)
    return matched


def _apply_reply_to_step(answers: _InferredAnswers, question: str, reply: str) -> None:
    step = _step_from_question(question)
    if not step:
        return
    reply_lower = reply.lower().strip()
    yes = reply_lower in {"oui", "yes", "o", "y"} or reply_lower.startswith("oui,")
    no = reply_lower in {"non", "no", "n"} or reply_lower.startswith("non,")

    if step == "first_load":
        if yes:
            answers.first_load = True
        elif no:
            answers.first_load = False
        return

    if step == "mutable":
        if yes:
            answers.mutable = True
        elif no:
            answers.mutable = False
        return

    if step == "history":
        if yes or "historique" in reply_lower:
            answers.needs_history = True
        elif no or "état actuel" in reply_lower:
            answers.needs_history = False
        return

    if step == "primary_key":
        if yes:
            answers.has_primary_key = True
        elif no:
            answers.has_primary_key = False
        return

    if step == "merge_modified_column":
        if yes:
            answers.has_modified_column = True
            col = _extract_column_name(reply)
            if col:
                answers.cursor_column = col
        elif no:
            answers.has_modified_column = False
        return

    if step == "replace_volume":
        if "petit" in reply_lower or "truncate" in reply_lower:
            answers.replace_volume = "small"
        elif "très gros" in reply_lower or "staging optim" in reply_lower:
            answers.replace_volume = "large"
        elif "moyen" in reply_lower or "minimiser" in reply_lower:
            answers.replace_volume = "medium"
        return

    if step == "upsert_cursor":
        col = _extract_column_name(reply)
        if col:
            answers.cursor_column = col
        return

    if step == "merge_primary_key":
        cols = _extract_column_list(reply)
        if cols:
            answers.primary_key_columns = cols


def _pick_replace_strategy(volume: str, destination_type: str | None) -> LoadStrategy:
    if volume == "small":
        return "truncate_and_insert"
    if volume == "large" and destination_type in _STAGING_DESTINATIONS:
        return "staging_optimized"
    return "insert_from_staging"


def _detect_explicit_disposition(text: str) -> WriteDisposition | None:
    match = _EXPLICIT_DISPOSITION.search(text)
    if not match:
        if re.search(r"\bappend\b", text, re.I) and not re.search(r"\bmerge\b|\breplace\b", text, re.I):
            return "append"
        if re.search(r"\bmerge\b", text, re.I):
            return "merge"
        if re.search(r"\breplace\b", text, re.I):
            return "replace"
        return None
    token = match.group(1).lower().replace(" ", "_")
    if token in ("append", "insert_only"):
        return "append"
    if token in ("merge", "upsert", "scd2", "scd"):
        return "merge"
    if token == "replace":
        return "replace"
    return None


def _apply_explicit_override(
    advice: WriteDispositionAdvice,
    explicit: WriteDisposition | None,
    full_user: str,
) -> WriteDispositionAdvice:
    if not explicit or explicit == advice.write_disposition:
        return advice
    advice.explicit_override = True
    advice.contradiction_warning = (
        f"Vous avez demandé explicitement « {explicit} », alors que vos réponses "
        f"suggèrent « {advice.write_disposition} » ({advice.load_strategy}). "
        f"Confirmez-vous le mode {explicit} ?"
    )
    advice.write_disposition = explicit
    advice.load_strategy = default_load_strategy(explicit)
    if explicit == "merge" and "upsert" in full_user.lower():
        advice.load_strategy = "upsert"
    elif explicit == "merge" and re.search(r"\bscd\s*2\b", full_user, re.I):
        advice.load_strategy = "scd2"
    advice.explanation = (
        f"Instruction explicite respectée : {explicit} ({advice.load_strategy}). "
        + (advice.contradiction_warning or "")
    )
    return advice


def apply_advice_to_hints(hints: dict[str, Any], advice: WriteDispositionAdvice) -> dict[str, Any]:
    """Fusionne le résultat de l'arbre dans source.hints."""
    updated = dict(hints)
    if advice.write_disposition:
        updated["write_disposition"] = advice.write_disposition
    if advice.load_strategy:
        updated["load_strategy"] = advice.load_strategy
    if advice.primary_key:
        updated["primary_key"] = advice.primary_key
    if advice.incremental_cursor:
        updated["incremental"] = {
            "cursor_path": advice.incremental_cursor,
            "initial_value": (updated.get("incremental") or {}).get("initial_value"),
        }
    elif advice.load_strategy == "delete_insert":
        updated["incremental"] = None
    return updated


def _is_strategy_question(text: str) -> bool:
    lower = text.lower()
    return any(question.lower() in lower for question in _STEP_QUESTIONS.values())


def _ask(step: str) -> WriteDispositionAdvice:
    return WriteDispositionAdvice(
        needs_question=True,
        question=_STEP_QUESTIONS[step],
        step=step,
    )


def _determined(
    write_disposition: WriteDisposition,
    load_strategy: LoadStrategy,
    explanation: str,
    *,
    primary_key: list[str] | None = None,
) -> WriteDispositionAdvice:
    return WriteDispositionAdvice(
        write_disposition=write_disposition,
        load_strategy=load_strategy,
        primary_key=primary_key or [],
        explanation=explanation,
    )


def _build_explanation(wd: str, ls: str) -> str:
    return f"Stratégie retenue : {wd} / {ls}."


def _replace_explanation(strategy: LoadStrategy) -> str:
    labels = {
        "truncate_and_insert": "Replace truncate & insert : refresh complet adapté aux petits volumes.",
        "insert_from_staging": "Replace insert from staging : limite l'indisponibilité sur volumes moyens/grands.",
        "staging_optimized": "Replace staging optimisé : swap atomique pour très gros volumes.",
    }
    return labels.get(strategy, f"Replace ({strategy}).")


def _as_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(v) for v in value]
    if isinstance(value, str) and value.strip():
        return [item.strip() for item in value.split(",") if item.strip()]
    return []


def _cursor_from_hints(hints: dict[str, Any]) -> str | None:
    incremental = hints.get("incremental")
    if isinstance(incremental, dict):
        return incremental.get("cursor_path")
    return None


def _extract_column_name(text: str) -> str | None:
    match = re.search(r"[`\"']?(\w+)[`\"']?", text.strip())
    if match and match.group(1).lower() not in {"oui", "non", "yes", "no"}:
        return match.group(1)
    return None


def _extract_column_list(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"[,;]", text) if part.strip()]


def _looks_like_cursor_answer(text: str) -> bool:
    return bool(re.match(r"^[`\"']?\w+[`\"']?$", text.strip()))


def _looks_like_pk_answer(text: str) -> bool:
    return bool(re.search(r"\w", text))
