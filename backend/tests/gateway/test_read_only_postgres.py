"""Opt-in tests for a separately initialized, disposable local PostgreSQL cluster."""
import ipaddress
import os
from urllib.parse import urlsplit

import asyncpg
import pytest

from app.common import read_only_db as db


@pytest.mark.asyncio
async def test_disposable_postgres_read_only_boundary(monkeypatch):
    url = os.environ.get("SENTINELFLOW_DISPOSABLE_POSTGRES_URL")
    if not url:
        pytest.skip("No disposable PostgreSQL cluster supplied.")
    parsed = urlsplit(url)
    if parsed.hostname != "127.0.0.1" or not parsed.path.startswith("/sentinelflow_readonly_test_"):
        pytest.fail("Disposable test connection must use the designated local database.")
    admin = await asyncpg.connect(url, ssl=False)
    pool = None
    created = False
    try:
        address = await admin.fetchval("SELECT host(inet_server_addr())")
        marker = await admin.fetchval("SELECT current_setting('cluster_name')")
        name = await admin.fetchval("SELECT current_database()")
        if not address or not ipaddress.ip_address(address).is_loopback or (
            marker != "sentinelflow-readonly-test" or not name.startswith("sentinelflow_readonly_test_")
        ):
            pytest.fail("Connection is not the designated disposable test cluster.")
        await admin.execute("CREATE TABLE public.readonly_probe (id integer)")
        created = True
        pool = await asyncpg.create_pool(
            url, ssl=False, min_size=1, max_size=1, statement_cache_size=0,
            server_settings={"default_transaction_read_only": "on"},
        )
        boundary = db.ReadOnlyPool(db.ReadOnlyDatabaseConfig(url))
        boundary._pool = pool
        # The bootstrap role is intentionally rejected by the production verifier.
        with pytest.raises(db.ReadOnlyDatabaseError):
            async with boundary.acquire():
                pass

        # Exercise the production catalog queries against PostgreSQL without
        # creating roles or grants. Identity and elevated-role results are simulated.
        class CatalogProbe:
            def __init__(self, conn, simulate_no_writes=False):
                self.conn = conn
                self.calls = 0
                self.simulate_no_writes = simulate_no_writes

            async def fetchval(self, sql, *args):
                self.calls += 1
                result = await self.conn.fetchval(sql, *args)
                if self.calls == 2:
                    return True
                if self.calls == 3 or (self.calls == 4 and self.simulate_no_writes):
                    return False
                return result

            async def fetchrow(self, sql, *args):
                return await self.conn.fetchrow(sql, *args)

        async with pool.acquire() as conn:
            async with conn.transaction(readonly=True):
                with pytest.raises(db.ReadOnlyDatabaseError, match="write or privileged"):
                    await db.verify_read_only_connection(CatalogProbe(conn))
                with pytest.raises(db.ReadOnlyDatabaseError, match="Required table"):
                    await db.verify_read_only_connection(CatalogProbe(conn, simulate_no_writes=True))

        # Exercise the real transaction wrapper independently of role verification.
        async def verify_transaction(conn):
            assert await conn.fetchval("SHOW transaction_read_only") == "on"
            assert await conn.fetchval("SHOW default_transaction_read_only") == "on"
        monkeypatch.setattr(db, "verify_read_only_connection", verify_transaction)
        async with boundary.acquire() as conn:
            pid = await conn.fetchval("SELECT pg_backend_pid()")
        for sql in (
            "INSERT INTO public.readonly_probe VALUES (1)",
            "UPDATE public.readonly_probe SET id = 2",
            "DELETE FROM public.readonly_probe",
            "TRUNCATE public.readonly_probe",
            "ALTER TABLE public.readonly_probe ADD COLUMN extra integer",
            "CREATE TABLE public.readonly_probe_extra (id integer)",
        ):
            with pytest.raises(asyncpg.ReadOnlySQLTransactionError):
                async with boundary.acquire() as conn:
                    assert await conn.fetchval("SELECT pg_backend_pid()") == pid
                    await conn.execute(sql)
        async with pool.acquire() as conn:
            await conn.execute("SET default_transaction_read_only = off")
        async with boundary.acquire() as conn:
            assert await conn.fetchval("SELECT pg_backend_pid()") == pid
            assert await conn.fetchval("SHOW default_transaction_read_only") == "on"
            assert await conn.fetchval("SELECT count(*) FROM public.readonly_probe") == 0
    finally:
        if pool:
            await pool.close()
        if created:
            await admin.execute("DROP TABLE public.readonly_probe")
        await admin.close()
