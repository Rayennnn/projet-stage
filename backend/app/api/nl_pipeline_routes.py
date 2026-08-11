"""Route isolée de génération de pipeline depuis une description."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.domain.nl_pipeline_state import ChatMessage
from app.services.nl_pipeline_service import NLPipelineService

router = APIRouter(prefix="/nl-pipelines", tags=["pipelines IA"])


class NLPipelineRequest(BaseModel):
    description: str = Field(min_length=1, max_length=10_000)
    additions: str = Field(default="", max_length=10_000)


class ChatMessageDTO(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=20_000)


class NLPipelineChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=10_000)
    messages: list[ChatMessageDTO] = Field(default_factory=list)
    current_config: dict[str, Any] | None = None
    run_error: str | None = Field(default=None, max_length=20_000)
    thread_id: str = Field(default="default", max_length=256, description="Identifiant de thread de conversation (persiste l'état entre les tours)")


class SuggestedChangeDTO(BaseModel):
    field: str
    issue: str
    suggestion: str


class NLPipelineResponse(BaseModel):
    config: dict[str, Any] | None
    yaml: str | None
    missing_fields: list[str]
    questions: list[str]
    validation_errors: dict[str, str]
    assistant_message: str = ""
    messages: list[ChatMessageDTO] = Field(default_factory=list)
    suggested_changes: list[SuggestedChangeDTO] = Field(default_factory=list)
    approval_required: bool = False
    approved: bool | None = None


class NLPipelineApproveRequest(BaseModel):
    thread_id: str = Field(default="default", max_length=256)
    decision: Literal["approve", "reject"]


@router.post("/generate", response_model=NLPipelineResponse, summary="Générer un pipeline depuis un texte")
def generate_pipeline(payload: NLPipelineRequest) -> NLPipelineResponse:
    """La persistance demeure le POST /pipelines existant."""
    result = NLPipelineService().generate(payload.description, payload.additions)
    approval_required = bool(result.pop("__interrupt__", None))
    # Retirer les clés HIL du dict pour éviter un conflit avec les kwargs explicites
    result.pop("approval_required", None)
    result.pop("approved", None)

    return NLPipelineResponse(
        approval_required=approval_required,
        **result
    )


@router.post("/chat", response_model=NLPipelineResponse, summary="Conversation pour créer ou corriger un pipeline")
def chat_pipeline(payload: NLPipelineChatRequest) -> NLPipelineResponse:
    """Tour de chat : création, compléments ou correction après erreur de run."""
    history: list[ChatMessage] = [
        {"role": item.role, "content": item.content} for item in payload.messages
    ]
    result = NLPipelineService().chat(
        payload.message,
        messages=history,
        current_config=payload.current_config,
        run_error=payload.run_error,
        thread_id=payload.thread_id,
    )
    approval_required = bool(result.pop("__interrupt__", None))
    # Retirer les clés HIL du dict pour éviter un conflit avec les kwargs explicites
    result.pop("approval_required", None)
    result.pop("approved", None)

    return NLPipelineResponse(
        approval_required=approval_required,
        **result
    )


@router.post("/approve", response_model=NLPipelineResponse, summary="Valider ou rejeter la configuration proposée (reprise LangGraph)")
def approve_pipeline(payload: NLPipelineApproveRequest) -> NLPipelineResponse:
    """Reprend l'exécution de l'agent après une interruption pour validation humaine."""
    result = NLPipelineService().resume_approval(
        thread_id=payload.thread_id,
        decision=payload.decision,
    )

    # Après reprise, le graphe a produit une réponse de fin
    approval_required = bool(result.pop("__interrupt__", None))
    # Extraire les valeurs HIL du dict avant de l'utiliser comme **kwargs
    approved = result.pop("approved", None)
    result.pop("approval_required", None)

    return NLPipelineResponse(
        approval_required=approval_required,
        approved=approved,
        **result
    )


class PromptEnhanceRequest(BaseModel):
    text: str = Field(min_length=1, max_length=5000)


class PromptEnhanceResponse(BaseModel):
    enhanced_prompt: str


@router.post("/enhance-prompt", response_model=PromptEnhanceResponse, summary="Améliorer un prompt simple")
def enhance_prompt(payload: PromptEnhanceRequest) -> PromptEnhanceResponse:
    """Transforme une idée de pipeline en un prompt complet et détaillé."""
    result = NLPipelineService().enhance_prompt(payload.text)
    return PromptEnhanceResponse(enhanced_prompt=result)

