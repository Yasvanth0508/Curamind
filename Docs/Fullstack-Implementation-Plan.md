# CuraMind | Full-stack application blueprint

**Decision record v1.1 · proposed implementation, not deployed. Frontend changed from Next.js to React SPA.** Scope: wrap the existing CAD evidence engine in an authenticated research workspace. Start with synthetic cases and non-commercial academic use. No real patient data, prescribing, diagnoses, uploads or unrestricted public release. Owner approval required to expand these boundaries.

## 1. Product promise and current baseline

A researcher signs in, asks a clinical question with optional structured context, sees which sources contributed, inspects original evidence and ranking factors, then exports the same ranked snapshot. The main screen is a search workspace, not a chatbot generating medical advice.

Module 7A selected 30 documents and 1,408 chunks; Module 12 verified cross-store IDs. Module 13 exported six synthetic cases but all six relationship queries returned zero graph hits. Entity-only probes worked. Four logical relationships are backed by five edges. Two context ablations showed no score change. These are release limitations, not evidence of clinical effectiveness. Never describe the earlier regex benchmark as clinical accuracy.

## 2. Core decisions — keep stable across modules

| ID | Decision | Why / change rule |
|---|---|---|
| D01 | React 19 single-page app with Vite, TypeScript strict, React Router, Tailwind, accessible Radix/shadcn primitives, Lucide icons, TanStack Query | One responsive browser client; no server-side React framework. Generate API types from FastAPI OpenAPI, not hand-maintained parallel contracts. |
| D02 | Same-origin FastAPI backend-for-frontend (BFF) → service layer → Python worker | Keep the existing Python engine. FastAPI owns Supabase session cookies and verifies identity before every API call. No service keys or provider tokens in browser code. |
| D03 | Supabase Auth: Google OAuth and verified email/password; one identity key `auth.users.id` | Account IDs never double as patient IDs. No local password table or custom token issuer. |
| D04 | Supabase Postgres job table and one bounded worker initially; short polling | No Redis, WebSockets or fake progress required. Move to a dedicated queue only after measured contention. |
| D05 | Offline ingestion, online query path strictly read-only on the knowledge base | No corpus rebuild on login, request or deploy. Pin each run to an active snapshot digest; fail readiness on drift. |
| D06 | Reuse query, retrieval, ranking and exporter contracts | Keep 30/30/15/15/10 base weights and existing missing-factor handling. Display effective weights; never interpret scores as probabilities. |
| D07 | Private by default, ephemeral runs, explicit saved history | No shared patient directory. Persistent bookmarks hold references, not copies of clinical notes. |
| D08 | No silent query substitution | A graph miss differs from an outage. Separate entity matches from verified clinical edges; never synthesize an edge. |
| D09 | Versioned, additive migrations and `/api/v1` | Never mutate shared test data during UI development. Document any breaking change, migration, approval and rollback below. |

## 3. Deployment and code boundaries

```mermaid
flowchart LR
 B[React SPA] -->|same-origin HTTPS + cookies| F[FastAPI BFF and API]
 F <-->|PKCE / email| A[Supabase Auth]
 F --> J[(Private jobs and user data)]
 J <--> P[Python worker]
 P -->|minimal synthetic context| G[Gemini]
 P --> S[(Supabase pgvector)]
 P --> L[Trusted BM25 snapshot]
 P --> N[(Neo4j read only)]
 P --> E[Ranked snapshot]
 E --> J
```

Proposed project layout: `web/` Vite React app with `src/routes`, `src/components`, `src/features`, tokens and generated types; `src/api/` routers, auth and transport adapters; `src/services/` orchestration; `src/workers/` run executor; `supabase/migrations/` reviewed SQL; `tests/` service tests; `web/e2e/` browser tests. Keep `scripts/validate_integration.py` as regression harness, not a server. Do not import CLI environment setup or process-wide logging changes into request handlers.

Startup: verify `data/corpus/metadata/active_corpus.json`, eligibility hash, ordered BM25 mapping, trusted index digest, model revision, vector dimension and latest consistency report. Resolve active files via the manifest, never the superseded 1,616-row snapshot. Load the trusted pickle and cached encoder once per worker. Reuse pooled read-only connections. Keep scispaCy extraction in the separate offline environment. CI pins dependencies and model snapshot. Never deserialize a user-supplied index.

## 4. Authentication and authorization

**Browser contract:** React never stores Supabase access or refresh tokens. It calls same-origin FastAPI auth routes; FastAPI uses Supabase Auth with PKCE, keeps the verifier server-side, and stores the session in cookies. Cookies Secure in production, HttpOnly for server-managed sessions, SameSite=Lax, Path=/; refresh only on server, propagate rotated cookies, disable caching on authenticated pages. Verify Origin and CSRF token on cookie-authenticated mutations. No tokens in localStorage, analytics or logs. For API calls FastAPI reads the session cookie and verifies the access token signature with Supabase JWKS, issuer, audience, expiry and subject; on unsupported legacy signing use verified Supabase Auth `getUser`, never decode-only. Reject missing/expired tokens. Derive owner from verified subject only.

| FastAPI BFF auth route | Behaviour |
|---|---|
| POST `/auth/signup` | Email, password, accepted terms version; call signUp, require email confirmation; generic check-inbox response. |
| POST `/auth/login` | signInWithPassword, throttle failures, reject unverified users. |
| POST `/auth/google` | Supabase OAuth with Google, minimal identity scopes, return provider redirect. |
| GET `/auth/callback` | Validate flow state and allowlisted next path; exchange one-time code for session, redirect to workspace. Reject replay. |
| GET `/auth/confirm` | Verify Supabase email token hash and allowed type; redirect to workspace or recovery form. |
| POST `/auth/forgot-password` | Generic response; send reset email with approved redirect. |
| POST `/auth/reset-password` | Require verified recovery session, update password, revoke other sessions. |
| POST `/auth/logout` | Sign out, clear cookies, cancel polling and purge client query caches. |

Configure Google web client with Supabase's exact provider callback `https://<project-ref>.supabase.co/auth/v1/callback`; place client secret only in Supabase provider settings. Configure site URL and exact local/staging/production app callbacks separately. Use production SMTP, expiry and resend limits. Do not auto-link accounts in application code by matching emails. Test provider cancellation, duplicate identity, unverified email, stale link, refresh races and logout/back-button isolation. Restrict pilot access to approved verified accounts, including Google users. No admin role from user-editable metadata.

### React implementation notes

- Run React with `npm run dev` on Vite and proxy `/auth` and `/api` to FastAPI locally. Serve the production `web/dist` from the same origin or a reverse proxy, so session cookies remain first-party.
- Use React Router protected layouts. On load, call `GET /api/v1/me`; redirect to `/login` on 401. Show a route-level skeleton while checking the session.
- Use TanStack Query for API calls, polling and cache invalidation; clear all queries on logout. Use React Hook Form with Zod schemas generated or checked against OpenAPI types.
- No `@supabase/supabase-js` session persistence in the browser for this architecture. Supabase project URL and anon key are not needed in React.
- FS01 creates the Vite React app and FastAPI BFF skeleton; FS03 implements auth routes in FastAPI and React login, callback and reset screens.

## 5. Data design and privacy

Existing `documents`, `evidence_chunks`, `chunk_embeddings` and graph are shared evidence, not user records. Inspect legacy `patient_profiles`, `patient_context`, `clinical_queries`, `retrieval_results`, `evidence_ranking` before reuse; no browser access or assumption of user ownership. Add the following **proposed** private app tables, not a replacement evidence schema:

| Table | Principal fields and constraints |
|---|---|
| profiles | user_id UUID PK → auth.users, display_name, terms_version, created_at |
| runs | id UUID PK, owner_id, snapshot_hash, request_key, request_hash, state, stage, revision, normalized_input, original_input, query_payload, method_status, error_code, attempts, lease_until, created_at, expires_at, saved_at; unique(owner_id,request_key) |
| run_items | owner_id, run_id, chunk_id, document_id, rank, retrieval_scores, methods, ranking_factors, effective_weights, final_score; unique(run_id,chunk_id), unique(run_id,rank), composite owner/run FK |
| bookmarks | owner_id, snapshot_hash, chunk_id, created_at; composite PK |
| audit_events | event_id, owner_id, opaque run_id, action, status, timestamp; no input or evidence content |

Enable RLS with owner checks for both reads and writes; deny anonymous access, revoke direct access to run state and scores, grant only narrowly scoped operations. For direct PostgreSQL use a non-owner, non-BYPASSRLS role and transaction-local verified identity, reset on pool return. Keep worker access separate. Validate two-user isolation for reads, polling, exports, deletes and guessed IDs. Do not assume Supabase service keys enforce RLS. Index owner/time and pending jobs. Store UTC timestamps.

Proposed defaults: unsaved runs expire after 24 hours; saved runs after 30 days, visible expiry and explicit delete. Purge expired inputs and outputs via scheduled retention job. Keep immutable corpus versions while referenced or return `SNAPSHOT_UNAVAILABLE`; never substitute newer text under reused IDs. Generate exports on demand in private temporary storage; expire immediately after delivery. No patient text in URLs, telemetry, error traces, browser persistence or shared caches. Minimize fields sent to Gemini; block direct identifiers and require synthetic-use confirmation. Before any real clinical use require privacy/security review, provider agreements, licensing review, approved retention and independent clinical validation.

## 6. HTTP API reference

FastAPI prefix `/api/v1`, served on the same origin as the React build or through the Vite development proxy. JSON UTF-8, UTC ISO dates, opaque UUID run IDs, cursor pagination (default 20, maximum 50). All routes require verified user except liveness. Readiness is internal. Authentication routes above are FastAPI BFF routes and are not called directly against Supabase from React. Never accept client-selected owners, raw Cypher, database addresses, model keys, weights or storage paths.

| Method and route | Request → response |
|---|---|
| GET `/health/live` | 200 minimal status; no secrets |
| GET `/health/ready` | Internal 200/503 snapshot and dependency readiness |
| GET `/me` / PATCH `/me` | Profile and permissions / allowlisted display name and terms fields |
| POST `/context/validate` | Existing structured context → normalized preview, calculated BMI, missing fields, errors; no persistence |
| POST `/runs` | Required Idempotency-Key, body below → 202, Location and run status. Same owner/key/body returns same run; different body 409. |
| GET `/runs?cursor=&saved=true` | Owner-scoped summaries; no sensitive previews by default |
| GET `/runs/{id}` | Status, stage, revision, method outcomes, warnings, timestamps, polling interval |
| POST `/runs/{id}/cancel` | 202 cooperative cancellation; terminal state returned if already finished |
| POST `/runs/{id}/retry` | New idempotent child run from failed run; never overwrite prior results |
| PATCH `/runs/{id}` | `{ "saved": true }` or false, retention change only |
| DELETE `/runs/{id}` | 204 remove own terminal run and private items, never evidence; active run 409 |
| GET `/runs/{id}/results?cursor=&limit=20` | Ranked items, total, method status, query representations, snapshot and limitations; 409 until ready |
| GET `/runs/{id}/results/{chunk_id}` | Full excerpt, source, section, DOI, methods, factors, missing criteria, evidence provenance; require membership |
| GET `/runs/{id}/export?format=json` | JSON or CSV attachment of ranked snapshot, private no-store, sanitized filename, safe spreadsheet cells |
| GET `/bookmarks` | Owner's saved source references |
| PUT or DELETE `/bookmarks/{snapshot}/{chunk_id}` | Idempotent add/remove; verify accessible evidence and snapshot |

Example request `POST /api/v1/runs` (synthetic):
```json
{"question":"What evidence addresses secondary prevention in CAD?","patient_context":{"medical_history":{"text":"CAD and type 2 diabetes"},"medication_history":{"text":"Aspirin"}},"top_k":10,"synthetic_confirmed":true}
```
Example accepted response (illustrative):
```json
{"run_id":"f4e58f2c-7582-4325-995a-856b2f204cab","state":"queued","stage":"validate","revision":1,"poll_after_ms":1000}
```
Question trimmed, 1–2,000 characters; optional context null means general search. Reuse StructuredPatientContext and seven categories. Limit top_k to 1–20, request size 32 KiB. Responses use existing ExportBundle fields plus a separate presentation envelope for section, DOI, per-method status, actual effective weights and source snapshot. No invented evidence. `run_id` is the user-facing resource; map to a valid runtime query ID, not the legacy numeric DB key.

Errors: `{ "error": { "code":"INVALID_CONTEXT", "message":"Check the highlighted fields", "fields":["demographics.height_cm"], "retryable":false, "request_id":"opaque" } }`. 401 reauthenticate; 403 pilot not authorized; 404 absent or another owner's resource; 409 conflict; 410 expired owned snapshot; 422 validation; 429 rate limit with Retry-After; 503 dependency unavailable. Never return stack traces or echo input.

## 7. End-to-end run lifecycle

1. Validate session, ownership, quota, synthetic consent, question and context. Transactionally enqueue once. Provisional per-user limit: two active jobs, ten submissions per minute.
2. Worker claims via short transaction with SKIP LOCKED and expiring lease. Heartbeat, cap attempts, fence stale workers by lease revision. Do not hold SQL transactions while waiting on Gemini.
3. PatientContextProcessor preserves original and normalized context. Unknown is not negative; calculate BMI only with valid height and weight. General search skips patient fields.
4. QueryProcessor and PatientAwareQueryGenerator return typed keyword, semantic and structured graph inputs. Validate entity labels against the canonical registry. Preserve original request and log any reviewed alias remapping. Never execute model-generated code.
5. HybridRetriever executes semantic, BM25 and graph branches. Status per branch: matched, no_match, unavailable, timed_out. Missing relationships must not become positive claims. An optional separately labelled entity lookup is a future, opt-in experiment, not a silent fallback.
6. Resolve every returned ID against pinned evidence. Deduplicate by chunk ID, preserve method scores and rank via RankingPipeline. Store one complete result snapshot atomically. ResultExporter serves JSON/CSV in stable order.
7. Terminal states: completed, partial (one or more methods failed but valid evidence exists), empty (all succeeded without hits), failed, cancelled. A successful graph search with no hits is not an outage. No fabricated results on failure. Cancellation prevents late publication. Poll at 1 s, back off to 5 s, stop on terminal states; resume after refresh. Provisional Gemini timeout 30 s, one transient retry with jitter; total job budget 120 s. Tune from observed latency.

## 8. Interface and motion specification

**Visual direction:** calm clinical reading environment, not a chat feed. Off-white `#F7F9FC` canvas, white cards, navy `#102A43` text, teal `#006B64` primary actions, amber `#854D0E` warnings. Use Inter or system sans, 16 px body, 24 px page title, 1.5 line height, 8 px spacing grid, 12 px corners. Verify WCAG 2.2 AA contrast, visible focus, keyboard navigation, labelled controls, 44 px touch targets. Never encode a result solely with color.

| Screen | Layout and interaction |
|---|---|
| `/login` | Single focused card, CuraMind wordmark, Google button, divider, email/password, reveal password, forgot link, signup and research-use notice. No misleading diagnostic claims. |
| `/app` | Left rail: New search, Saved searches, Bookmarks, Settings. Main workspace: large question box, example prompts, optional case panel, synthetic confirmation and one primary Search evidence action. |
| Context panel | Seven accordion groups: demographics, symptoms, medical history, medication history, measurements, diagnostics, lifestyle/risk factors. Show unknown defaults, units, inline validation, BMI preview, clear and review controls. Never require all groups. |
| `/app/runs/{id}` | Sticky question header and method badges. Wide ranked list, side-by-side evidence reader on desktop; mobile opens reader as separate view. Cards show title, year, subtype, exact excerpt, rank and method chips. |
| Evidence reader | Original passage and source link first; expandable Why ranked panel with effective weights and unavailable factors. Distinguish expert consensus from formal guideline. Show conflict/uncertainty wording intact. Score is relevance, not medical advice. |
| Saved searches and bookmarks | Private list, dates, expiry, reopen, export, remove. Confirm destructive actions. Account settings include sign-out and retention information. |

**Responsive wireframe**
```text
CuraMind     Research workspace                       Account
New search   [ Ask a CAD evidence question...          ]
Saved        [ Optional context · 2 groups ]  [ Search ]
Bookmarks    Semantic 10    Lexical 10    Graph: no match
             ┌ Ranked evidence ──────┬ Original excerpt ─┐
             │ 01  Title · year      │ Source · DOI      │
             │ Methods · Why ranked  │ Full passage      │
             │ 02  Title · year      │ Save · Export     │
             └───────────────────────┴───────────────────┘
```
Below 768 px collapse navigation and use a full-width reader. Preserve scroll and focus on return. Never truncate negation in an excerpt without exposing the full sentence.

**Loading animation:** after 250 ms show a three-dot teal pulse (900 ms cycle) beside live stage text: Checking context → Preparing search → Searching evidence → Ranking → Ready. Three retrieval lanes update independently from server status. Skeletons reserve card space; no invented percentage, fake citation, ECG animation or simulated clinical monitoring. After 10 s show elapsed time, background continuation and Cancel. At timeout offer Retry without double submission. Reduced-motion mode replaces pulse with static marks. Use aria-busy and polite live announcements on stage changes only. Empty, offline, expired session, partial result and no graph match each have separate wording and recovery actions.

## 9. Delivery modules and acceptance gates

| Module | Depends on | Deliverable and exit test |
|---|---|---|
| FS00 Baseline | — | Freeze active snapshot, verify all stores via Module 12 and reproduce six Module 13 cases; record graph misses before UI work. |
| FS01 Foundation | FS00 | Web/API skeleton, typed OpenAPI client, configuration validation, local isolation, CI and health checks. No production keys in builds. |
| FS02 Design system | FS01 | Tokens, navigation, login, search, result and mobile prototypes with loading/error states; keyboard and reduced-motion checks. |
| FS03 Supabase Auth | FS01–02 | Google and email verification, reset, callback, protected routes, logout. Test expired grants, CSRF and redirect rejection. |
| FS04 Ownership and storage | FS03 | Reviewed migrations, RLS, quotas, expiry, cleanup, two-account access tests, rollback rehearsal. |
| FS05 Python integration | FS00–01 | Extract reusable service from CLI harness; dependency injection, read-only clients, snapshot validation. No test-only paths in deployed services. |
| FS06 Search jobs/API | FS04–05 | Context validation, enqueue, status, cancel, retry, worker leases and failure handling. Double-click creates one job. |
| FS07 Search workspace | FS02, FS06 | General and contextual search, seven groups, review, real progress and resumable polling. Missing facts remain unknown. |
| FS08 Results and explanation | FS07 | Ranked reader, provenance, source links, scores, no-match/partial states. UI order and method sets match Python output. |
| FS09 History and export | FS08 | Save, reopen, bookmark, expire, delete and export both formats. Verify row and source parity, cross-user denial, CSV safety. |
| FS10 Graph compatibility | FS05, FS08 | Evaluate taxonomy errors and sparse edges separately. Test entity-only probe distinct from clinical relationships. No unsupported graph claims. |
| FS11 Quality and security | FS09–10 | Regression, browser, accessibility, privacy, load, dependency-outage and restore tests. Require reproducible evidence and signed release checklist. |
| FS12 Deployment | FS11 | Isolated staging, TLS, migrations, secrets, SMTP, OAuth callbacks, job monitoring, canary, rollback and runbook. Pilot only after review. |

**Recommended first vertical slice:** FS00 → FS01 → FS02/FS03 → FS04/FS05 → FS06 → FS07 → FS08. Demonstrate one signed-in synthetic case from question to original citation before polishing history or deployment. Each module ends with changed files, repeatable tests, known gaps and approval before live configuration changes.

## 10. Release criteria and decision log

- Unit: patient validation, unknown vs negative, BMI, empty question, aliases, score calculation and serialization. Contract: compare generated client schema with OpenAPI, reject extra privileged fields. Integration: mock Gemini and each store outage, retry and expiry. Browser: two accounts, both auth providers, refresh, keyboard, mobile, cancel, full six scenarios, history and export.
- Evidence: every returned ID resolves to pinned content; both exports preserve order, methods and scores. Measure per-method contributions including zeros. Separate topic proxy metrics from expert judgments. A successful request is not proof of medical relevance. No production clinical release on synthetic testing alone.
- Operations: distinct dev/staging/production projects and secrets. HTTPS, restrictive CSP, no wildcard credentialed CORS, dependency scans, redacted logs containing request IDs, timing, counts and error codes only. Monitor queue age, latency, provider failures and graph no-hit rate. Roll back application and snapshot together. Disable submissions on integrity failures.
- Change control: record date, decision ID, reason, affected endpoints, migration, rollback, test evidence and reviewer. Open decisions before public release: hosting/data region, retention approval, consent language, Gemini data handling, licensing and clinical review. Do not silently change retrieval or ranking to improve a demo.

### References

Repository: [DB design](DB-design.md), [integration contracts](Part1-Integration-Contracts.md), [shared contracts](Shared-Contracts.md), [baseline validation](../results/part1/reports/final_system_validation_report.md). Provider references to recheck at implementation: [Supabase Google](https://supabase.com/docs/guides/auth/social-login/auth-google), [email/password](https://supabase.com/docs/guides/auth/passwords), [server-side auth](https://supabase.com/docs/guides/auth/server-side), [RLS](https://supabase.com/docs/guides/database/postgres/row-level-security).

| Date | Decision | Change |
|---|---|---|
| 2026-12-22 | D01, D02 | Replaced Next.js with React + Vite SPA; FastAPI BFF now owns auth cookies. |
| 2026-12-22 | B11 | PKCE verifier stored in an HttpOnly cookie scoped to `/auth` (as Supabase's SSR helper does) instead of process memory, so email links survive API restarts and multiple workers. Never readable by JavaScript; cleared after use. |
| 2026-12-22 | B33 | Graph entity alignment uses only exact aliases from the reviewed extraction terminology; relationship types are never altered. Entity-only graph lookup remains disabled pending owner approval (it would return 20–387 chunks per Module 13 case, i.e. broad topic matches, not relationship evidence). |
| 2026-12-22 | B35 | Browser flow tests use puppeteer-core with the installed Edge instead of Playwright (no browser download; same coverage), plus Vitest component tests. |
| 2026-12-22 | B36/B37 | Session probing moved to `GET /auth/session` (200 with user or null). App DB uses a lazy connection pool with bounded waiting (503 `SERVICE_BUSY`) after load testing. zod upgraded to v4 (security advisory). |
| 2026-12-22 | B38 | Production serves the SPA from FastAPI (one origin, strict CSP); configuration may come from environment variables (container secrets) as well as the env file. |

