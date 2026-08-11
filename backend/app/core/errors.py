"""Erreurs du domaine.

La couche API les traduit en réponses HTTP (voir app/api/errors.py). Aucune
couche métier ne dépend de FastAPI ou du HTTP.
"""

from __future__ import annotations


class EngineError(Exception):
    """Racine de toutes les erreurs du moteur."""


class ConfigError(EngineError):
    """Configuration invalide.

    Portée par NF6 : on échoue au chargement, avec un message utilisable, et
    jamais au milieu d'un run.
    """

    def __init__(self, message: str, field_errors: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.field_errors = field_errors or {}


class UnknownSourceType(ConfigError):
    def __init__(self, type_name: str, available: list[str]) -> None:
        super().__init__(
            f"Type de source inconnu : {type_name!r}. "
            f"Types disponibles : {', '.join(sorted(available)) or 'aucun'}."
        )
        self.type_name = type_name


class UnknownDestinationType(ConfigError):
    def __init__(self, type_name: str, available: list[str]) -> None:
        super().__init__(
            f"Type de destination inconnu : {type_name!r}. "
            f"Types disponibles : {', '.join(sorted(available)) or 'aucun'}."
        )
        self.type_name = type_name


class ConnectionTestError(EngineError):
    """Le test de connexion a échoué (credentials, réseau, droits...)."""


class PipelineExecutionError(EngineError):
    """Le run a échoué pendant Extract / Normalize / Load."""


class NotFoundError(Exception):
    """Ressource absente du référentiel."""

    def __init__(self, kind: str, identifier: object) -> None:
        super().__init__(f"{kind} introuvable : {identifier!r}")
        self.kind = kind
        self.identifier = identifier


class ConflictError(Exception):
    """Violation d'unicité (nom de pipeline déjà pris, par exemple)."""
