"""Tests for monitoring migration parity and repositories (Member 2)."""
from __future__ import annotations

import re
from pathlib import Path
from uuid import UUID

from app.gateway.config import DEFAULT_SERVICE_PROFILES
from app.monitoring.models import CANONICAL_SERVICE_KEYS, service_id_for_key

REPO_ROOT = Path(__file__).resolve().parents[3]
MIGRATION_0001 = REPO_ROOT / "supabase" / "migrations" / "0001_monitoring_core_tables.sql"

_SEED_ROW_PATTERN = re.compile(
    r"\(\s*"
    r"'([0-9a-fA-F-]{36})'\s*,\s*"
    r"'([^']+)'\s*,\s*"
    r"'([^']+)'\s*,\s*"
    r"'([^']+)'\s*,\s*"
    r"'([^']+)'\s*,\s*"
    r"'([^']+)'\s*,\s*"
    r"'([^']+)'\s*,\s*"
    r"(\d+(?:\.\d+)?)\s*,\s*"
    r"(true|false)\s*,\s*"
    r"'([^']+)'\s*"
    r"\)",
    re.MULTILINE,
)


def test_migration_0001_seed_uuids_and_profiles_match_contract():
    sql = MIGRATION_0001.read_text(encoding="utf-8")
    matches = _SEED_ROW_PATTERN.findall(sql)
    assert len(matches) == len(CANONICAL_SERVICE_KEYS) == 5

    seeded_keys = tuple(row[1] for row in matches)
    assert seeded_keys == CANONICAL_SERVICE_KEYS

    for (
        seed_id,
        key,
        name,
        base_url,
        health_ep,
        metrics_ep,
        priority,
        rps_str,
        enabled_str,
        _description,
    ) in matches:
        expected_id = service_id_for_key(key)
        assert UUID(seed_id) == expected_id
        assert seed_id == str(expected_id)

        cfg_name, cfg_priority, cfg_rps, cfg_port = DEFAULT_SERVICE_PROFILES[key]
        assert name == cfg_name
        assert priority == cfg_priority
        assert float(rps_str) == cfg_rps
        assert base_url == f"http://127.0.0.1:{cfg_port}"
        assert health_ep == "/health"
        assert metrics_ep == "/metrics"
        assert enabled_str == "true"


def test_migration_0001_contains_rls_restrict_fks_and_required_indexes():
    sql = MIGRATION_0001.read_text(encoding="utf-8")
    lowered = sql.lower()

    assert "on delete cascade" not in lowered
    assert "on delete restrict" in lowered
    assert "generated always as identity primary key" in lowered
    assert "idx_metric_samples_experiment_observed_at" in lowered
    assert "idx_metric_samples_service_observed_at" in lowered
    for table in ("public.services", "public.experiments", "public.metric_samples"):
        assert f"alter table {table} enable row level security;" in lowered
