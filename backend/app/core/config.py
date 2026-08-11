"""Configuration de l'application (12-factor : tout par variables d'env)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DLTHUB_", env_file=".env", extra="ignore"
    )

    app_name: str = "Moteur générique d'ingestion"
    environment: str = "development"
    debug: bool = True

    # Référentiel des pipelines et de leur historique.
    database_url: str = f"sqlite:///{(BASE_DIR / 'data' / 'dlthub.db').as_posix()}"

    # Origines autorisées pour le frontend Vite.
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    # Export/import YAML par défaut (F10).
    pipelines_file: Path = BASE_DIR / "pipelines.yml"

    # Répertoire de travail dlt.
    dlt_working_dir: Path = BASE_DIR / "data" / ".dlt"


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    (BASE_DIR / "data").mkdir(parents=True, exist_ok=True)
    settings.dlt_working_dir.mkdir(parents=True, exist_ok=True)
    return settings
