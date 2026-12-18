# CURAMIND – SHARED DATA CONTRACTS AND MODULE INTERFACES

This document defines the canonical Phase 3 data contracts, naming conventions, module boundaries, and storage alignment rules shared between **Part 1 (Data Processing)** and **Part 2 (Retrieval and Ranking)**. Executable Pydantic v2 models enforcing these contracts live in [contracts.py](file:///d:/Mini_Project/Curamind/src/contracts.py).

---

## 1. Shared Conventions

| Convention | Specification |
|---|---|
| **Document ID** | `CAD_DOC_XXX` (regex `^CAD_DOC_\d{3,}$`, max 50 chars, e.g. `CAD_DOC_001`) |
| **Chunk ID** | `CAD_DOC_XXX_CHUNK_YYY` (regex `^CAD_DOC_\d{3,}_CHUNK_\d{3,}$`, max 80 chars, e.g. `CAD_DOC_001_CHUNK_001`); must share the parent `document_id` prefix |
| **Patient ID** | Standard UUID v4 (`uuid.UUID`) |
| **Field Naming** | `snake_case` across JSON, JSONL, Pydantic models, and PostgreSQL |
| **Exchange Formats** | `.json` for metadata arrays, patient bundles, queries, retrieval/ranking results; `.jsonl` (one JSON record per line) for bulk preprocessed evidence chunks |
| **Null / Missing Values** | Explicit `null` in JSON (`None` in Python); required fields reject empty or whitespace-only strings |
| **Score Range** | Normalized floating-point values in `[0.0, 1.0]` |
| **Retrieval Methods** | Exact enum strings: `BM25`, `SEMANTIC`, `GRAPH` |
| **Error Handling** | Typed exceptions inheriting from `CuraMindError`: `ContractValidationError`, `IDConsistencyError`, `DataExchangeError`, `StorageAlignmentError` |

---

## 2. Core Data Contracts (Aligned with `DB-design.md`)

### A. Document Metadata (`DocumentMetadata` → `documents`)
- **Required:** `document_id`, `title`, `document_type` (`Clinical Guideline` | `Original Research` | `Systematic Review` | `RCT` | `Clinical Trial`), `source`, `publication_year` (`> 1900`), `source_url` (`http://` or `https://`).
- **Optional:** `doi` (`null` allowed, unique in PostgreSQL), `created_at`.

### B. Evidence Chunk (`EvidenceChunk` → `evidence_chunks`)
- **Required:** `chunk_id`, `document_id`, `content` (also accepts `text` as an input alias during deserialization).
- **Optional Enriched Metadata (JSONL exchange):** `document_type`, `source`, `title`, `section`, `publication_year`, `doi`, `source_url`, `chunk_index` (`>= 0`), `token_count` (`> 0`).

### C. Patient Context (`PatientProfile` + `PatientContext` / Structured 7-Category JSON → `patient_profiles`, `patient_context`)
- **`Demographics`:** Predefined fields `name`, `age` (`0..120`), `gender`, `height_cm` (`> 0`), `weight_kg` (`> 0`), computed `bmi`, plus optional `additional_attributes` key-value pairs (`gender` maps to `patient_profiles.sex`).
- **Remaining Six Categories (`Symptoms`, `Medical History`, `Medication History`, `Clinical Measurements`, `Diagnostic Findings`, `Lifestyle and Risk Factors`):** Each accepts `{ "attributes": { ... } | null, "text": "..." | null }` where both fields are optional and can be provided together or independently.
- **`PatientContext` DB Record:** `patient_id` (UUID), `raw_input` (serialized original JSON payload), `category` (nullable, constrained to the 7 categories), `structured_context` (nullable JSONB), optional `context_id`, `recorded_at`.

### D. Clinical Query & Generated Retrieval Queries (`ClinicalQuery`, `GeneratedQueryPayload`, `QueryIdentifierMapping`)
- **Runtime vs. Database Query Identifier Separation:**
  - **Runtime Query Identifier (`RuntimeQueryId`, e.g. `"QUERY_001"`):** String identifier generated during query processing for temporary storage and module-to-module correlation (`GeneratedQueryPayload`, `QueryProcessingResult`, `HybridRetrievalOutput`, `RankingPipelineOutput`, `ExportBundle`).
  - **Database Query Identifier (`DatabaseQueryId`, strict positive `int` / `BIGSERIAL`):** Numeric PostgreSQL primary key (`clinical_queries.query_id`) and foreign key (`retrieval_results.query_id`, `evidence_ranking.query_id`). String runtime IDs are **never** stored in numeric foreign-key columns or silently coerced to integers.
  - **Mapping (`QueryIdentifierMapping`, `QueryIdRegistry`):** Explicit bijective registry correlating `runtime_query_id` ↔ `db_query_id` alongside `original_query`, `patient_aware_query`, and `patient_id`.
- **`ClinicalQuery`:** `query_id` (`DatabaseQueryId`), optional `runtime_query_id`, `patient_id` (UUID), `original_query`, `patient_aware_query`, `created_at`.
- **Generated Retrieval Queries (Temporary Storage Only):** `query_id` (`RuntimeQueryId`, e.g. `"QUERY_001"`), optional `db_query_id`, `bm25_query` (`{"keywords": [...]}`), `semantic_query` (`str`), `graph_query` (`{"entities": [{"name", "type"}], "relationships": [...], "parameters": {...}}`). Held temporarily per query (local JSON file or in-memory) and deleted after retrieval completes (including on errors); **not** persisted permanently in PostgreSQL.

### E. Retrieval Result (`RetrievalResult` → `retrieval_results`)
- **Required:** `query_id` (`QueryId`: `RuntimeQueryId` or `DatabaseQueryId`), `chunk_id`, `retrieval_method` (`BM25` | `SEMANTIC` | `GRAPH`), `retrieval_rank` (`> 0`).
- **Optional:** `runtime_query_id`, `db_query_id` (required via `require_db_query_id(registry)` before PostgreSQL FK insertion), `retrieval_score` (`[0.0, 1.0]` or `null`), `document_id` (verified against `chunk_id` if present), `retrieval_id`, `retrieved_at`.

### F. Evidence Ranking (`EvidenceRanking` → `evidence_ranking`)
- **Required:** `query_id` (`QueryId`), `chunk_id`, `query_relevance`, `patient_relevance`, `graph_relevance`, `evidence_recency` (all `[0.0, 1.0]`), `final_score` (`[0.0, 1.0]`), `final_rank` (`> 0`).
- **Quality & Availability:** `evidence_quality` (`[0.0, 1.0]` or `null` when explicit quality indicators are unavailable), `evidence_quality_available` (`bool`). Document category alone never produces a quality score.
- **Optional:** `ranking_id`, `runtime_query_id`, `db_query_id` (required via `require_db_query_id(registry)` before PostgreSQL FK insertion).
- **Weighted Formula & Renormalization Rationale:**
  - Base weights: `query_relevance=0.30`, `patient_relevance=0.30`, `graph_relevance=0.15`, `evidence_quality=0.15`, `evidence_recency=0.10`.
  - When `evidence_quality` is available: `final_score = 0.30*Q + 0.30*P + 0.15*G + 0.15*C + 0.10*R`.
  - When `evidence_quality` is unavailable (`null`) under `missing_quality_policy: renormalize_available_weights`: `final_score = (0.30*Q + 0.30*P + 0.15*G + 0.10*R) / (0.30 + 0.30 + 0.15 + 0.10)` (`sum = 0.85`). This preserves the exact relative proportions (`6:6:3:2`) among available criteria without penalizing records that lack quality metadata as poor quality (`0.0`).

---

## 3. Module Interfaces (Input / Output Contracts)

| Handoff Boundary | Producer | Consumer | Contract Model |
|---|---|---|---|
| **1. Collection → Preprocessing** | `src/collection/` | `src/preprocessing/` | `CollectedDocumentRecord` (`metadata: DocumentMetadata`, `raw_file_path`, `file_format`) |
| **2. Preprocessing → Knowledge Base** | `src/preprocessing/` | `src/knowledge_base/` | `PreprocessedCorpusBatch` (`documents: list[DocumentMetadata]`, `chunks: list[EvidenceChunk]`) or `.jsonl` of `EvidenceChunk` |
| **3. Patient Context → Query Processing** | `src/patient_context/` | `src/query_processing/` | `PatientInputLoader` (`LoadedPatientInput` preserving `raw_json` & `original_dict`) → optional `PatientContextProcessor` (Part 2) → `StructuredPatientContext` (7-category model); `QueryProcessor` also accepts raw file/JSON/dict directly |
| **4. Query Processing → Retrieval** | `src/query_processing/` | `src/retrieval/` | `GeneratedQueryPayload` (`query_id`, `bm25_query: {keywords}`, `semantic_query`, `graph_query: {entities, relationships, parameters}`) via temporary per-query storage (`TemporaryQueryStore`); direct identifiers (`name`, `patient_id`, PII) stripped before Gemini |
| **5. Retrieval → Deduplication & Ranking** | `src/retrieval/` | `src/ranking/` | `HybridRetrievalOutput` (`list[RetrievalResult]`) → `RankingPipelineOutput` (`list[EvidenceRanking]`, `list[RankedEvidenceDetail]`) |
| **6. Ranking → Evidence Export** | `src/ranking/` | `src/output/` | `RankingPipelineOutput` → `ResultExporter.export()` → `ExportBundle` (`.json`) & flat tabular `.csv` |

---

## 4. Database and Storage Alignment

- **PostgreSQL (`storage/postgres/schema.sql`):** Exact 1:1 table and constraint mapping to `Docs/DB-design.md` (`documents`, `evidence_chunks`, `chunk_embeddings`, `patient_profiles`, `patient_context`, `clinical_queries`, `retrieval_results`, `evidence_ranking`).
- **pgvector (`chunk_embeddings`):** `VECTOR(768)` configured in [settings.yaml](file:///d:/Mini_Project/Curamind/config/settings.yaml) (`embedding.dimension: 768`, `distance_metric: cosine`) with an HNSW `vector_cosine_ops` index.
- **BM25 (`storage/bm25/`):** `chunk_mapping.json` stores an ordered list of unique `chunk_id` strings aligned 1:1 with `bm25_index.pkl` corpus positions; every entry must match a valid PostgreSQL `evidence_chunks(chunk_id)`.
- **Neo4j (`storage/knowledge_graph/graph_schema.cypher`):** Unique IDs (`disease_id`, `symptom_id`, `medication_id`, `treatment_id`, `risk_id`, `test_id`, `outcome_id`) and name indexes on the 7 medical entity labels, plus `EvidenceChunk(chunk_id)` linked via `SUPPORTED_BY` for end-to-end chunk traceability. Validated medical relationships preserve `chunk_id`, `document_id`, `supporting_sentence`, `validation_method`, and `validation_status`.
- **Evidence Export (`config/settings.yaml` `export:`):** Configured with `output_dir: results/ranked_evidence`, `formats: [json, csv]`, `filename_template`, optional `top_k`, `include_detailed_scores`, and `include_clinical_disclaimer`.

---

## 5. Remaining Integration Dependencies

1. **Rectification Part 2 (`src/patient_context/context_processor.py`):** `PatientContextProcessor` is implemented (BMI calculated only from supplied height and weight, a supplied BMI is never overwritten; `missing_categories` and `missing_fields` report unprovided data without implying negative findings). `QueryProcessor` loads it automatically. Clinical/unit normalization is not yet implemented.
2. **Legacy Sample Fixture Migration (`data/sample/sample_patient.json`):** Currently uses the older Phase 3 `{"profile": ..., "contexts": [...]}` structure, which is explicitly rejected by `PatientInputLoader` (`ContractValidationError`). Must be migrated to the seven-category `StructuredPatientContext` schema (`demographics` + 6 `{attributes, text}` objects) and aligned with `tests/test_contracts.py` when sample-data updates are authorized.
3. **Part 1 Corpus & Live Databases:** Validated Part 1 evidence chunks, live PostgreSQL (`pgvector`), serialized BM25 index, and populated Neo4j Knowledge Graph are required before end-to-end corpus execution.
4. **PostgreSQL Query Persistence Methods:** `DatabaseLoader` currently implements relational/vector persistence only for `documents`, `evidence_chunks`, and `chunk_embeddings`. Query/retrieval/ranking persistence (`clinical_queries`, `retrieval_results`, `evidence_ranking`) is prepared via `storage/postgres/schema.sql` and `QueryIdRegistry` / `require_db_query_id(...)` contracts; actual SQL insert methods remain deferred until database integration.
