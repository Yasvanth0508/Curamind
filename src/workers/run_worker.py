"""Background run executor (B19) and retention purge (B21).

Lifecycle: queued → running (preparing → searching → ranking) → completed | partial | empty | failed | cancelled.

* Claims one job at a time with `FOR UPDATE SKIP LOCKED` and an expiring lease token. Stale leases
  (crashed worker) are reclaimed; attempts are capped.
* Every stage update and the final publish are fenced by the lease token, so a worker that lost its
  lease (timeout, reclaim) can never overwrite newer state.
* No SQL transaction is held while Gemini or retrieval runs.
* Cancellation is checked at every stage and again inside the publish transaction: a cancelled run
  publishes nothing.
* Results are written in one transaction (items + final state).

Run standalone:  python -m src.workers.run_worker
Or embedded in the API process with CURAMIND_EMBEDDED_WORKER=1 (shares the loaded engine).
"""
from __future__ import annotations

import argparse
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from pathlib import Path

import psycopg2.extras

from src.contracts import ContractValidationError
from src.logging_config import get_logger
from src.services.app_db import AppDatabase
from src.services.runs import stored_item
from src.services.search_service import SearchEngine, SearchUnavailable

logger = get_logger('workers.run')
TRANSIENT = {'QUERY_GENERATION_UNAVAILABLE', 'RETRIEVAL_UNAVAILABLE'}
# Append {"stage", "at"} to the run's timeline unless it is already the current stage.
LOG_STAGE = ("stage_log = CASE WHEN stage = %(stage)s THEN stage_log "
             "ELSE stage_log || jsonb_build_array(jsonb_build_object('stage', %(stage)s::text, 'at', now())) END")


class RunCancelled(Exception):
    pass


class LeaseLost(Exception):
    pass


class RunWorker:
    def __init__(self, db: AppDatabase, engine: SearchEngine, snapshot_hash: str, *, lease_seconds: int = 45,
                 budget_seconds: int = 120, poll_seconds: float = 1.0, purge_every_seconds: int = 600,
                 tombstone_days: int = 7, backoff_seconds: int = 5):
        self.db, self.engine, self.snapshot_hash = db, engine, snapshot_hash
        self.lease_seconds, self.budget_seconds = lease_seconds, budget_seconds
        self.poll_seconds, self.purge_every = poll_seconds, purge_every_seconds
        self.tombstone_days, self.backoff_seconds = tombstone_days, backoff_seconds
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='curamind-run')
        self._last_purge = 0.0

    # ------------------------------------------------------------------ queue
    def claim(self) -> dict | None:
        with self.db.as_worker() as cur:
            cur.execute("""
                WITH next AS (
                  SELECT id FROM curamind.runs
                   WHERE purged_at IS NULL AND expires_at > now()
                     AND ((state = 'queued' AND available_at <= now())
                          OR (state = 'running' AND lease_until < now()))
                   ORDER BY available_at, created_at
                   FOR UPDATE SKIP LOCKED
                   LIMIT 1)
                UPDATE curamind.runs r
                   SET state = 'running', stage = 'preparing', attempts = r.attempts + 1,
                       stage_log = r.stage_log || jsonb_build_array(jsonb_build_object('stage', 'preparing', 'at', now())),
                       lease_token = gen_random_uuid(), lease_until = now() + make_interval(secs => %s),
                       started_at = coalesce(r.started_at, now()), revision = r.revision + 1
                  FROM next WHERE r.id = next.id
                RETURNING r.*""", (self.lease_seconds,))
            row = cur.fetchone()
            return dict(row) if row else None

    def _fenced(self, run: dict, sql: str, params: tuple | dict = ()) -> dict | None:
        """UPDATE ... WHERE id AND lease_token match; returns the row or None if the lease was lost."""
        with self.db.as_worker() as cur:
            if isinstance(params, dict):
                cur.execute(sql + ' WHERE id = %(run_id)s AND lease_token = %(lease)s RETURNING *',
                            {**params, 'run_id': run['id'], 'lease': run['lease_token']})
            else:
                cur.execute(sql + ' WHERE id = %s AND lease_token = %s RETURNING *', params + (run['id'], run['lease_token']))
            row = cur.fetchone()
            return dict(row) if row else None

    def _stage(self, run: dict, stage: str) -> None:
        row = self._fenced(run, f"""UPDATE curamind.runs SET {LOG_STAGE}, stage = %(stage)s, revision = revision + 1,
                                        lease_until = now() + make_interval(secs => %(lease_s)s)""",
                           {'stage': stage, 'lease_s': self.lease_seconds})
        if row is None:
            raise LeaseLost()
        if row['cancel_requested_at'] is not None:
            raise RunCancelled()

    def _method_done(self, run: dict, method: str, count: int | None) -> None:
        """Record one retrieval lane as soon as it finishes (final counts are set at publish)."""
        status = 'unavailable' if count is None else 'matched' if count else 'no_match'
        self._fenced(run, """UPDATE curamind.runs
                                SET method_status = coalesce(method_status, '{}'::jsonb)
                                    || jsonb_build_object(%s::text, jsonb_build_object('status', %s::text, 'count', %s::int)),
                                    revision = revision + 1""", (method, status, count or 0))

    def _heartbeat(self, run: dict, done: threading.Event) -> None:
        while not done.wait(self.lease_seconds / 3):
            if self._fenced(run, 'UPDATE curamind.runs SET lease_until = now() + make_interval(secs => %s)',
                            (self.lease_seconds,)) is None:
                return

    def _finish(self, run: dict, state: str, *, error_code: str | None = None, retryable: bool | None = None,
                action: str = 'run.fail') -> bool:
        row = self._fenced(run, f"""UPDATE curamind.runs
                                       SET {LOG_STAGE}, state = %(state)s, stage = %(stage)s, error_code = %(code)s,
                                           error_retryable = %(retryable)s, finished_at = now(), lease_token = NULL,
                                           lease_until = NULL, revision = revision + 1""",
                           {'stage': 'done', 'state': state, 'code': error_code, 'retryable': retryable})
        if row:
            self._audit(run, action, state if not error_code else error_code)
        return row is not None

    def _requeue(self, run: dict, code: str) -> bool:
        delay = self.backoff_seconds * int(run['attempts'])
        row = self._fenced(run, f"""UPDATE curamind.runs
                                       SET {LOG_STAGE}, state = 'queued', stage = %(stage)s, error_code = %(code)s,
                                           available_at = now() + make_interval(secs => %(delay)s),
                                           lease_token = NULL, lease_until = NULL, revision = revision + 1""",
                           {'stage': 'queued', 'code': code, 'delay': delay})
        return row is not None

    def _audit(self, run: dict, action: str, status: str) -> None:
        with self.db.as_worker() as cur:
            cur.execute('INSERT INTO curamind.audit_events (owner_id, run_id, action, status) VALUES (%s, %s, %s, %s)',
                        (run['owner_id'], run['id'], action, status[:40]))

    def _publish(self, run: dict, result: dict) -> str:
        """Store items and final state atomically; nothing is written if cancelled or the lease was lost."""
        items = [stored_item(row) for row in result['results']]
        with self.db.as_worker() as cur:
            cur.execute('SELECT lease_token, cancel_requested_at FROM curamind.runs WHERE id = %s FOR UPDATE', (run['id'],))
            current = cur.fetchone()
            if current is None or current['lease_token'] != run['lease_token']:
                raise LeaseLost()
            if current['cancel_requested_at'] is not None:
                raise RunCancelled()
            if items:
                psycopg2.extras.execute_values(cur, """
                    INSERT INTO curamind.run_items (run_id, owner_id, rank, chunk_id, document_id, final_score,
                                                    retrieval_methods, retrieval_scores, ranking_factors,
                                                    effective_weights, item) VALUES %s""",
                    [(run['id'], run['owner_id'], i['rank'], i['chunk_id'], i['document_id'], i['final_score'],
                      i['retrieval_methods'], psycopg2.extras.Json(i['retrieval_scores']),
                      psycopg2.extras.Json(i['ranking_factors']), psycopg2.extras.Json(i['effective_weights']),
                      psycopg2.extras.Json(i['item'])) for i in items])
            meta = {k: result.get(k) for k in ('total_results', 'duplicates_merged', 'snapshot', 'elapsed_ms',
                                               'disclaimer', 'notice')}
            cur.execute("""UPDATE curamind.runs
                              SET stage_log = stage_log || jsonb_build_array(jsonb_build_object('stage', 'done', 'at', now())),
                                  state = %s, stage = 'done', method_status = %s, query_payload = %s,
                                  normalized_input = coalesce(%s, normalized_input), result_meta = %s,
                                  error_code = NULL, error_retryable = NULL, finished_at = now(),
                                  lease_token = NULL, lease_until = NULL, revision = revision + 1
                            WHERE id = %s""",
                        (result['state'], psycopg2.extras.Json(result['methods']),
                         psycopg2.extras.Json(result.get('queries')),
                         psycopg2.extras.Json(result['patient_context']) if result.get('patient_context') else None,
                         psycopg2.extras.Json(meta), run['id']))
            cur.execute('INSERT INTO curamind.audit_events (owner_id, run_id, action, status) VALUES (%s, %s, %s, %s)',
                        (run['owner_id'], run['id'], 'run.complete', result['state']))
        return result['state']

    # ------------------------------------------------------------------ execution
    def process(self, run: dict) -> str:
        """Execute one claimed run to a terminal (or requeued) state. Returns the outcome label."""
        if run['attempts'] > run['max_attempts']:
            self._finish(run, 'failed', error_code='WORKER_LOST', retryable=True)
            return 'failed'
        if run['cancel_requested_at'] is not None:
            self._finish(run, 'cancelled', action='run.cancel')
            return 'cancelled'
        if run['snapshot_hash'] != self.snapshot_hash:
            self._finish(run, 'failed', error_code='SNAPSHOT_UNAVAILABLE', retryable=False)
            return 'failed'
        original = run['original_input'] or {}
        done = threading.Event()
        beat = threading.Thread(target=self._heartbeat, args=(run, done), daemon=True)
        beat.start()
        try:
            future = self._executor.submit(self.engine.search, run['question'], original.get('patient_context'),
                                           int(run['top_k']), on_stage=lambda name: self._stage(run, name),
                                           on_method=lambda method, count: self._method_done(run, method, count))
            try:
                result = future.result(timeout=self.budget_seconds)
            except FutureTimeout:
                # The search thread keeps going but is fenced out: its next stage or publish fails.
                self._finish(run, 'failed', error_code='JOB_TIMEOUT', retryable=True)
                self._executor.shutdown(wait=False)
                self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='curamind-run')
                return 'failed'
            return self._publish(run, result)
        except RunCancelled:
            self._finish(run, 'cancelled', action='run.cancel')
            return 'cancelled'
        except LeaseLost:
            logger.warning('Lease lost for run %s; result discarded', run['id'])
            return 'lease_lost'
        except SearchUnavailable as exc:
            if exc.code in TRANSIENT and run['attempts'] < run['max_attempts'] and self._requeue(run, exc.code):
                logger.info('Run %s requeued after %s (attempt %s)', run['id'], exc.code, run['attempts'])
                return 'requeued'
            self._finish(run, 'failed', error_code=exc.code, retryable=exc.code in TRANSIENT)
            return 'failed'
        except ContractValidationError:
            self._finish(run, 'failed', error_code='INVALID_CONTEXT', retryable=False)
            return 'failed'
        except Exception as exc:  # never leak details; keep the run consistent
            logger.error('Run %s failed: %s', run['id'], type(exc).__name__)
            self._finish(run, 'failed', error_code='INTERNAL_ERROR', retryable=True)
            return 'failed'
        finally:
            done.set()

    def run_once(self) -> str | None:
        run = self.claim()
        if run is None:
            return None
        logger.info('Claimed run %s (attempt %s)', run['id'], run['attempts'])
        return self.process(run)

    # ------------------------------------------------------------------ retention (B21)
    def purge_expired(self) -> dict:
        """Delete results and inputs of expired runs; keep a content-free tombstone (→ 410) for a while."""
        with self.db.as_worker() as cur:
            cur.execute("""
                WITH expired AS (
                  SELECT id, owner_id FROM curamind.runs
                   WHERE purged_at IS NULL AND expires_at <= now() AND state NOT IN ('queued', 'running')
                   FOR UPDATE SKIP LOCKED),
                gone AS (DELETE FROM curamind.run_items i USING expired e WHERE i.run_id = e.id),
                cleared AS (
                  UPDATE curamind.runs r
                     SET question = NULL, original_input = NULL, normalized_input = NULL, query_payload = NULL,
                         result_meta = NULL, method_status = NULL, purged_at = now(), revision = r.revision + 1
                    FROM expired e WHERE r.id = e.id
                  RETURNING r.id, r.owner_id)
                INSERT INTO curamind.audit_events (owner_id, run_id, action, status)
                SELECT owner_id, id, 'run.expire', 'purged' FROM cleared""")
            purged = cur.rowcount
            # Active runs past expiry (should not happen within budgets) are failed, then purged next pass.
            cur.execute("""UPDATE curamind.runs SET state = 'failed', stage = 'done', error_code = 'JOB_TIMEOUT',
                                  error_retryable = true, finished_at = now(), lease_token = NULL, lease_until = NULL
                            WHERE purged_at IS NULL AND expires_at <= now() AND state IN ('queued', 'running')""")
            stuck = cur.rowcount
            cur.execute("DELETE FROM curamind.runs WHERE purged_at < now() - make_interval(days => %s)",
                        (self.tombstone_days,))
            removed = cur.rowcount
        if purged or stuck or removed:
            logger.info('Retention: purged %d, failed-expired %d, tombstones removed %d', purged, stuck, removed)
        return dict(purged=purged, expired_active=stuck, tombstones_removed=removed)

    def run_forever(self, stop: threading.Event) -> None:
        logger.info('Run worker started')
        while not stop.is_set():
            try:
                if time.monotonic() - self._last_purge > self.purge_every:
                    self._last_purge = time.monotonic()
                    self.purge_expired()
                outcome = self.run_once()
            except Exception as exc:  # database hiccup: back off, keep the loop alive
                logger.error('Worker loop error: %s', type(exc).__name__)
                outcome = None
                stop.wait(5)
            if outcome is None:
                stop.wait(self.poll_seconds)
        self._executor.shutdown(wait=False)
        logger.info('Run worker stopped')


def main() -> int:
    from src.services import stores
    from src.services.search_service import EvidenceSearchService

    parser = argparse.ArgumentParser(description='CuraMind background run worker')
    parser.add_argument('--env-file', type=Path, default=stores.ROOT / '.env.test')
    parser.add_argument('--once', action='store_true', help='process at most one run, then exit')
    parser.add_argument('--purge', action='store_true', help='run the retention purge once, then exit')
    args = parser.parse_args()
    db = AppDatabase.from_env_file(args.env_file)
    snapshot = stores.verify_snapshot().manifest_sha256
    worker = RunWorker(db, EvidenceSearchService(env_file=args.env_file), snapshot)
    try:
        if args.purge:
            print(worker.purge_expired())
        elif args.once:
            print(worker.run_once())
        else:
            stop = threading.Event()
            try:
                worker.run_forever(stop)
            except KeyboardInterrupt:
                stop.set()
    finally:
        db.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
