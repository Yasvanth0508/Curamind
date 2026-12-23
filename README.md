# CuraMind

**Patient-aware retrieval and ranking of coronary artery disease (CAD) evidence**

CuraMind is a Python research project. **Part 2** operates on prepared documents and evidence chunks. It uses patient context to reformulate a question, searches three complementary stores, consolidates hits and exports ranked evidence. The supplied functional corpus is fictional: [10 documents, 25 chunks, four profiles and eight questions](data/test/README.md).

> **Boundary:** Evidence retrieval only. Not an autonomous diagnosis, prescription or treatment recommendation system. Synthetic results do not establish clinical accuracy. Never enter real patient information or credentials into a question or profile.

**Part 1 is planned, not implemented.** Collection, extraction, preprocessing, section detection and initial chunking are not available. The exchange contracts are not a document-processing pipeline.

## Where to start

| Need | Reference |
|---|---|
| Locate code, tests and generated data | [Repository map](Docs/Folder-Structure.md) |
| Understand the pipeline, algorithms and score calculation | [Module guide and diagram](Docs/Module-Wise-Split.md) |
| Prepare a valid patient or inspect result fields | [Contracts and examples](Docs/Shared-Contracts.md) |
| Understand relational tables, graph links and index alignment | [Storage design](Docs/DB-design.md) |
| Check delivered vs pending work | [Implementation status](Docs/Implementation-plam.md) · [Documentation audit](Docs/Codebase-Documentation-Alignment-Report.md) |

## Local setup and offline checks

Use Git and Python. The recorded Windows test environment used Python 3.13.7. Prefer that version for this workflow; model-cache checks use `hashlib.file_digest` (Python 3.11+). Other platforms and a clean installation are **UNVERIFIED**. From the repository root in PowerShell:

```powershell
# Create only if missing. Do not replace an existing project environment.
if (!(Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scripts/validate_test_dataset.py
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

The validator checks local synthetic files. Unit tests use fixtures, temporary artifacts and test doubles; they do not prove hosted services are reachable. The complete unit suite includes disposable index-building tests. For an existing POSIX virtual environment, the corresponding interpreter is `.venv/bin/python`.

The [runtime manifest](requirements.txt) specifies minimums, not a lockfile: Pydantic, PyYAML, python-dotenv, Google GenAI, psycopg2-binary, neo4j, rank-bm25, NumPy, scikit-learn, sentence-transformers and packaging. [Optional dependencies](requirements-optional.txt) concern the spaCy/SciSpaCy hook. Rule-based extraction is the default; installing SciSpaCy alone does not install a model or replace the rule engine.

## Live synthetic testing prerequisites

A clean checkout is **not** a provisioned environment. The [repository map](Docs/Folder-Structure.md) identifies local-only scripts. Check that they and the existing trusted artifacts are present first. Never load an untrusted pickle.

```powershell
if (!(Test-Path .env.test)) { Copy-Item .env.test.example .env.test }
git check-ignore .env.test
```

Keep the file local, ignored and untracked. Do not commit credentials. Separate generic library defaults (`.env.example` / `.env`) from the following test settings. The manual and audit workflows expect an already populated dedicated test environment, not the production defaults.

| Requirement | What the test path checks |
|---|---|
| Environment | `CURAMIND_ENV=test`. Use `CURAMIND_TEST_SUPABASE_CONFIRMED=true` and `CURAMIND_TEST_NEO4J_CONFIRMED=true` **only after** verifying both dedicated targets. |
| Supabase PostgreSQL | `SUPABASE_TEST_PROJECT_REF`; authenticated Supabase CLI (`.venv/Scripts/supabase.exe` on Windows or `supabase` on PATH elsewhere) checks `curamind-part2-test` and health. Supply `SUPABASE_DB_URL` or `DATABASE_URL`, or separate `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_SSLMODE`. Use database credentials, not an API key. See [TLS and port checks](Docs/DB-design.md). |
| Neo4j Aura | `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD`, `NEO4J_DATABASE`. The runners require the confirmed encrypted Aura fingerprint, not an arbitrary local instance. |
| Gemini | `GEMINI_API_KEY` and matching `GEMINI_MODEL` or the YAML default `gemini-3.1-flash-lite`. Configuration readiness does not prove access, quota or successful generation. |
| Files | Existing test index and matching mapping, pinned `pritamdeka/S-PubMedBert-MS-MARCO` cache in `models/huggingface/`, and the fixture files. Consistency checks also read Batch 2.2 and 2.3 result reports for trusted fingerprints. These outputs are not provisioned by pip. |

`config/settings.yaml` controls model, connection, logging and export defaults. `config/retrieval.test.yaml` overrides the **index paths**; it does not select safe database credentials by itself. `config/ranking.yaml` supplies the active scoring rules. The manual and audit runners use repository-relative constants, not universal overrides from `TEST_DATA_DIR`, `TEST_STORAGE_DIR` or `TEST_RESULTS_DIR`.

## Running Part 2 in this working tree

Choose one command. Do not run initialization or population scripts just to test retrieval.

```powershell
# Interactive, confirmation before each stage. Stage 1 checks live services.
.\.venv\Scripts\python.exe scripts/manual_functional_test.py
# Selected unit checks and live read-only infrastructure checks; no Gemini generation.
.\.venv\Scripts\python.exe -B -X utf8 scripts/audit_part2.py --preflight
# Three fresh Gemini scenarios, individual and hybrid retrieval, ranking, exports and controls.
.\.venv\Scripts\python.exe -B -X utf8 scripts/audit_part2.py
```

**Manual:** choose stages 1–4, repeat 5 for individual methods, then 6–10. `q` pauses. Append `--resume` followed by the printed session directory name. Recheck the environment; after a restart, review deduplication again before ranking. `results/test/manual_runs/` contains local checkpoints, stage attempts, a log and a summary. A generated query can be reused without another API request.

**Audit:** the runner writes under `results/test/end_to_end/` and checks the existing stores. Inspect `audit.json` inside the new run, not only the shell exit code. Preflight does not execute inference. The live run sends sanitized synthetic context and the question to Gemini and may consume quota. It does not regenerate the separately authored historical reports or run every standalone batch script. The exporter needs hard-link support and rejects existing destinations.

**Limits:** No deployed production service or automated patient/result persistence is established. Local outputs can contain synthetic context and query text even after temporary query files are removed. Structured identifier filtering is not free-text anonymization. Retrieval scores are not probabilities. No gold relevance labels, clinical evaluation or validated treatment decisions are provided.


## Module 13 — synthetic integration validation

Run scripts/validate_integration.py with configured test services. Completed case audits are reused.
