<div align="center">

# CuraMind

**Patient-aware clinical evidence retrieval for coronary artery disease**

Ask a clinical question about a patient. CuraMind searches 30 curated cardiology guidelines and trials with
three complementary retrieval methods, ranks every passage transparently and links it to its source and DOI.

![FastAPI](https://img.shields.io/badge/API-FastAPI-0B625E)
![React](https://img.shields.io/badge/Web-React%2019%20%2B%20Vite-0B1B2B)
![Supabase](https://img.shields.io/badge/Data-Supabase%20Postgres%20%2B%20pgvector-0B625E)
![Neo4j](https://img.shields.io/badge/Graph-Neo4j%20Aura-0B1B2B)
![Gemini](https://img.shields.io/badge/Query%20generation-Gemini-0B625E)
![Status](https://img.shields.io/badge/status-research%20pilot-B08A3E)

![CuraMind landing page](Docs/screenshots/landing.png)

</div>

> [!IMPORTANT]
> **Research prototype — not a medical device.** CuraMind retrieves and ranks published evidence. It does not diagnose,
> prescribe or recommend treatment, and relevance scores are not measures of clinical correctness. Use **synthetic cases
> only**; direct identifiers (names, record numbers, contact details, birth dates) are rejected.

---

## Contents

- [Highlights](#highlights)
- [Screenshots](#screenshots)
- [How it works](#how-it-works)
- [Architecture](#architecture)
- [Tech stack](#tech-stack)
- [Getting started](#getting-started)
- [Testing](#testing)
- [Deployment](#deployment)
- [Security and privacy](#security-and-privacy)
- [Repository layout](#repository-layout)
- [Documentation](#documentation)

## Highlights

| | |
|---|---|
| **Patient-centred workspace** | Enter a synthetic patient's context **once** (seven structured groups: demographics, symptoms, history, medication, measurements, diagnostics, lifestyle), then ask any number of questions in chat-style **sessions**. Every question reuses the context automatically. |
| **Hybrid retrieval** | Semantic search (PubMedBERT embeddings in pgvector), lexical BM25 and knowledge-graph traversal (Neo4j) run in parallel; progress is shown per method. |
| **Patient-aware queries** | Gemini rewrites the clinical question into method-specific queries using only the structured, de-identified context. |
| **Transparent ranking** | Five factors — question match, case-context match, graph link, evidence quality, recency — with every score and weight visible in the evidence reader. |
| **Traceable evidence** | Full original passages (excerpts end on whole sentences), section, source link and DOI for every result; expert consensus is labelled apart from formal guidelines. |
| **Save, bookmark, export** | Keep searches for 30 days, bookmark passages, export CSV or JSON in the exact on-screen order. |
| **Built for privacy** | Private `curamind` schema with Row Level Security, HttpOnly cookie sessions with CSRF protection, strict Content Security Policy, short retention and identifier screening. |

## Screenshots

<table>
  <tr>
    <td width="50%"><b>Patients</b> — synthetic cases with their context at a glance<br><img src="Docs/screenshots/patients.png" alt="Patients list"></td>
    <td width="50%"><b>New patient</b> — context entered once, BMI calculated<br><img src="Docs/screenshots/new-patient.png" alt="New patient form"></td>
  </tr>
  <tr>
    <td><b>Patient overview</b> — versioned context and sessions<br><img src="Docs/screenshots/patient-overview.png" alt="Patient overview"></td>
    <td><b>Session</b> — several questions on the same patient context<br><img src="Docs/screenshots/patient-session.png" alt="Patient session"></td>
  </tr>
  <tr>
    <td><b>Ranked results</b> — methods, stage timings and relevance<br><img src="Docs/screenshots/results.png" alt="Ranked results"></td>
    <td><b>Evidence reader</b> — full passage, source, DOI and ranking factors<br><img src="Docs/screenshots/evidence-reader.png" alt="Evidence reader"></td>
  </tr>
  <tr>
    <td><b>Quick search</b> — one-off question with optional case context<br><img src="Docs/screenshots/quick-search-context.png" alt="Quick search with case context"></td>
    <td><b>Sign in</b> — split-screen authentication<br><img src="Docs/screenshots/sign-in.png" alt="Sign in"></td>
  </tr>
  <tr>
    <td><b>Saved searches</b> — 30-day retention, CSV/JSON export<br><img src="Docs/screenshots/saved-searches.png" alt="Saved searches"></td>
    <td><b>Bookmarks</b> — passages kept with their source<br><img src="Docs/screenshots/bookmarks.png" alt="Bookmarks"></td>
  </tr>
</table>

<details>
<summary><b>Mobile</b> and the full landing page</summary>

<p align="center"><img src="Docs/screenshots/mobile.png" alt="Mobile landing page and session" width="560"></p>
<p align="center"><img src="Docs/screenshots/landing-full.png" alt="Full landing page" width="720"></p>

</details>

## How it works

```mermaid
flowchart LR
    Q["Clinical question<br/>+ patient context"] --> G["Patient-aware query generation<br/>(Gemini)"]
    G --> S["Semantic<br/>PubMedBERT + pgvector"]
    G --> B["Lexical<br/>BM25"]
    G --> K["Knowledge graph<br/>Neo4j"]
    S --> D["Merge & deduplicate"]
    B --> D
    K --> D
    D --> R["Rank: 5 transparent factors"]
    R --> E["Ranked, cited passages<br/>+ CSV / JSON export"]
```

1. **Prepare** — the question and the patient's structured context are validated; identifiers are rejected.
2. **Query generation** — Gemini produces a patient-aware query for each retrieval method.
3. **Search** — the three methods run in parallel over the pinned evidence snapshot (30 publications, 1,408 passages).
4. **Merge** — hits are combined; duplicates are merged only when their text genuinely matches (cosine ≥ 0.98 *and* text agreement).
5. **Rank** — `0.30 × question + 0.30 × case context + 0.15 × graph + 0.15 × quality + 0.10 × recency`
   (weights from [`config/ranking.yaml`](config/ranking.yaml); missing factors are redistributed and shown as such).
6. **Publish** — results are stored for the owner only and shown with full provenance.

## Architecture

```mermaid
flowchart TB
    subgraph Browser
      UI["React 19 SPA<br/>Vite · Tailwind v4 · TanStack Query"]
    end
    subgraph "CuraMind server (one origin)"
      API["FastAPI BFF<br/>/auth · /api/v1"]
      W["Run worker<br/>leases queued runs"]
      ENG["Search engine<br/>PubMedBERT · BM25 · ranking"]
    end
    subgraph "Managed services"
      SA["Supabase Auth"]
      PG[("Supabase Postgres<br/>public: evidence + pgvector<br/>curamind: app data + RLS")]
      NEO[("Neo4j Aura<br/>knowledge graph")]
      GEM["Gemini API"]
    end
    UI -- "HttpOnly cookie + CSRF" --> API
    API --> SA
    API -- "SET LOCAL ROLE authenticated" --> PG
    W -- "role curamind_worker" --> PG
    W --> ENG
    ENG --> PG
    ENG --> NEO
    ENG --> GEM
```

**Asynchronous runs.** Creating a search returns `202 Accepted` immediately (idempotent via `Idempotency-Key`). A worker
leases the run, records each stage with timestamps and per-method status, and publishes results atomically. The UI polls
the run and shows real progress; runs can be cancelled or retried.

**Data model** (private `curamind` schema, Row Level Security on every table):

```
clinician ─┬─ patients (label + structured context, versioned)
           │    └─ sessions (chats)
           │         └─ runs (questions; context snapshot per run)
           │              └─ run_items (ranked evidence)
           ├─ runs without a session (quick search)
           ├─ bookmarks
           └─ audit_events (identifiers and outcomes only)
```

Each run keeps a snapshot of the context it used, so editing a patient never changes earlier answers. Retention: quick
searches 24 hours (30 days when saved); questions in a session 30 days; patients and sessions until deleted.
See [Patient sessions architecture](Docs/Patient-Sessions-Architecture.md).

## Tech stack

| Layer | Technology |
|---|---|
| Web | React 19, React Router 7, TanStack Query, Tailwind CSS v4, React Hook Form + Zod, Lucide icons, Inter + Source Serif 4 (self-hosted) |
| API | FastAPI, Pydantic v2, Uvicorn, OpenAPI-generated TypeScript types |
| Retrieval | sentence-transformers (`pritamdeka/S-PubMedBert-MS-MARCO`, 768-d), pgvector HNSW, rank-bm25, Neo4j |
| Query generation | Google Gemini (`gemini-3.1-flash-lite`) |
| Data | Supabase Postgres (evidence + private app schema), Supabase Auth (email; Google OAuth ready) |
| Quality | `unittest`, Vitest + Testing Library, Puppeteer + axe-core end-to-end and accessibility checks, Lighthouse |
| Delivery | Multi-stage Dockerfile (web build + Python runtime), GitHub Actions CI |

## Getting started

### Prerequisites

- Windows, macOS or Linux with **Python 3.13** and **Node.js 22**
- A Supabase project (Postgres + Auth), a Neo4j Aura instance and a Gemini API key, populated with the evidence corpus
  (see [Runs setup](Docs/Runs-Setup.md) and [Storage design](Docs/DB-design.md))

### 1. Install

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
cd web; npm ci; cd ..
```

### 2. Configure

```powershell
Copy-Item .env.test.example .env.test    # stays local and git-ignored
```

| Variables | Purpose |
|---|---|
| `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_TEST_PROJECT_REF` | Supabase Auth |
| `SUPABASE_DB_URL` (or `DATABASE_URL` / `POSTGRES_*`) | Postgres connection (pooler) |
| `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD`, `NEO4J_DATABASE` | Knowledge graph |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | Patient-aware query generation |
| `CURAMIND_ENV=test`, `CURAMIND_TEST_SUPABASE_CONFIRMED`, `CURAMIND_TEST_NEO4J_CONFIRMED` | Explicit confirmation of the target services |
| `CURAMIND_APP_ORIGIN`, `CURAMIND_EMBEDDED_WORKER`, `CURAMIND_PILOT_EMAILS` (optional) | Origin for cookies/CSRF, worker mode, sign-in allow-list |

Never place the Supabase secret / service-role key in the app environment.

### 3. Prepare the database

```powershell
.\.venv\Scripts\python.exe scripts\apply_app_migrations.py --status
.\.venv\Scripts\python.exe scripts\apply_app_migrations.py --apply      # every migration has a rollback
.\.venv\Scripts\python.exe scripts\supabase_auth_config.py apply-local  # auth URLs for local use
```

### 4. Run

```powershell
.\start-local.ps1      # builds the web app if needed, serves app + API + worker on http://localhost:5173
.\stop-local.ps1
```

For frontend development with hot reload, run the API on port 8000
(`.\.venv\Scripts\python.exe -m uvicorn src.api.main:app --port 8000`) and `npm run dev` in `web/`.

## Testing

```powershell
.\.venv\Scripts\python.exe -m unittest discover tests        # backend (offline)
$env:CURAMIND_LIVE_DB_TESTS = '1'                            # + live RLS / worker / patient tests (stop the local server first)
cd web; npm run ci                                           # API contract check, type check, build, Vitest
node e2e/public-check.mjs                                    # public pages: axe, CSP, hero, keyboard
node e2e/ui-check.mjs                                        # signed-in walkthrough (E2E_EMAIL / E2E_PASSWORD)
```

| Suite | Coverage | Result |
|---|---|---|
| Backend | 175 tests, incl. 37 live against the Supabase test project (RLS isolation, idempotency, worker, retention, patients and sessions) | ✅ pass |
| Frontend | 32 Vitest tests (forms, context mapping, excerpts, progress, landing) | ✅ pass |
| Public e2e | Landing, privacy, terms, 404, sign-in at desktop and mobile — axe WCAG 2.2 AA, no CSP violations | ✅ 35/35 |
| Signed-in e2e | Sign-in, quick search, context validation, progress, results, reader, bookmarks, saved searches, patient → session → questions, sign-out | ✅ 46/46 |

Temporary accounts for e2e runs: `python scripts/staging_test_user.py create|remove`.

## Deployment

One container serves the web app, the API and the worker from a single HTTPS origin; Supabase, Neo4j Aura and Gemini
remain managed services.

```bash
docker build -t curamind:0.1.0 .
docker run --env-file curamind.env -p 8000:8000 curamind:0.1.0
```

The runtime needs about **2 GB RAM** (PyTorch + the 420 MB embedding model). A static frontend host such as Vercel can
serve the web app and proxy `/api` and `/auth` to the container. See the [Deployment runbook](Docs/Deployment-Runbook.md)
and [Pilot release checklist](Docs/Pilot-Release.md).

## Security and privacy

- **Isolation** — app data lives in the private `curamind` schema (not exposed through the Supabase REST API). Every
  request runs as the verified user with Row Level Security; the worker uses a dedicated least-privilege role.
- **Sessions** — HttpOnly, Secure, SameSite cookies; double-submit CSRF token plus Origin checks on every mutation.
- **Browser hardening** — strict Content Security Policy (no inline scripts, self-hosted fonts and images), HSTS,
  `X-Content-Type-Options`, frame denial and a restrictive Permissions-Policy.
- **Data minimisation** — synthetic cases only, identifier screening on context and case labels, short retention with
  automatic purge, audit events without question or patient text.
- **Supply chain** — evidence snapshot pinned and verified at start-up; secrets only from the environment.

## Repository layout

```
src/
  api/             FastAPI app: auth, runs, patients & sessions, context, security headers, static web serving
  services/        App database (RLS), runs, patients, bookmarks, exports, search service
  workers/         Background run worker
  retrieval/       Semantic, BM25 and graph retrievers, hybrid orchestration
  ranking/         Deduplication and five-factor ranking
  query_processing/ Patient-aware query generation (Gemini)
  knowledge_base/  Embeddings, BM25 index, graph construction and loaders
web/               React app (src/), e2e checks (e2e/), design tools (tools/)
supabase/          App migrations, rollbacks and maintenance scripts
config/            Settings, retrieval and ranking configuration
scripts/           Corpus pipeline, migrations, local server, test-account and audit tools
tests/             Backend unit and live tests
Docs/              Architecture, contracts, setup, deployment and design documents
```

## Documentation

| Topic | Document |
|---|---|
| Patients → sessions → queries | [Patient-Sessions-Architecture.md](Docs/Patient-Sessions-Architecture.md) |
| Full-stack plan and build status | [Fullstack-Implementation-Plan.md](Docs/Fullstack-Implementation-Plan.md) · [Fullstack-Build-Tracker.md](Docs/Fullstack-Build-Tracker.md) |
| Retrieval pipeline and scoring | [Module-Wise-Split.md](Docs/Module-Wise-Split.md) |
| Data contracts | [Shared-Contracts.md](Docs/Shared-Contracts.md) |
| Storage design | [DB-design.md](Docs/DB-design.md) |
| Authentication setup | [Auth-Setup.md](Docs/Auth-Setup.md) |
| Runs and worker setup | [Runs-Setup.md](Docs/Runs-Setup.md) |
| Deployment and pilot release | [Deployment-Runbook.md](Docs/Deployment-Runbook.md) · [Pilot-Release.md](Docs/Pilot-Release.md) |
| UI design system | [UI-Redesign-Plan.md](Docs/UI-Redesign-Plan.md) |
| Evidence corpus | [Part1-Selected-Documents.md](Docs/Part1-Selected-Documents.md) |
| Repository map | [Folder-Structure.md](Docs/Folder-Structure.md) |

## Acknowledgements

- Evidence: 30 publicly available coronary artery disease guidelines, trials and reviews; each passage links to its original
  source and DOI. The processed full-text corpus is not redistributed in this repository.
- Embedding model: [`pritamdeka/S-PubMedBert-MS-MARCO`](https://huggingface.co/pritamdeka/S-PubMedBert-MS-MARCO).
- Landing-page photo: Antoni Shkraba / [Pexels](https://www.pexels.com/photo/a-woman-wearing-a-stethoscope-6749773/) (Pexels License).

## License

No license has been chosen yet; all rights reserved by the author until one is added.
