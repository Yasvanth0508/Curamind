"""B36: security headers, same-origin static serving, production hardening (offline)."""
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from src.api.main import create_app
from src.api.settings import ApiSettings
from tests.test_api import StubEngine


def app_with_dist(**settings):
    tmp = tempfile.TemporaryDirectory()
    dist = Path(tmp.name)
    (dist / 'assets').mkdir()
    (dist / 'index.html').write_text('<!doctype html><div id="root"></div>', encoding='utf-8')
    (dist / 'assets' / 'index-abc.js').write_text('console.log(1)', encoding='utf-8')
    (dist / 'favicon.svg').write_text('<svg/>', encoding='utf-8')
    app = create_app(service=StubEngine(), settings=ApiSettings(env_file=None, web_dist=dist, **settings))
    return TestClient(app), tmp


class SecurityHeaderTests(unittest.TestCase):
    def test_headers_on_api_and_errors(self):
        client = TestClient(create_app(service=StubEngine(), settings=ApiSettings(env_file=None)))
        for response in (client.get('/api/v1/health/live'), client.get('/api/v1/nope'),
                         client.post('/api/v1/runs', json={})):  # CSRF rejection also hardened
            self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')
            self.assertEqual(response.headers['X-Frame-Options'], 'DENY')
            csp = response.headers['Content-Security-Policy']
            self.assertIn("script-src 'self'", csp)
            self.assertIn("frame-ancestors 'none'", csp)
            self.assertNotIn('unsafe-eval', csp)
            self.assertNotIn("script-src 'self' 'unsafe-inline'", csp)
        self.assertNotIn('Strict-Transport-Security', client.get('/api/v1/health/live').headers)

    def test_production_hsts_and_no_docs(self):
        client = TestClient(create_app(service=StubEngine(), settings=ApiSettings(env_file=None, cookie_secure=True)))
        self.assertIn('max-age=31536000', client.get('/api/v1/health/live').headers['Strict-Transport-Security'])
        self.assertEqual(client.get('/docs').status_code, 404)
        self.assertEqual(client.get('/openapi.json').status_code, 404)

    def test_no_cors_headers(self):
        client = TestClient(create_app(service=StubEngine(), settings=ApiSettings(env_file=None)))
        r = client.get('/api/v1/health/live', headers={'Origin': 'https://evil.example'})
        self.assertNotIn('access-control-allow-origin', {k.lower() for k in r.headers})


class StaticServingTests(unittest.TestCase):
    def setUp(self):
        self.client, self.tmp = app_with_dist()
        self.addCleanup(self.tmp.cleanup)

    def test_spa_routes_fall_back_to_index(self):
        for path in ('/', '/login', '/app', '/app/runs/123?evidence=x', '/reset-password'):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 200, path)
            self.assertIn('id="root"', r.text)
            self.assertEqual(r.headers['Cache-Control'], 'no-cache')

    def test_assets_cached_immutably(self):
        r = self.client.get('/assets/index-abc.js')
        self.assertEqual(r.status_code, 200)
        self.assertIn('immutable', r.headers['Cache-Control'])
        self.assertEqual(self.client.get('/favicon.svg').status_code, 200)

    def test_api_routes_win_and_unknown_api_is_json(self):
        self.assertEqual(self.client.get('/api/v1/health/live').json()['status'], 'ok')
        r = self.client.get('/api/v1/does-not-exist')
        self.assertEqual(r.status_code, 404)
        self.assertNotIn('id="root"', r.text)
        self.assertEqual(self.client.get('/auth/not-a-route').status_code, 404)

    def test_path_traversal_blocked(self):
        for path in ('/assets/../index.html', '/assets/..%2F..%2Fsecret', '/..%2F..%2F.env.test'):
            r = self.client.get(path)
            self.assertNotIn('CURAMIND', r.text)
            self.assertIn(r.status_code, (200, 404))  # SPA index or 404, never a file outside dist


class PoolBackpressureTests(unittest.TestCase):
    def test_exhausted_pool_waits_then_reports_busy(self):
        import threading
        from src.services import app_db
        db = app_db.AppDatabase('postgresql://unused', maxconn=1)
        db._slots.acquire()  # the only connection is busy
        original = app_db.POOL_WAIT_SECONDS
        app_db.POOL_WAIT_SECONDS = 0.2
        try:
            with self.assertRaises(app_db.DatabaseBusy):
                with db.as_worker():
                    pass
        finally:
            app_db.POOL_WAIT_SECONDS = original
            db._slots.release()

    def test_busy_maps_to_retryable_503(self):
        from src.services.app_db import DatabaseBusy
        from tests.test_api import TEST_USER, signed_in_client

        class BusyRepo:
            db = None

            def get(self, *args):
                raise DatabaseBusy('busy')
        app = create_app(service=StubEngine(), settings=ApiSettings(env_file=None), runs=BusyRepo())
        client = signed_in_client(app)
        r = client.get('/api/v1/runs/00000000-0000-0000-0000-000000000000')
        self.assertEqual((r.status_code, r.json()['error']['code'], r.headers['Retry-After']), (503, 'SERVICE_BUSY', '2'))
        self.assertTrue(r.json()['error']['retryable'])


if __name__ == '__main__':
    unittest.main()
