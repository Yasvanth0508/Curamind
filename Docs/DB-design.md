# CURAMIND – FINAL DATABASE DESIGN

- **Database:** PostgreSQL
- **Vector Storage:** pgvector
- **Knowledge Graph:** Neo4j
- **BM25:** Python `rank_bm25` with serialized index files

---

## 1. PostgreSQL Tables

### 1.1 `documents`

**Purpose:** Store clinical document metadata.

| Attribute | Data Type | Constraints |
|---|---|---|
| `document_id` | `VARCHAR(50)` | `PRIMARY KEY` |
| `title` | `TEXT` | `NOT NULL` |
| `document_type` | `VARCHAR(50)` | `NOT NULL` |
| `source` | `VARCHAR(100)` | `NOT NULL` |
| `publication_year` | `SMALLINT` | `CHECK (publication_year > 1900)` |
| `doi` | `VARCHAR(255)` | `UNIQUE`, `NULL` allowed |
| `source_url` | `TEXT` | `NOT NULL` |
| `created_at` | `TIMESTAMP` | `DEFAULT CURRENT_TIMESTAMP` |

### 1.2 `evidence_chunks`

**Purpose:** Store preprocessed clinical evidence chunks.

| Attribute | Data Type | Constraints |
|---|---|---|
| `chunk_id` | `VARCHAR(80)` | `PRIMARY KEY` |
| `document_id` | `VARCHAR(50)` | `FOREIGN KEY → documents(document_id)` |
| `content` | `TEXT` | `NOT NULL` |

### 1.3 `chunk_embeddings`

**Purpose:** Store semantic embeddings of evidence chunks.

| Attribute | Data Type | Constraints |
|---|---|---|
| `embedding_id` | `BIGSERIAL` | `PRIMARY KEY` |
| `chunk_id` | `VARCHAR(80)` | `FOREIGN KEY → evidence_chunks(chunk_id)`, `UNIQUE` |
| `embedding` | `VECTOR(N)` | `NOT NULL` |

> `N` must match the selected embedding model's output dimension.

### 1.4 `patient_profiles`

**Purpose:** Store basic patient information.

| Attribute | Data Type | Constraints |
|---|---|---|
| `patient_id` | `UUID` | `PRIMARY KEY` |
| `age` | `SMALLINT` | `CHECK (age BETWEEN 0 AND 120)`, `NULL` allowed |
| `sex` | `VARCHAR(20)` | `NULL` allowed |
| `height_cm` | `NUMERIC(5,2)` | `CHECK (height_cm > 0)`, `NULL` allowed |
| `weight_kg` | `NUMERIC(5,2)` | `CHECK (weight_kg > 0)`, `NULL` allowed |
| `bmi` | `NUMERIC(5,2)` | `NULL` allowed |
| `created_at` | `TIMESTAMP` | `DEFAULT CURRENT_TIMESTAMP` |

> **Mapping Note:** When ingesting structured JSON `demographics` from an external source, `gender` maps to `sex` and `bmi` is automatically calculated when both `height_cm` and `weight_kg` are available. Full demographic fields (`name`, `gender`, computed `bmi`, and optional additional key-value attributes) are preserved in `patient_context.structured_context`.

### 1.5 `patient_context`

**Purpose:** Store structured JSON patient information received from an external source and its validated, category-level structured representations.

| Attribute | Data Type | Constraints |
|---|---|---|
| `context_id` | `BIGSERIAL` | `PRIMARY KEY` |
| `patient_id` | `UUID` | `FOREIGN KEY → patient_profiles(patient_id)` |
| `raw_input` | `TEXT` | `NOT NULL` |
| `category` | `VARCHAR(50)` | `NULL` allowed |
| `structured_context` | `JSONB` | `NULL` allowed |
| `recorded_at` | `TIMESTAMP` | `DEFAULT CURRENT_TIMESTAMP` |

**Supported context categories:**
- `Demographics` — Predefined fields (`name`, `age`, `gender`, `height_cm`, `weight_kg`), automatic `bmi` calculation when height and weight are available, plus optional additional key-value attributes (`additional_attributes`).
- `Symptoms` — Optional `attributes` (key-value pairs) and/or optional `text`.
- `Medical History` — Optional `attributes` (key-value pairs) and/or optional `text`.
- `Medication History` — Optional `attributes` (key-value pairs) and/or optional `text`.
- `Clinical Measurements` — Optional `attributes` (key-value pairs) and/or optional `text`.
- `Diagnostic Findings` — Optional `attributes` (key-value pairs) and/or optional `text`.
- `Lifestyle and Risk Factors` — Optional `attributes` (key-value pairs) and/or optional `text`.

**Implementation:** Accept structured JSON patient input from an external source, preserve the serialized original JSON payload in `raw_input`, validate fields with Pydantic (supporting missing/optional fields and independent or combined `attributes` and `text` in the six non-demographic categories), and store the normalized structured representation in `structured_context`.

### 1.6 `clinical_queries`

**Purpose:** Store original clinical queries and their patient-aware reformulations.

| Attribute | Data Type | Constraints |
|---|---|---|
| `query_id` | `BIGSERIAL` | `PRIMARY KEY` |
| `patient_id` | `UUID` | `FOREIGN KEY → patient_profiles(patient_id)`, `NULL` allowed |
| `original_query` | `TEXT` | `NOT NULL` |
| `patient_aware_query` | `TEXT` | `NULL` allowed |
| `created_at` | `TIMESTAMP` | `DEFAULT CURRENT_TIMESTAMP` |

> **Temporary & Runtime Query ID Note:** Generated retrieval-specific queries (`bm25_query`, `semantic_query`, and structured `graph_query` parameters) are **not** stored permanently in PostgreSQL; they are held temporarily in memory or a per-query temporary JSON file (keyed by runtime `query_id`, e.g., `QUERY_001`) and deleted after retrieval completes (including on error). When persisting rows into PostgreSQL (`clinical_queries`, `retrieval_results`, `evidence_ranking`), the database-generated numeric `BIGSERIAL`/`BIGINT` `query_id` (`DatabaseQueryId`) must be used via `QueryIdRegistry`, never a string runtime identifier.

### 1.7 `retrieval_results`

**Purpose:** Store evidence retrieved through BM25, semantic and Knowledge Graph retrieval.

| Attribute | Data Type | Constraints |
|---|---|---|
| `retrieval_id` | `BIGSERIAL` | `PRIMARY KEY` |
| `query_id` | `BIGINT` | `FOREIGN KEY → clinical_queries(query_id)` |
| `chunk_id` | `VARCHAR(80)` | `FOREIGN KEY → evidence_chunks(chunk_id)` |
| `retrieval_method` | `VARCHAR(20)` | `NOT NULL` |
| `retrieval_score` | `DOUBLE PRECISION` | `NULL` allowed |
| `retrieval_rank` | `INTEGER` | `CHECK (retrieval_rank > 0)` |
| `retrieved_at` | `TIMESTAMP` | `DEFAULT CURRENT_TIMESTAMP` |

- **Allowed retrieval methods:** `BM25`, `SEMANTIC`, `GRAPH`.
- **Additional constraint:** `UNIQUE (query_id, chunk_id, retrieval_method)`.

### 1.8 `evidence_ranking`

**Purpose:** Store individual relevance scores and final patient-aware evidence ranking.

| Attribute | Data Type | Constraints |
|---|---|---|
| `ranking_id` | `BIGSERIAL` | `PRIMARY KEY` |
| `query_id` | `BIGINT` | `FOREIGN KEY → clinical_queries(query_id)` |
| `chunk_id` | `VARCHAR(80)` | `FOREIGN KEY → evidence_chunks(chunk_id)` |
| `query_relevance` | `NUMERIC(5,4)` | `CHECK (query_relevance BETWEEN 0 AND 1)` |
| `patient_relevance` | `NUMERIC(5,4)` | `CHECK (patient_relevance BETWEEN 0 AND 1)` |
| `graph_relevance` | `NUMERIC(5,4)` | `CHECK (graph_relevance BETWEEN 0 AND 1)` |
| `evidence_quality` | `NUMERIC(5,4)` | `CHECK (evidence_quality IS NULL OR evidence_quality BETWEEN 0 AND 1)` |
| `evidence_quality_available` | `BOOLEAN` | `NOT NULL DEFAULT TRUE` |
| `evidence_recency` | `NUMERIC(5,4)` | `CHECK (evidence_recency BETWEEN 0 AND 1)` |
| `final_score` | `NUMERIC(6,5)` | `CHECK (final_score BETWEEN 0 AND 1)` |
| `final_rank` | `INTEGER` | `CHECK (final_rank > 0)` |

- **Additional constraint:** `UNIQUE (query_id, chunk_id)`.
- **Unavailable Quality Handling:** When explicit quality indicators are unavailable for a chunk, `evidence_quality` is stored as `NULL` with `evidence_quality_available = FALSE` (never substituted with `0.0` poor quality), and the remaining base weights (`0.30, 0.30, 0.15, 0.10`) are renormalized across `{query_relevance, patient_relevance, graph_relevance, evidence_recency}`.

---

## 2. Neo4j Knowledge Graph Design

### Node Types and Attributes

| Node | Attributes | Constraints |
|---|---|---|
| `Disease` | `disease_id`, `name` | `disease_id UNIQUE`, `name NOT NULL` |
| `Symptom` | `symptom_id`, `name` | `symptom_id UNIQUE`, `name NOT NULL` |
| `Medication` | `medication_id`, `name` | `medication_id UNIQUE`, `name NOT NULL` |
| `Treatment` | `treatment_id`, `name` | `treatment_id UNIQUE`, `name NOT NULL` |
| `RiskFactor` | `risk_id`, `name` | `risk_id UNIQUE`, `name NOT NULL` |
| `DiagnosticTest` | `test_id`, `name` | `test_id UNIQUE`, `name NOT NULL` |
| `ClinicalOutcome` | `outcome_id`, `name` | `outcome_id UNIQUE`, `name NOT NULL` |

### Relationship Types

| Relationship | Connection |
|---|---|
| `HAS_SYMPTOM` | `Disease → Symptom` |
| `TREATED_BY` | `Disease → Medication` |
| `HAS_TREATMENT` | `Disease → Treatment` |
| `ASSOCIATED_WITH` | `Disease → RiskFactor` |
| `DIAGNOSED_BY` | `Disease → DiagnosticTest` |
| `HAS_OUTCOME` | `Treatment → ClinicalOutcome` |
| `INTERACTS_WITH` | `Medication → Medication` |
| `SUPPORTED_BY` | `Medical Entity → Evidence reference` |

### Graph Constraints

- Unique ID for each node type.
- Required node ID and name properties.
- Index frequently searched entity names.
- Preserve evidence `chunk_id` references for traceability.

---

## 3. BM25 Index Files

BM25 is maintained outside PostgreSQL.

| File | Purpose |
|---|---|
| `bm25_index.pkl` | Store the BM25 index and tokenized corpus. |
| `chunk_mapping.json` | Map BM25 corpus positions to evidence `chunk_id`. |

- **Constraint:** Every indexed evidence chunk must map to a valid PostgreSQL `chunk_id`.

---

## 4. PostgreSQL Indexes

| Table | Index |
|---|---|
| `evidence_chunks` | `document_id` |
| `chunk_embeddings` | HNSW vector index using cosine distance |
| `patient_context` | `patient_id` |
| `clinical_queries` | `patient_id` |
| `retrieval_results` | `query_id`, `chunk_id` |
| `evidence_ranking` | `query_id`, `final_rank` |

---

## 5. Database Relationships

```text
documents
    |
    | 1 : Many
    v
evidence_chunks
    |
    | 1 : 1
    v
chunk_embeddings


patient_profiles
    |
    | 1 : Many
    +-----------------> patient_context
    |
    +-----------------> clinical_queries
                              |
                              | 1 : Many
                              v
                       retrieval_results
                              |
                              | Many : 1
                              v
                       evidence_chunks
                              |
                              |
```
