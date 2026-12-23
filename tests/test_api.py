"""API tests with a stub engine; no external services."""
import unittest

from fastapi.testclient import TestClient

from src.api.auth.service import current_user
from src.api.auth.tokens import AuthUser
from src.api.main import create_app
from src.api.settings import ApiSettings
from src.services.search_service import SearchUnavailable


class StubEngine:
    def __init__(self, ready=True, fail=None):
        self.ready, self.fail, self.calls = ready, fail, []

    def readiness(self):
        return dict(ready=self.ready, components=dict(snapshot=dict(ok=True), neo4j=dict(ok=self.ready, error=None if self.ready else 'ServiceUnavailable')))

    def search(self, question, patient_context, top_k):
        self.calls.append((question, patient_context, top_k))
        if self.fail:
            raise self.fail
        item = dict(chunk_id='CAD_DOC_101_CHUNK_001', document_id='CAD_DOC_101', final_rank=1, final_score=0.8,
                    title='Guideline', content='Evidence text.', retrieval_methods=['BM25'])
        return dict(run_id='run-1', state='completed', question=question, queries={}, total_results=1, results=[item],
                    methods=dict(BM25=dict(status='matched', count=1), SEMANTIC=dict(status='no_match', count=0),
                                 GRAPH=dict(status='unavailable', count=0)),
                    duplicates_merged=0, elapsed_ms=5, notice='Relevance only.')


TEST_USER = AuthUser(id='00000000-0000-0000-0000-000000000001', email='tester@example.org', provider='email',
                     session_id='s1', display_name='Tester')
BROWSER = {'Origin': 'http://localhost:5173', 'X-CSRF-Token': 'csrf-test'}


def signed_in_client(app, **kwargs) -> TestClient:
    """Client acting as a signed-in browser: verified user, trusted Origin and CSRF token."""
    app.dependency_overrides[current_user] = lambda: TEST_USER
    test_client = TestClient(app, headers=BROWSER, **kwargs)
    test_client.cookies.set('cm_csrf', 'csrf-test')
    return test_client


def client(engine=None, dev=True):
    settings = ApiSettings(env_file=None, enable_dev_search=dev)
    return signed_in_client(create_app(service=engine or StubEngine(), settings=settings))


BODY = dict(question='What evidence supports aspirin in CAD?', synthetic_confirmed=True)


class ApiTests(unittest.TestCase):
    def test_live_and_request_id(self):
        r = client().get('/api/v1/health/live')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['status'], 'ok')
        self.assertTrue(r.headers['X-Request-ID'])

    def test_unknown_route_envelope(self):
        r = client().get('/api/v1/nope')
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()['error']['code'], 'NOT_FOUND')
        self.assertIn('request_id', r.json()['error'])

    def test_ready(self):
        self.assertEqual(client().get('/api/v1/health/ready').status_code, 200)
        r = client(StubEngine(ready=False)).get('/api/v1/health/ready')
        self.assertEqual(r.status_code, 503)
        self.assertFalse(r.json()['components']['neo4j']['ok'])

    def test_dev_search(self):
        engine = StubEngine()
        r = client(engine).post('/api/v1/dev/search', json=BODY)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['results'][0]['chunk_id'], 'CAD_DOC_101_CHUNK_001')
        self.assertEqual(engine.calls[0][2], 10)

    def test_dev_search_disabled(self):
        self.assertEqual(client(dev=False).post('/api/v1/dev/search', json=BODY).status_code, 404)

    def test_validation(self):
        c = client()
        for bad in [dict(BODY, question='  '), dict(BODY, synthetic_confirmed=False), dict(BODY, top_k=50),
                    dict(BODY, owner='x'), dict(BODY, patient_context=dict(demographics=dict(age=-3)))]:
            r = c.post('/api/v1/dev/search', json=bad)
            self.assertEqual(r.status_code, 422, bad)
            self.assertEqual(r.json()['error']['code'], 'INVALID_REQUEST')
            self.assertTrue(r.json()['error']['fields'])

    def test_context_forwarded(self):
        engine = StubEngine()
        client(engine).post('/api/v1/dev/search', json=dict(BODY, patient_context=dict(medical_history=dict(text='CAD'))))
        self.assertEqual(engine.calls[0][1]['medical_history']['text'], 'CAD')

    def test_service_unavailable(self):
        r = client(StubEngine(fail=SearchUnavailable('QUERY_GENERATION_UNAVAILABLE', 'down'))).post('/api/v1/dev/search', json=BODY)
        self.assertEqual(r.status_code, 503)
        self.assertTrue(r.json()['error']['retryable'])

    def test_runs_unavailable_without_storage(self):
        r = client().post('/api/v1/runs', json=BODY, headers={'Idempotency-Key': 'abcdefgh12'})
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()['error']['code'], 'RUNS_UNAVAILABLE')

    def test_unexpected_error_hidden(self):
        app_client = signed_in_client(create_app(service=StubEngine(fail=RuntimeError('secret detail')),
                                                 settings=ApiSettings(env_file=None, enable_dev_search=True)),
                                      raise_server_exceptions=False)
        r = app_client.post('/api/v1/dev/search', json=BODY)
        self.assertEqual(r.status_code, 500)
        self.assertNotIn('secret', r.text)


if __name__ == '__main__':
    unittest.main()
