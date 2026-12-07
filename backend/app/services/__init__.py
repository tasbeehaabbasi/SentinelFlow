"""Simulated microservices package (Member 3).

Keep package initialization minimal: do not import instances or runner here
so importing `app.services` never constructs FastAPI applications eagerly.
"""
from .profiles import (
    CANONICAL_SERVICE_KEYS,
    DEFAULT_SERVICE_PROFILES,
    VALID_PRIORITIES,
    ServiceProfile,
    ServiceProfileRegistryLoader,
    ServiceRecordData,
    export_registry_records,
    load_all_service_profiles,
    load_service_profile,
)

__all__ = [
    "CANONICAL_SERVICE_KEYS",
    "DEFAULT_SERVICE_PROFILES",
    "VALID_PRIORITIES",
    "ServiceProfile",
    "ServiceProfileRegistryLoader",
    "ServiceRecordData",
    "export_registry_records",
    "load_all_service_profiles",
    "load_service_profile",
]
