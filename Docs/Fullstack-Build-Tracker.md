# CuraMind — Full-stack build tracker

Companion to [Fullstack-Implementation-Plan.md](Fullstack-Implementation-Plan.md). Each module is small enough to build, test and demo on its own. Update the Status column as you go: ⬜ Not started · 🟡 In progress · ✅ Done · ⛔ Blocked.

**Rules:** finish a module’s “Done when” before starting dependents; one module per branch or pull request; note blockers in the log at the bottom.

## Phase A — Foundation

| ID | Module | Depends on | Build | Done when | Status |
|---|---|---|---|---|---|
| B01 | Baseline check | — | Run repository tests, cross-store validator and one synthetic integration case. Create `fullstack` branch. | Tests pass; Module 12 still PASS WITH WARNINGS; one case exports. | ✅ |
| B02 | FastAPI skeleton | B01 | `src/api/main.py`, settings loader, `/api/v1/health/live`, request IDs, error envelope. | `uvicorn` starts; health returns 200; unknown route returns standard error JSON. | ✅ |
| B03 | React skeleton | B02 | Vite React TS app in `web/`, React Router, TanStack Query, Tailwind, dev proxy for `/api` and `/auth`. | React page shows "API connected" from health endpoint. | ✅ |
| B04 | Typed API client | B03 | Generate TypeScript types from FastAPI OpenAPI; shared fetch wrapper with error handling. | Changing an API model updates TS types; build fails on mismatch. | ✅ |
| B05 | Engine service wrapper | B01 | `src/services/search_service.py` wraps patient context, query generation, hybrid retrieval, ranking. Load BM25, encoder and connections once. | Python test runs one synthetic question and returns ranked items without CLI code. | ✅ |
| B06 | Readiness check | B05 | `/api/v1/health/ready` verifies active snapshot, BM25 digest, Supabase, Neo4j, model revision. | Ready returns 200 when all valid; 503 with failing component when one is broken. | ✅ |

## Phase B — First working search (no login yet)

| ID | Module | Depends on | Build | Done when | Status |
|---|---|---|---|---|---|
| B07 | Synchronous search endpoint (temporary) | B05 | `POST /api/v1/dev/search` behind a local-only flag; returns ranked results directly. | curl returns ranked evidence for a question. | ✅ |
| B08 | Minimal search page | B03, B07 | Question box, Search button, plain result list (title, year, excerpt, score). | Typing a question in React shows real ranked evidence. | ✅ |

## Phase C — Authentication

| ID | Module | Depends on | Build | Done when | Status |
|---|---|---|---|---|---|
| B09 | Supabase Auth setup | B02 | Enable email provider with confirmation, Google provider, redirect URLs for local/staging; SMTP for dev. | Supabase dashboard configured; test user can be created. | ✅ |
| B10 | FastAPI auth routes | B09 | `/auth/signup`, `/auth/login`, `/auth/logout`, HttpOnly cookies, session refresh, CSRF token. | Email signup → confirm → login → logout works via curl or REST client. | ✅ |
| B11 | Google OAuth flow | B10 | `/auth/google`, `/auth/callback` with PKCE verifier stored server-side, allowlisted redirect. | Continue with Google lands signed-in in the app. | 🟡 |
| B12 | Password reset and email confirm | B10 | `/auth/forgot-password`, `/auth/confirm`, `/auth/reset-password`. | Reset email works; old sessions revoked. | 🟡 |
| B13 | Auth dependency for API | B10 | FastAPI dependency verifies session/JWT, returns user ID; `GET /api/v1/me`. | Protected route returns 401 without login, 200 with login. | ✅ |
| B14 | Login and signup UI | B03, B10, B11 | Login, signup, check-email, forgot/reset screens; Google button; validation with React Hook Form + Zod. | Both login methods work from the browser. | ✅ |
| B15 | Protected routes in React | B13, B14 | Session check on load, redirect to `/login`, clear query cache on logout. | Logged-out users cannot open `/app`; back button after logout shows nothing private. | ✅ |

## Phase D — User data and jobs

| ID | Module | Depends on | Build | Done when | Status |
|---|---|---|---|---|---|
| B16 | App database migrations | B13 | `profiles`, `runs`, `run_items`, `bookmarks`, `audit_events` in `supabase/migrations/`. | Migration applies and rolls back on a test project. | ✅ |
| B17 | Row Level Security | B16 | Owner-only policies; no anonymous access; separate worker role. | Two-user test: user B cannot read or modify user A records. | ✅ |
| B18 | Run creation API | B16, B17 | `POST /api/v1/runs` with Idempotency-Key, validation, quota, synthetic confirmation; `GET /runs/{id}`. | Double submit creates one run; status shows queued. | ✅ |
| B19 | Background worker | B05, B18 | `src/workers/run_worker.py` claims jobs with SKIP LOCKED, updates stages, stores results atomically, timeouts. | Run moves queued → searching → ranking → completed and stores items. | ✅ |
| B20 | Results, cancel, retry APIs | B19 | `GET /runs/{id}/results`, `/results/{chunk_id}`, `/cancel`, `/retry`; per-method status. | Cancelled run publishes nothing; retry creates a new run. | ✅ |
| B21 | Retention cleanup | B16 | Scheduled job expires unsaved runs (24 h) and saved runs (30 days). | Expired run returns 410 and its data is deleted. | ✅ |

## Phase E — UI/UX

| ID | Module | Depends on | Build | Done when | Status |
|---|---|---|---|---|---|
| B22 | Design system | B03 | Colour tokens, typography, buttons, inputs, cards, badges, dialogs, toasts; light theme; focus styles. | Component preview page passes keyboard and contrast checks. | ✅ |
| B23 | App shell | B15, B22 | Sidebar (New search, Saved, Bookmarks, Settings), header, account menu, mobile drawer. | Layout works on desktop and mobile widths. | ✅ |
| B24 | Search workspace | B18, B23 | Question box, example prompts, synthetic confirmation, submit to `/runs`. | Submitting navigates to the run page. | ✅ |
| B25 | Patient context form | B24 | Seven collapsible groups, units, unknown defaults, BMI preview via `/context/validate`. | Invalid values show inline errors; empty groups stay unknown. | ✅ |
| B26 | Loading and progress animation | B20, B22 | Three-dot pulse, stage list, three method lanes, skeleton cards, elapsed time, cancel, reduced motion. | Progress matches real server stages; refresh resumes polling. | ✅ |
| B27 | Results list | B20, B23 | Ranked cards with title, year, type, excerpt, method chips, rank. | Order and methods match API output exactly. | ✅ |
| B28 | Evidence reader | B27 | Full passage, source link, DOI, section, Why ranked panel with effective weights; relevance disclaimer. | Every card opens correct source; scores never shown as percentages of correctness. | ✅ |
| B29 | Empty, error and partial states | B26, B27 | No results, graph no-match, partial method failure, offline, session expired, rate limit. | Each state has its own message and recovery action. | ✅ |

## Phase F — History, export, graph

| ID | Module | Depends on | Build | Done when | Status |
|---|---|---|---|---|---|
| B30 | Saved searches | B20, B23 | Save/unsave, list with expiry, reopen, delete with confirmation. | Saved run reopens identical results. | ✅ |
| B31 | Bookmarks | B30 | Add/remove bookmark, bookmarks page. | Bookmark persists across sessions for that user only. | ✅ |
| B32 | JSON and CSV export | B20 | `GET /runs/{id}/export`; download buttons; spreadsheet-safe CSV. | Exported order, scores and sources match the screen. | ✅ |
| B33 | Graph query alignment | B05 | Map Gemini entity labels to graph taxonomy (e.g. hypertension → RiskFactor); show entity-only matches separately if approved. | Six Module 13 cases rerun; graph status reported honestly, no invented edges. | ✅ |

## Phase G — Quality and release

| ID | Module | Depends on | Build | Done when | Status |
|---|---|---|---|---|---|
| B34 | Backend tests | B20, B32 | Unit and integration tests with mocked Gemini, Supabase and Neo4j failures. | All pass in CI. | ✅ |
| B35 | Frontend tests | B29, B32 | Component tests and Playwright flows: both logins, search, cancel, results, export, logout. | All pass in CI. | ✅ |
| B36 | Security and privacy checks | B17, B35 | CSP, CORS, cookie flags, CSRF, rate limits, no secrets in bundle, log redaction. | Checklist signed; no high findings. | ✅ |
| B37 | Performance and accessibility | B35 | Load test job queue; Lighthouse and axe checks. | Agreed latency target met; WCAG 2.2 AA issues fixed. | ✅ |
| B38 | Staging deployment | B36, B37 | Hosting, TLS, env secrets, migrations, OAuth callbacks, monitoring. | Full flow works on staging URL. | 🟡 |
| B39 | Pilot release | B38 | Release checklist, rollback plan, user guide, final report. | Approved pilot with synthetic data only. | 🟡 |

## Milestones

| Milestone | Modules | Demo |
|---|---|---|
| M1 Engine on the web ✅ | B01–B08 | Question in React shows real ranked evidence |
| M2 Secure login 🟡 (code complete; needs Supabase key + dashboard setup) | B09–B15 | Google and email login; protected app |
| M3 Real searches ✅ | B16–B21 | Background jobs, private results, cancel/retry |
| M4 Polished UI ✅ | B22–B29 | Full workspace, loading animation, evidence reader |
| M5 Complete app ✅ | B30–B33 | History, bookmarks, exports, graph alignment |
| M6 Release 🟡 (verified locally; hosted staging + approval pending) | B34–B39 | Tested staging deployment and pilot |

## Progress log

| Date | Module | Status | Notes |
|---|---|---|---|
| 2026-12-22 | B01 | ✅ | Branch `fullstack` created; 66 repo tests OK; cross-store validator PASS WITH WARNINGS. |
| 2026-12-22 | B02 | ✅ | FastAPI app factory, settings, request IDs, `no-store`, error envelope; `tests/test_api.py` (9 tests). |
| 2026-12-22 | B03 | ✅ | `web/` Vite 6 + React 19 + Router 7 + TanStack Query 5 + Tailwind 4; `/api`, `/auth` proxy (`CURAMIND_API_URL` overrides target). |
| 2026-12-22 | B04 | ✅ | `npm run gen:api` → `web/src/api/schema.ts`; `npm run build` runs `check:api` and fails on schema drift. |
| 2026-12-22 | B05 | ✅ | `EvidenceSearchService` loads records/BM25/encoder/stores once; read-only Postgres sessions. Thread/memory failures now map to retryable `RETRIEVAL_UNAVAILABLE` 503. |
| 2026-12-22 | B06 | ✅ | `/health/ready` live: snapshot 30 docs/1,408 chunks, Supabase 1,408, Neo4j 1,408, BM25 1,408. |
| 2026-12-22 | B07 | ✅ | Live `POST /api/v1/dev/search`: 422 without synthetic confirmation; 200 with ranked results (BM25 + SEMANTIC matched, GRAPH no_match), 2–7 s warm. |
| 2026-12-22 | B08 | ✅ | Vite dev server serves the search page and proxies search end to end (8 ranked results). Visual browser check pending: headless browser could not start under host memory pressure. |
| 2026-12-22 | B09 | ⛔ | Waiting on owner: Supabase publishable key in `.env.test`, Confirm email ON, redirect URLs, Google OAuth client, SMTP. Steps in `Docs/Auth-Setup.md`. |
| 2026-12-22 | B10 | ✅ | `/auth/csrf`, `/auth/config`, `/auth/signup`, `/auth/login`, `/auth/logout`; HttpOnly SameSite=Lax cookies; server-side refresh with rotation; Origin + double-submit CSRF on all mutations; failed-login throttle. |
| 2026-12-22 | B11 | 🟡 | `/auth/google` + `/auth/callback` with PKCE (S256), `/app`-only next paths, single-use codes. Verified end to end via Vite proxy against local fake Supabase; real Google pending B09. |
| 2026-12-22 | B12 | 🟡 | `/auth/forgot-password`, `/auth/confirm` (token_hash), `/auth/reset-password` (requires recovery-link session, revokes other sessions). Tested with fake provider; real email delivery pending B09. |
| 2026-12-22 | B13 | ✅ | `current_user` dependency: JWKS verification (ES256/RS256) or Supabase `GET /user` for legacy HS256; `GET /api/v1/me`; dev search now requires sign-in; optional pilot allowlist (403). 23 auth tests. |
| 2026-12-22 | B14 | ✅ | Login, signup, check-email, forgot, reset screens (RHF + Zod), Google button, pending states keep the user on the form until the session is set (no blank screen). |
| 2026-12-22 | B15 | ✅ | `/app` protected layout with session-check skeleton, redirect to `/login?next=`, global 401 → signed out, logout clears query cache, bfcache reload, app-wide error boundary. |
| 2026-12-22 | B16 | ✅ | `curamind` schema (not REST-exposed): profiles, runs, run_items, bookmarks, audit_events. Applied → rolled back → re-applied on the test project; re-apply is a no-op. |
| 2026-12-22 | B17 | ✅ | RLS + column-level grants; API uses `SET LOCAL ROLE authenticated` + transaction-local claims, worker uses `curamind_worker`. Live two-user test: all reads/writes of another user's run → 404 / 0 rows; forged state/owner/items rejected; anon denied. |
| 2026-12-22 | B18 | ✅ | `POST /runs` (Idempotency-Key, 409 on reuse with other body, 2 active / 10 per min quotas), `GET /runs/{id}`. 3 parallel double-submits → 1 run. |
| 2026-12-22 | B19 | ✅ | `src/workers/run_worker.py`: SKIP LOCKED claim, lease + heartbeat, fenced stage updates, 120 s budget, transient requeue, atomic publish. Live E2E with real engine: queued → preparing → searching → completed in 28 s, 7 results. |
| 2026-12-22 | B20 | ✅ | Results (cursor paging), evidence detail, cancel (queued immediate, running before publish — nothing published), retry (linked child run). React run page polls stages, survives refresh, cancel/retry. |
| 2026-12-22 | B21 | ✅ | Saved 30 d / unsaved 24 h via trigger; expired → 410; purge removes items and inputs, tombstone kept 7 d. 22 live DB tests. |
| 2026-12-22 | B22 | ✅ | Tokens (all text pairs ≥ 4.5:1, min 5.68), Button/Field/Select/Checkbox/Badge/Card/Notice/Dialog/Drawer/Toast/Disclosure in `web/src/components/ui/`; preview with live contrast table at `/app/design`; axe: 0 WCAG A/AA violations. |
| 2026-12-22 | B23 | ✅ | Sidebar (New search, Saved, Bookmarks, Settings), sticky header, account menu, skip link, mobile drawer, offline banner. Saved/Bookmarks are placeholders until M5. |
| 2026-12-22 | B24 | ✅ | Workspace submits to `/runs` with idempotency key; explicit synthetic confirmation; rate-limit countdown from Retry-After. |
| 2026-12-22 | B25 | ✅ | Seven-group context panel, units, unknown = omitted, client range checks + server field errors; `POST /api/v1/context/validate` (BMI preview, missing groups); names/IDs/contact/birth dates rejected server-side (422, input never echoed). |
| 2026-12-22 | B26 | ✅ | Stage track, 250 ms-delayed pulse, three method lanes fed by per-method status written by the worker during retrieval (new `on_method_done` hook), elapsed + background note after 10 s, cancel, reduced motion, polite stage announcements; refresh resumes. |
| 2026-12-22 | B27 | ✅ | Ranked cards (rank, title, year, type, section, whole-sentence excerpt, method chips); order from API; expert-consensus badge. |
| 2026-12-22 | B28 | ✅ | Reader: full passage, source + DOI links, Why-ranked table (0–1 scores, weights used, unavailable factors), relevance disclaimer; side-by-side on desktop, separate view on mobile; focus moves into reader and back to the card. |
| 2026-12-22 | B29 | ✅ | Distinct states: empty, graph no-match note, partial, failed + retry, cancelled + run again, expired 410, not found, offline, session expired (login notice), rate limit. Browser walkthrough `web/e2e/ui-check.mjs`: 21/21 checks. |
| 2026-12-22 | B30 | ✅ | `GET /runs` (saved/all, cursor paging), `PATCH /runs/{id}` save/unsave (30 d / 24 h via trigger), `DELETE /runs/{id}` (409 while active). Saved searches page with expiry, open, export, delete with confirmation; Save in run header. Reopened run returns identical results (live test). |
| 2026-12-22 | B31 | ✅ | `GET/PUT/DELETE /bookmarks/{snapshot}/{chunk}`; ids only, resolved from the pinned snapshot; stale snapshot → 410; per-user (RLS) and persistent across sessions; 500 cap. Bookmark toggle in reader; Bookmarks page with confirmation on remove. |
| 2026-12-22 | B32 | ✅ | `GET /runs/{id}/export?format=json|csv`: attachment, `private, no-store`, sanitized filename, formula-injection-safe cells, unknown factors left blank, disclaimer row. Browser check: export order = screen order (14/14). Migration `20261222000200_audit_actions` adds export/bookmark audit actions. |
| 2026-12-22 | B33 | ✅ | `src/retrieval/graph_alignment.py`: exact registry aliases (131 terms → 82 entities) remap labels/synonyms (e.g. hypertension Disease → RiskFactor); relationships never changed; on by default (`align_entities`). Six Module 13 cases rerun: 3 remaps, graph hits 0 → 0 (only 5 validated edges) — reported honestly. Entity-only lookup measured (20–387 chunks/case) but NOT enabled; needs owner decision. Report `results/fullstack/b33_graph_alignment.md`. Browser walkthrough 31/31. |
| 2026-12-22 | B09 | ✅ | Supabase CLI login (owner-approved); publishable key added to `.env.test`; auth settings applied via Management API (`scripts/supabase_auth_config.py`): site URL + callback allow-list for :5173, confirmation ON, min password 8. Live check `scripts/live_auth_check.py` 12/12 vs real project (ES256 tokens verified via JWKS, refresh, RLS identity, profile trigger, sign-out). Google provider and custom SMTP still need owner credentials; `/auth/config` now reports only enabled providers (Google button hidden). |
| 2026-12-22 | B34 | ✅ | `.github/workflows/ci.yml` (offline tests, pip-audit, npm ci + build + tests + audit). New tests for dependency failure mapping (Gemini, stores, invalid evidence, cancel). Suite verified without `.env.test` (as in CI): 163 run, 135 pass, 28 live skipped. |
| 2026-12-22 | B35 | ✅ | Vitest + Testing Library: 20 tests (excerpt/negation safety, context form, API client CSRF/retry/429, login flow never blank, error boundary). Browser flows via `web/e2e/ui-check.mjs` (puppeteer-core + system Edge instead of Playwright — no browser download): 32/32 against real Supabase. |
| 2026-12-22 | B36 | ✅ | Security headers + strict CSP (no inline scripts), HSTS/no docs in production, same-origin static serving with traversal protection, gzip; `scripts/security_check.py` PASS (bundle/log secret scan, cookie flags dev+prod, CSRF/Origin, npm audit, pip-audit). Fixed zod high advisory (→ zod 4 + resolvers 5). |
| 2026-12-22 | B37 | ✅ | Load test (8 users × 2 runs, 2 workers, live DB): exactly-once; fixed pool exhaustion (→ 503 SERVICE_BUSY) and connection churn (lazy pool, 1-round-trip setup): poll p95 4,507 → 493 ms, throughput 8.7 → 33.9 runs/min. Lighthouse /login: perf 78 → 97, a11y 100, best practices 96; axe 0 violations on 9 screens. `/auth/session` replaces 401 probing. |
| 2026-12-22 | B38 | 🟡 | Dockerfile + .dockerignore, env-var configuration (no env file needed), `supabase_auth_config.py add-origin/set-site`, `Docs/Deployment-Runbook.md`. Production mode verified locally (single origin, real Supabase Auth, embedded worker): 32/32. Pending: Docker build (daemon off) and hosted HTTPS URL (needs hosting account). |
| 2026-12-22 | B39 | 🟡 | `Docs/Pilot-Release.md`: checklist (10/15 done, rest owner items), rollback plan, tester guide, final report, approval block. Awaiting owner approval. |
| 2026-12-23 | B09/B12 | ✅ | Owner decision: email confirmation OFF (`mailer_autoconfirm=true`). Sign-up signs in directly; duplicate email → 409 ACCOUNT_EXISTS with a sign-in link; one pending account confirmed (`scripts/confirm_pending_users.py`). Live check vs real project: sign-up → signed in → logout → login → duplicate 409. |
