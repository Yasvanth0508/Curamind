"""Live tests against the Supabase TEST project (RLS, idempotency, worker, retention).

Opt-in: set CURAMIND_LIVE_DB_TESTS=1. Creates two synthetic auth users and removes them
(and, by cascade, all their CuraMind rows) afterwards. Evidence tables are never touched.
"""
import os
import threading
import time
import unittest
import uuid
from pathlib import Path

import psycopg2

from src.services import stores
from src.services.app_db import AppDatabase
from src.services.runs import RunError, RunLimits, RunRepository
from src.services.search_service import SearchUnavailable
from src.workers.run_worker import RunWorker

LIVE = os.getenv('CURAMIND_LIVE_DB_TESTS') == '1'
ENV_FILE = stores.ROOT / '.env.test'
SNAPSHOT = 'a' * 64
QUESTION = 'What evidence supports aspirin for secondary prevention in CAD?'


def ranked_item(rank: int, chunk: str) -> dict:
    return dict(query_id='q', original_query=QUESTION, chunk_id=chunk, document_id=chunk.split('_CHUNK')[0],
                final_rank=rank, final_score=0.9 - rank / 100, title='Guideline', content='Evidence text.',
                retrieval_methods=['BM25'], individual_retrieval_scores={'BM25': 0.8}, query_relevance=0.7,
                patient_relevance=None, graph_relevance=None, evidence_quality=0.6, evidence_recency=0.5,
                effective_weights={'query_relevance': 0.5})


class ScriptedEngine:
    """Stands in for the search engine; behaviour per call is scripted by the test."""

    def __init__(self):
        self.behaviour = 'ok'
        self.gate = threading.Event()
        self.calls = 0

    def search(self, question, patient_context, top_k, on_stage=None, on_method=None):
        self.calls += 1
        on_stage('preparing')
        if self.behaviour == 'unavailable':
            raise SearchUnavailable('RETRIEVAL_UNAVAILABLE', 'down')
        on_stage('searching')
        if on_method:
            on_method('BM25', 2)
            on_method('GRAPH', 0)
            on_method('SEMANTIC', None)
        if self.behaviour == 'wait':
            self.gate.wait(20)
            on_stage('ranking')  # raises RunCancelled when cancel was requested meanwhile
        if self.behaviour == 'slow':
            time.sleep(3)
        on_stage('ranking')
        results = [] if self.behaviour == 'empty' else [ranked_item(1, 'CAD_DOC_101_CHUNK_001'),
                                                         ranked_item(2, 'CAD_DOC_102_CHUNK_002')]
        return dict(state='completed' if results else 'empty', results=results, total_results=len(results),
                    methods={'BM25': {'status': 'matched', 'count': len(results)},
                             'SEMANTIC': {'status': 'no_match', 'count': 0},
                             'GRAPH': {'status': 'no_match', 'count': 0}},
                    queries={'bm25': ['aspirin']}, patient_context=None, duplicates_merged=0,
                    snapshot={'manifest_sha256': SNAPSHOT}, elapsed_ms=5, disclaimer='Research use.',
                    notice='Relevance only.')

    def readiness(self):
        return {'ready': True, 'components': {}}


@unittest.skipUnless(LIVE, 'set CURAMIND_LIVE_DB_TESTS=1 to run against the Supabase test project')
class LiveFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        env = stores.load_environment(ENV_FILE)
        cls.dsn = stores.confirmed_postgres_config(env).dsn
        cls.admin = psycopg2.connect(cls.dsn)
        cls.admin.autocommit = True
        cls.users = [str(uuid.uuid4()), str(uuid.uuid4())]
        with cls.admin.cursor() as cur:
            for i, uid in enumerate(cls.users):
                cur.execute("""INSERT INTO auth.users (id, instance_id, aud, role, email, raw_app_meta_data,
                                                       raw_user_meta_data, created_at, updated_at)
                               VALUES (%s, '00000000-0000-0000-0000-000000000000', 'authenticated', 'authenticated',
                                       %s, '{"provider":"email"}', %s, now(), now())""",
                            (uid, f'curamind-live-test-{i}-{uid[:8]}@example.invalid',
                             '{"terms_version":"2026-12-pilot","full_name":"Live Test"}'))
        cls.db = AppDatabase(cls.dsn, maxconn=4)
        cls.repo = RunRepository(cls.db, lambda: SNAPSHOT, RunLimits(max_active=2, per_minute=10))
        import json as _json
        from src.services.bookmarks import BookmarkStore, EvidenceCatalog
        active = _json.loads((stores.ROOT / 'data/corpus/metadata/active_corpus.json').read_text())
        folder = stores.ROOT / 'data/corpus' / active['directory']
        cls.bookmarks = BookmarkStore(cls.db, EvidenceCatalog(lambda: (SNAPSHOT, folder)))

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        with cls.admin.cursor() as cur:
            cur.execute('DELETE FROM auth.users WHERE id = ANY(%s::uuid[])', (cls.users,))
            cur.execute('SELECT count(*) FROM curamind.runs WHERE owner_id = ANY(%s::uuid[])', (cls.users,))
            assert cur.fetchone()[0] == 0
        cls.admin.close()

    def setUp(self):
        with self.admin.cursor() as cur:
            cur.execute('DELETE FROM curamind.runs WHERE owner_id = ANY(%s::uuid[])', (self.users,))
            cur.execute('DELETE FROM curamind.bookmarks WHERE owner_id = ANY(%s::uuid[])', (self.users,))
        self.engine = ScriptedEngine()
        self.worker = RunWorker(self.db, self.engine, SNAPSHOT, lease_seconds=6, budget_seconds=8, backoff_seconds=0)

    def create(self, user=0, key=None, question=QUESTION):
        run, created = self.repo.create(self.users[user], question=question, patient_context=None, top_k=5,
                                        request_key=key or uuid.uuid4().hex)
        return run



@unittest.skipUnless(LIVE, 'set CURAMIND_LIVE_DB_TESTS=1 to run against the Supabase test project')
class LiveRunTests(LiveFixture):
    # ------------------------------------------------------------------ B16/B17
    def test_profile_created_by_trigger(self):
        with self.db.as_user(self.users[0]) as cur:
            cur.execute('SELECT user_id, terms_version FROM curamind.profiles')
            rows = cur.fetchall()
        self.assertEqual([str(r['user_id']) for r in rows], [self.users[0]])  # only own profile visible
        self.assertEqual(rows[0]['terms_version'], '2026-12-pilot')

    def test_two_user_isolation(self):
        run = self.create(0)
        self.worker.run_once()
        a, b = self.users
        self.assertEqual(self.repo.get(a, run['id'])['state'], 'completed')
        for action in (lambda: self.repo.get(b, run['id']), lambda: self.repo.results(b, run['id']),
                       lambda: self.repo.item(b, run['id'], 'CAD_DOC_101_CHUNK_001'),
                       lambda: self.repo.cancel(b, run['id']),
                       lambda: self.repo.retry(b, run['id'], uuid.uuid4().hex)):
            with self.assertRaises(RunError) as ctx:
                action()
            self.assertEqual(ctx.exception.status, 404)
        with self.db.as_user(b) as cur:
            cur.execute('SELECT count(*) AS n FROM curamind.run_items')
            self.assertEqual(cur.fetchone()['n'], 0)
            cur.execute('UPDATE curamind.runs SET saved_at = now() WHERE id = %s', (run['id'],))
            self.assertEqual(cur.rowcount, 0)
            cur.execute('DELETE FROM curamind.runs WHERE id = %s', (run['id'],))
            self.assertEqual(cur.rowcount, 0)
            cur.execute('SELECT curamind.cancel_run(%s) AS s', (run['id'],))
            self.assertIsNone(cur.fetchone()['s'])
        self.assertEqual(self.repo.get(a, run['id'])['state'], 'completed')

    def test_users_cannot_forge_state_or_owner(self):
        a, b = self.users
        for sql, params in (
            ('UPDATE curamind.runs SET state = %s', ('completed',)),
            ('INSERT INTO curamind.run_items (run_id, owner_id, rank, chunk_id, document_id, final_score, item) '
             'VALUES (gen_random_uuid(), %s, 1, %s, %s, 1, %s)', (a, 'x', 'y', '{}')),
            ('INSERT INTO curamind.runs (owner_id, snapshot_hash, request_key, request_hash, question, top_k) '
             'VALUES (%s, %s, %s, %s, %s, 5)', (b, SNAPSHOT, 'forged-key-123', SNAPSHOT, QUESTION)),
        ):
            with self.assertRaises(psycopg2.Error):
                with self.db.as_user(a) as cur:
                    cur.execute(sql, params)

    def test_anon_has_no_access(self):
        with self.assertRaises(psycopg2.Error):
            with self.db._transaction('anon', None) as cur:
                cur.execute('SELECT count(*) FROM curamind.runs')

    # ------------------------------------------------------------------ B18
    def test_idempotency_and_conflict(self):
        key = uuid.uuid4().hex
        first, created = self.repo.create(self.users[0], question=QUESTION, patient_context=None, top_k=5, request_key=key)
        again, created_again = self.repo.create(self.users[0], question=QUESTION, patient_context=None, top_k=5, request_key=key)
        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(first['id'], again['id'])
        self.assertEqual(first['state'], 'queued')
        with self.assertRaises(RunError) as ctx:
            self.repo.create(self.users[0], question='Different question', patient_context=None, top_k=5, request_key=key)
        self.assertEqual(ctx.exception.code, 'IDEMPOTENCY_CONFLICT')

    def test_parallel_double_submit_creates_one_run(self):
        key = uuid.uuid4().hex
        ids, errors = [], []

        def submit():
            try:
                ids.append(self.repo.create(self.users[0], question=QUESTION, patient_context=None, top_k=5,
                                            request_key=key)[0]['id'])
            except Exception as exc:  # pragma: no cover - reported below
                errors.append(exc)

        threads = [threading.Thread(target=submit) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertFalse(errors)
        self.assertEqual(len(set(ids)), 1)

    def test_active_quota(self):
        self.create(0)
        self.create(0)
        with self.assertRaises(RunError) as ctx:
            self.create(0)
        self.assertEqual(ctx.exception.code, 'TOO_MANY_ACTIVE_RUNS')
        self.assertEqual(ctx.exception.status, 429)
        self.create(1)  # other user unaffected

    # ------------------------------------------------------------------ B19
    def test_worker_lifecycle_and_results(self):
        run = self.create(0)
        stages = []
        original = self.worker._stage
        self.worker._stage = lambda r, s: (stages.append(s), original(r, s))[1]
        self.assertEqual(self.worker.run_once(), 'completed')
        self.assertEqual(stages, ['preparing', 'searching', 'ranking'])
        log = self.repo.get(self.users[0], run['id'])['stage_log']
        self.assertEqual([e['stage'] for e in log], ['preparing', 'searching', 'ranking', 'done'])  # no duplicates
        times = [e['at'] for e in log]
        self.assertEqual(times, sorted(times))
        with self.admin.cursor() as cur:
            cur.execute("SELECT action FROM curamind.audit_events WHERE run_id = %s ORDER BY event_id", (run['id'],))
            self.assertEqual([r[0] for r in cur.fetchall()], ['run.create', 'run.complete'])
        done = self.repo.get(self.users[0], run['id'])
        self.assertEqual((done['state'], done['stage']), ('completed', 'done'))
        self.assertIsNone(done['lease_token'])
        self.assertGreater(done['revision'], run['revision'])
        _, items, cursor = self.repo.results(self.users[0], run['id'], 0, 1)
        self.assertEqual([i['rank'] for i in items], [1])
        self.assertEqual(cursor, 1)
        _, items, cursor = self.repo.results(self.users[0], run['id'], cursor, 1)
        self.assertEqual(items[0]['chunk_id'], 'CAD_DOC_102_CHUNK_002')
        self.assertIsNone(cursor)
        self.assertNotIn('original_query', items[0]['item'])
        self.assertIsNone(self.worker.run_once())  # queue empty

    def test_method_lanes_recorded_while_running(self):
        self.engine.behaviour = 'wait'
        run = self.create(0)
        thread = threading.Thread(target=self.worker.run_once)
        thread.start()
        lanes = None
        for _ in range(50):
            lanes = self.repo.get(self.users[0], run['id'])['method_status']
            if lanes and len(lanes) == 3:
                break
            time.sleep(0.1)
        self.engine.gate.set()
        thread.join(20)
        self.assertEqual(lanes, {'BM25': {'status': 'matched', 'count': 2}, 'GRAPH': {'status': 'no_match', 'count': 0},
                                 'SEMANTIC': {'status': 'unavailable', 'count': 0}})
        self.assertEqual(self.repo.get(self.users[0], run['id'])['method_status']['SEMANTIC']['status'], 'no_match')

    def test_results_not_ready_while_queued(self):
        run = self.create(0)
        with self.assertRaises(RunError) as ctx:
            self.repo.results(self.users[0], run['id'])
        self.assertEqual(ctx.exception.status, 409)

    def test_empty_result(self):
        self.engine.behaviour = 'empty'
        run = self.create(0)
        self.assertEqual(self.worker.run_once(), 'empty')
        self.assertEqual(self.repo.results(self.users[0], run['id'])[1], [])

    def test_transient_failure_requeues_then_fails(self):
        self.engine.behaviour = 'unavailable'
        run = self.create(0)
        self.assertEqual(self.worker.run_once(), 'requeued')
        self.assertEqual(self.repo.get(self.users[0], run['id'])['state'], 'queued')
        self.assertEqual(self.worker.run_once(), 'failed')
        failed = self.repo.get(self.users[0], run['id'])
        self.assertEqual((failed['state'], failed['error_code'], failed['error_retryable']),
                         ('failed', 'RETRIEVAL_UNAVAILABLE', True))

    def test_snapshot_mismatch_fails(self):
        run = self.create(0)
        other = RunWorker(self.db, self.engine, 'b' * 64)
        self.assertEqual(other.run_once(), 'failed')
        self.assertEqual(self.repo.get(self.users[0], run['id'])['error_code'], 'SNAPSHOT_UNAVAILABLE')
        self.assertEqual(self.engine.calls, 0)

    def test_stale_lease_reclaimed_and_old_worker_fenced(self):
        run = self.create(0)
        claimed = self.worker.claim()
        with self.admin.cursor() as cur:  # simulate a crashed worker whose lease ran out
            cur.execute("UPDATE curamind.runs SET lease_until = now() - interval '1 second' WHERE id = %s", (run['id'],))
        self.assertEqual(self.worker.run_once(), 'completed')
        from src.workers.run_worker import LeaseLost
        with self.assertRaises(LeaseLost):
            self.worker._stage(claimed, 'searching')

    def test_job_timeout(self):
        self.engine.behaviour = 'slow'
        quick = RunWorker(self.db, self.engine, SNAPSHOT, lease_seconds=6, budget_seconds=1)
        run = self.create(0)
        self.assertEqual(quick.run_once(), 'failed')
        self.assertEqual(self.repo.get(self.users[0], run['id'])['error_code'], 'JOB_TIMEOUT')
        time.sleep(3.5)  # late publish from the abandoned thread must be fenced out
        self.assertEqual(self.repo.get(self.users[0], run['id'])['state'], 'failed')
        with self.db.as_worker() as cur:
            cur.execute('SELECT count(*) AS n FROM curamind.run_items WHERE run_id = %s', (run['id'],))
            self.assertEqual(cur.fetchone()['n'], 0)

    # ------------------------------------------------------------------ B20
    def test_cancel_queued(self):
        run = self.create(0)
        self.assertEqual(self.repo.cancel(self.users[0], run['id'])['state'], 'cancelled')
        self.assertIsNone(self.worker.run_once())  # nothing to claim
        self.assertEqual(self.engine.calls, 0)

    def test_cancel_running_publishes_nothing(self):
        self.engine.behaviour = 'wait'
        run = self.create(0)
        outcome = []
        thread = threading.Thread(target=lambda: outcome.append(self.worker.run_once()))
        thread.start()
        for _ in range(50):
            if self.repo.get(self.users[0], run['id'])['stage'] == 'searching':
                break
            time.sleep(0.1)
        self.assertEqual(self.repo.cancel(self.users[0], run['id'])['state'], 'running')  # cancel requested
        self.engine.gate.set()
        thread.join(20)
        self.assertEqual(outcome, ['cancelled'])
        self.assertEqual(self.repo.get(self.users[0], run['id'])['state'], 'cancelled')
        with self.assertRaises(RunError):
            self.repo.results(self.users[0], run['id'])
        with self.db.as_worker() as cur:
            cur.execute('SELECT count(*) AS n FROM curamind.run_items WHERE run_id = %s', (run['id'],))
            self.assertEqual(cur.fetchone()['n'], 0)

    def test_retry_creates_child_run(self):
        run = self.create(0)
        self.repo.cancel(self.users[0], run['id'])
        key = uuid.uuid4().hex
        child, created = self.repo.retry(self.users[0], run['id'], key)
        self.assertTrue(created)
        self.assertNotEqual(child['id'], run['id'])
        self.assertEqual(child['parent_run_id'], run['id'])
        self.assertEqual(self.repo.retry(self.users[0], run['id'], key)[0]['id'], child['id'])  # idempotent
        self.assertEqual(self.repo.get(self.users[0], run['id'])['state'], 'cancelled')  # parent untouched
        self.worker.run_once()
        with self.assertRaises(RunError) as ctx:
            self.repo.retry(self.users[0], child['id'], uuid.uuid4().hex)
        self.assertEqual(ctx.exception.code, 'NOT_RETRYABLE')

    # ------------------------------------------------------------------ B21
    def test_save_changes_retention(self):
        run = self.create(0)
        self.worker.run_once()
        with self.db.as_user(self.users[0]) as cur:
            cur.execute('UPDATE curamind.runs SET saved_at = now() WHERE id = %s RETURNING expires_at - saved_at AS keep',
                        (run['id'],))
            self.assertEqual(cur.fetchone()['keep'].days, 30)
            with self.assertRaises(psycopg2.Error):
                cur.execute("UPDATE curamind.runs SET expires_at = now() + interval '1 year' WHERE id = %s", (run['id'],))

    def test_expired_run_returns_410_and_data_is_deleted(self):
        run = self.create(0)
        self.worker.run_once()
        with self.admin.cursor() as cur:
            cur.execute("UPDATE curamind.runs SET expires_at = now() - interval '1 minute' WHERE id = %s", (run['id'],))
        with self.assertRaises(RunError) as ctx:
            self.repo.get(self.users[0], run['id'])
        self.assertEqual(ctx.exception.status, 410)
        report = self.worker.purge_expired()
        self.assertGreaterEqual(report['purged'], 1)
        with self.admin.cursor() as cur:
            cur.execute('SELECT question, original_input, result_meta, purged_at FROM curamind.runs WHERE id = %s', (run['id'],))
            question, original, meta, purged = cur.fetchone()
            cur.execute('SELECT count(*) FROM curamind.run_items WHERE run_id = %s', (run['id'],))
            items = cur.fetchone()[0]
        self.assertEqual((question, original, meta, items), (None, None, None, 0))
        self.assertIsNotNone(purged)
        with self.assertRaises(RunError) as ctx:
            self.repo.results(self.users[0], run['id'])
        self.assertEqual(ctx.exception.status, 410)


@unittest.skipUnless(LIVE, 'set CURAMIND_LIVE_DB_TESTS=1 to run against the Supabase test project')
class LiveRunApiTests(LiveFixture):
    """Same fixtures, exercised through the HTTP routes as a signed-in browser."""

    def http(self, user=0):
        return self._http(user)

    def _http(self, user=0):
        from fastapi.testclient import TestClient
        from src.api.auth.service import current_user
        from src.api.auth.tokens import AuthUser
        from src.api.main import create_app
        from src.api.settings import ApiSettings
        from tests.test_api import BROWSER, StubEngine

        app = create_app(service=StubEngine(), settings=ApiSettings(env_file=None), runs=self.repo,
                         bookmarks=self.bookmarks)
        uid = self.users[user]
        app.dependency_overrides[current_user] = lambda: AuthUser(id=uid, email=None, provider='email',
                                                                    session_id='s', display_name=None)
        client = TestClient(app, headers=BROWSER)
        client.cookies.set('cm_csrf', 'csrf-test')
        return client

    def test_http_run_lifecycle(self):
        c = self.http()
        body = {'question': QUESTION, 'top_k': 5, 'synthetic_confirmed': True}
        r = c.post('/api/v1/runs', json=body)
        self.assertEqual((r.status_code, r.json()['error']['code']), (400, 'IDEMPOTENCY_KEY_REQUIRED'))
        key = uuid.uuid4().hex
        r = c.post('/api/v1/runs', json=body, headers={'Idempotency-Key': key})
        self.assertEqual(r.status_code, 202, r.text)
        run = r.json()
        self.assertEqual((run['state'], run['poll_after_ms']), ('queued', 500))
        self.assertEqual(r.headers['Location'], '/api/v1/runs/' + run['run_id'])
        self.assertEqual(r.headers['Idempotent-Replayed'], 'false')
        again = c.post('/api/v1/runs', json=body, headers={'Idempotency-Key': key})
        self.assertEqual((again.json()['run_id'], again.headers['Idempotent-Replayed']), (run['run_id'], 'true'))
        self.assertEqual(c.post('/api/v1/runs', json=dict(body, question='Other'), headers={'Idempotency-Key': key}).status_code, 409)
        self.assertEqual(c.get(f"/api/v1/runs/{run['run_id']}/results").status_code, 409)
        self.worker.run_once()
        status = c.get(f"/api/v1/runs/{run['run_id']}").json()
        self.assertEqual((status['state'], status['total_results'], status['poll_after_ms']), ('completed', 2, None))
        self.assertEqual(status['methods']['BM25']['status'], 'matched')
        res = c.get(f"/api/v1/runs/{run['run_id']}/results", params={'limit': 1}).json()
        self.assertEqual((len(res['items']), res['next_cursor'], res['total_results']), (1, 1, 2))
        detail = c.get(f"/api/v1/runs/{run['run_id']}/results/CAD_DOC_101_CHUNK_001").json()
        self.assertEqual(detail['ranking_factors']['query_relevance'], 0.7)
        self.assertEqual(c.get(f"/api/v1/runs/{run['run_id']}/results/CAD_DOC_999_CHUNK_001").status_code, 404)
        self.assertEqual(self.http(1).get(f"/api/v1/runs/{run['run_id']}").status_code, 404)
        self.assertEqual(c.get('/api/v1/runs/not-a-uuid').status_code, 404)
        self.assertEqual(c.post(f"/api/v1/runs/{run['run_id']}/retry", headers={'Idempotency-Key': uuid.uuid4().hex}).status_code, 409)

    def test_http_cancel_and_retry(self):
        c = self.http()
        r = c.post('/api/v1/runs', json={'question': QUESTION, 'synthetic_confirmed': True},
                   headers={'Idempotency-Key': uuid.uuid4().hex})
        run_id = r.json()['run_id']
        cancelled = c.post(f'/api/v1/runs/{run_id}/cancel')
        self.assertEqual((cancelled.status_code, cancelled.json()['state']), (202, 'cancelled'))
        child = c.post(f'/api/v1/runs/{run_id}/retry', headers={'Idempotency-Key': uuid.uuid4().hex})
        self.assertEqual(child.status_code, 202)
        self.assertEqual(child.json()['parent_run_id'], run_id)

    def test_http_quota(self):
        c = self.http()
        for i in range(2):
            c.post('/api/v1/runs', json={'question': QUESTION, 'synthetic_confirmed': True},
                   headers={'Idempotency-Key': uuid.uuid4().hex})
        r = c.post('/api/v1/runs', json={'question': QUESTION, 'synthetic_confirmed': True},
                   headers={'Idempotency-Key': uuid.uuid4().hex})
        self.assertEqual((r.status_code, r.json()['error']['code']), (429, 'TOO_MANY_ACTIVE_RUNS'))
        self.assertTrue(r.headers['Retry-After'])


@unittest.skipUnless(LIVE, 'set CURAMIND_LIVE_DB_TESTS=1 to run against the Supabase test project')
class LiveHistoryTests(LiveRunApiTests):
    """M5: saved searches, delete, export, bookmarks — through HTTP, two users."""

    test_http_run_lifecycle = test_http_cancel_and_retry = test_http_quota = None  # covered above

    def completed_run(self, c):
        r = c.post('/api/v1/runs', json={'question': QUESTION, 'top_k': 5, 'synthetic_confirmed': True,
                                         'patient_context': {'medical_history': {'text': 'CAD'}, 'demographics': {'age': 60}}},
                   headers={'Idempotency-Key': uuid.uuid4().hex})
        self.assertEqual(r.status_code, 202, r.text)
        run_id = r.json()['run_id']
        for _ in range(5):  # the worker may pick up another queued run first
            self.worker.run_once()
            if c.get(f'/api/v1/runs/{run_id}').json()['state'] == 'completed':
                break
        return run_id

    def test_save_list_reopen_delete(self):
        c, other = self.http(0), self.http(1)
        run_id = self.completed_run(c)
        listed = c.get('/api/v1/runs').json()
        self.assertEqual(listed['items'][0]['run_id'], run_id)
        self.assertEqual(listed['items'][0]['context_groups'], 2)
        self.assertEqual(c.get('/api/v1/runs', params={'saved': 'true'}).json()['items'], [])
        before = c.get(f'/api/v1/runs/{run_id}/results').json()
        saved = c.patch(f'/api/v1/runs/{run_id}', json={'saved': True}).json()
        self.assertTrue(saved['saved'])
        self.assertGreater(saved['expires_at'][:10], listed['items'][0]['expires_at'][:10])  # 30 days
        self.assertEqual([i['run_id'] for i in c.get('/api/v1/runs', params={'saved': 'true'}).json()['items']], [run_id])
        self.assertEqual(c.get(f'/api/v1/runs/{run_id}/results').json(), before)  # reopens identical results
        self.assertEqual(other.get('/api/v1/runs').json()['items'], [])  # isolation
        self.assertEqual(other.patch(f'/api/v1/runs/{run_id}', json={'saved': False}).status_code, 404)
        self.assertEqual(other.delete(f'/api/v1/runs/{run_id}').status_code, 404)
        self.assertEqual(c.patch(f'/api/v1/runs/{run_id}', json={'saved': False, 'expires_at': 'x'}).status_code, 422)
        self.assertEqual(c.delete(f'/api/v1/runs/{run_id}').status_code, 204)
        self.assertEqual(c.get(f'/api/v1/runs/{run_id}').status_code, 404)
        self.assertEqual(c.delete(f'/api/v1/runs/{run_id}').status_code, 404)

    def test_active_run_cannot_be_deleted(self):
        c = self.http(0)
        r = c.post('/api/v1/runs', json={'question': QUESTION, 'synthetic_confirmed': True},
                   headers={'Idempotency-Key': uuid.uuid4().hex})
        resp = c.delete(f"/api/v1/runs/{r.json()['run_id']}")
        self.assertEqual((resp.status_code, resp.json()['error']['code']), (409, 'RUN_ACTIVE'))

    def test_pagination(self):
        c = self.http(0)
        ids = []
        for _ in range(3):
            ids.append(self.completed_run(c))
        first = c.get('/api/v1/runs', params={'limit': 2}).json()
        second = c.get('/api/v1/runs', params={'limit': 2, 'cursor': first['next_cursor']}).json()
        self.assertEqual([i['run_id'] for i in first['items'] + second['items']], list(reversed(ids)))
        self.assertIsNone(second['next_cursor'])
        self.assertEqual(c.get('/api/v1/runs', params={'cursor': 'garbage'}).status_code, 400)

    def test_export_matches_results(self):
        import csv as _csv
        import io as _io
        c, other = self.http(0), self.http(1)
        run_id = self.completed_run(c)
        screen = c.get(f'/api/v1/runs/{run_id}/results').json()['items']
        js = c.get(f'/api/v1/runs/{run_id}/export', params={'format': 'json'})
        self.assertEqual(js.status_code, 200)
        self.assertIn('attachment; filename="curamind-search-', js.headers['content-disposition'])
        self.assertEqual(js.headers['cache-control'], 'private, no-store')
        data = js.json()
        self.assertEqual([(r['rank'], r['chunk_id'], r['final_score']) for r in data['results']],
                         [(i['final_rank'], i['chunk_id'], round(i['final_score'], 4)) for i in screen])
        self.assertEqual(data['patient_context']['demographics']['age'], 60)
        self.assertIn('not a measure of clinical correctness', data['disclaimer'])
        csv_resp = c.get(f'/api/v1/runs/{run_id}/export', params={'format': 'csv'})
        self.assertTrue(csv_resp.headers['content-type'].startswith('text/csv'))
        rows = list(_csv.reader(_io.StringIO(csv_resp.content.decode('utf-8-sig'))))
        header = rows[2]
        self.assertEqual(header[:3], ['rank', 'final_score', 'title'])
        self.assertEqual([r[header.index('chunk_id')] for r in rows[3:]], [i['chunk_id'] for i in screen])
        self.assertEqual(other.get(f'/api/v1/runs/{run_id}/export').status_code, 404)
        self.assertEqual(c.get(f'/api/v1/runs/{run_id}/export', params={'format': 'xlsx'}).status_code, 422)

    def test_bookmarks_per_user(self):
        c, other = self.http(0), self.http(1)
        chunk = 'CAD_DOC_101_CHUNK_001'
        r = c.put(f'/api/v1/bookmarks/{SNAPSHOT}/{chunk}')
        self.assertEqual(r.json(), {'bookmarked': True, 'created': True})
        self.assertEqual(c.put(f'/api/v1/bookmarks/{SNAPSHOT}/{chunk}').json()['created'], False)  # idempotent
        items = c.get('/api/v1/bookmarks').json()['items']
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0]['available'])
        self.assertTrue(items[0]['evidence']['title'])
        self.assertEqual(other.get('/api/v1/bookmarks').json()['items'], [])
        self.assertEqual(other.delete(f'/api/v1/bookmarks/{SNAPSHOT}/{chunk}').status_code, 204)  # no effect on user 0
        self.assertEqual(len(c.get('/api/v1/bookmarks').json()['items']), 1)
        self.assertEqual(c.put(f'/api/v1/bookmarks/{"b" * 64}/{chunk}').status_code, 410)
        self.assertEqual(c.put(f'/api/v1/bookmarks/{SNAPSHOT}/CAD_DOC_999_CHUNK_001').status_code, 404)
        # persists across sessions: a fresh client for the same user sees it
        self.assertEqual(len(self.http(0).get('/api/v1/bookmarks').json()['items']), 1)
        self.assertEqual(c.delete(f'/api/v1/bookmarks/{SNAPSHOT}/{chunk}').status_code, 204)
        self.assertEqual(c.get('/api/v1/bookmarks').json()['items'], [])


if __name__ == '__main__':
    unittest.main()
