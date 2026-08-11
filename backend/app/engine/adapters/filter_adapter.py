"""FilterAdapter — Adaptateur simple de filtrage d'enregistrements en flux."""

from __future__ import annotations

from typing import Any, ClassVar

from dlt.extract.source import DltResource

from app.engine.adapters.base import BaseAdapter
from app.engine.adapters.registry import register_adapter
from app.engine.options import OptionField, OptionSchema


@register_adapter
class FilterAdapter(BaseAdapter):
    """Adaptateur de filtrage d'enregistrements en flux."""

    type_name: ClassVar[str] = "filter"
    label: ClassVar[str] = "Filtre en flux"
    description: ClassVar[str] = "Filtre les enregistrements selon la présence d'un champ obligatoire"

    @classmethod
    def option_schema(cls) -> OptionSchema:
        return (
            OptionField(
                name="required_field",
                label="Champ obligatoire",
                type="string",
                required=True,
                help="Nom de la colonne devant être présente et non-nulle dans chaque ligne",
            ),
        )

    def apply(self, resource: DltResource) -> DltResource:
        resolved = self.resolved_params()
        field_name = resolved["required_field"]

        def _keep_record(item: dict[str, Any]) -> bool:
            if not isinstance(item, dict):
                return True
            return item.get(field_name) is not None

        resource.add_filter(_keep_record)
        return resource
