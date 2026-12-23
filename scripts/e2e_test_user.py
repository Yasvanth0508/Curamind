"""Create or remove the synthetic E2E account in the Supabase TEST project.

Usage: python scripts/e2e_test_user.py create|remove
The id matches FAKE_ALICE_ID for tests/fake_supabase_server.py. Removing it cascades to its runs.
"""
import sys
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.services import stores  # noqa: E402

USER_ID = '6b1c1e7e-0000-4000-8000-00000000e2e1'


def main(action: str) -> None:
    env = stores.load_environment(ROOT / '.env.test')
    conn = psycopg2.connect(stores.confirmed_postgres_config(env).dsn)
    conn.autocommit = True
    with conn.cursor() as cur:
        if action == 'create':
            cur.execute("""INSERT INTO auth.users (id, instance_id, aud, role, email, raw_app_meta_data, raw_user_meta_data,
                                                   created_at, updated_at)
                           VALUES (%s, '00000000-0000-0000-0000-000000000000', 'authenticated', 'authenticated',
                                   'curamind-e2e@example.invalid', '{"provider":"email"}',
                                   '{"terms_version":"2026-12-pilot"}', now(), now())
                           ON CONFLICT (id) DO NOTHING""", (USER_ID,))
            print('created', USER_ID)
        else:
            cur.execute('DELETE FROM auth.users WHERE id = %s', (USER_ID,))
            cur.execute('SELECT count(*) FROM curamind.runs WHERE owner_id = %s', (USER_ID,))
            print('removed; remaining runs:', cur.fetchone()[0])
    conn.close()


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'create')
