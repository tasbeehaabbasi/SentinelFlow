"""Tests for monitoring migration parity, DB config/pool, and repositories (Member 2)."""
from __future__ import annotations

import json
import os
import re
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, List, Optional, Tuple
from uuid import UUID, uuid4

import pytest

from app.common.db import DatabaseConfig, DatabasePool, sanitize_db_error
from app.gateway.config import DEFAULT_SERVICE_PROFILES
from app.monitoring.models import CANONICAL_SERVICE_KEYS, MetricSampleRecord, service_id_for_key
from app.monitoring.repositories import MetricSampleRepository

REPO_ROOT = Path(__file__).resolve().parents[3]
MIGRATION_0001 = REPO_ROOT / "supabase" / "migrations" / "0001_monitoring_core_tables.sql"
SMOKE_TEST_EXPERIMENT_ID = UUID("11111111-1111-4111-8111-111111111111")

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


def _utc(offset_seconds: float = 0.0) -> datetime:
    return datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc) + timedelta(
        seconds=offset_seconds
    )


class _FakeConnection:
    def __init__(self, rows: Optional[List[dict[str, Any]]] = None) -> None:
        self.executemany_calls: List[Tuple[str, List[Tuple[Any, ...]]]] = []
        self.fetch_calls: List[Tuple[str, Tuple[Any, ...]]] = []
        self.fetchval_calls: List[str] = []
        self.rows = rows or []
        self.raise_on_fetchval: Optional[Exception] = None

    async def executemany(self, sql: str, args: List[Tuple[Any, ...]]) -> None:
        self.executemany_calls.append((sql, list(args)))

    async def fetch(self, sql: str, *args: Any) -> List[dict[str, Any]]:
        self.fetch_calls.append((sql, args))
        return list(self.rows)

    async def fetchval(self, sql: str) -> Any:
        self.fetchval_calls.append(sql)
        if self.raise_on_fetchval is not None:
            raise self.raise_on_fetchval
        return 1


class _FakePool:
    def __init__(self, conn: _FakeConnection) -> None:
        self.conn = conn
        self.closed = False

    @asynccontextmanager
    async def acquire(self):
        yield self.conn

    async def close(self) -> None:
        self.closed = True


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


def test_database_config_and_error_sanitization():
    with pytest.raises(ValueError, match="DATABASE_URL"):
        DatabaseConfig.from_env({})
    with pytest.raises(ValueError, match="DATABASE_URL"):
        DatabaseConfig.from_env({"DATABASE_URL": "   "})
    with pytest.raises(ValueError, match="DATABASE_URL"):
        DatabaseConfig.from_env({"DATABASE_URL": "mysql://user:pass@host/db"})

    cfg = DatabaseConfig.from_env(
        {"DATABASE_URL": "postgresql://postgres.ref:supersecret@aws-0-ap-south-1.pooler.supabase.com:5432/postgres"}
    )
    assert cfg.min_size == 1
    assert cfg.max_size == 5
    assert cfg.command_timeout == 10.0
    assert cfg.statement_cache_size == 0
    assert cfg.ssl == "require"
    assert "supersecret" not in repr(cfg)

    err_msg = sanitize_db_error(
        RuntimeError("failed connecting to postgresql://postgres:supersecret@db.host:5432/postgres password=abc")
    )
    assert "supersecret" not in err_msg
    assert "password=abc" not in err_msg
    assert "RuntimeError" in err_msg


@pytest.mark.asyncio
async def test_database_pool_lifecycle_and_ping():
    conn = _FakeConnection()
    fake_pool = _FakePool(conn)
    captured_kwargs: dict[str, Any] = {}

    async def fake_factory(**kwargs: Any) -> _FakePool:
        captured_kwargs.update(kwargs)
        return fake_pool

    cfg = DatabaseConfig.from_env({"DATABASE_URL": "postgresql://postgres:pw@localhost:5432/postgres"})
    db = DatabasePool(cfg, pool_factory=fake_factory)

    assert await db.ping() is False
    await db.create()
    assert db.is_initialized is True
    assert captured_kwargs["min_size"] == 1
    assert captured_kwargs["max_size"] == 5
    assert captured_kwargs["command_timeout"] == 10.0
    assert captured_kwargs["statement_cache_size"] == 0
    assert captured_kwargs["ssl"] == "require"

    assert await db.ping() is True
    conn.raise_on_fetchval = OSError("network down")
    assert await db.ping() is False

    await db.close()
    await db.close()  # idempotent
    assert fake_pool.closed is True
    assert db.is_initialized is False


@pytest.mark.asyncio
async def test_repository_insert_batch_preserves_none_and_encodes_metadata():
    conn = _FakeConnection()
    repo = MetricSampleRepository(_FakePool(conn))

    assert await repo.insert_batch([]) == 0
    assert conn.executemany_calls == []

    exp_id = uuid4()
    svc_id = service_id_for_key("identity")
    svc_rec = MetricSampleRecord(
        experiment_id=exp_id,
        service_id=svc_id,
        source="service",
        observed_at=_utc(0),
        window_start=None,
        window_end=None,
        cpu=42.5,
        latency_ms=None,
        rps=0.0,
        error_rate=None,
        queue_depth=None,
        sample_count=0,
        is_stale=False,
        metadata={"kind": "svc"},
    )
    gw_rec = MetricSampleRecord(
        experiment_id=exp_id,
        service_id=svc_id,
        source="gateway",
        observed_at=_utc(0),
        window_start=_utc(-10),
        window_end=_utc(0),
        cpu=None,
        latency_ms=110.0,
        rps=12.5,
        error_rate=0.05,
        queue_depth=3,
        sample_count=125,
        is_stale=True,
        metadata={},
    )

    inserted = await repo.insert_batch([svc_rec, gw_rec])
    assert inserted == 2
    assert len(conn.executemany_calls) == 1
    sql, params = conn.executemany_calls[0]
    assert "$14::jsonb" in sql

    p_svc, p_gw = params
    assert p_svc[0] == exp_id
    assert p_svc[1] == svc_id
    assert p_svc[2] == "service"
    assert p_svc[4] is None and p_svc[5] is None  # window bounds stay None
    assert p_svc[7] is None and p_svc[9] is None and p_svc[10] is None  # NULL stays None, not 0
    assert p_svc[8] == 0.0 and p_svc[11] == 0  # real zeros preserved
    assert p_svc[13] == json.dumps({"kind": "svc"})

    assert p_gw[6] is None  # cpu stays None for gateway row
    assert p_gw[10] == 3
    assert p_gw[12] is True
    assert p_gw[13] == "{}"


@pytest.mark.asyncio
async def test_repository_list_converts_decimal_and_decodes_jsonb():
    exp_id = uuid4()
    svc_id = service_id_for_key("query")
    rows = [
        {
            "experiment_id": exp_id,
            "service_id": svc_id,
            "source": "service",
            "observed_at": _utc(0),
            "window_start": _utc(-10),
            "window_end": _utc(0),
            "cpu": Decimal("62.50"),
            "latency_ms": None,
            "rps": Decimal("0.0"),
            "error_rate": Decimal("0.0125"),
            "queue_depth": None,
            "sample_count": 0,
            "is_stale": False,
            "metadata": '{"note": "ok"}',
        },
        {
            "experiment_id": exp_id,
            "service_id": svc_id,
            "source": "gateway",
            "observed_at": _utc(1),
            "window_start": None,
            "window_end": None,
            "cpu": None,
            "latency_ms": Decimal("180.25"),
            "rps": Decimal("40.0"),
            "error_rate": Decimal("0"),
            "queue_depth": 4,
            "sample_count": 400,
            "is_stale": True,
            "metadata": {"decoded": True},
        },
    ]
    conn = _FakeConnection(rows=rows)
    repo = MetricSampleRepository(_FakePool(conn))

    by_exp = await repo.list_by_experiment(exp_id, from_=_utc(-5), to=_utc(10), limit=500)
    assert len(by_exp) == 2
    assert isinstance(by_exp[0].cpu, float) and by_exp[0].cpu == 62.5
    assert by_exp[0].latency_ms is None
    assert by_exp[0].queue_depth is None
    assert by_exp[0].metadata == {"note": "ok"}
    assert isinstance(by_exp[1].latency_ms, float) and by_exp[1].latency_ms == 180.25
    assert by_exp[1].cpu is None
    assert by_exp[1].metadata == {"decoded": True}

    sql_exp, args_exp = conn.fetch_calls[0]
    assert "experiment_id = $1" in sql_exp
    assert "observed_at >= $2" in sql_exp
    assert "observed_at <= $3" in sql_exp
    assert "ORDER BY observed_at ASC" in sql_exp
    assert args_exp == (exp_id, _utc(-5), _utc(10), 500)

    by_svc = await repo.list_by_service(svc_id)
    assert len(by_svc) == 2
    sql_svc, args_svc = conn.fetch_calls[1]
    assert "service_id = $1" in sql_svc
    assert args_svc == (svc_id, 500)


@pytest.mark.asyncio
async def test_repository_list_validates_limit_and_time_range():
    conn = _FakeConnection()
    repo = MetricSampleRepository(_FakePool(conn))
    sid = service_id_for_key("worker")

    for bad_limit in (0, -5, 5001, True):
        with pytest.raises(ValueError, match="limit"):
            await repo.list_by_experiment(uuid4(), limit=bad_limit)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="from_ must be <= to"):
        await repo.list_by_service(sid, from_=_utc(10), to=_utc(0))

    naive = datetime(2026, 12, 14, 12, 0, 0)
    with pytest.raises(ValueError, match="timezone-aware"):
        await repo.list_by_service(sid, from_=naive)

    assert conn.fetch_calls == []


@pytest.mark.skipif(
    not os.environ.get("DATABASE_URL"),
    reason="DATABASE_URL is unset; live Supabase DB test skipped",
)
@pytest.mark.asyncio
async def test_live_supabase_insert_and_query_round_trip():
    cfg = DatabaseConfig.from_env()
    db = DatabasePool(cfg)
    await db.create()
    run_tag = str(uuid4())
    t0 = datetime.now(timezone.utc).replace(microsecond=0)
    svc_id = service_id_for_key("identity")
    try:
        assert await db.ping() is True
        repo = MetricSampleRepository(db.pool)
        samples = [
            MetricSampleRecord(
                experiment_id=SMOKE_TEST_EXPERIMENT_ID,
                service_id=svc_id,
                source="service",
                observed_at=t0,
                window_start=t0 - timedelta(seconds=10),
                window_end=t0,
                cpu=35.5,
                latency_ms=None,
                rps=0.0,
                error_rate=None,
                queue_depth=None,
                sample_count=0,
                is_stale=False,
                metadata={"test_marker": "step3_live_db_test", "run_tag": run_tag},
            ),
            MetricSampleRecord(
                experiment_id=SMOKE_TEST_EXPERIMENT_ID,
                service_id=svc_id,
                source="gateway",
                observed_at=t0,
                window_start=t0 - timedelta(seconds=10),
                window_end=t0,
                cpu=None,
                latency_ms=25.0,
                rps=10.0,
                error_rate=0.0,
                queue_depth=2,
                sample_count=100,
                is_stale=False,
                metadata={"test_marker": "step3_live_db_test", "run_tag": run_tag},
            ),
        ]
        assert await repo.insert_batch(samples) == 2

        by_exp = await repo.list_by_experiment(
            SMOKE_TEST_EXPERIMENT_ID, from_=t0, to=t0, limit=50
        )
        matched_exp = [r for r in by_exp if r.metadata.get("run_tag") == run_tag]
        assert len(matched_exp) == 2
        assert matched_exp[0].latency_ms is None
        assert matched_exp[1].cpu is None

        by_svc = await repo.list_by_service(svc_id, from_=t0, to=t0, limit=50)
        matched_svc = [r for r in by_svc if r.metadata.get("run_tag") == run_tag]
        assert len(matched_svc) == 2
    finally:
        # Clean up only the rows inserted by this test run.
        if db.is_initialized:
            async with db.pool.acquire() as conn:
                await conn.execute(
                    "DELETE FROM public.metric_samples "
                    "WHERE experiment_id = $1 AND metadata->>'run_tag' = $2",
                    SMOKE_TEST_EXPERIMENT_ID,
                    run_tag,
                )
            await db.close()
