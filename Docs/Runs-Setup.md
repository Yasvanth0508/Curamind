# CuraMind searches as background runs (Milestone M3)

## Database

Private app data lives in the `curamind` schema of the Supabase **test** project (not exposed through
the Supabase REST API). Migration: `supabase/migrations/20261222000100_curamind_app.sql`;
rollback: `supabase/rollback/20261222000100_curamind_app.down.sql`.

```powershell
.\.venv\Scripts\python.exe scripts\apply_app_migrations.py --status
.\.venv\Scripts\python.exe scripts\apply_app_migrations.py --apply
.\.venv\Scripts\python.exe scripts\apply_app_migrations.py --rollback --yes   # deletes all app data
```

Tables: `profiles` (auto-created for each new account), `runs`, `run_items`, `bookmarks`, `audit_events`.
Row Level Security: users see and change only their own rows; they cannot write run state, scores or
results (worker only); cancel goes through `curamind.cancel_run()`.

## Worker

By default the API process runs the worker in a background thread (`CURAMIND_EMBEDDED_WORKER=1`,
sharing the loaded search engine; best on a memory-limited PC). To run it separately:

```powershell
$env:CURAMIND_EMBEDDED_WORKER="0"   # for the API process
.\.venv\Scripts\python.exe -m src.workers.run_worker            # loop
.\.venv\Scripts\python.exe -m src.workers.run_worker --purge    # retention pass only
```

Several workers may run at once (`FOR UPDATE SKIP LOCKED`).

| Setting | Value |
|---|---|
| Active runs per user | 2 (`429 TOO_MANY_ACTIVE_RUNS`) |
| Submissions per user per minute | 10 (`429 RATE_LIMITED`, `Retry-After`) |
| Job budget | 120 s (`JOB_TIMEOUT`), lease 45 s with heartbeat |
| Automatic retries | 1 retry for transient Gemini/retrieval outages, 5 s backoff |
| Retention | unsaved 24 h, saved 30 days; expired → `410 RUN_EXPIRED`; content purged every 10 min; tombstone removed after 7 days |

## API

| Route | Notes |
|---|---|
| `POST /api/v1/runs` | `Idempotency-Key` header required; same key + same body → same run (`Idempotent-Replayed: true`), different body → 409 |
| `GET /api/v1/runs/{id}` | state, stage, methods, error, `poll_after_ms` (null when finished) |
| `GET /api/v1/runs/{id}/results?cursor=&limit=` | 409 until finished; cursor = last rank |
| `GET /api/v1/runs/{id}/results/{chunk_id}` | full passage, ranking factors, retrieval scores |
| `POST /api/v1/runs/{id}/cancel` | queued → cancelled at once; running → cancelled before publishing |
| `POST /api/v1/runs/{id}/retry` | failed/cancelled only; new linked run, original untouched |

## Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover tests                      # offline
$env:CURAMIND_LIVE_DB_TESTS="1"; .\.venv\Scripts\python.exe -m unittest tests.test_runs_live   # test project
```

Live tests create two temporary `auth.users` rows and delete them (and their runs) at the end.

## Saved searches, bookmarks, export (M5)

| Route | Notes |
|---|---|
| `GET /api/v1/runs?saved=true&cursor=&limit=` | Own searches, newest first; cursor paging |
| `PATCH /api/v1/runs/{id}` `{"saved": true}` | Save (30 days) / unsave (24 h from creation) |
| `DELETE /api/v1/runs/{id}` | Finished searches only (`409 RUN_ACTIVE` otherwise) |
| `GET /api/v1/runs/{id}/export?format=json|csv` | Download; same order and scores as the screen; spreadsheet-safe |
| `GET /api/v1/bookmarks`, `PUT`/`DELETE /api/v1/bookmarks/{snapshot}/{chunk_id}` | Idempotent; stale corpus version → 410 |

## Browser walkthrough

With the fake auth server, API and `npx vite preview --port 5173` running and
`python scripts/e2e_test_user.py create` (run `remove` then `create` to reset the account):
`cd web; npm run e2e` → screenshots and `report.json` in `results/m4-ui/`.
