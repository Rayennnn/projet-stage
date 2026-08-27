"""Contrat commun des sources.

dlt expose ses capacités d'extraction via des helpers *hétérogènes* :
`sql_database()` prend des credentials et une liste de tables, `rest_api_source()`
prend un dictionnaire de configuration, `filesystem()` renvoie une resource qu'il
faut encore composer avec un lecteur. `BaseSource` les ramène à un contrat unique
— c'est précisément ce qui justifie l'abstraction ici, alors qu'elle ne se
justifie pas côté destination (voir engine/destinations/resolver.py).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, ClassVar

import dlt
from dlt.extract.source import DltSource

from app.core.errors import ConnectionTestError
from app.engine.config import AdapterConfig, SourceHints, dlt_write_disposition
from app.engine.options import OptionSchema, validate_options
from app.engine.secrets import resolve_options


@dataclass
class Discovery:
    """Ce qu'une source sait lister avant qu'on ait écrit quoi que ce soit.

    `target` nomme l'option que ces éléments viennent remplir — le formulaire
    y branche alors des cases à cocher au lieu d'une saisie libre. Quand
    `target` vaut None, la découverte est purement informative (un aperçu des
    fichiers trouvés, par exemple).
    """

    assets: list[str] = field(default_factory=list)
    target: str | None = None
    note: str = ""


class BaseSource(ABC):
    """Toute source concrète hérite de cette classe.

    Sous-classer impose trois choses : un identifiant (`type_name`), la
    déclaration des options (`option_schema`), et la construction effective
    (`_build`). Le reste — validation, résolution des secrets, application des
    hints — est fourni ici et n'est donc jamais réimplémenté par connecteur.
    """

    type_name: ClassVar[str]
    label: ClassVar[str]
    description: ClassVar[str] = ""

    # Découverte : un connecteur qui sait lister son contenu le déclare ici.
    # Les autres n'ont rien à faire — le formulaire garde la saisie libre.
    supports_discovery: ClassVar[bool] = False
    discovery_target: ClassVar[str | None] = None
    discovery_label: ClassVar[str] = "Découvrir"

    def __init__(
        self,
        options: dict[str, Any],
        hints: SourceHints | None = None,
        adapters: list[AdapterConfig] | None = None,
    ) -> None:
        # Validation immédiate (NF6) : on échoue à la construction, pas au run.
        self.options = validate_options(self.option_schema(), options)
        self.hints = hints or SourceHints()
        self.adapters = adapters or []

    # -- à implémenter par les sous-classes ---------------------------------

    @classmethod
    @abstractmethod
    def option_schema(cls) -> OptionSchema:
        """Déclare les options du connecteur (F8)."""

    @abstractmethod
    def _build(self, options: dict[str, Any]) -> DltSource:
        """Construit la DltSource à partir d'options déjà résolues."""

    def _check_connection(self, options: dict[str, Any]) -> None:
        """Vérifie l'accès à la source. Surchargeable ; par défaut, un build."""
        self._build(options)

    # -- API publique -------------------------------------------------------

    def build(self) -> DltSource:
        """Produit une DltSource prête à charger, hints et adaptateurs appliqués."""
        source = self._build(self.resolved_options())
        self._apply_hints(source)
        self._apply_adapters(source)
        return source

    def test_connection(self) -> None:
        """Lève ConnectionTestError si la source est inatteignable."""
        try:
            self._check_connection(self.resolved_options())
        except Exception as exc:  # noqa: BLE001 — on remonte un message lisible
            raise ConnectionTestError(str(exc)) from exc

    def discover(self) -> Discovery:
        """Liste ce que la source contient : tables, fichiers, endpoints.

        Évite d'avoir à deviner un nom de table et à découvrir la faute de
        frappe au premier run.
        """
        if not self.supports_discovery:
            return Discovery(note="Ce type de source ne sait pas s'explorer.")

        try:
            return self._discover(self.resolved_options())
        except Exception as exc:  # noqa: BLE001
            raise ConnectionTestError(str(exc)) from exc

    def _discover(self, options: dict[str, Any]) -> Discovery:
        """Surchargée par les connecteurs qui déclarent `supports_discovery`."""
        raise NotImplementedError

    def resolved_options(self) -> dict[str, Any]:
        """Options avec les références `${VAR}` remplacées (NF1)."""
        return resolve_options(self.options)

    # -- interne ------------------------------------------------------------

    def _apply_hints(self, source: DltSource) -> None:
        """Applique write_disposition / primary_key / incrémental.

        Ces hints vivent sur les resources, donc côté source. Les appliquer ici
        garantit que les trois connecteurs se comportent identiquement, sans
        que chacun ait à y penser.
        """
        hints: dict[str, Any] = {"write_disposition": dlt_write_disposition(self.hints)}

        if self.hints.primary_key:
            hints["primary_key"] = list(self.hints.primary_key)

        for resource in source.resources.values():
            resource_hints = dict(hints)
            if self.hints.incremental is not None:
                incremental = self.hints.incremental
                resource_hints["incremental"] = dlt.sources.incremental(
                    cursor_path=incremental.cursor_path,
                    initial_value=_coerce_incremental_initial_value(
                        resource,
                        incremental.cursor_path,
                        incremental.initial_value,
                    ),
                )
            resource.apply_hints(**resource_hints)

    def _apply_adapters(self, source: DltSource) -> None:
        """Applique les adaptateurs de transformation en flux (RGPD, anonymisation, filtres).

        Chaque adaptateur enregistré est instancié et exécuté sur les resources dlt
        de la source.
        """
        if not self.adapters:
            return

        from app.engine.adapters.registry import get_adapter_class

        for adapter_cfg in self.adapters:
            adapter_cls = get_adapter_class(adapter_cfg.type)
            adapter = adapter_cls(params=adapter_cfg.params)
            for resource in source.resources.values():
                adapter.apply(resource)

    def __repr__(self) -> str:  # pragma: no cover - confort de debug
        return f"<{type(self).__name__} type={self.type_name!r}>"


def _coerce_incremental_initial_value(
    resource: Any, cursor_path: str, initial_value: Any
) -> Any:
    """Aligne une valeur initiale YAML avec le type du curseur SQL réfléchi.

    Le formulaire sérialise les valeurs initiales en chaînes. Pour une colonne
    ``timestamp``, dlt compare ensuite cette chaîne à un ``datetime`` Python,
    ce qui échoue avant même l'extraction. Les ressources REST ne déclarent en
    général pas ce type : leur valeur est donc laissée inchangée.
    """
    if not isinstance(initial_value, str):
        return initial_value

    column = getattr(resource, "columns", {}).get(cursor_path, {})
    data_type = column.get("data_type") if isinstance(column, dict) else None

    try:
        if data_type in {"timestamp", "timestamp_tz", "datetime"}:
            return datetime.fromisoformat(initial_value.replace("Z", "+00:00"))
        if data_type == "date":
            return date.fromisoformat(initial_value)
    except ValueError:
        # dlt garde son message de validation habituel, plus précis qu'un
        # message de parsing anticipé, lorsque l'utilisateur a saisi un format
        # réellement invalide.
        return initial_value

    return initial_value


def wrap_resource(resource: Any, name: str) -> DltSource:
    """Emballe une resource isolée dans une DltSource.

    `filesystem()` renvoie une DltResource, pas une DltSource. Sans cette
    fonction, `FilesystemSource` romprait le contrat commun.
    """

    @dlt.source(name=name)
    def _source() -> Any:
        return resource

    return _source()
