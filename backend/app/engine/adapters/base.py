"""BaseAdapter — Contrat commun des adaptateurs de transformation en flux."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, ClassVar

from dlt.extract.source import DltResource

from app.engine.options import OptionSchema, validate_options
from app.engine.secrets import resolve_options


class BaseAdapter(ABC):
    """Toute classe d'adaptateur hérite de BaseAdapter.

    Déclarer un adaptateur impose :
    - `type_name` : identifiant unique d'enregistrement (ex: "anonymize", "filter")
    - `option_schema()` : schéma des paramètres validés
    - `apply(self, resource: DltResource) -> DltResource` : applique les transformations en flux (`resource.add_map`, `resource.add_filter`).
    """

    type_name: ClassVar[str]
    label: ClassVar[str]
    description: ClassVar[str] = ""

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        self.params = validate_options(self.option_schema(), params or {})

    @classmethod
    @abstractmethod
    def option_schema(cls) -> OptionSchema:
        """Déclare les paramètres de l'adaptateur."""

    @abstractmethod
    def apply(self, resource: DltResource) -> DltResource:
        """Applique l'adaptateur en flux sur la resource dlt donnée."""

    def resolved_params(self) -> dict[str, Any]:
        """Résout d'éventuels secrets dans les paramètres."""
        return resolve_options(self.params)
