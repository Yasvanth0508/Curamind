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

### C. Patient Context (`PatientProfile` + `PatientContext` → `patient_profiles`, `patient_context`)
- **`PatientProfile`:** `patient_id` (UUID), optional `age` (`0..120`), `sex`, `height_cm` (`> 0`), `weight_kg` (`> 0`), `bmi` (`> 0`), `created_at`.
- **`PatientContext`:** `patient_id` (UUID), `raw_input` (required non-empty text), `category` (nullable, constrained to the 7 categories below), `structured_context` (nullable JSON object), optional `context_id`, `recorded_at`.
- **Supported Categories:**
  1. `Demographics`
  2. `Symptoms`
  3. `Medical History`
  4. `Medication History`
  5. `Clinical Measurements`
  6. `Diagnostic Findings`
  7. `Lifestyle and Risk Factors`

### D. Clinical Query (`ClinicalQuery` → `clinical_queries`)
- **Required:** `query_id` (`> 0`), `original_query`.
- **Optional:** `patient_id` (UUID), `patient_aware_query`, `created_at`.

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
| **3. Patient Context → Query Processing** | `src/patient_context/` | `src/query_processing/` | `StructuredPatientBundle` (`profile: PatientProfile`, `contexts: list[PatientContext]`, `missing_categories`) |
| **4. Query Processing → Retrieval** | `src/query_processing/` | `src/retrieval/` | `RetrievalQueryBundle` (`clinical_query`, `clinical_intent`, `selected_patient_attributes`, `bm25_query`, `semantic_query`, `graph_entities`, `cypher_conditions`) |
| **5. Retrieval → Deduplication & Ranking** | `src/retrieval/` | `src/ranking/` | `list[RetrievalResult]` → `list[ConsolidatedCandidate]` (`query_id`, `chunk_id`, `document_id`, `retrieval_methods`, `method_scores`, `near_duplicate_group_ids`) |
| **6. Ranking → Evidence Export** | `src/ranking/` | `src/output/` | `ExportedEvidenceRecord` (`ranking: EvidenceRanking`, `document: DocumentMetadata`, `content`, `section`, `retrieval_methods`) |

---

## 4. Database and Storage Alignment

- **PostgreSQL (`storage/postgres/schema.sql`):** Exact 1:1 table and constraint mapping to `Docs/DB-design.md` (`documents`, `evidence_chunks`, `chunk_embeddings`, `patient_profiles`, `patient_context`, `clinical_queries`, `retrieval_results`, `evidence_ranking`).
- **pgvector (`chunk_embeddings`):** `VECTOR(768)` configured in [settings.yaml](file:///d:/Mini_Project/Curamind/config/settings.yaml) (`embedding.dimension: 768`, `distance_metric: cosine`) with an HNSW `vector_cosine_ops` index.
- **BM25 (`storage/bm25/`):** `chunk_mapping.json` stores an ordered list of unique `chunk_id` strings aligned 1:1 with `bm25_index.pkl` corpus positions; every entry must match a valid PostgreSQL `evidence_chunks(chunk_id)`.
- **Neo4j (`storage/knowledge_graph/graph_schema.cypher`):** Unique IDs (`disease_id`, `symptom_id`, `medication_id`, `treatment_id`, `risk_id`, `test_id`, `outcome_id`) and name indexes on the 7 medical entity labels, plus `EvidenceChunk(chunk_id)` linked via `SUPPORTED_BY` for end-to-end chunk traceability.
