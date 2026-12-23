"""Create/remove a temporary confirmed account in the REAL Supabase test project for staging checks.

create: admin-creates a confirmed synthetic user (no email sent) and writes its credentials to
        results/.staging-user.json (git-ignored); remove: deletes it (cascading its CuraMind rows).
The secret key is fetched from the logged-in Supabase CLI and kept in memory only.
Usage: python scripts/staging_test_user.py create|remove
"""
from __future__ import annotations

import json
import secrets
import subprocess
import sys
import urllib.request
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / 'results/.staging-user.json'
REF = dotenv_values(ROOT / '.env.test')['SUPABASE_TEST_PROJECT_REF']
BASE = f'https://{REF}.supabase.co/auth/v1'


def secret_key() -> str:
    cli = ROOT / 'tools/supabase-cli/node_modules/.bin/supabase.cmd'
    out = subprocess.run([str(cli), 'projects', 'api-keys', '--project-ref', REF, '--reveal', '-o', 'json'],
                         capture_output=True, text=True, check=True).stdout
    return next(k['api_key'] for k in json.loads(out) if k.get('type') == 'secret')


def admin(method: str, path: str, body: dict | None = None) -> dict:
    key = secret_key()
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={'apikey': key, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=30) as response:
        raw = response.read()
        return json.loads(raw) if raw else {}


def main(action: str) -> int:
    if action == 'create':
        email = f'curamind-staging-{secrets.token_hex(4)}@example.com'
        password = 'Staging-' + secrets.token_urlsafe(12) + '7'
        user = admin('POST', '/admin/users', {'email': email, 'password': password, 'email_confirm': True,
                                               'user_metadata': {'terms_version': '2026-12-pilot'}})
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps({'id': user['id'], 'email': email, 'password': password}), encoding='utf-8')
        print('created', email)
    else:
        if STATE.exists():
            state = json.loads(STATE.read_text(encoding='utf-8'))
            admin('DELETE', f"/admin/users/{state['id']}")
            STATE.unlink()
            print('removed', state['email'])
        else:
            print('nothing to remove')
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else 'create'))
