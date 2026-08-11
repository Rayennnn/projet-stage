"""Package des adaptateurs de transformation en flux dlt."""

from app.engine.adapters.anonymize import AnonymizeAdapter
from app.engine.adapters.base import BaseAdapter
from app.engine.adapters.filter_adapter import FilterAdapter
from app.engine.adapters.registry import ADAPTER_REGISTRY, get_adapter_class, register_adapter

__all__ = [
    "BaseAdapter",
    "AnonymizeAdapter",
    "FilterAdapter",
    "ADAPTER_REGISTRY",
    "register_adapter",
    "get_adapter_class",
]
