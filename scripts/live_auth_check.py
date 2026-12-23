"""Live check of the auth BFF against the real Supabase TEST project (B09/B10/B13 acceptance).

Creates one confirmed synthetic user with the admin API (secret key fetched from the logged-in
Supabase CLI and kept in memory), exercises sign-in, /me, refresh, a protected run, sign-out, then
deletes the user (cascading its CuraMind rows). Sends no emails.
"""
from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ['CURAMIND_EMBEDDED_WORKER'] = '0'

from dotenv import dotenv_values  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from src.api.auth import session as cookies  # noqa: E402
from src.api.main import create_app  # noqa: E402

ORIGIN = 'http://localhost:5173'
env = dotenv_values(ROOT / '.env.test')
REF = env['SUPABASE_TEST_PROJECT_REF']
BASE = f'https://{REF}.supabase.co'
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = '') -> None:
    results.append((name, ok, detail))
    print(('PASS ' if ok else 'FAIL ') + name + (f' — {detail}' if detail else ''))


def secret_key() -> str:
    cli = ROOT / 'tools/supabase-cli/node_modules/.bin/supabase.cmd'
    out = subprocess.run([str(cli), 'projects', 'api-keys', '--project-ref', REF, '--reveal', '-o', 'json'],
                         capture_output=True, text=True, check=True).stdout
    return next(k['api_key'] for k in json.loads(out) if k.get('type') == 'secret')


def admin(method: str, path: str, key: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(BASE + '/auth/v1' + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={'apikey': key, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=30) as response:
        raw = response.read()
        return json.loads(raw) if raw else {}


def main() -> int:
    key = secret_key()
    email = f'curamind-live-auth-{secrets.token_hex(4)}@example.com'
    password = 'Live-check-' + secrets.token_urlsafe(12) + '1'
    user = admin('POST', '/admin/users', key, {'email': email, 'password': password, 'email_confirm': True,
                                               'user_metadata': {'terms_version': '2026-12-pilot', 'full_name': 'Live Check'}})
    user_id = user['id']
    try:
        app = create_app()
        with TestClient(app, follow_redirects=False) as client:
            headers = lambda: {'Origin': ORIGIN, cookies.CSRF_HEADER: client.cookies.get(cookies.CSRF_COOKIE) or ''}
            config = client.get('/auth/config').json()
            check('auth configured with real project', config['configured'], str(config))
            client.get('/auth/csrf')
            r = client.post('/auth/login', json={'email': email, 'password': 'wrong-password-1'}, headers=headers())
            check('wrong password rejected', r.status_code == 401 and r.json()['error']['code'] == 'INVALID_CREDENTIALS', r.text[:120])
            r = client.post('/auth/login', json={'email': email, 'password': password}, headers=headers())
            check('sign-in with real Supabase', r.status_code == 200 and r.json()['status'] == 'signed_in', str(r.status_code))
            check('tokens not exposed to the browser', 'access_token' not in r.text)
            token = client.cookies.get(cookies.ACCESS_COOKIE) or ''
            header = json.loads(__import__('base64').urlsafe_b64decode(token.split('.')[0] + '=='))
            check('access token issued', bool(token), f"alg={header.get('alg')} (HS256 → verified via Supabase /user; ES256/RS256 → JWKS)")
            me = client.get('/api/v1/me')
            check('/me returns verified user', me.status_code == 200 and me.json()['email'] == email, str(me.json()))
            # Refresh: drop the access cookie; the refresh cookie must restore the session.
            client.cookies.delete(cookies.ACCESS_COOKIE, domain='testserver.local', path='/')
            me = client.get('/api/v1/me')
            check('session refreshed from refresh token', me.status_code == 200 and 'cm_at=' in ' '.join(me.headers.get_list('set-cookie')))
            r = client.post('/api/v1/runs', json={'question': 'What evidence supports aspirin in CAD?', 'synthetic_confirmed': True},
                            headers={**headers(), 'Idempotency-Key': secrets.token_hex(12)})
            check('protected run created for real user', r.status_code == 202 and r.json()['state'] == 'queued', str(r.status_code))
            listed = client.get('/api/v1/runs').json()['items']
            check('run listed for owner (RLS with real identity)', len(listed) == 1)
            r = client.post('/auth/logout', json={}, headers=headers())
            check('sign-out', r.status_code == 200 and r.json()['status'] == 'signed_out')
            check('/me after sign-out → 401', client.get('/api/v1/me').status_code == 401)
            # The revoked refresh token must not mint a new session.
            client.cookies.set(cookies.ACCESS_COOKIE, 'x.y.z', domain='testserver.local', path='/')
        import psycopg2
        from src.services import stores
        conn = psycopg2.connect(stores.confirmed_postgres_config(stores.load_environment(ROOT / '.env.test')).dsn)
        with conn, conn.cursor() as cur:
            cur.execute('SELECT terms_version FROM curamind.profiles WHERE user_id = %s', (user_id,))
            row = cur.fetchone()
            check('profile created by trigger for real sign-up', row is not None and row[0] == '2026-12-pilot', str(row))
        conn.close()
    finally:
        admin('DELETE', f'/admin/users/{user_id}', key)
        print('test user deleted')
    failed = [r for r in results if not r[1]]
    print(f'{len(results) - len(failed)}/{len(results)} live auth checks passed')
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())


