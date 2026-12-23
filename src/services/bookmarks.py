"""Bookmarks (B31): owner-only references to evidence passages in a pinned corpus snapshot.

Only identifiers are stored (snapshot hash + chunk id). Titles and passages are resolved from the
immutable snapshot files, so a bookmark never shows text from a different corpus version.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Callable

from src.services.app_db import AppDatabase
from src.services.runs import RunError

MAX_BOOKMARKS = 500
FIELDS = ('chunk_id', 'document_id', 'title', 'document_type', 'publication_year', 'source', 'source_url', 'doi',
          'section', 'content')


class EvidenceCatalog:
    """Lazy, read-only view of the active snapshot's chunks.jsonl (no model or database needed)."""

    def __init__(self, snapshot: Callable[[], tuple[str, Path]]):
        self._snapshot = snapshot
        self._lock = threading.Lock()
        self._records: dict[str, dict] | None = None
        self._hash: str | None = None

    def _load(self) -> None:
        with self._lock:
            if self._records is not None:
                return
            digest, directory = self._snapshot()
            records = {}
            with (directory / 'chunks.jsonl').open(encoding='utf-8') as handle:
                for line in handle:
                    if line.strip():
                        row = json.loads(line)
                        records[row['chunk_id']] = {k: row.get(k) for k in FIELDS}
            self._records, self._hash = records, digest

    @property
    def snapshot_hash(self) -> str:
        self._load()
        return self._hash  # type: ignore[return-value]

    def get(self, chunk_id: str) -> dict | None:
        self._load()
        return self._records.get(chunk_id)  # type: ignore[union-attr]


class BookmarkStore:
    def __init__(self, db: AppDatabase, catalog: EvidenceCatalog):
        self.db, self.catalog = db, catalog

    def _check(self, snapshot_hash: str, chunk_id: str) -> None:
        if snapshot_hash != self.catalog.snapshot_hash:
            raise RunError(410, 'SNAPSHOT_UNAVAILABLE', 'This evidence belongs to a corpus version that is no longer available.')
        if self.catalog.get(chunk_id) is None:
            raise RunError(404, 'NOT_FOUND', 'Evidence passage not found.')

    def list(self, user_id: str) -> list[dict]:
        with self.db.as_user(user_id) as cur:
            cur.execute('SELECT snapshot_hash, chunk_id, created_at FROM curamind.bookmarks ORDER BY created_at DESC')
            rows = [dict(r) for r in cur.fetchall()]
        out = []
        for row in rows:
            current = row['snapshot_hash'] == self.catalog.snapshot_hash
            evidence = self.catalog.get(row['chunk_id']) if current else None
            out.append({**row, 'available': evidence is not None, 'evidence': evidence})
        return out

    def add(self, user_id: str, snapshot_hash: str, chunk_id: str) -> bool:
        self._check(snapshot_hash, chunk_id)
        with self.db.as_user(user_id) as cur:
            cur.execute('SELECT count(*) AS n FROM curamind.bookmarks')
            if cur.fetchone()['n'] >= MAX_BOOKMARKS:
                raise RunError(409, 'BOOKMARK_LIMIT', f'You can keep up to {MAX_BOOKMARKS} bookmarks. Remove some first.')
            cur.execute("""INSERT INTO curamind.bookmarks (owner_id, snapshot_hash, chunk_id) VALUES (%s, %s, %s)
                           ON CONFLICT DO NOTHING""", (user_id, snapshot_hash, chunk_id))
            created = cur.rowcount == 1
            if created:
                cur.execute("INSERT INTO curamind.audit_events (owner_id, action, status) VALUES (%s, 'bookmark.add', 'ok')",
                            (user_id,))
            return created

    def remove(self, user_id: str, snapshot_hash: str, chunk_id: str) -> bool:
        with self.db.as_user(user_id) as cur:
            cur.execute('DELETE FROM curamind.bookmarks WHERE snapshot_hash = %s AND chunk_id = %s', (snapshot_hash, chunk_id))
            removed = cur.rowcount == 1
            if removed:
                cur.execute("INSERT INTO curamind.audit_events (owner_id, action, status) VALUES (%s, 'bookmark.remove', 'ok')",
                            (user_id,))
            return removed
