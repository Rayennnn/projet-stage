"""CRUD des pipelines, test de connexion, import/export YAML."""

from __future__ import annotations

from fastapi import APIRouter, Response, status

from app.api.deps import PipelineServiceDep, RunServiceDep
from app.api.schemas import (
    ConnectionTestResult,
    DiscoveryResult,
    PipelineCreate,
    PipelineRead,
    PipelineSummary,
    RunRead,
    SecretFinding,
    YamlDocument,
)
from app.core.errors import ConnectionTestError

router = APIRouter(prefix="/pipelines", tags=["pipelines"])


@router.get("", response_model=list[PipelineSummary], summary="Lister les pipelines")
def list_pipelines(
    service: PipelineServiceDep, runs: RunServiceDep
) -> list[PipelineSummary]:
    summaries: list[PipelineSummary] = []

    for record in service.list():
        config = record.config
        history = runs.list_for_pipeline(record.id, limit=1)
        summaries.append(
            PipelineSummary(
                id=record.id,
                name=record.name,
                description=record.description,
                source_type=config.get("source", {}).get("type", "?"),
                destination_type=config.get("destination", {}).get("type", "?"),
                dataset_name=config.get("destination", {}).get("dataset_name", ""),
                updated_at=record.updated_at,
                last_run=RunRead.model_validate(history[0]) if history else None,
            )
        )

    return summaries


@router.post(
    "",
    response_model=PipelineRead,
    status_code=status.HTTP_201_CREATED,
    summary="Créer un pipeline",
)
def create_pipeline(payload: PipelineCreate, service: PipelineServiceDep) -> PipelineRead:
    record = service.create(payload.model_dump(mode="json"))
    return PipelineRead.model_validate(service.to_public_dict(record))


@router.get("/export/yaml", response_model=YamlDocument, summary="Exporter en YAML")
def export_yaml(service: PipelineServiceDep) -> YamlDocument:
    """Réciproque exacte de l'import (F10) : le référentiel reste versionnable."""
    return YamlDocument(content=service.export_yaml())


@router.post(
    "/import/yaml",
    response_model=list[PipelineSummary],
    summary="Importer un pipelines.yml (remplace tout)",
)
def import_yaml(
    document: YamlDocument, service: PipelineServiceDep, runs: RunServiceDep
) -> list[PipelineSummary]:
    service.import_yaml(document.content)
    return list_pipelines(service, runs)


@router.post(
    "/test-connection",
    response_model=ConnectionTestResult,
    summary="Tester une configuration non enregistrée",
)
def test_connection(
    payload: PipelineCreate, service: PipelineServiceDep
) -> ConnectionTestResult:
    """Permet au formulaire d'essayer avant d'enregistrer."""
    try:
        service.test_connection(payload.model_dump(mode="json"))
    except ConnectionTestError as exc:
        return ConnectionTestResult(ok=False, message=str(exc))
    return ConnectionTestResult(ok=True, message="Connexion établie.")


# Les routes littérales ci-dessus doivent précéder `/{pipeline_id}` : sinon
# FastAPI tente de lire "export" comme un entier et répond 422.
@router.get("/{pipeline_id}", response_model=PipelineRead, summary="Détail")
def read_pipeline(pipeline_id: int, service: PipelineServiceDep) -> PipelineRead:
    return PipelineRead.model_validate(service.to_public_dict(service.get(pipeline_id)))


@router.put("/{pipeline_id}", response_model=PipelineRead, summary="Modifier")
def update_pipeline(
    pipeline_id: int, payload: PipelineCreate, service: PipelineServiceDep
) -> PipelineRead:
    record = service.update(pipeline_id, payload.model_dump(mode="json"))
    return PipelineRead.model_validate(service.to_public_dict(record))


@router.delete(
    "/{pipeline_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Supprimer"
)
def delete_pipeline(pipeline_id: int, service: PipelineServiceDep) -> Response:
    service.delete(pipeline_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/discover",
    response_model=DiscoveryResult,
    summary="Lister ce que contient une source",
)
def discover(payload: PipelineCreate, service: PipelineServiceDep) -> DiscoveryResult:
    """Évite de saisir un nom de table à l'aveugle.

    N'enregistre rien : le formulaire peut explorer avant de valider.
    """
    discovery = service.discover(payload.model_dump(mode="json"))
    return DiscoveryResult(
        assets=discovery.assets, target=discovery.target, note=discovery.note
    )


@router.get(
    "/secrets/audit",
    response_model=list[SecretFinding],
    summary="Secrets en clair et références non résolues",
)
def audit_secrets(service: PipelineServiceDep) -> list[SecretFinding]:
    return [SecretFinding(**finding) for finding in service.audit_secrets()]


@router.post(
    "/{pipeline_id}/test-connection",
    response_model=ConnectionTestResult,
    summary="Tester un pipeline enregistré",
)
def test_stored_connection(
    pipeline_id: int, service: PipelineServiceDep
) -> ConnectionTestResult:
    try:
        service.test_connection_stored(pipeline_id)
    except ConnectionTestError as exc:
        return ConnectionTestResult(ok=False, message=str(exc))
    return ConnectionTestResult(ok=True, message="Connexion établie.")
