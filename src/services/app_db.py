"""Private application data access (runs, results, bookmarks) with Row Level Security.

Every transaction drops to a non-bypass role before touching `curamind.*`:
* `as_user(user_id)` → `SET LOCAL ROLE authenticated` + transaction-local JWT claims, so
  Supabase's `auth.uid()` returns the verified user and owner policies apply.
* `as_worker()` → `SET LOCAL ROLE curamind_worker` for the background job runner.
`SET LOCAL` and `set_config(..., true)` end with the transaction, so a pooled connection never
carries one user's identity into the next request.
"""
from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import psycopg2
import psycopg2.extras

from src.services import stores

STATEMENT_TIMEOUT_MS = 10_000
POOL_WAIT_SECONDS = 10


class DatabaseBusy(RuntimeError):
    """Every pooled connection stayed in use for POOL_WAIT_SECONDS (overload; retry shortly)."""


class _LazyPool:
    """Thread-safe pool that opens connections on demand and keeps them all for reuse.

    (psycopg2's ThreadedConnectionPool closes every connection above `minconn` on return, which
    forces a new TLS + auth handshake — ~2 s to Supabase — for most concurrent requests.)
    Total connections are bounded by AppDatabase's semaphore.
    """

    def __init__(self, dsn: str):
        self._dsn = dsn
        self._idle: list[Any] = []
        self._lock = threading.Lock()

    def get(self) -> tuple[Any, bool]:
        with self._lock:
            while self._idle:
                conn = self._idle.pop()
                if not conn.closed:
                    return conn, False
        return psycopg2.connect(self._dsn, application_name='curamind-app', connect_timeout=10,
                                keepalives=1, keepalives_idle=60), True

    def put(self, conn: Any, discard: bool) -> None:
        if discard or conn.closed:
            try:
                conn.close()
            except psycopg2.Error:
                pass
            return
        with self._lock:
            self._idle.append(conn)

    def close_all(self) -> None:
        with self._lock:
            idle, self._idle = self._idle, []
        for conn in idle:
            try:
                conn.close()
            except psycopg2.Error:
                pass


class AppDatabase:
    def __init__(self, dsn: str, minconn: int = 1, maxconn: int = 8):
        self._pool = _LazyPool(dsn)
        self.maxconn = maxconn
        # Callers queue here (bounded wait) instead of failing when every connection is in use.
        self._slots = threading.BoundedSemaphore(maxconn)

    @classmethod
    def from_env_file(cls, env_file: Path) -> 'AppDatabase':
        import os
        env = stores.load_environment(env_file)
        maxconn = int(os.getenv('CURAMIND_DB_POOL_MAX') or env.get('CURAMIND_DB_POOL_MAX') or 10)
        return cls(stores.confirmed_postgres_config(env).dsn, maxconn=maxconn)

    def close(self) -> None:
        self._pool.close_all()

    @contextmanager
    def _transaction(self, role: str, claims: dict | None) -> Iterator[Any]:
        if not self._slots.acquire(timeout=POOL_WAIT_SECONDS):
            raise DatabaseBusy('All database connections are busy')
        try:
            with self._checked_out(role, claims) as cur:
                yield cur
        finally:
            self._slots.release()

    def _begin(self, conn: Any, role: str, claims: dict | None) -> Any:
        """Open the transaction with role, timeout and identity in a single round trip."""
        conn.autocommit = False
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        claims_json = json.dumps(claims) if claims is not None else ''
        cur.execute(f"SET LOCAL ROLE {role}; "
                    "SELECT set_config('statement_timeout', %s, true), "
                    "set_config('request.jwt.claims', %s, true), set_config('request.jwt.claim.sub', %s, true)",
                    (str(STATEMENT_TIMEOUT_MS), claims_json, claims['sub'] if claims else ''))
        return cur

    @contextmanager
    def _checked_out(self, role: str, claims: dict | None) -> Iterator[Any]:
        conn, fresh = self._pool.get()
        try:
            cur = self._begin(conn, role, claims)
        except psycopg2.OperationalError:
            # A pooled connection went stale (server or network closed it): reconnect once.
            self._pool.put(conn, discard=True)
            if fresh:
                raise
            conn, fresh = self._pool.get()
            cur = self._begin(conn, role, claims)
        broken = False
        try:
            with cur:
                yield cur
            conn.commit()
        except psycopg2.OperationalError:
            broken = True
            raise
        except BaseException:
            try:
                conn.rollback()
            except psycopg2.Error:
                broken = True
            raise
        finally:
            self._pool.put(conn, discard=broken)

    @contextmanager
    def as_user(self, user_id: str) -> Iterator[Any]:
        with self._transaction('authenticated', {'sub': str(user_id), 'role': 'authenticated'}) as cur:
            yield cur

    @contextmanager
    def as_worker(self) -> Iterator[Any]:
        with self._transaction('curamind_worker', None) as cur:
            yield cur
