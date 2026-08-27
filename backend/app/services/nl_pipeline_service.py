"""Génération LangGraph de configurations de pipeline depuis un texte."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any, Literal

import httpx
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.errors import ConfigError
from app.domain.error_suggestions import (
    analyze_run_error,
    apply_heuristic_fixes,
    is_auto_analyze_message,
    is_fix_confirmation,
)
from app.domain.nl_pipeline_state import (
    ChatMessage,
    NLPipelineState,
    build_assistant_message,
    find_missing_fields,
    normalize_extracted_config,
    resolve_write_disposition_strategy,
    validate_generated_config,
)
from app.domain.write_disposition_advisor import (
    advise_write_disposition,
    config_has_pipeline_shape,
    is_strategy_followup,
    original_pipeline_prompt,
)
from app.engine.loader import dump_pipelines

_OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
_DEFAULT_MODEL = "anthropic/claude-3.5-haiku"
_SYSTEM_PROMPT = """Tu extrais une configuration de pipeline d'ingestion de données.
Réponds UNIQUEMENT avec un objet JSON valide, sans Markdown, sans commentaire.
Ne déduis jamais une valeur manquante — laisse le champ absent.

SCHÉMA CIBLE :
{
  "name": "string (minuscules, chiffres, underscores, commence par une lettre)",
  "description": "string",
  "source": {
    "type": "sql | rest_api | filesystem",
    "options": { ... selon le type },
    "hints": {
      "write_disposition": "append | merge | replace",
      "load_strategy": "insert_only | delete_insert | scd2 | upsert | truncate_and_insert | insert_from_staging | staging_optimized",
      "primary_key": ["liste", "de", "colonnes"],
      "incremental": { "cursor_path": "colonne", "initial_value": "optionnel" } | null
    },
    "adapters": [ { "type": "anonymize|filter", "params": { ... } } ]
  },
  "destination": {
    "type": "duckdb | bigquery | postgres | snowflake | filesystem",
    "dataset_name": "string",
    "options": { ... selon le type }
  }
}

══════════════════════════════════════════════════════════════════
RÈGLE DE PRIORITÉ DES NOMS (ABSOLUE) :
Si l'utilisateur donne un nom EXPLICITE pour un champ (nom de pipeline, nom de table,
nom de dataset, endpoint), utilise CE NOM tel quel. Ne le remplace JAMAIS par une
valeur déduite d'une URL, d'un endpoint ou d'un autre champ.
Exemples :
  - "charge dans la table gros_volume" → utiliser table_name/endpoint "gros_volume"
  - "pipeline nommé import_clients" → name: "import_clients"
  - "dataset production" → dataset_name: "production"
══════════════════════════════════════════════════════════════════

══════════════════════════════════════════════════════════════════
CLÉ PRIMAIRE vs COLONNE DE CURSEUR (DISTINCTION CRITIQUE) :
- primary_key = identifiant(s) UNIQUE(s) pour la déduplication merge (ex: ["id"]).
  Ce n'est PAS une colonne de date/horodatage.
- incremental.cursor_path = colonne de TRI TEMPOREL pour le chargement incrémental
  (ex: "updated_at", "created_at"). Ce n'est PAS la clé primaire.
RÈGLE : primary_key et cursor_path doivent TOUJOURS être des colonnes DIFFÉRENTES.
  Si l'utilisateur dit "curseur" ou "colonne de curseur" → c'est cursor_path.
  Si l'utilisateur dit "clé primaire" ou "identifiant unique" → c'est primary_key.
  En mode merge, si seul le curseur est mentionné, déduis primary_key = ["id"].
  En mode merge, si seule la clé primaire est mentionnée, ne déduis PAS de curseur.
══════════════════════════════════════════════════════════════════

══════════════════════════════════════════════════════════════════
STRATÉGIE DE CHARGEMENT — DEUX CHAMPS DISTINCTS, TOUJOURS LES DEUX :
- write_disposition = mode d'écriture UNIQUEMENT : "append" | "merge" | "replace"
- load_strategy = sous-type UNIQUEMENT, il ne remplace JAMAIS write_disposition

Exemple YAML attendu :
  hints:
    write_disposition: replace
    load_strategy: truncate_and_insert

Correspondances load_strategy :
- append → insert_only
- merge → delete_insert | scd2 | upsert
- replace → truncate_and_insert | insert_from_staging | staging_optimized

INTERDIT : write_disposition: "truncate_and_insert" (c'est un load_strategy).
INTERDIT : fusionner les deux dans un seul objet.

Arbre :
1. Première charge + données immuables → append + insert_only
2. Données non modifiables → append + insert_only
3. Historique complet requis → merge + scd2
4. Sans clé primaire → replace + sous-type selon volume
5. Avec clé primaire :
   - Colonne de modification (updated_at) → merge + upsert + incremental
   - Sinon → merge + delete_insert

Inclure dans le JSON :
"write_disposition_decision": {
  "current_step": "first_load|mutable|history|...|determined",
  "question_to_ask": "string ou null",
  "explanation": "phrase si déterminé"
}

Si la stratégie n'est pas encore connue, extraire QUAND MÊME name, source, destination et options
à partir de la demande initiale. Ne retourne JAMAIS un JSON qui ne contient que
write_disposition_decision. L'arbre de questions est géré hors LLM.

OPTIONS PAR TYPE DE SOURCE :

SQL :
  connection_string: URL SQLAlchemy COMPLÈTE avec de VRAIES valeurs.
    Format: driver://username:${PASSWORD_VAR}@real_host:real_port/real_database
    JAMAIS de placeholders "host", "port", "database" comme valeurs littérales.
    Ex: "postgresql://admin:${PG_PASSWORD}@localhost:5432/mydb"
  table_names: liste de tables à ingérer
  (les deux dans source.options uniquement)

REST API :
  base_url: URL de base de l'API (ex: "https://api.example.com/v1")
  endpoints: liste des chemins relatifs (ex: ["users", "orders"])
  Pagination — TOUJOURS inclure si mentionnée par l'utilisateur :
    paginator: "offset" | "page_number" | "cursor" | "auto"
    page_size: entier (ex: 100, 1000)
    Ex: "pagination offset, taille de page 1000" →
      source.options: {"paginator": "offset", "page_size": 1000}
  (tous dans source.options)

Filesystem :
  bucket_url: chemin ou URL du fichier/dossier.
    Windows : TOUJOURS file:///C:/chemin (trois slashs après file:), JAMAIS file://C:/chemin.
  file_glob: STRICTEMENT INTERDIT DE CONFIGURER AUTOMATIQUEMENT. Ne JAMAIS inclure file_glob dans le JSON sauf si l'utilisateur demande explicitement un motif glob/wildcard dans son message textuel.
  file_format: csv, jsonl, parquet
  table_name: nom de la table cible
  encoding: encodage des fichiers CSV si spécifié (ex: "utf-8", "latin-1", "cp1252")
  delimiter: séparateur de colonnes CSV si spécifié (ex: ",", ";", "\t")

DESTINATION :
  DuckDB: database_path optionnel dans destination.options, JAMAIS connection_string.

SECRETS :
  Toujours ${VARIABLE}, jamais de valeurs en clair inventées.

══════════════════════════════════════════════════════════════════
ADAPTERS (transformations en flux) — dans source.adapters UNIQUEMENT :

1. "anonymize" — Anonymisation RGPD
   params:
     hash_fields: ["email", "telephone"]     (SHA-256 salé)
     mask_fields: ["nom", "adresse"]          (remplacé par "***")
     drop_fields: ["numero_secu"]             (supprimé de l'enregistrement)
     salt: "${ANONYMIZATION_SALT}"            (optionnel)

2. "filter" — Filtre en flux
   params:
     required_field: "id"                     (colonne obligatoire non-nulle)

INTERDIT : hash_fields, mask_fields, drop_fields ne doivent JAMAIS apparaître
dans source.hints. Ce sont des paramètres d'adapter uniquement.

Exemple complet d'anonymisation :
  "adapters": [{"type": "anonymize", "params": {"hash_fields": ["email"], "mask_fields": ["nom"], "drop_fields": ["carte_bancaire"]}}]
══════════════════════════════════════════════════════════════════"""

_FIX_SYSTEM_PROMPT = """Tu corriges une configuration de pipeline d'ingestion qui pose problème.
Réponds UNIQUEMENT avec un objet JSON complet (même schéma que pour une création), sans Markdown.
Tu reçois la configuration actuelle, éventuellement une erreur d'exécution, et les instructions utilisateur.
Applique les corrections demandées. Ne supprime pas de champs valides non concernés par la correction.

══════════════════════════════════════════════════════════════════
RÈGLE DE STABILITÉ DES SECRETS (CRITIQUE) :
Ne change JAMAIS la structure des secrets/variables d'environnement existants.
  - Si connection_string utilise ${PG_PASSWORD}, conserve cette variable.
  - Ne décompose pas une connection_string en champs séparés host/port/password.
  - Ne renomme pas les variables d'environnement existantes.
  - Si un changement de variable est absolument nécessaire, indique-le clairement.
══════════════════════════════════════════════════════════════════

CLÉ PRIMAIRE vs CURSEUR :
  primary_key = identifiant(s) UNIQUE(s) (ex: ["id"]), JAMAIS une colonne temporelle.
  cursor_path = colonne de tri temporel (ex: "updated_at"), JAMAIS la clé primaire.
  En mode merge : primary_key OBLIGATOIRE et DIFFÉRENT du cursor_path.

REST API :
  paginator: "offset" | "page_number" | "cursor" | "auto" dans source.options.
  page_size: entier dans source.options.
  L'incrémental doit utiliser une colonne réellement présente dans les données.

SQL :
  connection_string: URL SQLAlchemy avec de VRAIES valeurs, pas de placeholders littéraux.
  JAMAIS "host", "port", "database" comme valeurs — utiliser les vraies adresses.

ADAPTERS (transformations en flux) — dans source.adapters UNIQUEMENT :
  "anonymize": params: {hash_fields, mask_fields, drop_fields, salt}
  "filter": params: {required_field}
  INTERDIT: hash_fields/mask_fields/drop_fields dans source.hints ou à la racine."""


class _OpenRouterSettings(BaseSettings):
    """Lit les clés OpenRouter du ``backend/.env`` ou de l'environnement."""

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env", extra="ignore"
    )

    api_key: str | None = Field(default=None, validation_alias="OPENROUTER_API_KEY")
    model: str = Field(default=_DEFAULT_MODEL, validation_alias="OPENROUTER_MODEL")


class NLPipelineService:
    """Orchestre extraction, complétude, validation et export YAML avec validation humaine."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        checkpointer: Any = None,
    ) -> None:
        settings = _OpenRouterSettings()
        self._api_key = api_key or os.getenv("OPENROUTER_API_KEY") or settings.api_key
        self._model = model or os.getenv("OPENROUTER_MODEL") or settings.model
        if checkpointer is None:
            db_path = Path(__file__).resolve().parents[2] / "checkpoints.sqlite"
            conn = sqlite3.connect(str(db_path), check_same_thread=False)
            self._checkpointer = SqliteSaver(conn)
        else:
            self._checkpointer = checkpointer
        self._graph = self._build_graph()

    def enhance_prompt(self, text: str) -> str:
        """Utilise le LLM pour transformer une idée simple en un prompt parfait."""
        system_prompt = (
            "Tu es un Prompt Engineer expert en data engineering, spécialisé dans la création de pipelines d'ingestion. "
            "Ton rôle est de prendre une idée vague de l'utilisateur et de la transformer en un prompt parfait, "
            "complet et structuré, destiné à être envoyé à un assistant de création de pipeline. "
            "Le prompt final doit inciter l'utilisateur à préciser : la source de données, la destination, "
            "les clés primaires, la méthode de chargement (append, merge, replace) et son type "
            "(insert only, delete-insert, SCD2, upsert, truncate, staging), "
            "et les besoins d'anonymisation si nécessaire.\n\n"
            "Retourne UNIQUEMENT le texte du prompt optimisé, sans introduction ni conclusion. "
            "Fais en sorte que le prompt soit formulé comme si c'était l'utilisateur qui décrivait son besoin de façon experte."
        )
        if not self._api_key:
            raise ConfigError("OPENROUTER_API_KEY doit être définie pour utiliser cette fonctionnalité.")
        
        try:
            response = httpx.post(
                _OPENROUTER_URL,
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={
                    "model": self._model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": f"Améliore ce prompt simple :\n\n{text}"}
                    ],
                    "temperature": 0.5,
                },
                timeout=45.0,
            )
            response.raise_for_status()
            return response.json()["choices"][0]["message"]["content"].strip()
        except httpx.HTTPError as exc:
            raise ConfigError(f"Appel OpenRouter impossible : {exc}") from exc

    def generate(self, description: str, additions: str = "", thread_id: str = "default") -> dict[str, Any]:
        """Produit une proposition : elle n'est ni persistée ni exécutée."""
        from app.engine.anonymizer import scrub_secrets
        from app.engine.secrets import save_secrets_to_env

        user_message = description.strip()
        if additions.strip():
            user_message += f"\n\nCompléments : {additions.strip()}"
            
        safe_message, new_secrets = scrub_secrets(user_message)
        if new_secrets:
            save_secrets_to_env(new_secrets)
            
        return dict(
            self._graph.invoke(
                {
                    "description": description,
                    "additions": additions,
                    "message": safe_message,
                    "messages": [{"role": "user", "content": safe_message}],
                    "current_config": None,
                    "run_error": None,
                    "suggested_changes": [],
                    "auto_analyze": False,
                },
                config={"configurable": {"thread_id": thread_id}},
            )
        )

    def chat(
        self,
        message: str,
        *,
        messages: list[ChatMessage] | None = None,
        current_config: dict[str, Any] | None = None,
        run_error: str | None = None,
        thread_id: str = "default",
    ) -> dict[str, Any]:
        """Tour de conversation : historique, config courante et erreur de run optionnels."""
        from app.engine.anonymizer import scrub_secrets
        from app.engine.secrets import save_secrets_to_env

        auto_analyze = is_auto_analyze_message(message)
        
        # Anonymiser le nouveau message
        safe_message, new_secrets = scrub_secrets(message)
        if new_secrets:
            save_secrets_to_env(new_secrets)

        # Anonymiser l'historique (au cas où, bien qu'il devrait déjà l'être)
        history: list[ChatMessage] = []
        for msg in (messages or []):
            safe_content, hist_secrets = scrub_secrets(msg["content"])
            if hist_secrets:
                save_secrets_to_env(hist_secrets)
            history.append({"role": msg["role"], "content": safe_content})
            
        if not auto_analyze:
            history.append({"role": "user", "content": safe_message.strip()})

        intent = original_pipeline_prompt(history) or safe_message.strip()

        return dict(
            self._graph.invoke(
                {
                    "message": safe_message.strip(),
                    "messages": history,
                    "current_config": current_config,
                    "run_error": run_error,
                    "description": intent,
                    "additions": "",
                    "suggested_changes": [],
                    "auto_analyze": auto_analyze,
                },
                config={"configurable": {"thread_id": thread_id}},
            )
        )

    def resume_approval(self, thread_id: str = "default", decision: str = "approve") -> dict[str, Any]:
        """Reprend le graphe après une interruption humaine (`interrupt()`)."""
        return dict(
            self._graph.invoke(
                Command(resume=decision),
                config={"configurable": {"thread_id": thread_id}},
            )
        )

    def _build_graph(self):
        graph = StateGraph(NLPipelineState)
        graph.add_node("analyze_error", self._analyze_error)
        graph.add_node("extract", self._extract)
        graph.add_node("validate", self._validate)
        graph.add_node("human_approval", self._human_approval)
        graph.add_node("respond", self._respond)
        graph.add_conditional_edges(START, self._route_start)
        graph.add_edge("analyze_error", "respond")
        graph.add_edge("extract", "validate")
        graph.add_edge("validate", "human_approval")
        graph.add_edge("human_approval", "respond")
        graph.add_edge("respond", END)
        return graph.compile(checkpointer=self._checkpointer)

    def _route_start(self, state: NLPipelineState) -> Literal["analyze_error", "extract"]:
        if state.get("auto_analyze") and state.get("run_error"):
            return "analyze_error"
        return "extract"

    def _human_approval(self, state: NLPipelineState) -> dict[str, Any]:
        """Node de validation humaine (Human-in-the-loop) via interrupt()."""
        if state.get("yaml") and not state.get("missing_fields") and not state.get("validation_errors"):
            config = state.get("config") or {}
            pipeline_name = config.get("name") if isinstance(config, dict) else None
            decision = interrupt(
                {
                    "type": "human_approval_required",
                    "pipeline": pipeline_name,
                    "message": "Validation humaine requise avant l'exécution du chargement.",
                }
            )
            is_approved = decision in ("approve", "yes", "oui", True)
            return {"approval_required": True, "approved": is_approved}
        return {"approval_required": False, "approved": None}

    def _analyze_error(self, state: NLPipelineState) -> dict[str, Any]:
        from app.domain.error_suggestions import classify_error
        
        run_error = state.get("run_error") or ""
        error_kind = classify_error(run_error)
        
        if error_kind == "environment":
            return {"suggested_changes": []}
            
        suggestions = analyze_run_error(
            run_error,
            state.get("current_config"),
        )
        return {"suggested_changes": suggestions}

    @staticmethod
    def _base_pipeline_config(state: NLPipelineState) -> dict[str, Any]:
        """Config déjà extraite pour ce tour.

        On privilégie ``current_config`` (frontend). Le checkpoint LangGraph
        n'est utilisé que pour les réponses à l'arbre de décision, afin de ne
        pas recycler un autre pipeline du même ``thread_id``.
        """
        current = state.get("current_config")
        if config_has_pipeline_shape(current if isinstance(current, dict) else None):
            return dict(current)
        if is_strategy_followup(list(state.get("messages") or [])):
            for key in ("config", "extracted", "current_config"):
                value = state.get(key)
                if config_has_pipeline_shape(value if isinstance(value, dict) else None):
                    return dict(value)
            for key in ("config", "extracted", "current_config"):
                value = state.get(key)
                if isinstance(value, dict) and value:
                    return dict(value)
        if isinstance(current, dict) and current:
            return dict(current)
        return {}

    def _extract(self, state: NLPipelineState) -> dict[str, Any]:
        run_error = state.get("run_error")
        current_config = self._base_pipeline_config(state)
        messages = list(state.get("messages", []))
        intent = (
            original_pipeline_prompt(messages)
            or (state.get("description") or "").strip()
            or state.get("message", "").strip()
        )
        # fix_mode: only when there's a real run error to fix.
        # completion_mode: user is providing missing fields for a partial config.
        fix_mode = bool(run_error)
        completion_mode = bool(current_config) and not fix_mode
        system_prompt = _FIX_SYSTEM_PROMPT if fix_mode else _SYSTEM_PROMPT

        llm_messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
        for item in messages:
            llm_messages.append({"role": item["role"], "content": item["content"]})

        user_block = intent or state["message"].strip()
        if fix_mode:
            context_parts: list[str] = []
            if current_config:
                context_parts.append(
                    "Configuration actuelle :\n"
                    + json.dumps(current_config, ensure_ascii=False, indent=2)
                )
            if run_error:
                context_parts.append(f"Erreur du dernier run :\n{run_error.strip()}")
            if state.get("suggested_changes"):
                context_parts.append(
                    "Corrections suggérées :\n"
                    + json.dumps(state["suggested_changes"], ensure_ascii=False, indent=2)
                )
            if context_parts:
                user_block = "\n\n".join(context_parts) + f"\n\nInstructions utilisateur :\n{state['message'].strip()}"
            if is_fix_confirmation(state["message"]):
                user_block = (
                    "\n\n".join(context_parts)
                    + "\n\nInstructions utilisateur :\n"
                    "Applique toutes les corrections suggérées pour résoudre l'erreur d'exécution. "
                    "Conserve les champs valides non concernés."
                )
        elif completion_mode:
            user_block = (
                "Demande initiale (à respecter intégralement) :\n"
                f"{intent}\n\n"
                "Configuration partielle à compléter :\n"
                + json.dumps(current_config, ensure_ascii=False, indent=2)
                + "\n\nRéponse utilisateur à la question en cours :\n"
                + state["message"].strip()
                + "\n\nINSTRUCTION CRITIQUE : Retourne l'objet JSON complet du pipeline demandé "
                "dans la demande initiale, en y intégrant les précisions. "
                "Ne construis pas un nouveau pipeline à partir des seuls oui/non."
            )
        elif state.get("additions", "").strip():
            user_block += f"\n\nCompléments utilisateur :\n{state['additions'].strip()}"

        hints = {}
        source = current_config.get("source") if isinstance(current_config.get("source"), dict) else {}
        if isinstance(source.get("hints"), dict):
            hints = source["hints"]
        destination = current_config.get("destination") if isinstance(current_config.get("destination"), dict) else {}
        strategy_advice = None if fix_mode else advise_write_disposition(
            messages=messages,
            current_hints=hints,
            destination_type=destination.get("type"),
        )

        if (
            not fix_mode
            and strategy_advice
            and not strategy_advice.needs_question
            and strategy_advice.write_disposition
            and strategy_advice.load_strategy
        ):
            locked = (
                "\n\nSTRATÉGIE DE CHARGEMENT DÉJÀ DÉCIDÉE (obligatoire, ne pas changer) :\n"
                f"- write_disposition: {strategy_advice.write_disposition}\n"
                f"- load_strategy: {strategy_advice.load_strategy}\n"
            )
            if strategy_advice.primary_key:
                locked += f"- primary_key: {strategy_advice.primary_key}\n"
            if strategy_advice.incremental_cursor:
                locked += f"- incremental.cursor_path: {strategy_advice.incremental_cursor}\n"
            user_block = (
                f"Demande initiale :\n{intent}\n"
                f"{locked}\n"
                "Génère la configuration JSON COMPLÈTE correspondant à la demande initiale "
                "(source, destination, options), avec cette stratégie imposée."
            )

        llm_messages.append({"role": "user", "content": user_block})

        # ── En mode fix, on tente TOUJOURS les heuristiques d'abord ──────────
        if fix_mode and current_config:
            suggestions = state.get("suggested_changes") or analyze_run_error(
                run_error or "", current_config
            )
            heuristic_base = apply_heuristic_fixes(current_config, suggestions)
            if heuristic_base and heuristic_base != current_config:
                return {"extracted": heuristic_base}
            try:
                extracted = self._call_openrouter(llm_messages)
                merged = self._merge_with_current(
                    heuristic_base or current_config, extracted, protect_identity=True
                )
                return {"extracted": merged}
            except Exception:
                if heuristic_base:
                    return {"extracted": heuristic_base}
                raise

        # Pendant l'arbre : ne pas relancer le LLM si on a déjà source + destination.
        if (
            not fix_mode
            and is_strategy_followup(messages)
            and strategy_advice
            and strategy_advice.needs_question
            and config_has_pipeline_shape(current_config)
        ):
            return {"extracted": current_config}

        # Stratégie déterminée et pipeline déjà extrait : on garde la demande initiale.
        if (
            not fix_mode
            and strategy_advice
            and not strategy_advice.needs_question
            and config_has_pipeline_shape(current_config)
        ):
            return {"extracted": current_config}

        extracted = self._call_openrouter(llm_messages)
        if current_config:
            return {"extracted": self._merge_with_current(current_config, extracted, protect_identity=fix_mode, message=state.get("message", ""))}
        return {"extracted": extracted}

    @staticmethod
    def _merge_with_current(
        current: dict[str, Any],
        extracted: dict[str, Any],
        protect_identity: bool = False,
        message: str = "",
    ) -> dict[str, Any]:
        """Fusionne la config courante avec l'extraction pour éviter les champs effacés."""
        import re
        from app.domain.nl_pipeline_state import _apply_user_deletion_requests

        _SECRET_REF = re.compile(r"^\$\{[A-Za-z_][A-Za-z0-9_]*\}$")

        def _is_secret_ref(val: Any) -> bool:
            return isinstance(val, str) and bool(_SECRET_REF.match(val))

        merged = json.loads(json.dumps(current))
        protected_root = {"name", "description"} if protect_identity else set()

        for key, value in extracted.items():
            if key in protected_root and merged.get(key):
                continue

            if isinstance(value, dict) and isinstance(merged.get(key), dict):
                for sub_key, sub_value in value.items():
                    if protect_identity:
                        if key in ("source", "destination") and sub_key == "type" and merged[key].get(sub_key):
                            continue
                        if key == "destination" and sub_key == "dataset_name" and merged[key].get(sub_key):
                            continue

                    if isinstance(sub_value, dict) and isinstance(merged[key].get(sub_key), dict):
                        for nested_key, nested_val in sub_value.items():
                            if nested_val is None:
                                merged[key][sub_key].pop(nested_key, None)
                                continue
                            existing_val = merged[key][sub_key].get(nested_key)
                            if protect_identity and _is_secret_ref(existing_val) and not _is_secret_ref(nested_val):
                                continue  # Don't overwrite ${VAR} with a non-ref
                            merged[key][sub_key][nested_key] = nested_val
                    elif sub_value is None:
                        merged[key].pop(sub_key, None)
                    else:
                        # Protect secret refs at this level
                        if protect_identity:
                            existing_val = merged[key].get(sub_key)
                            if _is_secret_ref(existing_val) and not _is_secret_ref(sub_value):
                                continue
                        merged[key][sub_key] = sub_value
            elif value is None:
                merged.pop(key, None)
            else:
                merged[key] = value

        if message:
            _apply_user_deletion_requests(merged, message)

        return merged

    def _validate(self, state: NLPipelineState) -> dict[str, Any]:
        from pydantic import ValidationError
        if state.get("auto_analyze"):
            return {
                "config": state.get("current_config"),
                "missing_fields": [],
                "questions": [],
                "validation_errors": {},
                "yaml": None,
            }
        user_msg = ""
        msgs = state.get("messages")
        if isinstance(msgs, list) and msgs:
            last = msgs[-1]
            if isinstance(last, dict):
                user_msg = last.get("content", "")
        candidate = normalize_extracted_config(state.get("extracted", {}), message=user_msg)

        strategy_explanation: str | None = None
        skip_advisor = bool(state.get("run_error"))
        if not skip_advisor:
            candidate, strategy_advice = resolve_write_disposition_strategy(
                messages=state.get("messages", []),
                candidate=candidate,
            )
            if strategy_advice and strategy_advice.needs_question and strategy_advice.question:
                return {
                    "config": candidate,
                    "missing_fields": ["source.hints.write_disposition"],
                    "questions": [strategy_advice.question],
                    "validation_errors": {},
                    "yaml": None,
                    "write_disposition_explanation": strategy_advice.explanation,
                }
            if strategy_advice and strategy_advice.explanation:
                strategy_explanation = strategy_advice.explanation
                if strategy_advice.contradiction_warning:
                    strategy_explanation = (
                        f"{strategy_advice.explanation}\n\n⚠️ {strategy_advice.contradiction_warning}"
                    )

        missing, questions = find_missing_fields(candidate)

        if missing:
            return {
                "config": candidate,
                "missing_fields": missing,
                "questions": questions,
                "validation_errors": {},
                "yaml": None,
                "write_disposition_explanation": strategy_explanation,
            }
        try:
            config = validate_generated_config(candidate)
        except (ValidationError, ConfigError) as exc:
            from app.domain.nl_pipeline_state import humanize_validation_errors
            if isinstance(exc, ValidationError):
                errors = {}
                for err in exc.errors():
                    field = ".".join(str(loc) for loc in err.get("loc", []))
                    msg = err.get("msg", "Valeur invalide")
                    # Clean up standard pydantic prefixes
                    if msg.startswith("Value error, "):
                        msg = msg.replace("Value error, ", "", 1)
                    errors[field or "configuration"] = msg
            else:
                errors = getattr(exc, "field_errors", {}) or {"configuration": str(exc)}

            # Translate technical Pydantic messages to natural language
            errors = humanize_validation_errors(errors)

            return {
                "config": candidate,
                "missing_fields": [],
                "questions": [],
                "validation_errors": errors,
                "yaml": None,
                "write_disposition_explanation": strategy_explanation,
            }
        return {
            "config": config.model_dump(mode="json"),
            "missing_fields": [],
            "questions": [],
            "validation_errors": {},
            "yaml": dump_pipelines([config]),
            "write_disposition_explanation": strategy_explanation,
        }

    def _respond(self, state: NLPipelineState) -> dict[str, Any]:
        suggested = state.get("suggested_changes") or []
        run_error = state.get("run_error")
        auto_analyze = bool(state.get("auto_analyze"))
        
        if not suggested and run_error and not auto_analyze:
            suggested = analyze_run_error(run_error, state.get("current_config"))

        # Si l'utilisateur vient de valider une correction et que c'est un succès,
        # on n'affiche plus l'erreur d'exécution comme si on venait de la découvrir.
        is_fix = bool(run_error) and is_fix_confirmation(state.get("message", ""))
        success = bool(state.get("yaml") and not state.get("missing_fields") and not state.get("validation_errors"))
        
        display_run_error = run_error
        if is_fix and success:
            display_run_error = None

        # Explication stratégie (arbre Python ou décision LLM)
        strategy_explanation = state.get("write_disposition_explanation")
        decision = state.get("extracted", {}).get("write_disposition_decision")
        explanation = strategy_explanation
        if not explanation and isinstance(decision, dict):
            explanation = decision.get("explanation")

        assistant_message = build_assistant_message(
            missing_fields=state.get("missing_fields", []),
            questions=state.get("questions", []),
            validation_errors=state.get("validation_errors", {}),
            yaml=state.get("yaml"),
            run_error=display_run_error,
            suggested_changes=suggested,
            auto_analyze=auto_analyze,
            config=state.get("current_config"),
            write_disposition_explanation=explanation,
        )
        messages = list(state.get("messages", []))
        messages.append({"role": "assistant", "content": assistant_message})
        return {
            "assistant_message": assistant_message,
            "messages": messages,
            "suggested_changes": suggested,
        }

    def _call_openrouter(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        if not self._api_key:
            raise ConfigError("OPENROUTER_API_KEY doit être définie pour générer un pipeline.")
        try:
            response = httpx.post(
                _OPENROUTER_URL,
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={
                    "model": self._model,
                    "messages": messages,
                    "temperature": 0,
                    "response_format": {"type": "json_object"},
                },
                timeout=45.0,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ConfigError(f"Appel OpenRouter impossible : {exc}") from exc
        try:
            content = response.json()["choices"][0]["message"]["content"]
            parsed = json.loads(content)
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise ConfigError("La réponse OpenRouter ne contient pas un JSON exploitable.") from exc
        if not isinstance(parsed, dict):
            raise ConfigError("La réponse OpenRouter doit être un objet JSON.")
        return parsed
