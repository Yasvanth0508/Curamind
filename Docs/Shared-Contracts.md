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

### D. Clinical Query & Generated Retrieval Queries (`ClinicalQuery`, `GeneratedRetrievalQueries`)
- **`ClinicalQuery`:** `query_id` (`> 0` in PostgreSQL or string ID e.g. `"QUERY_001"` at query generation), `original_query`, optional `patient_id` (UUID), `patient_aware_query`, `created_at`.
- **Generated Retrieval Queries (Temporary Storage Only):** `query_id` (e.g. `"QUERY_001"`), `bm25_query` (`{"keywords": [...]}`), `semantic_query` (`str`), `graph_query` (`{"entities": [{"name", "type"}], "relationships": [...], "parameters": {...}}`). Held temporarily per query (local JSON file or in-memory) and deleted after retrieval completes (including on errors); **not** persisted permanently in PostgreSQL.

### E. Retrieval Result (`RetrievalResult` → `retrieval_results`)
- **Required:** `query_id` (`> 0`), `chunk_id`, `retrieval_method` (`BM25` | `SEMANTIC` | `GRAPH`), `retrieval_rank` (`> 0`).
- **Optional:** `retrieval_score` (`[0.0, 1.0]` or `null`), `document_id` (verified against `chunk_id` if present), `retrieval_id`, `retrieved_at`.

### F. Evidence Ranking (`EvidenceRanking` → `evidence_ranking`)
- **Required:** `query_id` (`> 0`), `chunk_id`, `query_relevance`, `patient_relevance`, `graph_relevance`, `evidence_quality`, `evidence_recency` (all `[0.0, 1.0]`), `final_score` (`[0.0, 1.0]`), `final_rank` (`> 0`).
- **Optional:** `ranking_id`.
- **Formula:** `final_score = 0.30 * query_relevance + 0.30 * patient_relevance + 0.15 * graph_relevance + 0.15 * evidence_quality + 0.10 * evidence_recency`.

---

## 3. Module Interfaces (Input / Output Contracts)

| Handoff Boundary | Producer | Consumer | Contract Model |
|---|---|---|---|
| **1. Collection → Preprocessing** | `src/collection/` | `src/preprocessing/` | `CollectedDocumentRecord` (`metadata: DocumentMetadata`, `raw_file_path`, `file_format`) |
| **2. Preprocessing → Knowledge Base** | `src/preprocessing/` | `src/knowledge_base/` | `PreprocessedCorpusBatch` (`documents: list[DocumentMetadata]`, `chunks: list[EvidenceChunk]`) or `.jsonl` of `EvidenceChunk` |
| **3. Patient Context → Query Processing** | `src/patient_context/` | `src/query_processing/` | Validated 7-category structured patient JSON (`demographics` + 6 `{attributes, text}` categories, or `StructuredPatientBundle`) |
| **4. Query Processing → Retrieval** | `src/query_processing/` | `src/retrieval/` | `GeneratedRetrievalQueries` (`query_id`, `bm25_query: {keywords}`, `semantic_query`, `graph_query: {entities, relationships, parameters}`) via temporary per-query storage |
| **5. Retrieval → Deduplication & Ranking** | `src/retrieval/` | `src/ranking/` | `HybridRetrievalOutput` (`list[RetrievalResult]`) → `RankingPipelineOutput` (`list[EvidenceRanking]`, `list[RankedEvidenceDetail]`) |
| **6. Ranking → Evidence Export** | `src/ranking/` | `src/output/` | `RankingPipelineOutput` → `ResultExporter.export()` → `ExportBundle` (`.json`) & flat tabular `.csv` |

---

## 4. Database and Storage Alignment

- **PostgreSQL (`storage/postgres/schema.sql`):** Exact 1:1 table and constraint mapping to `Docs/DB-design.md` (`documents`, `evidence_chunks`, `chunk_embeddings`, `patient_profiles`, `patient_context`, `clinical_queries`, `retrieval_results`, `evidence_ranking`).
- **pgvector (`chunk_embeddings`):** `VECTOR(768)` configured in [settings.yaml](file:///d:/Mini_Project/Curamind/config/settings.yaml) (`embedding.dimension: 768`, `distance_metric: cosine`) with an HNSW `vector_cosine_ops` index.
- **BM25 (`storage/bm25/`):** `chunk_mapping.json` stores an ordered list of unique `chunk_id` strings aligned 1:1 with `bm25_index.pkl` corpus positions; every entry must match a valid PostgreSQL `evidence_chunks(chunk_id)`.
- **Neo4j (`storage/knowledge_graph/graph_schema.cypher`):** Unique IDs (`disease_id`, `symptom_id`, `medication_id`, `treatment_id`, `risk_id`, `test_id`, `outcome_id`) and name indexes on the 7 medical entity labels, plus `EvidenceChunk(chunk_id)` linked via `SUPPORTED_BY` for end-to-end chunk traceability.
- **Evidence Export (`config/settings.yaml` `export:`):** Configured with `output_dir: results/ranked_evidence`, `formats: [json, csv]`, `filename_template`, optional `top_k`, `include_detailed_scores`, and `include_clinical_disclaimer`.

---

## 5. Remaining Integration Dependencies

1. **Step 2 (`src/patient_context/`):** `patient_loader.py` and `context_processor.py` are not yet implemented; Step 3 and Step 6 currently accept `StructuredPatientContext` JSON/models directly.
2. **Part 1 Corpus & Live Databases:** Validated Part 1 evidence chunks, live PostgreSQL (`pgvector`), serialized BM25 index, and populated Neo4j Knowledge Graph are required before end-to-end corpus execution.
3. **PostgreSQL `query_id` Type Alignment:** `DB-design.md` uses `BIGSERIAL`/`BIGINT` for `clinical_queries.query_id`, whereas Steps 3–7 pipeline contracts support string IDs (e.g., `"QUERY_001"`). Phase 16 integration must map or enforce integer DB IDs when persisting `retrieval_results` and `evidence_ranking` rows to PostgreSQL.
