"""Sources du moteur.

Importer ce paquet suffit à peupler SOURCE_REGISTRY : chaque module se
déclare via le décorateur `@register_source`. Un nouveau connecteur s'ajoute
en créant un module et en l'important ici — rien d'autre à modifier.
"""

from app.engine.sources.base import BaseSource
from app.engine.sources.filesystem_source import FilesystemSource
from app.engine.sources.registry import (
    available_source_types,
    get_source_class,
    register_source,
    source_catalog,
)
from app.engine.sources.rest import RestAPISource
from app.engine.sources.sql import SQLSource

__all__ = [
    "BaseSource",
    "FilesystemSource",
    "RestAPISource",
    "SQLSource",
    "available_source_types",
    "get_source_class",
    "register_source",
    "source_catalog",
]
