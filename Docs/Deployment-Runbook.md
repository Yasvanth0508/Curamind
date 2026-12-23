# CuraMind deployment runbook (staging / pilot)

One container serves the React app, the `/api` + `/auth` backend-for-frontend and the background
worker from a single HTTPS origin. Supabase (Auth + Postgres), Neo4j Aura and Gemini stay managed
services. Status: **container files ready; local production-mode staging verified; hosted staging
URL pending a hosting account** (see "Decisions needed").

## 1. Requirements

| Item | Minimum |
|---|---|
| Container host | 2 vCPU, **2 GB RAM** (embedding model + PyTorch ≈ 1 GB), HTTPS ingress, health checks |
| Examples | Render (Standard), Railway, Fly.io (2 GB machine), Azure Container Apps (2 GiB), Google Cloud Run (2 GiB, min-instances 1 for the worker) |
| Image size | ≈ 1.6 GB (CPU PyTorch 0.8 GB, model 0.42 GB) |

## 2. Build and verify locally

```powershell
cd web; npm ci; npm run ci; cd ..                       # type check, API contract check, tests, build
.\.venv\Scripts\python.exe -m unittest discover tests     # backend tests
.\.venv\Scripts\python.exe scripts\security_check.py      # B36 checklist (must PASS)
docker build -t curamind:0.1.0 .                          # needs Docker Desktop running (≈ 4 GB free RAM)
```

Without Docker, the identical production mode runs directly:

```powershell
$env:CURAMIND_WEB_DIST="web\dist"; $env:CURAMIND_APP_ORIGIN="http://localhost:8010"
.\.venv\Scripts\python.exe -m uvicorn src.api.main:app --port 8010 --no-server-header
```

## 3. Environment (platform secrets — never baked into the image)

From `.env.test.example`: `CURAMIND_ENV=test`, `CURAMIND_TEST_SUPABASE_CONFIRMED=true`, `SUPABASE_TEST_PROJECT_REF`,
`SUPABASE_DB_URL` (or `DATABASE_URL`), `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `NEO4J_URI/USER/PASSWORD/DATABASE`,
`CURAMIND_TEST_NEO4J_CONFIRMED=true`, `GEMINI_API_KEY`, `GEMINI_MODEL`, and:

| Variable | Staging value |
|---|---|
| `CURAMIND_APP_ORIGIN` | `https://<staging-host>` (https ⇒ Secure cookies + HSTS, docs disabled) |
| `CURAMIND_PILOT_EMAILS` | comma-separated approved testers (recommended for the pilot) |
| `CURAMIND_EMBEDDED_WORKER` | `1` (single instance) or `0` + separate worker process |
| `CURAMIND_DB_POOL_MAX` | `10` per instance (Supabase direct connections are limited) |

Never set the Supabase **secret/service_role** key in the app. The worker uses the `curamind_worker` role.

## 4. Database migrations

Migrations are additive and run before a release:

```powershell
.\.venv\Scripts\python.exe scripts\apply_app_migrations.py --status
.\.venv\Scripts\python.exe scripts\apply_app_migrations.py --apply
```

## 5. Supabase Auth for the staging domain

```powershell
tools\supabase-cli\node_modules\.bin\supabase login            # once, opens the browser
.\.venv\Scripts\python.exe scripts\supabase_auth_config.py add-origin https://<staging-host>
.\.venv\Scripts\python.exe scripts\supabase_auth_config.py set-site https://<staging-host>   # email links → staging
```

Google: add `https://<staging-host>` as an authorized JavaScript origin in the Google OAuth client and enable the
Google provider in Supabase (client ID/secret). Email: configure custom SMTP before inviting testers (the built-in
mailer allows ~2 emails/hour).

## 6. Deploy

1. Push the image with an immutable tag (`curamind:<git-sha>`).
2. Set secrets (section 3); health check path `/api/v1/health/live`; readiness `/api/v1/health/ready` (checks snapshot,
   engine, Supabase, Neo4j, BM25 — first call loads the model, allow 60 s).
3. One instance first (canary). Run the smoke test: `node web/e2e/ui-check.mjs https://<staging-host> <out>` with
   `E2E_EMAIL`/`E2E_PASSWORD` of a test account (`scripts/staging_test_user.py create`), then `remove` it.
4. Scale only after the smoke test passes (32/32 checks).

## 7. Monitoring

| Signal | Source | Alert |
|---|---|---|
| Liveness | `/api/v1/health/live` | 2 consecutive failures |
| Readiness | `/api/v1/health/ready` every 5 min | any component `ok: false` |
| Errors | container logs: `curamind.api.errors` (request IDs only, no inputs) | > 5 per 10 min |
| Queue | `select state, count(*) from curamind.runs group by 1` | queued > 20 or running > 15 min |
| Retention | worker log "Retention: purged …" every 10 min | missing for 1 h |

## 8. Rollback

1. Redeploy the previous image tag (stateless; sessions survive because they live in Supabase Auth cookies).
2. Migrations are additive and backward compatible; roll back schema only if a release added one and it is faulty:
   `python scripts/apply_app_migrations.py --rollback --yes` removes **all** CuraMind app data — last resort.
3. Supabase Auth URL changes: re-run `set-site` with the previous origin.
4. Record the incident and the request IDs involved.

## Decisions needed from the owner

- Hosting provider/account for the staging URL (any 2 GB container host above).
- Google OAuth client (ID + secret) if Google sign-in is wanted for the pilot.
- SMTP provider for confirmation and reset emails.
- Whether to enable the entity-only graph lookup (B33 report) — currently off.
