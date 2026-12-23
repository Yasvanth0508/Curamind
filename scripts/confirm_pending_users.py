"""List (and optionally confirm) accounts in the Supabase TEST project that never confirmed their email.

After switching email confirmation off, earlier sign-ups would still be blocked; `--confirm` marks them
confirmed through the admin API (secret key from the logged-in Supabase CLI, in memory only).
Usage: python scripts/confirm_pending_users.py [--confirm]
"""
from __future__ import annotations

import sys
import urllib.request
import json
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.staging_test_user import BASE, secret_key  # noqa: E402
from src.services import stores  # noqa: E402


def main() -> int:
    dsn = stores.confirmed_postgres_config(stores.load_environment(ROOT / '.env.test')).dsn
    with psycopg2.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute('SELECT id, email, created_at FROM auth.users WHERE email_confirmed_at IS NULL ORDER BY created_at')
        pending = cur.fetchall()
    print(f'{len(pending)} unconfirmed account(s)')
    for user_id, email, created in pending:
        print(f'  {email}  (created {created:%Y-%m-%d %H:%M})')
    if pending and '--confirm' in sys.argv:
        key = secret_key()
        for user_id, email, _ in pending:
            req = urllib.request.Request(f'{BASE}/admin/users/{user_id}', method='PUT',
                                         data=json.dumps({'email_confirm': True}).encode(),
                                         headers={'apikey': key, 'Content-Type': 'application/json'})
            urllib.request.urlopen(req, timeout=30).read()
            print('  confirmed', email)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
