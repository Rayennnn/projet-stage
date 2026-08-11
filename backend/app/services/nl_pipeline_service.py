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
    validate_generated_config,
)
from app.engine.loader import dump_pipelines

_OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
_DEFAULT_MODEL = "anthropic/claude-3.5-haiku"
_SYSTEM_PROMPT = """Tu extrais une configuration de pipeline d'ingestion.
Réponds uniquement avec un objet JSON, sans Markdown. Ne déduis jamais une valeur manquante.
Sources: sql, rest_api, filesystem. Destinations: duckdb, bigquery, postgres, snowflake, filesystem.
Retourne un objet partiel avec name, description, source{type,options,hints,adapters} et destination{type,dataset_name,options}.
Les hints doivent être dans source.hints (jamais à la racine).
Les hints contiennent write_disposition (append, merge ou replace), primary_key (liste de chaînes, [] si absent) et incremental (objet {cursor_path, initial_value?} ou null, jamais false).
Les secrets doivent être des références ${VARIABLE}, jamais des valeurs inventées.
SQL: connection_string et table_names dans source.options uniquement.
REST: base_url, endpoints, paginator (offset, page_number, cursor, auto…), page_size dans source.options.
Filesystem: bucket_url, file_format et table_name.
DuckDB: database_path optionnel dans destination.options, jamais connection_string.
Pour rest_api avec pagination offset: paginator=offset, page_size adapté, primary_key sur id si merge.
Anonymisation/hachage/masquage RGPD: utilise TOUJOURS source.adapters (jamais source.hints).
  Ex: "adapters": [{"type": "anonymize", "params": {"hash_fields": ["email", "telephone"], "mask_fields": [], "drop_fields": []}}]
  hash_fields: colonnes à hacher (SHA-256 salé), mask_fields: colonnes remplacées par '***', drop_fields: colonnes supprimées.
  Ne mets JAMAIS hash_fields, mask_fields ou drop_fields dans source.hints."""

_FIX_SYSTEM_PROMPT = """Tu corriges une configuration de pipeline d'ingéstion qui pose problème.
Réponds uniquement avec un objet JSON complet (même schéma que pour une création), sans Markdown.
Tu reçois la configuration actuelle, éventuellement une erreur d'exécution, et les instructions utilisateur.
Applique les corrections demandées. Ne supprime pas de champs valides non concernés par la correction.
REST API: l'incrémental doit utiliser une colonne réellement présente dans les données source.
REST offset: paginator=offset, page_size cohérent, limit côté API (pas per_page sauf si l'API l'exige).
Merge: primary_key obligatoire, distinct du curseur incrémental quand possible (ex. id vs updated_at).
Anonymisation/hachage/masquage RGPD: utilise TOUJOURS source.adapters (jamais source.hints).
  Ex: "adapters": [{"type": "anonymize", "params": {"hash_fields": ["email", "telephone"], "mask_fields": [], "drop_fields": []}}]
  Ne mets JAMAIS hash_fields, mask_fields ou drop_fields dans source.hints ou à la racine."""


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
            "les clés primaires, la méthode de chargement (append, merge, replace), la stratégie incrémentale, "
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
        user_message = description.strip()
        if additions.strip():
            user_message += f"\n\nCompléments : {additions.strip()}"
        return dict(
            self._graph.invoke(
                {
                    "description": description,
                    "additions": additions,
                    "message": user_message,
                    "messages": [{"role": "user", "content": user_message}],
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
        auto_analyze = is_auto_analyze_message(message)
        history = list(messages or [])
        if not auto_analyze:
            history.append({"role": "user", "content": message.strip()})
        return dict(
            self._graph.invoke(
                {
                    "message": message.strip(),
                    "messages": history,
                    "current_config": current_config,
                    "run_error": run_error,
                    "description": message.strip(),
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

    def _extract(self, state: NLPipelineState) -> dict[str, Any]:
        fix_mode = bool(state.get("current_config") or state.get("run_error"))
        system_prompt = _FIX_SYSTEM_PROMPT if fix_mode else _SYSTEM_PROMPT

        llm_messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
        for item in state.get("messages", []):
            llm_messages.append({"role": item["role"], "content": item["content"]})

        user_block = state["message"].strip()
        if fix_mode:
            context_parts: list[str] = []
            if state.get("current_config"):
                context_parts.append(
                    "Configuration actuelle :\n"
                    + json.dumps(state["current_config"], ensure_ascii=False, indent=2)
                )
            if state.get("run_error"):
                context_parts.append(f"Erreur du dernier run :\n{state['run_error'].strip()}")
            if state.get("suggested_changes"):
                context_parts.append(
                    "Corrections suggérées :\n"
                    + json.dumps(state["suggested_changes"], ensure_ascii=False, indent=2)
                )
            if context_parts:
                user_block = "\n\n".join(context_parts) + f"\n\nInstructions utilisateur :\n{user_block}"
            if is_fix_confirmation(state["message"]):
                user_block = (
                    "\n\n".join(context_parts)
                    + "\n\nInstructions utilisateur :\n"
                    "Applique toutes les corrections suggérées pour résoudre l'erreur d'exécution. "
                    "Conserve les champs valides non concernés."
                )
        elif state.get("additions", "").strip():
            user_block += f"\n\nCompléments utilisateur :\n{state['additions'].strip()}"

        llm_messages.append({"role": "user", "content": user_block})
        
        if fix_mode and is_fix_confirmation(state["message"]):
            suggestions = state.get("suggested_changes") or analyze_run_error(
                state.get("run_error") or "", state.get("current_config")
            )
            heuristic_base = apply_heuristic_fixes(state.get("current_config"), suggestions)
            # Si les heuristiques ont modifié la config, on les utilise directement
            # sans appeler le LLM (qui risque de retourner une config incomplète).
            if heuristic_base and heuristic_base != state.get("current_config"):
                return {"extracted": heuristic_base}
            # Sinon, on demande au LLM de tenter une correction.
            try:
                extracted = self._call_openrouter(llm_messages)
                merged = self._merge_with_current(
                    heuristic_base or state.get("current_config", {}), extracted
                )
                return {"extracted": merged}
            except Exception:
                if heuristic_base:
                    return {"extracted": heuristic_base}
                raise

        extracted = self._call_openrouter(llm_messages)
        if fix_mode and state.get("current_config"):
            return {"extracted": self._merge_with_current(state["current_config"], extracted)}
        return {"extracted": extracted}

    @staticmethod
    def _merge_with_current(current: dict[str, Any], extracted: dict[str, Any]) -> dict[str, Any]:
        """Fusionne la config courante avec l'extraction pour éviter les champs effacés."""
        merged = json.loads(json.dumps(current))
        for key, value in extracted.items():
            if isinstance(value, dict) and isinstance(merged.get(key), dict):
                for sub_key, sub_value in value.items():
                    if isinstance(sub_value, dict) and isinstance(merged[key].get(sub_key), dict):
                        merged[key][sub_key].update(sub_value)
                    else:
                        merged[key][sub_key] = sub_value
            else:
                merged[key] = value
        return merged

    def _validate(self, state: NLPipelineState) -> dict[str, Any]:
        if state.get("auto_analyze"):
            return {
                "config": state.get("current_config"),
                "missing_fields": [],
                "questions": [],
                "validation_errors": {},
                "yaml": None,
            }
        candidate = normalize_extracted_config(state.get("extracted", {}))
        missing, questions = find_missing_fields(candidate)
        if missing:
            return {
                "config": candidate,
                "missing_fields": missing,
                "questions": questions,
                "validation_errors": {},
                "yaml": None,
            }
        try:
            config = validate_generated_config(candidate)
        except (ValidationError, ConfigError) as exc:
            errors = getattr(exc, "field_errors", {}) or {"configuration": str(exc)}
            return {
                "config": candidate,
                "missing_fields": [],
                "questions": [],
                "validation_errors": errors,
                "yaml": None,
            }
        return {
            "config": config.model_dump(mode="json"),
            "missing_fields": [],
            "questions": [],
            "validation_errors": {},
            "yaml": dump_pipelines([config]),
        }

    def _respond(self, state: NLPipelineState) -> dict[str, Any]:
        suggested = state.get("suggested_changes") or []
        if not suggested and state.get("run_error") and not state.get("auto_analyze"):
            suggested = analyze_run_error(state["run_error"], state.get("current_config"))

        assistant_message = build_assistant_message(
            missing_fields=state.get("missing_fields", []),
            questions=state.get("questions", []),
            validation_errors=state.get("validation_errors", {}),
            yaml=state.get("yaml"),
            run_error=state.get("run_error"),
            suggested_changes=suggested,
            auto_analyze=bool(state.get("auto_analyze")),
            config=state.get("current_config"),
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
