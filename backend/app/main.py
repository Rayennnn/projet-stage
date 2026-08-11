"""Point d'entrée FastAPI.

    uvicorn app.main:app --reload
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.errors import register_exception_handlers
from app.api import nl_pipeline_routes
from app.api.routers import catalog, pipelines, runs
from app.core.config import get_settings
from app.repositories.db import init_db

settings = get_settings()

# dlt écrit son état de pipeline sur disque (reprise, incrémental). On le
# cantonne au répertoire de données de l'application plutôt qu'au home de
# l'utilisateur qui fait tourner le serveur.
os.environ.setdefault("DLT_DATA_DIR", str(settings.dlt_working_dir))


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    summary="Moteur générique d'ingestion : une configuration, N pipelines.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

register_exception_handlers(app)

app.include_router(catalog.router, prefix="/api")
app.include_router(pipelines.router, prefix="/api")
app.include_router(runs.router, prefix="/api")
app.include_router(nl_pipeline_routes.router, prefix="/api")


@app.get("/api/health", tags=["système"], summary="Sonde de vivacité")
def health() -> dict[str, str]:
    return {"status": "ok", "environment": settings.environment}
