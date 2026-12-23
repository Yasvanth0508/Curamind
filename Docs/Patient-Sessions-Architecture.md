# Patient-centred workspace (patients → sessions → queries)

A clinician enters a synthetic patient's structured context **once**, then asks any number of questions
about that patient, grouped into sessions (chats). Quick search without a patient remains available.

```
clinician (auth.users)
 └── patient            curamind.patients   label + structured context (versioned)
      └── session       curamind.sessions   one conversation about the patient
           └── query    curamind.runs       question → ranked evidence (run_items)
```

## Database (`supabase/migrations/20261224000400_patients_sessions.sql`)

| Table / column | Purpose |
|---|---|
| `patients(id, owner_id, label, context jsonb, context_version, created_at, updated_at)` | Case label (≤ 80 chars, screened for identifiers) and the `StructuredPatientContext` |
| `sessions(id, owner_id, patient_id, title, created_at, updated_at)` | Chat under a patient; untitled sessions take their first question as title |
| `runs.session_id`, `runs.patient_id`, `runs.context_version` | Links a query to its session; `patient_id` is set by trigger `bind_session_run` |

* **Context snapshot:** each run stores the context it used in `original_input.patient_context`, so the search
  worker is unchanged and earlier answers stay reproducible after the patient is edited (`context_version` + 1).
* **Retention:** patients and sessions persist until deleted; queries in a session are kept 30 days (quick searches
  keep 24 h, or 30 d when saved). Deleting a patient cascades to its sessions, runs and results; it is refused
  (409) while a search is still running.
* **Security:** owner-only RLS policies and column-level grants, same model as runs; audit events
  `patient.create|update|delete`, `session.create|delete` (identifiers only). Rollback:
  `supabase/rollback/20261224000400_patients_sessions.down.sql`.

## API (`src/api/patients_routes.py`, `src/services/patients.py`)

| Method | Path | |
|---|---|---|
| GET / POST | `/api/v1/patients` | list (by latest activity) / create (`label`, `patient_context`, `synthetic_confirmed`) |
| GET / PATCH / DELETE | `/api/v1/patients/{id}` | read / edit label or context / delete |
| GET / POST | `/api/v1/patients/{id}/sessions` | list / start a session |
| GET / PATCH / DELETE | `/api/v1/sessions/{id}` | session + patient + queries (top-3 preview each) / rename / delete |
| POST | `/api/v1/runs` with `session_id` | ask in a session; the server applies the patient's current context (`patient_context` must be omitted) |

## Frontend (`web/src/pages/PatientPages.tsx`)

* `/app` — **Patients** (home): list with context chips, session count, last activity.
* `/app/patients/new` — case label + the seven context groups + synthetic confirmation.
* `/app/patients/:id` — context summary, edit, sessions list, *New session*.
* `/app/patients/:id/sessions/:sid` — chat: question bubbles, answers with top-3 passages and *Open results*,
  composer (Enter to send); patient context pinned on the right; flags answers made with an earlier context version.
* `/app/search` — Quick search (no patient). Results pages link back to their session.

## Tests

`tests/test_patients_live.py` (context reuse, worker receives the patient context, versioning, RLS isolation,
label screening, delete cascade, retention) · `web/e2e/ui-check.mjs` patient → session → two questions → results → back.
