"""Catalogue des types — c'est cet endpoint qui rend les formulaires génériques."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.api.schemas import EnvStatusRequest
from app.engine.secrets import env_status
from app.services.catalog_service import get_catalog

router = APIRouter(prefix="/catalog", tags=["catalogue"])


@router.post(
    "/env-status",
    summary="Ces variables d'environnement sont-elles définies ?",
)
def check_env(request: EnvStatusRequest) -> dict[str, bool]:
    """Dit si un secret référencé existera au moment du run.

    Ne renvoie jamais de valeur : l'interface n'a pas à connaître les secrets,
    seulement à prévenir qu'il en manque un.
    """
    return env_status(request.names)


@router.get("", summary="Types de sources et de destinations disponibles")
def read_catalog() -> dict[str, Any]:
    """Retourne, pour chaque type, son libellé et le schéma de ses options.

    Le frontend en dérive ses formulaires. Enregistrer un nouveau connecteur
    le fait apparaître ici, donc dans l'interface, sans développement front.
    """
    return get_catalog()
