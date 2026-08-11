"""ADAPTER_REGISTRY — Registre dynamique des adaptateurs."""

from __future__ import annotations

from typing import Type

from app.core.errors import ConfigError
from app.engine.adapters.base import BaseAdapter

ADAPTER_REGISTRY: dict[str, Type[BaseAdapter]] = {}


def register_adapter(cls: Type[BaseAdapter]) -> Type[BaseAdapter]:
    """Décorateur d'enregistrement d'adaptateur."""
    name = getattr(cls, "type_name", None)
    if not name:
        raise ConfigError(f"L'adaptateur {cls.__name__} doit déclarer un `type_name`.")
    ADAPTER_REGISTRY[name] = cls
    return cls


def get_adapter_class(type_name: str) -> Type[BaseAdapter]:
    """Récupère une classe d'adaptateur par son type_name."""
    if type_name not in ADAPTER_REGISTRY:
        supported = ", ".join(sorted(ADAPTER_REGISTRY.keys())) or "aucun"
        raise ConfigError(
            f"Type d'adaptateur inconnu : {type_name!r}. Adaptateurs enregistrés : {supported}.",
            field_errors={"adapters": f"adaptateur inconnu : {type_name}"},
        )
    return ADAPTER_REGISTRY[type_name]
