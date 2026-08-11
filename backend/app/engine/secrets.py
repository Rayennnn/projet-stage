"""Résolution des secrets — exigence NF1.

Un secret n'est jamais écrit en clair dans `pipelines.yml`. Le fichier porte
une référence, résolue au moment du run :

    password: ${PG_PASSWORD}

Le stockage effectif (variables d'environnement ici, Vault ou secret manager
cloud plus tard) est un détail d'implémentation : seule cette fonction change.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from app.core.errors import ConfigError

_REFERENCE = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")

# Les configurations de pipeline sont résolues via ``os.environ``. Pydantic
# charge déjà ``.env`` pour ses propres réglages, mais ne le copie pas dans cet
# environnement : les secrets référencés par le moteur seraient donc absents.
load_dotenv(Path(__file__).resolve().parents[2] / ".env", override=False)


def is_reference(value: Any) -> bool:
    return isinstance(value, str) and bool(_REFERENCE.match(value))


def resolve_value(value: Any) -> Any:
    """Remplace `${VAR}` par la valeur d'environnement correspondante."""
    if not isinstance(value, str):
        return value

    match = _REFERENCE.match(value)
    if match is None:
        return value

    variable = match.group(1)
    try:
        return os.environ[variable]
    except KeyError:
        raise ConfigError(
            f"La variable d'environnement {variable!r} est référencée dans la "
            "configuration mais n'est pas définie."
        ) from None


def reference_name(value: Any) -> str | None:
    """Nom de la variable si `value` est une référence, sinon None."""
    if not isinstance(value, str):
        return None
    match = _REFERENCE.match(value)
    return match.group(1) if match else None


def env_status(names: list[str]) -> dict[str, bool]:
    """Dit lesquelles de ces variables sont définies sur le serveur.

    Ne renvoie jamais les valeurs : l'interface a seulement besoin de savoir
    si un run échouera faute de secret, pas de connaître le secret.
    """
    return {name: name in os.environ for name in names}


def resolve_options(options: dict[str, Any]) -> dict[str, Any]:
    """Résout récursivement toutes les références d'un bloc d'options."""
    resolved: dict[str, Any] = {}
    for key, value in options.items():
        if isinstance(value, dict):
            resolved[key] = resolve_options(value)
        elif isinstance(value, list):
            resolved[key] = [resolve_value(item) for item in value]
        else:
            resolved[key] = resolve_value(value)
    return resolved
