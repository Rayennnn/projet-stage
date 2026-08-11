"""Catalogue des types disponibles.

Alimente directement les formulaires du frontend (NF7) : les sources viennent
du registry, les destinations du résolveur. Ajouter un connecteur le fait
apparaître dans l'interface sans une ligne de React.
"""

from __future__ import annotations

from typing import Any

from app.engine import sources as _sources  # noqa: F401 — peuple SOURCE_REGISTRY
from app.engine.config import SourceHints
from app.engine.destinations.resolver import destination_catalog
from app.engine.sources.registry import source_catalog


def get_catalog() -> dict[str, Any]:
    return {
        "sources": source_catalog(),
        "destinations": destination_catalog(),
        "write_dispositions": ["append", "replace", "merge"],
        "hints_defaults": SourceHints().model_dump(mode="json"),
    }
