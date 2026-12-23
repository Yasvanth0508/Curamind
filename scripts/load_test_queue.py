"""B37 job-queue load test against the Supabase TEST project.

N synthetic users each submit two runs concurrently (the per-user active limit) while W competing
workers drain the queue with a stub engine (fixed simulated search time). Measures submission and
status-poll latency (through the HTTP API in-process), queue wait, end-to-end time and checks that
every run is processed exactly once. Users and their rows are removed afterwards.

Usage: python scripts/load_test_queue.py [--users 8] [--workers 2] [--search-seconds 1.5]
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import psycopg2  # noqa: E402
from fastapi import Request  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from src.api.auth.service import current_user  # noqa: E402
from src.api.auth.tokens import AuthUser  # noqa: E402
from src.api.main import create_app  # noqa: E402
from src.api.settings import ApiSettings  # noqa: E402
from src.services import stores  # noqa: E402
from src.services.app_db import AppDatabase  # noqa: E402
from src.services.runs import RunLimits, RunRepository  # noqa: E402
from src.workers.run_worker import RunWorker  # noqa: E402
from tests.test_api import BROWSER, StubEngine  # noqa: E402

SNAPSHOT = 'c' * 64


class TimedEngine:
    def __init__(self, seconds: float):
        self.seconds = seconds

    def search(self, question, patient_context, top_k, on_stage=None, on_method=None):
        on_stage('preparing')
        time.sleep(self.seconds * 0.6)
        on_stage('searching')
        for method in ('BM25', 'SEMANTIC', 'GRAPH'):
            on_method(method, 3 if method != 'GRAPH' else 0)
        time.sleep(self.seconds * 0.4)
        on_stage('ranking')
        items = [dict(chunk_id=f'CAD_DOC_101_CHUNK_{i:03d}', document_id='CAD_DOC_101', final_rank=i, final_score=1 - i / 20,
                      title='T', content='Passage.', retrieval_methods=['BM25']) for i in range(1, 6)]
        return dict(state='completed', results=items, total_results=5, methods={'BM25': {'status': 'matched', 'count': 5}},
                    queries={}, patient_context=None, duplicates_merged=0, snapshot={}, elapsed_ms=int(self.seconds * 1000),
                    disclaimer='', notice='')

    def readiness(self):
        return {'ready': True, 'components': {}}


def pct(values: list[float], p: float) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, int(round(p / 100 * (len(values) - 1))))]


def summary(values: list[float]) -> dict:
    return {'n': len(values), 'p50_ms': round(pct(values, 50) * 1000), 'p95_ms': round(pct(values, 95) * 1000),
            'max_ms': round(max(values) * 1000)} if values else {'n': 0}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--users', type=int, default=8)
    parser.add_argument('--workers', type=int, default=2)
    parser.add_argument('--search-seconds', type=float, default=1.5)
    args = parser.parse_args()

    dsn = stores.confirmed_postgres_config(stores.load_environment(ROOT / '.env.test')).dsn
    admin = psycopg2.connect(dsn)
    admin.autocommit = True
    users = [str(uuid.uuid4()) for _ in range(args.users)]
    with admin.cursor() as cur:
        for i, uid in enumerate(users):
            cur.execute("""INSERT INTO auth.users (id, instance_id, aud, role, email, raw_app_meta_data, raw_user_meta_data, created_at, updated_at)
                           VALUES (%s, '00000000-0000-0000-0000-000000000000', 'authenticated', 'authenticated', %s,
                                   '{"provider":"email"}', '{}', now(), now())""", (uid, f'load-{i}-{uid[:8]}@example.invalid'))
    db = AppDatabase(dsn, maxconn=4 + args.users)
    repo = RunRepository(db, lambda: SNAPSHOT, RunLimits(max_active=2, per_minute=10))
    report: dict = {}
    try:
        app = create_app(service=StubEngine(), settings=ApiSettings(env_file=None), runs=repo)
        def load_user(request: Request) -> AuthUser:  # test-only identity; never part of the real app
            return AuthUser(id=request.headers['x-load-user'], email=None, provider='email', session_id='s', display_name=None)
        app.dependency_overrides[current_user] = load_user
        submit_times, poll_times, run_ids = [], [], []
        lock = threading.Lock()

        def submit(uid: str) -> None:
            client = TestClient(app, headers={**BROWSER, 'X-Load-User': uid})
            client.cookies.set('cm_csrf', 'csrf-test')
            for _ in range(2):
                started = time.perf_counter()
                r = client.post('/api/v1/runs', json={'question': 'Load test question about CAD evidence?', 'synthetic_confirmed': True},
                                headers={'Idempotency-Key': uuid.uuid4().hex})
                elapsed = time.perf_counter() - started
                assert r.status_code == 202, r.text
                with lock:
                    submit_times.append(elapsed)
                    run_ids.append((uid, r.json()['run_id']))

        wall = time.perf_counter()
        with ThreadPoolExecutor(max_workers=args.users) as pool:
            list(pool.map(submit, users))

        stop = threading.Event()
        workers = [RunWorker(db, TimedEngine(args.search_seconds), SNAPSHOT, lease_seconds=30, poll_seconds=0.2,
                             purge_every_seconds=10 ** 6) for _ in range(args.workers)]
        threads = [threading.Thread(target=w.run_forever, args=(stop,), daemon=True) for w in workers]
        for t in threads:
            t.start()

        def poll(uid_run):
            uid, run_id = uid_run
            client = TestClient(app, headers={**BROWSER, 'X-Load-User': uid})
            while True:
                started = time.perf_counter()
                status = client.get(f'/api/v1/runs/{run_id}').json()
                with lock:
                    poll_times.append(time.perf_counter() - started)
                if status['poll_after_ms'] is None:
                    return status['state']
                time.sleep(0.5)

        with ThreadPoolExecutor(max_workers=len(run_ids)) as pool:
            states = list(pool.map(poll, run_ids))
        wall = time.perf_counter() - wall
        stop.set()
        for t in threads:
            t.join(10)

        with admin.cursor() as cur:
            cur.execute("""SELECT extract(epoch FROM started_at - created_at), extract(epoch FROM finished_at - created_at), attempts
                             FROM curamind.runs WHERE owner_id = ANY(%s::uuid[])""", (users,))
            rows = cur.fetchall()
            cur.execute("""SELECT run_id, count(*) FROM curamind.audit_events
                            WHERE owner_id = ANY(%s::uuid[]) AND action = 'run.complete' GROUP BY run_id""", (users,))
            completes = dict(cur.fetchall())
        report = {
            'generated_at': datetime.now(timezone.utc).isoformat(),
            'setup': {'users': args.users, 'runs': len(run_ids), 'workers': args.workers, 'simulated_search_s': args.search_seconds},
            'submit_latency': summary(submit_times),
            'status_poll_latency': summary(poll_times),
            'queue_wait': summary([float(r[0]) for r in rows]),
            'end_to_end': summary([float(r[1]) for r in rows]),
            'states': {s: states.count(s) for s in set(states)},
            'processed_exactly_once': len(completes) == len(run_ids) and all(v == 1 for v in completes.values()),
            'max_attempts_seen': max(r[2] for r in rows),
            'wall_seconds': round(wall, 1),
            'throughput_runs_per_min': round(len(run_ids) / wall * 60, 1),
        }
    finally:
        db.close()
        with admin.cursor() as cur:
            cur.execute('DELETE FROM auth.users WHERE id = ANY(%s::uuid[])', (users,))
        admin.close()
    out = ROOT / 'results/fullstack/load_test_queue.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, indent=2))
    return 0 if report.get('processed_exactly_once') else 1


if __name__ == '__main__':
    raise SystemExit(main())
