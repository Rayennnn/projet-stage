"""Schémas d'options déclaratifs — exigence F8.

Chaque source et chaque destination décrit ses options une seule fois. Cette
déclaration sert simultanément à :

  * valider la configuration au chargement (NF6),
  * générer les formulaires du frontend sans code React dédié (NF7),
  * savoir quels champs sont des secrets, pour ne jamais les réafficher (NF8).

C'est le point qui rend le coût d'ajout d'un connecteur quasi nul côté
interface : on ajoute une classe, le formulaire suit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from app.core.errors import ConfigError

OptionType = Literal["string", "text", "integer", "boolean", "select", "list", "object"]


@dataclass(frozen=True)
class OptionField:
    """Description d'une option unitaire."""

    name: str
    label: str
    type: OptionType = "string"
    required: bool = False
    default: Any = None
    help: str | None = None
    choices: tuple[str, ...] = ()
    secret: bool = False
    placeholder: str | None = None
    essential: bool = False

    def as_dict(self) -> dict[str, Any]:
        """Représentation transmise au frontend pour construire le champ."""
        return {
            "name": self.name,
            "label": self.label,
            "type": self.type,
            "required": self.required,
            "default": self.default,
            "help": self.help,
            "choices": list(self.choices),
            "secret": self.secret,
            "placeholder": self.placeholder,
            "essential": self.essential,
        }


OptionSchema = tuple[OptionField, ...]

_MASK = "••••••••"


def _coerce(spec: OptionField, value: Any) -> Any:
    """Convertit une valeur brute (YAML, JSON, formulaire) vers son type cible."""
    if value is None:
        return None

    if spec.type == "integer":
        try:
            return int(value)
        except (TypeError, ValueError):
            raise ValueError("doit être un entier")

    if spec.type == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in {"true", "1", "yes", "oui"}:
                return True
            if lowered in {"false", "0", "no", "non"}:
                return False
        raise ValueError("doit être un booléen")

    if spec.type == "list":
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        if isinstance(value, (list, tuple)):
            return list(value)
        raise ValueError("doit être une liste")

    if spec.type == "object":
        if isinstance(value, dict):
            return value
        raise ValueError("doit être un objet")

    if spec.type == "select":
        text = str(value)
        if spec.choices and text not in spec.choices:
            raise ValueError(f"valeur attendue parmi : {', '.join(spec.choices)}")
        return text

    return str(value)


def validate_options(schema: OptionSchema, values: dict[str, Any]) -> dict[str, Any]:
    """Valide et normalise `values` au regard de `schema`.

    Lève une ConfigError unique portant *toutes* les erreurs de champ, pour que
    l'appelant (API, puis formulaire) puisse les afficher d'un coup plutôt que
    de les découvrir une par une.
    """
    known = {spec.name: spec for spec in schema}
    errors: dict[str, str] = {}
    cleaned: dict[str, Any] = {}

    for unexpected in sorted(set(values) - set(known)):
        errors[unexpected] = "option inconnue pour ce type"

    for name, spec in known.items():
        raw = values.get(name, spec.default)

        if raw is None or raw == "":
            if spec.required:
                errors[name] = "champ obligatoire"
            elif spec.default is not None:
                cleaned[name] = spec.default
            continue

        try:
            cleaned[name] = _coerce(spec, raw)
        except ValueError as exc:
            errors[name] = str(exc)

    if errors:
        raise ConfigError("Options invalides", field_errors=errors)

    return cleaned


def mask_secrets(schema: OptionSchema, values: dict[str, Any]) -> dict[str, Any]:
    """Remplace la valeur des champs secrets par un masque (NF8).

    Utilisé sur tout ce qui sort vers l'API. Les secrets sont saisissables mais
    jamais relus.
    """
    secret_names = {spec.name for spec in schema if spec.secret}
    return {
        key: (_MASK if key in secret_names and value else value)
        for key, value in values.items()
    }


def is_masked(value: Any) -> bool:
    """Vrai si la valeur reçue est un masque, donc à ignorer en mise à jour."""
    return value == _MASK


def merge_secrets(
    schema: OptionSchema,
    incoming: dict[str, Any],
    existing: dict[str, Any],
) -> dict[str, Any]:
    """Conserve le secret déjà stocké quand le client renvoie le masque.

    Sans cela, éditer un pipeline depuis le formulaire effacerait le mot de
    passe simplement parce que l'interface ne l'a jamais affiché.
    """
    merged = dict(incoming)
    for spec in schema:
        if spec.secret and is_masked(merged.get(spec.name)):
            if spec.name in existing:
                merged[spec.name] = existing[spec.name]
            else:
                merged.pop(spec.name, None)
    return merged
