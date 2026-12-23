"""Apply or roll back CuraMind private app migrations on the confirmed Supabase TEST project.

Usage:
  python scripts/apply_app_migrations.py --status
  python scripts/apply_app_migrations.py --apply
  python scripts/apply_app_migrations.py --rollback --yes   # deletes all CuraMind app data
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.services import stores  # noqa: E402

MIGRATIONS = sorted((ROOT / 'supabase/migrations').glob('*.sql'))
ROLLBACKS = ROOT / 'supabase/rollback'


def connect(env_file: Path):
    env = stores.load_environment(env_file)
    conn = psycopg2.connect(stores.confirmed_postgres_config(env).dsn, application_name='curamind-migrate')
    conn.autocommit = False
    return conn


def applied(cur) -> set[str]:
    cur.execute("select to_regclass('curamind.schema_migrations') is not null")
    if not cur.fetchone()[0]:
        return set()
    cur.execute('select version from curamind.schema_migrations')
    return {row[0] for row in cur.fetchall()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--status', action='store_true')
    mode.add_argument('--apply', action='store_true')
    mode.add_argument('--rollback', action='store_true')
    parser.add_argument('--yes', action='store_true', help='confirm rollback')
    parser.add_argument('--env-file', type=Path, default=ROOT / '.env.test')
    args = parser.parse_args()

    conn = connect(args.env_file)
    try:
        with conn.cursor() as cur:
            done = applied(cur)
            if args.status:
                for path in MIGRATIONS:
                    print(('applied  ' if path.stem in done else 'pending  ') + path.stem)
                return 0
            if args.apply:
                for path in MIGRATIONS:
                    if path.stem in done:
                        print('skip     ' + path.stem)
                        continue
                    cur.execute(path.read_text(encoding='utf-8'))  # one transaction per run
                    print('applied  ' + path.stem)
                conn.commit()
                return 0
            if not args.yes:
                print('Rollback deletes all CuraMind app data. Re-run with --yes to confirm.')
                return 2
            for path in reversed(MIGRATIONS):
                if path.stem not in done:
                    continue
                down = ROLLBACKS / (path.stem + '.down.sql')
                cur.execute(down.read_text(encoding='utf-8'))
                print('rolled back ' + path.stem)
            conn.commit()
            return 0
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    raise SystemExit(main())
