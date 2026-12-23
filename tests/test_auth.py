"""Authentication BFF tests against a fake Supabase Auth server (no network)."""
import time
import unittest
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from src.api.auth import session as cookies
from src.api.main import create_app
from tests.auth_fakes import ORIGIN, FakeSupabase, auth_service, auth_settings
from tests.test_api import StubEngine

def put_cookie(client: TestClient, name: str, value: str) -> None:
    """Replace a cookie the way a browser would (same domain/path as the server set it)."""
    client.cookies.set(name, value, domain='testserver.local', path='/')


SEARCH = dict(question='What evidence supports aspirin in CAD?', synthetic_confirmed=True)


class AuthHarness(unittest.TestCase):
    fake_kwargs: dict = {}
    settings_kwargs: dict = {}

    def setUp(self):
        self.fake = FakeSupabase(**self.fake_kwargs)
        self.alice = self.fake.add_user('alice@example.org', 'correct-horse-1')
        self.settings = auth_settings(**self.settings_kwargs)
        self.app = create_app(service=StubEngine(), settings=self.settings,
                              auth=auth_service(self.fake, self.settings))
        self.client = TestClient(self.app, follow_redirects=False)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def csrf(self, client=None) -> dict:
        client = client or self.client
        token = client.get('/auth/csrf').json()['csrf_token']
        return {'Origin': ORIGIN, cookies.CSRF_HEADER: token}

    def post(self, path, json=None, client=None):
        client = client or self.client
        return client.post(path, json=json or {}, headers=self.csrf(client))

    def login(self, email='alice@example.org', password='correct-horse-1', client=None):
        return self.post('/auth/login', dict(email=email, password=password), client=client)


class EmailPasswordTests(AuthHarness):
    def test_protected_routes_need_login(self):
        self.assertEqual(self.client.get('/api/v1/me').status_code, 401)
        r = self.post('/api/v1/dev/search', SEARCH)
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.json()['error']['code'], 'UNAUTHENTICATED')

    def test_session_endpoint_never_errors_when_signed_out(self):
        r = self.client.get('/auth/session')
        self.assertEqual((r.status_code, r.json()), (200, {'user': None}))
        self.login()
        self.assertEqual(self.client.get('/auth/session').json()['user']['email'], 'alice@example.org')
        self.post('/auth/logout')
        self.assertEqual(self.client.get('/auth/session').json(), {'user': None})

    def test_login_me_search_logout(self):
        r = self.login()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()['status'], 'signed_in')
        set_cookie = ' '.join(r.headers.get_list('set-cookie'))
        self.assertIn('cm_at=', set_cookie)
        self.assertIn('HttpOnly', set_cookie)
        self.assertIn('SameSite=lax', set_cookie)
        self.assertNotIn('access_token', r.text)  # tokens never reach browser JS
        me = self.client.get('/api/v1/me')
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()['email'], 'alice@example.org')
        self.assertEqual(self.post('/api/v1/dev/search', SEARCH).status_code, 200)
        out = self.post('/auth/logout')
        self.assertEqual(out.json()['status'], 'signed_out')
        self.assertEqual(self.client.get('/api/v1/me').status_code, 401)

    def test_logout_clears_cookies_and_revokes_refresh(self):
        self.login()
        refresh = self.client.cookies.get(cookies.REFRESH_COOKIE)
        self.post('/auth/logout')
        self.assertIsNone(self.client.cookies.get(cookies.ACCESS_COOKIE))
        self.assertIsNone(self.client.cookies.get(cookies.REFRESH_COOKIE))
        # A copied refresh cookie can no longer mint sessions after logout.
        user = self.fake.users['alice@example.org']
        put_cookie(self.client, cookies.REFRESH_COOKIE, refresh)
        put_cookie(self.client, cookies.ACCESS_COOKIE, self.fake.token_for(user, 'gone', ttl=-120))
        self.assertEqual(self.client.get('/api/v1/me').status_code, 401)

    def test_wrong_password_and_throttle(self):
        for _ in range(5):
            r = self.login(password='wrong')
            self.assertEqual(r.status_code, 401)
            self.assertEqual(r.json()['error']['code'], 'INVALID_CREDENTIALS')
        r = self.login(password='wrong')
        self.assertEqual(r.status_code, 429)
        self.assertTrue(int(r.headers['Retry-After']) > 0)

    def test_unconfirmed_user_rejected(self):
        self.fake.add_user('bob@example.org', 'correct-horse-2', confirmed=False)
        r = self.login('bob@example.org', 'correct-horse-2')
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()['error']['code'], 'EMAIL_NOT_CONFIRMED')

    def test_csrf_and_origin_required(self):
        token = self.client.get('/auth/csrf').json()['csrf_token']
        r = self.client.post('/auth/login', json=dict(email='alice@example.org', password='correct-horse-1'),
                             headers={'Origin': ORIGIN})
        self.assertEqual(r.json()['error']['code'], 'CSRF_FAILED')
        r = self.client.post('/auth/login', json=dict(email='alice@example.org', password='correct-horse-1'),
                             headers={'Origin': 'https://evil.example', cookies.CSRF_HEADER: token})
        self.assertEqual(r.json()['error']['code'], 'ORIGIN_REJECTED')

    def test_expired_access_token_is_refreshed(self):
        self.login()
        user = self.fake.users['alice@example.org']
        expired = self.fake.token_for(user, 'sess-x', ttl=-120)
        put_cookie(self.client, cookies.ACCESS_COOKIE, expired)
        r = self.client.get('/api/v1/me')
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn('cm_at=', ' '.join(r.headers.get_list('set-cookie')))
        self.assertNotEqual(self.client.cookies.get(cookies.ACCESS_COOKIE), expired)

    def test_revoked_refresh_signs_out_and_clears_cookies(self):
        self.login()
        self.fake.refresh_tokens.clear()
        user = self.fake.users['alice@example.org']
        put_cookie(self.client, cookies.ACCESS_COOKIE, self.fake.token_for(user, 'sess-y', ttl=-120))
        r = self.client.get('/api/v1/me')
        self.assertEqual(r.status_code, 401)
        self.assertIn('cm_at=""', ' '.join(r.headers.get_list('set-cookie')))

    def test_forged_token_rejected(self):
        import jwt
        claims = dict(sub='attacker', aud='authenticated', iss='https://example-ref.supabase.co/auth/v1',
                      exp=int(time.time()) + 600)
        forged = jwt.encode(claims, 'guess', algorithm='HS512')
        put_cookie(self.client, cookies.ACCESS_COOKIE, forged)
        self.assertEqual(self.client.get('/api/v1/me').status_code, 401)


class SignupTests(AuthHarness):
    def test_signup_requires_confirmation_then_callback_signs_in(self):
        r = self.post('/auth/signup', dict(email='new@example.org', password='a-long-password-1', accept_terms=True))
        self.assertEqual(r.json()['status'], 'check_email')
        self.assertEqual(self.login('new@example.org', 'a-long-password-1').json()['error']['code'],
                         'EMAIL_NOT_CONFIRMED')
        call = [c for c in self.fake.calls if c[1] == '/signup'][-1][2]
        self.assertEqual(call['redirect_to'], ORIGIN + '/auth/callback')
        self.assertEqual(call['data']['terms_version'], self.settings.terms_version)
        r = self.client.get('/auth/callback', params={'code': self.fake.last_signup_code})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers['location'], ORIGIN + '/app')
        self.assertEqual(self.client.get('/api/v1/me').json()['email'], 'new@example.org')

    def test_existing_email_gets_same_generic_reply(self):
        r = self.post('/auth/signup', dict(email='alice@example.org', password='a-long-password-1', accept_terms=True))
        self.assertEqual(r.json()['status'], 'check_email')

    def test_signup_validation(self):
        r = self.post('/auth/signup', dict(email='nope', password='short', accept_terms=False))
        self.assertEqual(r.status_code, 422)
        self.assertEqual(set(r.json()['error']['fields']), {'email', 'password', 'accept_terms'})
        r = self.post('/auth/signup', dict(email='x@example.org', password='only9char', accept_terms=True))
        self.assertEqual(r.json()['error']['code'], 'WEAK_PASSWORD')

    def test_link_in_other_browser_and_replay(self):
        self.post('/auth/signup', dict(email='new@example.org', password='a-long-password-1', accept_terms=True))
        code = self.fake.last_signup_code
        other = TestClient(self.app, follow_redirects=False)
        r = other.get('/auth/callback', params={'code': code})
        self.assertIn('error=link_other_browser', r.headers['location'])
        self.client.get('/auth/callback', params={'code': code})
        self.post('/auth/logout')
        self.post('/auth/signup', dict(email='z@example.org', password='a-long-password-1', accept_terms=True))
        r = self.client.get('/auth/callback', params={'code': code})  # replayed code
        self.assertIn('error=link_expired', r.headers['location'])

    def test_confirm_token_hash(self):
        r = self.client.get('/auth/confirm', params={'token_hash': 'good-hash', 'type': 'signup'})
        self.assertEqual(r.headers['location'], ORIGIN + '/app')
        self.assertEqual(self.client.get('/api/v1/me').status_code, 200)
        r = self.client.get('/auth/confirm', params={'token_hash': 'bad', 'type': 'signup'})
        self.assertIn('error=link_expired', r.headers['location'])
        r = self.client.get('/auth/confirm', params={'token_hash': 'good-hash', 'type': 'weird'})
        self.assertIn('error=link_expired', r.headers['location'])


class NoConfirmationSignupTests(AuthHarness):
    """Owner setting: email confirmation off (mailer_autoconfirm) — sign-up signs in directly."""
    fake_kwargs = dict(confirm_required=False)

    def test_signup_signs_in_immediately(self):
        r = self.post('/auth/signup', dict(email='new@example.org', password='a-long-password-1', accept_terms=True))
        self.assertEqual(r.json()['status'], 'signed_in', r.text)
        self.assertEqual(r.json()['user']['email'], 'new@example.org')
        self.assertNotIn('access_token', r.text)
        self.assertEqual(self.client.get('/api/v1/me').json()['email'], 'new@example.org')
        self.assertTrue(self.client.cookies.get(cookies.ACCESS_COOKIE))

    def test_duplicate_email_is_reported(self):
        r = self.post('/auth/signup', dict(email='alice@example.org', password='a-long-password-1', accept_terms=True))
        self.assertEqual((r.status_code, r.json()['error']['code']), (409, 'ACCOUNT_EXISTS'))


class GoogleTests(AuthHarness):
    def test_google_flow(self):
        r = self.post('/auth/google', dict(next='/app/status'))
        url = urlsplit(r.json()['url'])
        query = parse_qs(url.query)
        self.assertEqual(url.path, '/auth/v1/authorize')
        self.assertEqual(query['provider'], ['google'])
        self.assertEqual(query['redirect_to'], [ORIGIN + '/auth/callback'])
        self.assertEqual(query['code_challenge_method'], ['s256'])
        self.assertNotIn('code_verifier', r.text)
        code = self.fake.issue_code('alice@example.org', query['code_challenge'][0], 'oauth')
        r = self.client.get('/auth/callback', params={'code': code})
        self.assertEqual(r.headers['location'], ORIGIN + '/app/status')
        self.assertEqual(self.client.get('/api/v1/me').status_code, 200)

    def test_google_hidden_when_disabled_in_supabase(self):
        self.fake.google_enabled = False
        self.app.state.auth._providers = None
        self.assertEqual(self.client.get('/auth/config').json()['providers'], ['email'])
        r = self.post('/auth/google', dict(next='/app'))
        self.assertEqual((r.status_code, r.json()['error']['code']), (503, 'PROVIDER_DISABLED'))

    def test_open_redirect_rejected(self):
        for bad in ('https://evil.example', '//evil.example', '/\\evil', '/login', 'javascript:alert(1)'):
            self.assertEqual(cookies.safe_next(bad), '/app')
        self.assertEqual(cookies.safe_next('/app/history?x=1'), '/app/history?x=1')

    def test_provider_cancel(self):
        r = self.client.get('/auth/callback', params={'error': 'access_denied'})
        self.assertIn('error=oauth_cancelled', r.headers['location'])


class RecoveryTests(AuthHarness):
    def test_reset_flow_revokes_other_sessions(self):
        other = TestClient(self.app, follow_redirects=False)
        self.login(client=other)
        self.assertEqual(other.get('/api/v1/me').status_code, 200)
        r = self.post('/auth/forgot-password', dict(email='alice@example.org'))
        self.assertEqual(r.json()['status'], 'check_email')
        r = self.client.get('/auth/callback', params={'code': self.fake.last_recovery_code})
        self.assertEqual(r.headers['location'], ORIGIN + '/reset-password')
        r = self.post('/auth/reset-password', dict(password='brand-new-password-9'))
        self.assertEqual(r.json()['status'], 'password_updated', r.text)
        self.assertEqual(self.fake.users['alice@example.org']['password'], 'brand-new-password-9')
        # The other browser's refresh token is revoked; once its access token expires it is signed out.
        user = self.fake.users['alice@example.org']
        put_cookie(other, cookies.ACCESS_COOKIE, self.fake.token_for(user, 'old', ttl=-120))
        self.assertEqual(other.get('/api/v1/me').status_code, 401)

    def test_unknown_email_same_reply(self):
        r = self.post('/auth/forgot-password', dict(email='nobody@example.org'))
        self.assertEqual(r.json()['status'], 'check_email')

    def test_reset_needs_recovery_link(self):
        self.login()
        r = self.post('/auth/reset-password', dict(password='brand-new-password-9'))
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()['error']['code'], 'RECOVERY_REQUIRED')


class PilotAllowlistTests(AuthHarness):
    settings_kwargs = dict(pilot_emails=('someone-else@example.org',))

    def test_unapproved_account(self):
        r = self.login()
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()['error']['code'], 'PILOT_NOT_AUTHORIZED')


class LegacyKeyTests(AuthHarness):
    fake_kwargs = dict(legacy_hs256=True)

    def test_hs256_tokens_verified_with_supabase(self):
        self.login()
        self.assertEqual(self.client.get('/api/v1/me').status_code, 200)
        self.assertTrue(any(c[1] == '/user' for c in self.fake.calls))


class NotConfiguredTests(unittest.TestCase):
    def test_auth_not_configured(self):
        settings = auth_settings(supabase_key=None)
        client = TestClient(create_app(service=StubEngine(), settings=settings))
        self.assertFalse(client.get('/auth/config').json()['configured'])
        r = client.get('/api/v1/me')
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()['error']['code'], 'AUTH_NOT_CONFIGURED')


if __name__ == '__main__':
    unittest.main()
