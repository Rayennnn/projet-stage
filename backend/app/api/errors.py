"""Traduction des erreurs métier en réponses HTTP.

Unique endroit où le domaine rencontre le HTTP. Les services lèvent des
exceptions métier ; aucun d'eux n'importe FastAPI.
"""

from __future__ import annotations

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from app.core.errors import (
    ConfigError,
    ConflictError,
    ConnectionTestError,
    NotFoundError,
    PipelineExecutionError,
)


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(ConfigError)
    async def _config_error(_: Request, exc: ConfigError) -> JSONResponse:
        # 422 : la requête est bien formée mais la configuration est invalide.
        # `field_errors` permet au formulaire d'annoter les champs fautifs
        # plutôt que d'afficher un message global.
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={"detail": exc.message, "field_errors": exc.field_errors},
        )

    @app.exception_handler(NotFoundError)
    async def _not_found(_: Request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"detail": str(exc), "field_errors": {}},
        )

    @app.exception_handler(ConflictError)
    async def _conflict(_: Request, exc: ConflictError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": str(exc), "field_errors": {}},
        )

    @app.exception_handler(ConnectionTestError)
    async def _connection(_: Request, exc: ConnectionTestError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"detail": f"Connexion impossible : {exc}", "field_errors": {}},
        )

    @app.exception_handler(PipelineExecutionError)
    async def _execution(_: Request, exc: PipelineExecutionError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": str(exc), "field_errors": {}},
        )
