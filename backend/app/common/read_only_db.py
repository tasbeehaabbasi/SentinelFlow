"""Dedicated, fail-closed PostgreSQL access for the read-only gateway."""
from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import os
from typing import Any, AsyncIterator, Mapping

import asyncpg


class ReadOnlyDatabaseError(RuntimeError):
    """A read-only boundary could not be established. Never include a DSN."""


REQUIRED_TABLES = (
    "services", "experiments", "metric_samples", "predictions", "control_events", "policy_states",
)
REQUIRED_READ_ONLY_ROLE = "sentinelflow_readonly"


@dataclass(frozen=True)
class ReadOnlyDatabaseConfig:
    url: str = field(repr=False)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> ReadOnlyDatabaseConfig:
        source = os.environ if env is None else env
        url = source.get("SENTINELFLOW_READONLY_DATABASE_URL", "").strip()
        if not url.startswith(("postgresql://", "postgres://")):
            raise ReadOnlyDatabaseError("A dedicated read-only PostgreSQL URL is required.")
        return cls(url=url)


async def verify_read_only_connection(conn: Any) -> None:
    """Verify effective privileges, including PUBLIC and inherited grants.

    Reject all role memberships conservatively, including roles reachable via SET ROLE.
    No write probes are issued against the connected database.
    """
    protected = await conn.fetchval(
        "SELECT current_user = session_user AND current_setting('transaction_read_only') = 'on' "
        "AND current_setting('default_transaction_read_only') = 'on'"
    )
    if not protected:
        raise ReadOnlyDatabaseError("Read-only transaction protection is unavailable.")
    expected_role = await conn.fetchval(
        "SELECT current_user = $1 AND session_user = $1", REQUIRED_READ_ONLY_ROLE
    )
    if not expected_role:
        raise ReadOnlyDatabaseError("The connection does not use the dedicated read-only role.")
    elevated = await conn.fetchval("""
        SELECT r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication
            OR r.rolbypassrls OR EXISTS (
                SELECT 1 FROM pg_auth_members m WHERE m.member = r.oid
            ) OR has_database_privilege(current_user, current_database(), 'CREATE')
        FROM pg_roles r WHERE r.rolname = current_user
    """)
    if elevated is None or elevated:
        raise ReadOnlyDatabaseError("The database role has elevated or inherited privileges.")
    writable = await conn.fetchval("""
        SELECT EXISTS (
            SELECT 1 FROM pg_namespace n
            WHERE n.nspname NOT LIKE 'pg_%' AND n.nspname <> 'information_schema'
              AND has_schema_privilege(current_user, n.oid, 'CREATE')
        ) OR EXISTS (
            SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname NOT LIKE 'pg_%' AND n.nspname <> 'information_schema'
              AND c.relkind IN ('r','p','v','m','f') AND (
                pg_has_role(current_user, c.relowner, 'USAGE') OR
                has_table_privilege(current_user, c.oid, 'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER') OR
                has_any_column_privilege(current_user, c.oid, 'INSERT,UPDATE')
              )
        ) OR EXISTS (
            SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE c.relkind = 'S' AND n.nspname NOT LIKE 'pg_%'
              AND (pg_has_role(current_user, c.relowner, 'USAGE') OR
                   has_sequence_privilege(current_user, c.oid, 'USAGE,UPDATE'))
        ) OR EXISTS (
            SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE p.prosecdef AND n.nspname NOT LIKE 'pg_%'
              AND n.nspname <> 'information_schema'
              AND has_schema_privilege(current_user, n.oid, 'USAGE')
              AND has_function_privilege(current_user, p.oid, 'EXECUTE')
              AND NOT (
                  n.nspname = 'public' AND p.proname = 'rls_auto_enable'
                  AND p.prokind = 'f' AND p.pronargs = 0
                  AND p.prorettype = 'pg_catalog.event_trigger'::pg_catalog.regtype
                  AND EXISTS (SELECT 1 FROM pg_event_trigger e WHERE e.evtfoid = p.oid)
              )
        )
    """)
    if writable:
        raise ReadOnlyDatabaseError("The database role has write or privileged execution access.")
    for table in REQUIRED_TABLES:
        row = await conn.fetchrow("""
            SELECT c.oid, has_table_privilege(current_user, c.oid, 'SELECT') AS readable,
                   c.relrowsecurity AS rls, row_security_active(c.oid) AS rls_active,
                   EXISTS (
                       SELECT 1 FROM pg_policy p WHERE p.polrelid = c.oid
                         AND p.polpermissive AND p.polcmd IN ('r', '*')
                         AND (p.polqual IS NULL OR pg_get_expr(p.polqual, p.polrelid) = 'true')
                         AND (0 = ANY(p.polroles) OR EXISTS (
                             SELECT 1 FROM pg_roles r WHERE r.rolname = current_user
                               AND r.oid = ANY(p.polroles)
                         ))
                   ) AND NOT EXISTS (
                       SELECT 1 FROM pg_policy p WHERE p.polrelid = c.oid
                         AND NOT p.polpermissive AND p.polcmd IN ('r', '*')
                         AND p.polqual IS NOT NULL
                         AND pg_get_expr(p.polqual, p.polrelid) <> 'true'
                         AND (0 = ANY(p.polroles) OR EXISTS (
                             SELECT 1 FROM pg_roles r WHERE r.rolname = current_user
                               AND r.oid = ANY(p.polroles)
                         ))
                   ) AS select_policy
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relname = $1 AND c.relkind IN ('r','p')
        """, table)
        if row is None or not row['readable'] or not (
            row['rls'] and row['rls_active'] and row['select_policy']
        ):
            raise ReadOnlyDatabaseError("Required table access or RLS protection is unavailable.")


class ReadOnlyPool:
    """Expose only read-only transactions to existing repository acquire() calls."""

    def __init__(self, config: ReadOnlyDatabaseConfig) -> None:
        self._config = config
        self._pool: Any = None

    async def open(self) -> None:
        async def check_checkout(conn: Any) -> None:
            if not await conn.fetchval("SELECT current_setting('default_transaction_read_only') = 'on'"):
                raise ReadOnlyDatabaseError("Read-only session protection was lost.")

        try:
            self._pool = await asyncpg.create_pool(
                dsn=self._config.url, ssl='require', min_size=1, max_size=5,
                command_timeout=20, statement_cache_size=0,
                server_settings={'default_transaction_read_only': 'on'}, setup=check_checkout,
            )
            async with self.acquire():
                pass
        except ReadOnlyDatabaseError:
            await self.close()
            raise
        except Exception:
            await self.close()
            raise ReadOnlyDatabaseError("Read-only database connection or privilege verification failed.") from None

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[Any]:
        if self._pool is None:
            raise ReadOnlyDatabaseError("Read-only database pool is unavailable.")
        async with self._pool.acquire() as conn:
            async with conn.transaction(readonly=True):
                await verify_read_only_connection(conn)
                yield conn

    async def close(self) -> None:
        if self._pool is not None:
            pool, self._pool = self._pool, None
            await pool.close()
