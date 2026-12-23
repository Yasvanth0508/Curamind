"""Owner-scoped run storage: create (idempotent, rate-limited), status, results, cancel, retry.

All reads and writes go through `AppDatabase.as_user`, so Row Level Security decides visibility;
another user's run is indistinguishable from a missing one (404).
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

import psycopg2.extras

from src.services.app_db import AppDatabase

ACTIVE = ('queued', 'running')
TERMINAL = ('completed', 'partial', 'empty', 'failed', 'cancelled')
WITH_RESULTS = ('completed', 'partial', 'empty')
RETRYABLE_FROM = ('failed', 'cancelled')
KEY_PATTERN = re.compile(r'^[A-Za-z0-9_\-]{8,128}$')
FACTORS = ('query_relevance', 'patient_relevance', 'graph_relevance', 'evidence_quality', 'evidence_recency')
DROP_FROM_ITEM = ('query_id', 'db_query_id', 'original_query', 'patient_aware_query')

ERROR_MESSAGES = {
    'QUERY_GENERATION_UNAVAILABLE': 'The query-generation service was unavailable. Try again.',
    'RETRIEVAL_UNAVAILABLE': 'Evidence retrieval was unavailable. Try again.',
    'INVALID_EVIDENCE': 'Retrieved evidence failed integrity checks; no results were published.',
    'SNAPSHOT_INVALID': 'The evidence corpus failed its integrity check. Contact the maintainer.',
    'SNAPSHOT_UNAVAILABLE': 'This run used an evidence snapshot that is no longer available.',
    'JOB_TIMEOUT': 'The search took longer than the 120-second limit. Try again.',
    'INVALID_CONTEXT': 'The patient context could not be processed.',
    'WORKER_LOST': 'The search stopped unexpectedly. Try again.',
    'INTERNAL_ERROR': 'The search failed unexpectedly. Try again.',
}


class RunError(Exception):
    def __init__(self, status: int, code: str, message: str, *, retry_after: int | None = None,
                 retryable: bool = False):
        super().__init__(message)
        self.status, self.code, self.retry_after, self.retryable = status, code, retry_after, retryable
        self.fields: list[str] = []


def request_hash(question: str, patient_context: dict | None, top_k: int, session_id: str | None = None) -> str:
    body = {'question': question, 'patient_context': patient_context, 'top_k': top_k}
    if session_id:
        body['session_id'] = session_id
    canonical = json.dumps(body,
                           sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


def valid_key(key: str | None) -> str:
    if not key or not KEY_PATTERN.match(key):
        raise RunError(400, 'IDEMPOTENCY_KEY_REQUIRED',
                       'Send an Idempotency-Key header (8–128 letters, digits, "-" or "_").')
    return key


def _run_uuid(run_id: str) -> str:
    try:
        return str(uuid.UUID(str(run_id)))
    except ValueError:
        raise RunError(404, 'NOT_FOUND', 'Run not found.') from None


def stored_item(row: dict) -> dict:
    """Split one ranked export row into columns + a presentation copy (no query text duplicated)."""
    item = {k: v for k, v in row.items() if k not in DROP_FROM_ITEM}
    return dict(
        rank=int(row['final_rank']), chunk_id=row['chunk_id'], document_id=row['document_id'],
        final_score=float(row['final_score']),
        retrieval_methods=[str(m) for m in row.get('retrieval_methods') or []],
        retrieval_scores=row.get('individual_retrieval_scores'),
        ranking_factors={k: row.get(k) for k in FACTORS},
        effective_weights=row.get('effective_weights'),
        item=item,
    )


@dataclass
class RunLimits:
    max_active: int = 2
    per_minute: int = 10


class RunRepository:
    def __init__(self, db: AppDatabase, snapshot_hash: Callable[[], str], limits: RunLimits | None = None):
        self.db = db
        self.snapshot_hash = snapshot_hash
        self.limits = limits or RunLimits()

    # ------------------------------------------------------------------ create
    def create(self, user_id: str, *, question: str, patient_context: dict | None, top_k: int,
               request_key: str, parent_run_id: str | None = None, session_id: str | None = None,
               context_version: int | None = None) -> tuple[dict, bool]:
        request_key = valid_key(request_key)
        digest = request_hash(question, patient_context, top_k, session_id)
        snapshot = self.snapshot_hash()
        with self.db.as_user(user_id) as cur:
            # Serialise one user's submissions so idempotency and quotas cannot race.
            cur.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s, 7))', (str(user_id),))
            cur.execute('SELECT * FROM curamind.runs WHERE owner_id = %s AND request_key = %s',
                        (user_id, request_key))
            existing = cur.fetchone()
            if existing:
                if existing['request_hash'] != digest:
                    raise RunError(409, 'IDEMPOTENCY_CONFLICT',
                                   'This request key was already used for a different search.')
                return dict(existing), False
            cur.execute("""SELECT count(*) FILTER (WHERE state IN ('queued', 'running')) AS active,
                                  count(*) FILTER (WHERE created_at > now() - interval '60 seconds') AS recent,
                                  extract(epoch FROM (min(created_at) FILTER (WHERE created_at > now() - interval '60 seconds')
                                                     + interval '60 seconds' - now())) AS wait
                             FROM curamind.runs WHERE owner_id = %s""", (user_id,))
            quota = cur.fetchone()
            if quota['active'] >= self.limits.max_active:
                raise RunError(429, 'TOO_MANY_ACTIVE_RUNS',
                               f'You already have {quota["active"]} searches running. Wait for one to finish or cancel it.',
                               retry_after=5, retryable=True)
            if quota['recent'] >= self.limits.per_minute:
                raise RunError(429, 'RATE_LIMITED', 'Too many searches in the last minute. Try again shortly.',
                               retry_after=max(1, int(float(quota['wait'] or 60)) + 1), retryable=True)
            original = {'question': question, 'patient_context': patient_context, 'top_k': top_k}
            cur.execute("""INSERT INTO curamind.runs (owner_id, parent_run_id, snapshot_hash, request_key, request_hash,
                                                      question, original_input, normalized_input, top_k,
                                                      session_id, context_version)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *""",
                        (user_id, parent_run_id, snapshot, request_key, digest, question,
                         psycopg2.extras.Json(original),
                         psycopg2.extras.Json(patient_context) if patient_context is not None else None, top_k,
                         session_id, context_version))
            run = dict(cur.fetchone())
            if session_id:
                from src.services.patients import touch_session
                touch_session(cur, session_id, question)
            cur.execute("INSERT INTO curamind.audit_events (owner_id, run_id, action, status) VALUES (%s, %s, %s, %s)",
                        (user_id, run['id'], 'run.retry' if parent_run_id else 'run.create', 'queued'))
            return run, True

    # ------------------------------------------------------------------ read
    def _fetch(self, cur, user_id: str, run_id: str) -> dict:
        cur.execute('SELECT * FROM curamind.runs WHERE id = %s', (_run_uuid(run_id),))
        run = cur.fetchone()
        if run is None:
            raise RunError(404, 'NOT_FOUND', 'Run not found.')
        if run['purged_at'] is not None or run['expires_at'] <= datetime.now(timezone.utc):
            raise RunError(410, 'RUN_EXPIRED', 'This search has expired and its results were deleted.')
        return dict(run)

    def get(self, user_id: str, run_id: str) -> dict:
        with self.db.as_user(user_id) as cur:
            return self._fetch(cur, user_id, run_id)

    def results(self, user_id: str, run_id: str, cursor: int = 0, limit: int = 20) -> tuple[dict, list[dict], int | None]:
        with self.db.as_user(user_id) as cur:
            run = self._fetch(cur, user_id, run_id)
            if run['state'] not in WITH_RESULTS:
                raise RunError(409, 'RESULTS_NOT_READY', 'Results are not available for this search yet.',
                               retryable=run['state'] in ACTIVE)
            cur.execute("""SELECT * FROM curamind.run_items WHERE run_id = %s AND rank > %s
                            ORDER BY rank LIMIT %s""", (run['id'], cursor, limit + 1))
            rows = [dict(r) for r in cur.fetchall()]
            more = len(rows) > limit
            rows = rows[:limit]
            return run, rows, (rows[-1]['rank'] if more and rows else None)

    def item(self, user_id: str, run_id: str, chunk_id: str) -> tuple[dict, dict]:
        with self.db.as_user(user_id) as cur:
            run = self._fetch(cur, user_id, run_id)
            if run['state'] not in WITH_RESULTS:
                raise RunError(409, 'RESULTS_NOT_READY', 'Results are not available for this search yet.')
            cur.execute('SELECT * FROM curamind.run_items WHERE run_id = %s AND chunk_id = %s', (run['id'], chunk_id))
            row = cur.fetchone()
            if row is None:
                raise RunError(404, 'NOT_FOUND', 'This evidence is not part of the search results.')
            return run, dict(row)

    # ------------------------------------------------------------------ actions
    def cancel(self, user_id: str, run_id: str) -> dict:
        with self.db.as_user(user_id) as cur:
            run = self._fetch(cur, user_id, run_id)
            if run['state'] in ACTIVE:
                cur.execute('SELECT curamind.cancel_run(%s) AS state', (run['id'],))
                cur.execute("INSERT INTO curamind.audit_events (owner_id, run_id, action, status) VALUES (%s, %s, 'run.cancel', %s)",
                            (user_id, run['id'], 'requested' if run['state'] == 'running' else 'cancelled'))
            return self._fetch(cur, user_id, run_id)

    def retry(self, user_id: str, run_id: str, request_key: str) -> tuple[dict, bool]:
        parent = self.get(user_id, run_id)
        if parent['state'] not in RETRYABLE_FROM:
            raise RunError(409, 'NOT_RETRYABLE', 'Only failed or cancelled searches can be retried.')
        original = parent['original_input'] or {}
        # A retry repeats the exact request, including the context snapshot and the session it belongs to.
        return self.create(user_id, question=original['question'], patient_context=original.get('patient_context'),
                           top_k=int(original.get('top_k') or parent['top_k']), request_key=request_key,
                           parent_run_id=str(parent['id']),
                           session_id=str(parent['session_id']) if parent.get('session_id') else None,
                           context_version=parent.get('context_version'))


CONTEXT_GROUPS = ('demographics', 'symptoms', 'medical_history', 'medication_history', 'clinical_measurements',
                  'diagnostic_findings', 'lifestyle_and_risk_factors')


def has_content(value: Any) -> bool:
    """True when a context value holds real data (empty dicts/lists/strings, e.g. `additional_attributes: {}`, do not count)."""
    if isinstance(value, dict):
        return any(has_content(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(has_content(v) for v in value)
    if isinstance(value, str):
        return value.strip() != ''
    return value is not None


def count_context_groups(context: dict | None) -> int:
    context = context or {}
    return sum(1 for g in CONTEXT_GROUPS if has_content(context.get(g)))


def context_groups(run: dict) -> int:
    return count_context_groups((run.get('original_input') or {}).get('patient_context'))


def encode_cursor(run: dict) -> str:
    return f"{run['created_at'].isoformat()}|{run['id']}"


def decode_cursor(cursor: str | None) -> tuple[str, str] | None:
    if not cursor:
        return None
    try:
        stamp, run_id = cursor.split('|', 1)
        datetime.fromisoformat(stamp)
        return stamp, str(uuid.UUID(run_id))
    except ValueError:
        raise RunError(400, 'INVALID_CURSOR', 'The page cursor is invalid. Reload the list.') from None


class RunHistory:
    """List, save/unsave, delete and export — all owner-scoped through RLS."""

    def __init__(self, repo: RunRepository):
        self.repo = repo
        self.db = repo.db

    def list(self, user_id: str, *, saved: bool | None = None, cursor: str | None = None,
             limit: int = 20) -> tuple[list[dict], str | None]:
        after = decode_cursor(cursor)
        clauses = ['purged_at IS NULL', 'expires_at > now()']
        params: list = []
        if saved is True:
            clauses.append('saved_at IS NOT NULL')
        elif saved is False:
            clauses.append('saved_at IS NULL')
        if after:
            clauses.append('(created_at, id) < (%s::timestamptz, %s::uuid)')
            params += list(after)
        params.append(limit + 1)
        with self.db.as_user(user_id) as cur:
            cur.execute(f"""SELECT id, question, state, stage, stage_log, created_at, finished_at, expires_at, saved_at,
                                   result_meta, original_input, parent_run_id, top_k, revision, error_code, error_retryable,
                                   method_status, purged_at, session_id, patient_id
                              FROM curamind.runs WHERE {' AND '.join(clauses)}
                             ORDER BY created_at DESC, id DESC LIMIT %s""", params)
            rows = [dict(r) for r in cur.fetchall()]
        more = len(rows) > limit
        rows = rows[:limit]
        return rows, (encode_cursor(rows[-1]) if more and rows else None)

    def set_saved(self, user_id: str, run_id: str, saved: bool) -> dict:
        with self.db.as_user(user_id) as cur:
            run = self.repo._fetch(cur, user_id, run_id)
            if (run['saved_at'] is not None) != saved:
                cur.execute('UPDATE curamind.runs SET saved_at = %s WHERE id = %s',
                            (datetime.now(timezone.utc) if saved else None, run['id']))
                cur.execute("INSERT INTO curamind.audit_events (owner_id, run_id, action, status) VALUES (%s, %s, %s, 'ok')",
                            (user_id, run['id'], 'run.save' if saved else 'run.unsave'))
            return self.repo._fetch(cur, user_id, run_id)

    def delete(self, user_id: str, run_id: str) -> None:
        with self.db.as_user(user_id) as cur:
            cur.execute('SELECT id, state FROM curamind.runs WHERE id = %s', (_run_uuid(run_id),))
            run = cur.fetchone()
            if run is None:
                raise RunError(404, 'NOT_FOUND', 'Run not found.')
            if run['state'] in ACTIVE:
                raise RunError(409, 'RUN_ACTIVE', 'Cancel the search before deleting it.')
            cur.execute("INSERT INTO curamind.audit_events (owner_id, run_id, action, status) VALUES (%s, %s, 'run.delete', 'ok')",
                        (user_id, run['id']))
            cur.execute('DELETE FROM curamind.runs WHERE id = %s', (run['id'],))

    def export_snapshot(self, user_id: str, run_id: str) -> tuple[dict, list[dict]]:
        with self.db.as_user(user_id) as cur:
            run = self.repo._fetch(cur, user_id, run_id)
            if run['state'] not in WITH_RESULTS:
                raise RunError(409, 'RESULTS_NOT_READY', 'Only finished searches with results can be exported.')
            cur.execute('SELECT * FROM curamind.run_items WHERE run_id = %s ORDER BY rank', (run['id'],))
            items = [dict(r) for r in cur.fetchall()]
            cur.execute("INSERT INTO curamind.audit_events (owner_id, run_id, action, status) VALUES (%s, %s, 'run.export', 'ok')",
                        (user_id, run['id']))
            return run, items


def poll_after_ms(run: dict) -> int | None:
    if run['state'] not in ACTIVE:
        return None
    age = (datetime.now(timezone.utc) - run['created_at']).total_seconds()
    # Stages can be sub-second; poll fast while a search can still be running (status reads are ~10–30 ms).
    return 500 if age < 120 else 2000


def error_of(run: dict) -> dict | None:
    if run['state'] != 'failed' or not run.get('error_code'):
        return None
    code = run['error_code']
    return {'code': code, 'message': ERROR_MESSAGES.get(code, ERROR_MESSAGES['INTERNAL_ERROR']),
            'retryable': bool(run.get('error_retryable'))}
