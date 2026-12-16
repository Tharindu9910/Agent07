"""One connection pool per process.

Connections are in autocommit mode, so a single statement is one round trip and
cannot be left open in a transaction. Use tx() when statements must commit together.

Settings: DATABASE_URL, DB_POOL_MIN (1), DB_POOL_MAX (10), DB_APPLICATION_NAME, and
DB_PGBOUNCER=1 when the URL points at PgBouncer in transaction mode.
"""
import atexit
import os
import threading
import time
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout

from ..config import env

RETRIES = 2
_pool = None
_pool_lock = threading.Lock()


def pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                options = {
                    "autocommit": True,
                    "row_factory": dict_row,
                    "connect_timeout": 5,
                    # Shows in pg_stat_activity which service holds a connection.
                    "application_name": os.getenv("DB_APPLICATION_NAME") or "support-widget",
                }
                if os.getenv("DB_PGBOUNCER") == "1":
                    # A later statement may run on another server connection.
                    options["prepare_threshold"] = None
                _pool = ConnectionPool(
                    env("DATABASE_URL"),
                    min_size=int(os.getenv("DB_POOL_MIN") or 1),
                    max_size=int(os.getenv("DB_POOL_MAX") or 10),
                    kwargs=options,
                    timeout=5,  # fail fast when the pool is exhausted rather than pile up requests
                    check=ConnectionPool.check_connection,  # drop connections a failover killed
                    open=True,
                )
                atexit.register(close)
    return _pool


def close() -> None:
    global _pool
    with _pool_lock:
        if _pool is not None:
            _pool.close()
            _pool = None


def _transient(err: psycopg.OperationalError) -> bool:
    """True for failures worth repeating: a lost connection, serialization failure or deadlock.

    Timeouts are not: repeating them only adds load to a database that is already slow.
    """
    if isinstance(err, PoolTimeout):
        return False
    state = err.sqlstate
    return state is None or state.startswith(("08", "57P")) or state in ("40001", "40P01")


def _run(query, params, fetch, retry: bool):
    for attempt in range(RETRIES + 1):
        try:
            with pool().connection() as conn:
                return fetch(conn.execute(query, params))
        except psycopg.OperationalError as err:
            if not retry or attempt == RETRIES or not _transient(err):
                raise
            time.sleep(0.05 * 2 ** attempt)


# Pass retry=True only for statements that give the same result when run twice.

def fetch_one(query, params=(), *, retry: bool = False) -> dict | None:
    return _run(query, params, lambda cursor: cursor.fetchone(), retry)


def fetch_all(query, params=(), *, retry: bool = False) -> list[dict]:
    return _run(query, params, lambda cursor: cursor.fetchall(), retry)


def execute(query, params=(), *, retry: bool = False) -> int:
    """Run a statement and return how many rows it changed."""
    return _run(query, params, lambda cursor: cursor.rowcount, retry)


@contextmanager
def tx():
    """A connection inside one transaction, committed on exit and rolled back on error."""
    with pool().connection() as conn, conn.transaction():
        yield conn
