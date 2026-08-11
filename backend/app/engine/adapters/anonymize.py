"""AnonymizeAdapter — Adaptateur d'anonymisation RGPD (hachage salé, masquage, suppression)."""

from __future__ import annotations

import hashlib
import os
from typing import Any, ClassVar

from dlt.extract.source import DltResource

from app.engine.adapters.base import BaseAdapter
from app.engine.adapters.registry import register_adapter
from app.engine.options import OptionField, OptionSchema


@register_adapter
class AnonymizeAdapter(BaseAdapter):
    """Adaptateur de conformité RGPD pour masquer ou pseudonymiser les PII en flux."""

    type_name: ClassVar[str] = "anonymize"
    label: ClassVar[str] = "Anonymisation RGPD"
    description: ClassVar[str] = "Hachage salé, masquage et suppression de colonnes PII"

    @classmethod
    def option_schema(cls) -> OptionSchema:
        return (
            OptionField(
                name="hash_fields",
                label="Champs à hacher (salé)",
                type="list",
                required=False,
                default=[],
                help="Liste des colonnes PII à pseudonymiser via SHA-256 salé (ex: email, telephone)",
            ),
            OptionField(
                name="mask_fields",
                label="Champs à masquer",
                type="list",
                required=False,
                default=[],
                help="Liste des colonnes à remplacer par un masque '***'",
            ),
            OptionField(
                name="drop_fields",
                label="Champs à supprimer",
                type="list",
                required=False,
                default=[],
                help="Liste des colonnes sensibles à retirer entièrement de l'enregistrement",
            ),
            OptionField(
                name="salt",
                label="Sel de hachage (Secret)",
                type="string",
                required=False,
                secret=True,
                default=None,
                help="Sel optionnel pour le hachage SHA-256. Utilise ${ANONYMIZATION_SALT} par défaut.",
            ),
        )

    def apply(self, resource: DltResource) -> DltResource:
        resolved = self.resolved_params()
        hash_fields = set(resolved.get("hash_fields") or [])
        mask_fields = set(resolved.get("mask_fields") or [])
        drop_fields = set(resolved.get("drop_fields") or [])
        salt = resolved.get("salt") or os.getenv("ANONYMIZATION_SALT", "dlt_secret_salt_2026")

        def _anonymize_record(item: dict[str, Any]) -> dict[str, Any]:
            if not isinstance(item, dict):
                return item

            record = dict(item)

            for key in drop_fields:
                record.pop(key, None)

            for key in mask_fields:
                if key in record and record[key] is not None:
                    record[key] = "***"

            for key in hash_fields:
                if key in record and record[key] is not None:
                    val_bytes = f"{record[key]}:{salt}".encode("utf-8")
                    record[key] = hashlib.sha256(val_bytes).hexdigest()

            return record

        resource.add_map(_anonymize_record)
        return resource
