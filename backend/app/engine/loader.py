"""Chargement et export YAML — exigence F10.

`pipelines.yml` et l'interface graphique produisent le *même* `PipelineConfig`.
Ces deux fonctions sont l'unique frontière entre le fichier et le modèle ; il
n'existe pas de second chemin de désérialisation.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from app.core.errors import ConfigError
from app.engine.config import PipelineConfig
from app.engine.pipeline import GenericPipeline


def parse_pipelines(document: Any) -> list[PipelineConfig]:
    """Valide un document déjà désérialisé."""
    if document is None:
        return []

    if not isinstance(document, dict) or "pipelines" not in document:
        raise ConfigError("Le document doit contenir une clé racine `pipelines`.")

    raw = document["pipelines"]
    if not isinstance(raw, list):
        raise ConfigError("`pipelines` doit être une liste.")

    configs: list[PipelineConfig] = []
    errors: dict[str, str] = {}

    for index, entry in enumerate(raw):
        label = entry.get("name", f"#{index}") if isinstance(entry, dict) else f"#{index}"
        try:
            configs.append(PipelineConfig.model_validate(entry))
        except Exception as exc:  # noqa: BLE001 — agrégé pour tout signaler d'un coup
            errors[str(label)] = str(exc)

    if errors:
        raise ConfigError("Configuration YAML invalide", field_errors=errors)

    names = [config.name for config in configs]
    duplicates = {name for name in names if names.count(name) > 1}
    if duplicates:
        raise ConfigError(
            f"Noms de pipeline en double : {', '.join(sorted(duplicates))}."
        )

    return configs


def load_pipeline_configs(path: str | Path) -> list[PipelineConfig]:
    """Lit `pipelines.yml` et retourne les configurations validées."""
    file_path = Path(path)
    if not file_path.exists():
        raise ConfigError(f"Fichier de configuration introuvable : {file_path}")

    try:
        document = yaml.safe_load(file_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"YAML illisible ({file_path}) : {exc}") from exc

    return parse_pipelines(document)


def load_pipelines(path: str | Path) -> list[GenericPipeline]:
    """Retourne des pipelines prêts à `.run()`."""
    return [GenericPipeline(config) for config in load_pipeline_configs(path)]


def to_document(configs: list[PipelineConfig]) -> dict[str, Any]:
    """Modèle → document, en omettant les valeurs par défaut inutiles."""
    return {
        "pipelines": [
            config.model_dump(mode="json", exclude_defaults=False, exclude_none=True)
            for config in configs
        ]
    }


def dump_pipelines(configs: list[PipelineConfig]) -> str:
    """Modèle → YAML. Réciproque exacte de `parse_pipelines` (F10).

    C'est cette réciprocité qui garantit qu'un pipeline créé dans l'interface
    reste exportable, versionnable en Git, et relisible par le moteur.
    """
    return yaml.safe_dump(
        to_document(configs),
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    )
