"""PostgreSQL / Supabase asyncpg connection pool management (Member 2).

Uses asyncpg + raw SQL directly (MONITORING_INTERFACE_CONTRACT.md D4).
Never prints, logs, or includes DATABASE_URL or credentials in errors.
"""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Mapping, Optional

import asyncpg

DEFAULT_POOL_MIN_SIZE = 1
DEFAULT_POOL_MAX_SIZE = 5
DEFAULT_COMMAND_TIMEOUT_SECONDS = 10.0
DEFAULT_STATEMENT_CACHE_SIZE = 0
DEFAULT_SSL_MODE = "require"

_DSN_PATTERN = re.compile(r"postgres(?:ql)?://\S+", re.IGNORECASE)
_PASSWORD_KV_PATTERN = re.compile(r"(password\s*=\s*)\S+", re.IGNORECASE)


def sanitize_db_error(exc: BaseException, *, max_length: int = 160) -> str:
    """Return `ExcType: sanitized_message` with DSNs/passwords redacted."""
    raw = str(exc).strip()
    redacted = _DSN_PATTERN.sub("postgresql://[REDACTED]", raw)
    redacted = _PASSWORD_KV_PATTERN.sub(r"\1[REDACTED]", redacted)
    if len(redacted) > max_length:
        redacted = redacted[: max_length - 3] + "..."
    name = type(exc).__name__
    return f"{name}: {redacted}" if redacted else name


@dataclass(frozen=True)
class DatabaseConfig:
    """Validated database configuration loaded solely from `DATABASE_URL`."""

    database_url: str = field(repr=False)
    min_size: int = DEFAULT_POOL_MIN_SIZE
    max_size: int = DEFAULT_POOL_MAX_SIZE
    command_timeout: float = DEFAULT_COMMAND_TIMEOUT_SECONDS
    statement_cache_size: int = DEFAULT_STATEMENT_CACHE_SIZE
    ssl: str = DEFAULT_SSL_MODE

    def __post_init__(self) -> None:
        url = self.database_url.strip() if isinstance(self.database_url, str) else ""
        if not url or not url.startswith(("postgresql://", "postgres://")):
            raise ValueError("DATABASE_URL must be a postgresql:// or postgres:// URI")
        if self.min_size < 1:
            raise ValueError("min_size must be >= 1")
        if self.max_size < self.min_size:
            raise ValueError("max_size must be >= min_size")
        if not math.isfinite(self.command_timeout) or self.command_timeout <= 0:
            raise ValueError("command_timeout must be finite and > 0")
        if self.statement_cache_size < 0:
            raise ValueError("statement_cache_size must be >= 0")

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "DatabaseConfig":
        source = os.environ if env is None else env
        raw_url = source.get("DATABASE_URL")
        if raw_url is None or not raw_url.strip():
            raise ValueError("DATABASE_URL environment variable is not set")
        return cls(database_url=raw_url.strip())


class DatabasePool:
    """Lifecycle wrapper around an asyncpg connection pool."""

    def __init__(
        self,
        config: DatabaseConfig,
        *,
        pool_factory: Callable[..., Awaitable[Any]] = asyncpg.create_pool,
    ) -> None:
        self._config = config
        self._pool_factory = pool_factory
        self._pool: Optional[Any] = None

    @property
    def pool(self) -> Any:
        if self._pool is None:
            raise RuntimeError("Database pool is not initialized")
        return self._pool

    @property
    def is_initialized(self) -> bool:
        return self._pool is not None

    async def create(self) -> Any:
        """Create the asyncpg pool if not already created."""
        if self._pool is not None:
            return self._pool
        self._pool = await self._pool_factory(
            dsn=self._config.database_url,
            min_size=self._config.min_size,
            max_size=self._config.max_size,
            command_timeout=self._config.command_timeout,
            statement_cache_size=self._config.statement_cache_size,
            ssl=self._config.ssl,
        )
        return self._pool

    async def close(self) -> None:
        """Close the asyncpg pool cleanly (idempotent)."""
        if self._pool is None:
            return
        pool = self._pool
        self._pool = None
        await pool.close()

    async def ping(self) -> bool:
        """Execute `SELECT 1` to check database connectivity without leaking secrets."""
        if self._pool is None:
            return False
        try:
            async with self._pool.acquire() as conn:
                result = await conn.fetchval("SELECT 1")
            return result == 1
        except (OSError, TimeoutError, asyncpg.PostgresError, RuntimeError):
            return False
