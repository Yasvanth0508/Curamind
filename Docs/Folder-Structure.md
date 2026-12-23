# CuraMind repository map

Snapshot of project files in this working tree, not a proposed layout. Paths are relative to the repository root. `(local)` means present here but not tracked at the audit baseline. The new audit report is included. A fresh clone of the baseline does not contain all of these files. Git internals, third-party packages, caches, private configuration, logs, generated result contents and provider state are not distributable source.

## Files

```text
.env.example
.env.test.example
.gitignore
Docs/Codebase-Documentation-Alignment-Report.md  (local)
Docs/DB-design.md
Docs/Folder-Structure.md
Docs/Implementation-plam.md
Docs/Module-Wise-Split.md
Docs/Shared-Contracts.md
README.md
config/ranking.yaml
config/retrieval.test.yaml
config/retrieval.yaml
config/settings.yaml
data/sample/sample_chunks.jsonl
data/sample/sample_documents.json
data/sample/sample_patient.json
data/sample/sample_queries.json
data/sample/sample_ranked_evidence.json
data/sample/sample_retrieval_results.json
data/test/README.md
data/test/synthetic_chunks.jsonl
data/test/synthetic_documents.json
data/test/synthetic_patients.json
data/test/synthetic_queries.json
requirements-optional.txt
requirements.txt
scripts/audit_part2.py  (local)
scripts/build_bm25_test_index.py
scripts/initialize_test_databases.py
scripts/manual_functional_test.py  (local)
scripts/populate_neo4j_test_graph.py
scripts/populate_pgvector_test_data.py
scripts/populate_supabase_test_data.py
scripts/test_bm25_retrieval.py
scripts/test_evidence_deduplication.py
scripts/test_evidence_ranking.py  (local)
scripts/test_graph_retrieval.py
scripts/test_hybrid_retrieval.py
scripts/test_patient_aware_query_generation.py
scripts/test_result_export.py  (local)
scripts/test_semantic_retrieval.py
scripts/validate_test_dataset.py
scripts/verify_knowledge_base_consistency.py
scripts/verify_test_infrastructure.py
src/__init__.py
src/contracts.py
src/knowledge_base/__init__.py
src/knowledge_base/bm25_builder.py
src/knowledge_base/database_loader.py
src/knowledge_base/embedding_generator.py
src/knowledge_base/entity_extractor.py
src/knowledge_base/graph_builder.py
src/knowledge_base/knowledge_base_pipeline.py
src/knowledge_base/relationship_extractor.py
src/logging_config.py
src/output/__init__.py
src/output/result_exporter.py
src/patient_context/__init__.py
src/patient_context/context_processor.py
src/patient_context/patient_loader.py
src/query_processing/__init__.py
src/query_processing/patient_aware_query_generator.py
src/query_processing/query_processor.py
src/ranking/__init__.py
src/ranking/evidence_deduplicator.py
src/ranking/ranking_pipeline.py
src/ranking/relevance_scorer.py
src/retrieval/__init__.py
src/retrieval/bm25_retriever.py
src/retrieval/graph_retriever.py
src/retrieval/hybrid_retriever.py
src/retrieval/semantic_retriever.py
storage/knowledge_graph/graph_schema.cypher
storage/postgres/schema.sql
storage/test/bm25/bm25_index.pkl  (local)
storage/test/bm25/chunk_mapping.json  (local)
tests/test_contracts.py
tests/test_deduplication.py
tests/test_knowledge_base_infra.py
tests/test_part2_foundation.py
tests/test_query_processing.py
tests/test_ranking.py
tests/test_retrieval.py
```

## How to navigate

- `Docs/` — schema, interfaces, module behavior, implementation progress and audit. The historical spelling `Implementation-plam.md` is intentional for link compatibility.
- `src/contracts.py` — Pydantic exchange, validation and configuration models. `src/logging_config.py` — logger setup. Package initializers are not an application entry point. See the [module guide](Module-Wise-Split.md) for each implementation class.
- `config/` — shared defaults, normal/test retrieval paths and deduplication/ranking settings. Read [setup](../README.md) before using any script with a remote target.
- `data/sample/` — contract and unit-test examples. The profile/contexts bundle is **not** an input for the seven-section loader. `data/test/` — [synthetic functional fixtures](../data/test/README.md). `data/raw/` and `data/processed/` are empty placeholders here, not Part 1 implementations.
- `storage/` — DDL and local test BM25 files. The default non-test BM25 paths are configured, not present in this snapshot. Ignore rules for default mappings do not automatically cover the untracked test mapping.
- `tests/` — unittest modules covering foundation, contracts, query processing, knowledge-base adapters, retrieval, deduplication and ranking. Not every test is live. `scripts/test_*.py` are separately invoked functional checks, not a single offline suite.

## Script responsibilities and side effects

| Entry point under `scripts/` | Purpose |
|---|---|
| `validate_test_dataset.py` | Local fixture contracts, IDs, joins and coverage. |
| `initialize_test_databases.py` | **Writes** schema objects on confirmed targets. Not an environment check. |
| `verify_test_infrastructure.py` | Read-only schema and pre-population checks; expects empty stores, so not a post-population verdict. |
| `populate_supabase_test_data.py`, `populate_pgvector_test_data.py` | **Write** corpus records and vectors respectively. The vector program can download weights. |
| `build_bm25_test_index.py`, `populate_neo4j_test_graph.py` | **Write** test artifacts or graph; staged test population, not query execution. |
| `verify_knowledge_base_consistency.py` | Read-only post-population checks across PostgreSQL, pgvector, test BM25 and Aura. |
| `test_bm25_retrieval.py`, `test_semantic_retrieval.py`, `test_graph_retrieval.py` | Individual functional checks with live services and edge cases. |
| `test_patient_aware_query_generation.py`, `test_hybrid_retrieval.py` | Live Gemini generation vs hybrid tests that reuse saved generation outputs. |
| `test_evidence_deduplication.py` | Reads synthetic vectors; uses local embeddings for extra in-memory cases and saved hybrid output. |
| `test_evidence_ranking.py`, `test_result_export.py` | Offline ranking checks and file round trips. |
| `manual_functional_test.py`, `audit_part2.py` | Interactive session vs automated synthetic integration runs. Both need local prerequisites. |

## Generated and local locations

- `results/test/` currently contains: `bm25/`, `deduplication/`, `end_to_end/`, `exports/`, `graph/`, `hybrid_retrieval/`, `manual_runs/`, `query_generation/`, `ranking/`, `reports/`, `semantic/`. These are local records, not code or guaranteed checkout contents.
- `.venv/`, `models/huggingface/`, `logs/` and `supabase/.temp/` are environment-specific. Do not publish local credentials, provider metadata, model files, logs or session checkpoints. The generic exporter default is `results/ranked_evidence/`, not a test destination.
- No implemented collection, preprocessing or dedicated evaluation package was found. See [phase status](Implementation-plam.md).


## Module 13 — synthetic integration validation

results/part1/module13 contains synthetic audits and paired exports. Reports are in results/part1/reports.
