"""Tests unitaires et preuve de généricité de la couche d'adaptateurs (Anonymisation RGPD)."""

from __future__ import annotations

import hashlib
import dlt

from app.engine.adapters import ADAPTER_REGISTRY, AnonymizeAdapter, BaseAdapter, FilterAdapter, get_adapter_class, register_adapter
from app.engine.config import PipelineConfig
from app.engine.pipeline import GenericPipeline
from app.engine.options import OptionField, OptionSchema


def test_anonymize_adapter_hashes_masks_and_drops_fields() -> None:
    @dlt.resource(name="users")
    def _users():
        yield [
            {"id": 1, "email": "user1@example.com", "phone": "0601020304", "ssn": "12345", "name": "Alice"},
            {"id": 2, "email": "user2@example.com", "phone": "0605060708", "ssn": "67890", "name": "Bob"},
        ]

    source = _users()

    adapter = AnonymizeAdapter(
        params={
            "hash_fields": ["email"],
            "mask_fields": ["phone"],
            "drop_fields": ["ssn"],
            "salt": "secret_salt_123",
        }
    )

    adapter.apply(source)
    records = list(source)

    # Vérification hachage salé
    expected_hash_1 = hashlib.sha256(b"user1@example.com:secret_salt_123").hexdigest()
    assert records[0]["email"] == expected_hash_1
    assert records[0]["email"] != "user1@example.com"

    # Vérification masquage
    assert records[0]["phone"] == "***"
    assert records[1]["phone"] == "***"

    # Vérification suppression PII
    assert "ssn" not in records[0]
    assert "ssn" not in records[1]

    # Champ intact
    assert records[0]["name"] == "Alice"


def test_filter_adapter_filters_records() -> None:
    @dlt.resource(name="orders")
    def _orders():
        yield [
            {"id": 101, "amount": 50.0},
            {"id": 102, "amount": None},
            {"id": 103, "amount": 120.0},
        ]

    resource = _orders()
    adapter = FilterAdapter(params={"required_field": "amount"})
    adapter.apply(resource)

    records = list(resource)
    assert len(records) == 2
    assert [r["id"] for r in records] == [101, 103]


def test_proof_of_genericity_custom_adapter_registration() -> None:
    """Preuve de généricité : Ajout d'un adaptateur personnalisé sans modifier le moteur."""

    @register_adapter
    class UppercaseAdapter(BaseAdapter):
        type_name = "uppercase_test"
        label = "Majuscules"

        @classmethod
        def option_schema(cls) -> OptionSchema:
            return (OptionField(name="target_field", label="Champ à passer en majuscules", type="string", required=True),)

        def apply(self, resource: dlt.DltResource) -> dlt.DltResource:
            field_name = self.resolved_params()["target_field"]

            def _upper(item: dict) -> dict:
                if isinstance(item, dict) and field_name in item and item[field_name]:
                    item[field_name] = str(item[field_name]).upper()
                return item

            resource.add_map(_upper)
            return resource

    # Vérification que le registre reconnaît l'adaptateur sans toucher à l'engine
    assert "uppercase_test" in ADAPTER_REGISTRY
    assert get_adapter_class("uppercase_test") is UppercaseAdapter

    # Test d'application via GenericPipeline
    config_dict = {
        "name": "genericity_pipeline",
        "source": {
            "type": "filesystem",
            "options": {"bucket_url": "file:///tmp", "file_format": "csv", "table_name": "test"},
            "hints": {"write_disposition": "append"},
            "adapters": [{"type": "uppercase_test", "params": {"target_field": "name"}}],
        },
        "destination": {"type": "duckdb", "dataset_name": "test_ds"},
    }

    pipeline = GenericPipeline.from_dict(config_dict)
    assert pipeline.source.adapters[0].type == "uppercase_test"
