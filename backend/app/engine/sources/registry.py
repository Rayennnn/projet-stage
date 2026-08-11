"""SOURCE_REGISTRY — le point d'extension du moteur (F7).

Ajouter un connecteur = écrire une classe + l'enregistrer. Il devient
immédiatement disponible en YAML *et* dans l'interface graphique, sans qu'une
seule ligne du reste du code — ni du frontend — ne change.
"""

from __future__ import annotations

from app.core.errors import UnknownSourceType
from app.engine.sources.base import BaseSource

_REGISTRY: dict[str, type[BaseSource]] = {}


def register_source(source_cls: type[BaseSource]) -> type[BaseSource]:
    """Enregistre une source. Utilisable comme décorateur."""
    type_name = getattr(source_cls, "type_name", None)
    if not type_name:
        raise ValueError(f"{source_cls.__name__} doit définir un `type_name`.")

    existing = _REGISTRY.get(type_name)
    if existing is not None and existing is not source_cls:
        raise ValueError(
            f"Le type de source {type_name!r} est déjà pris par {existing.__name__}."
        )

    _REGISTRY[type_name] = source_cls
    return source_cls


def get_source_class(type_name: str) -> type[BaseSource]:
    try:
        return _REGISTRY[type_name]
    except KeyError:
        raise UnknownSourceType(type_name, list(_REGISTRY)) from None


def available_source_types() -> list[str]:
    return sorted(_REGISTRY)


def source_catalog() -> list[dict]:
    """Catalogue consommé par le frontend pour bâtir ses formulaires."""
    return [
        {
            "type": cls.type_name,
            "label": cls.label,
            "description": cls.description,
            "options": [field.as_dict() for field in cls.option_schema()],
            "discovery": {
                "supported": cls.supports_discovery,
                "target": cls.discovery_target,
                "label": cls.discovery_label,
            },
        }
        for _, cls in sorted(_REGISTRY.items())
    ]
