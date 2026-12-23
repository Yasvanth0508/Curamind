# CuraMind pilot release pack (B39)

**Status: ready for owner review — not yet approved.** Pilot scope: research use with **synthetic cases only**,
approved testers, Supabase/Neo4j **test** projects. CuraMind retrieves and ranks published evidence; it does not
diagnose, recommend treatment or replace clinical judgement.

## 1. Release checklist

| # | Item | Evidence | Status |
|---|---|---|---|
| 1 | Backend tests pass (offline, mocked Gemini/Supabase/Neo4j failures) | `python -m unittest discover tests` → 163 run, 135 pass, 28 live skipped | ✅ |
| 2 | Live database tests (RLS two-user isolation, worker, retention, history, bookmarks, export) | `CURAMIND_LIVE_DB_TESTS=1 … tests.test_runs_live` → 28/28 | ✅ |
| 3 | Live auth against the real Supabase project | `scripts/live_auth_check.py` → 12/12 | ✅ |
| 4 | Frontend type check, API contract check, component tests, build | `npm run ci` → 20/20 tests | ✅ |
| 5 | Browser walkthrough in production mode (single origin, strict CSP, real Supabase Auth) | `web/e2e/ui-check.mjs` → 32/32, 0 CSP violations, 0 axe violations | ✅ |
| 6 | Security checklist (secrets in bundle/logs, cookies, headers, CSRF/Origin, dependency audits) | `results/fullstack/security_report.md` → PASS, 0 high/medium | ✅ |
| 7 | Performance and accessibility targets | `results/fullstack/performance_report.md` → all met; Lighthouse 97/100/96 | ✅ |
| 8 | Graph alignment rerun of six Module 13 cases, reported honestly | `results/fullstack/b33_graph_alignment.md` | ✅ |
| 9 | Migrations apply and roll back cleanly | `scripts/apply_app_migrations.py` (2 migrations) | ✅ |
| 10 | Container image builds | `Dockerfile` written; build not run (Docker daemon off, memory) | ⏳ owner |
| 11 | Hosted staging URL with HTTPS, smoke test 32/32 | needs hosting account (`Docs/Deployment-Runbook.md`) | ⏳ owner |
| 12 | Custom SMTP for confirmation/reset emails | Supabase built-in mailer limited to ~2/hour | ⏳ owner |
| 13 | Google sign-in (optional) | needs OAuth client ID/secret; button hidden until enabled | ⏳ owner |
| 14 | Pilot allowlist set (`CURAMIND_PILOT_EMAILS`) | recommended | ⏳ owner |
| 15 | Owner approval of scope, data handling and limitations below | — | ⏳ owner |

## 2. Rollback plan

See `Docs/Deployment-Runbook.md` §8: redeploy the previous image tag; schema changes are additive; full app-data
rollback (`apply_app_migrations.py --rollback --yes`) only as a last resort; restore Supabase site URL with
`supabase_auth_config.py set-site`. Pilot data is synthetic and retained ≤ 30 days, so no data recovery is required.

## 3. User guide (for pilot testers)

1. **Sign in** at the pilot URL with the email account you were invited with (confirm your email first). If your
   session ends, you are returned to the sign-in page and brought back afterwards.
2. **Ask a question** about coronary artery disease evidence. Tick the box confirming the case is **synthetic**.
3. **Add case context (optional)** in seven groups. Leave anything unknown blank — blank is never treated as "no".
   Never enter names, record numbers, contact details or dates of birth (they are rejected).
4. **Watch progress**: Checking context → Preparing search → Searching evidence → Ranking → Ready, with a lane for
   each retrieval method. Searches usually take 5–40 s; you can leave the page and come back via the link.
5. **Read results**: passages are ranked by **relevance to your question**, not by clinical correctness. Open a
   result for the full passage, source, DOI and "Why was this ranked here?". Expert-consensus papers are labelled.
6. **Save, bookmark, export**: Save keeps a search for 30 days (otherwise 24 hours). Bookmark passages you want to
   keep. Export CSV/JSON in the on-screen order. Delete searches you no longer need.
7. **Graph method**: "Graph: no match" is normal for most questions — the knowledge graph has few validated
   relationships so far. It is not an error.
8. **Problems**: note the time and the reference code shown in error messages (e.g. `ref 1a2b3c4d`) and report it.

## 4. Final report (Full-stack M1–M6)

| Milestone | Outcome |
|---|---|
| M1 Engine on the web | FastAPI service around the existing engine; React app; typed API client generated from OpenAPI |
| M2 Secure login | Supabase Auth via BFF: HttpOnly cookies, CSRF + Origin checks, PKCE, refresh, reset; live against the real project; Google pending credentials |
| M3 Real searches | Private `curamind` schema with RLS; idempotent run API; SKIP LOCKED worker with leases, cancel, retry, budgets; retention 24 h / 30 days |
| M4 Polished UI | Design system (AA contrast), app shell, context form with BMI preview, live progress lanes, evidence reader, all error states |
| M5 Complete app | Saved searches, bookmarks, spreadsheet-safe exports, graph entity alignment (honest 0 → 0) |
| M6 Release | CI workflow, 20 component tests, security checklist PASS, load test + 2 pool fixes, Lighthouse 97/100, container + runbook |

**Known limitations (to accept before the pilot)**

- Graph retrieval rarely contributes: only 5 validated clinical relationships exist; entity-only lookup is off pending a decision.
- Corpus is 30 curated publications (1,408 passages); answers outside that scope return few or no results.
- Search latency is dominated by Gemini query generation (observed 4–34 s).
- A copied access token stays valid until expiry (1 h) because it is verified locally; logout revokes the refresh token.
- Not validated for clinical use; requires privacy/security review, provider agreements and independent clinical
  validation before any real patient data.

## 5. Approval

| Role | Name | Decision | Date |
|---|---|---|---|
| Project owner | | ☐ Approve synthetic-data pilot ☐ Changes needed | |
