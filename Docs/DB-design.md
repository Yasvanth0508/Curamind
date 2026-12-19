# CuraMind storage design

The [PostgreSQL DDL](../storage/postgres/schema.sql) and [Neo4j DDL](../storage/knowledge_graph/graph_schema.cypher) define the physical schema. They are not evidence that a particular database has been initialized. [Shared contracts](Shared-Contracts.md) describe in-memory validation. Part 1 is pending: ingestion starts with prepared records.

## Relational and vector store

`PostgresConnectionConfig.from_settings` uses `SUPABASE_DB_URL`, then `DATABASE_URL`, then individual options for missing values. With no explicit environment it loads dotenv. Keys: `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_SSLMODE`. Generic defaults are localhost, port 5432, database `curamind`, SSL mode `prefer`; recognized Supabase domains are upgraded to at least `require`. Generic settings are not proof of test identity. The test code checks an explicit reference, direct or session-pooler endpoint on 5432, TLS, CLI project identity and the `postgres` database. See [setup](../README.md).

`PostgresConnectionManager` pools psycopg2 connections. Borrowed transactions commit on success and roll back on exceptions. The three `DatabaseLoader.insert_*` corpus methods use conflict updates. They are **not** inherently insert-only. `get_chunks_by_ids` joins parent metadata; `similarity_search` joins vectors, chunks and documents. The generic ingestion pipeline is not a cross-store transaction. Normal test retrieval uses read-only access and does not insert patients, queries or results.

### Table definitions

The following are definitions, not setup instructions. Constraints and defaults are reproduced from the SQL; unspecified nullability means nullable except for primary keys. `BIGSERIAL` is sequence-backed. The extension is named `vector` in PostgreSQL (pgvector package).

#### `documents`

```sql
CREATE TABLE IF NOT EXISTS documents (
    document_id       VARCHAR(50)  PRIMARY KEY,
    title             TEXT         NOT NULL,
    document_type     VARCHAR(50)  NOT NULL,
    source            VARCHAR(100) NOT NULL,
    publication_year  SMALLINT     CHECK (publication_year > 1900),
    doi               VARCHAR(255) UNIQUE,
    source_url        TEXT         NOT NULL,
    created_at        TIMESTAMP    DEFAULT CURRENT_TIMESTAMP
);
```

#### `evidence_chunks`

```sql
CREATE TABLE IF NOT EXISTS evidence_chunks (
    chunk_id          VARCHAR(80)  PRIMARY KEY,
    document_id       VARCHAR(50)  NOT NULL REFERENCES documents(document_id),
    content           TEXT         NOT NULL
);
```

#### `chunk_embeddings`

```sql
CREATE TABLE IF NOT EXISTS chunk_embeddings (
    embedding_id      BIGSERIAL    PRIMARY KEY,
    chunk_id          VARCHAR(80)  NOT NULL UNIQUE REFERENCES evidence_chunks(chunk_id),
    embedding         VECTOR(768)  NOT NULL
);
```

#### `patient_profiles`

```sql
CREATE TABLE IF NOT EXISTS patient_profiles (
    patient_id        UUID         PRIMARY KEY,
    age               SMALLINT     CHECK (age BETWEEN 0 AND 120),
    sex               VARCHAR(20),
    height_cm         NUMERIC(5,2) CHECK (height_cm > 0),
    weight_kg         NUMERIC(5,2) CHECK (weight_kg > 0),
    bmi               NUMERIC(5,2),
    created_at        TIMESTAMP    DEFAULT CURRENT_TIMESTAMP
);
```

#### `patient_context`

```sql
CREATE TABLE IF NOT EXISTS patient_context (
    context_id        BIGSERIAL    PRIMARY KEY,
    patient_id        UUID         NOT NULL REFERENCES patient_profiles(patient_id),
    raw_input         TEXT         NOT NULL,
    category          VARCHAR(50)  CHECK (
        category IS NULL OR category IN (
            'Demographics',
            'Symptoms',
            'Medical History',
            'Medication History',
            'Clinical Measurements',
            'Diagnostic Findings',
            'Lifestyle and Risk Factors'
        )
    ),
    structured_context JSONB,
    recorded_at       TIMESTAMP    DEFAULT CURRENT_TIMESTAMP
);
```

#### `clinical_queries`

```sql
CREATE TABLE IF NOT EXISTS clinical_queries (
    query_id          BIGSERIAL    PRIMARY KEY,
    patient_id        UUID         REFERENCES patient_profiles(patient_id),
    original_query    TEXT         NOT NULL,
    patient_aware_query TEXT,
    created_at        TIMESTAMP    DEFAULT CURRENT_TIMESTAMP
);
```

#### `retrieval_results`

```sql
CREATE TABLE IF NOT EXISTS retrieval_results (
    retrieval_id      BIGSERIAL    PRIMARY KEY,
    query_id          BIGINT       NOT NULL REFERENCES clinical_queries(query_id),
    chunk_id          VARCHAR(80)  NOT NULL REFERENCES evidence_chunks(chunk_id),
    retrieval_method  VARCHAR(20)  NOT NULL CHECK (retrieval_method IN ('BM25', 'SEMANTIC', 'GRAPH')),
    retrieval_score   DOUBLE PRECISION,
    retrieval_rank    INTEGER      NOT NULL CHECK (retrieval_rank > 0),
    retrieved_at      TIMESTAMP    DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (query_id, chunk_id, retrieval_method)
);
```

#### `evidence_ranking`

```sql
CREATE TABLE IF NOT EXISTS evidence_ranking (
    ranking_id                  BIGSERIAL    PRIMARY KEY,
    query_id                    BIGINT       NOT NULL REFERENCES clinical_queries(query_id),
    chunk_id                    VARCHAR(80)  NOT NULL REFERENCES evidence_chunks(chunk_id),
    query_relevance             NUMERIC(5,4) NOT NULL CHECK (query_relevance BETWEEN 0 AND 1),
    patient_relevance           NUMERIC(5,4) NOT NULL CHECK (patient_relevance BETWEEN 0 AND 1),
    graph_relevance             NUMERIC(5,4) NOT NULL CHECK (graph_relevance BETWEEN 0 AND 1),
    evidence_quality            NUMERIC(5,4) CHECK (evidence_quality IS NULL OR evidence_quality BETWEEN 0 AND 1),
    evidence_quality_available  BOOLEAN      NOT NULL DEFAULT TRUE,
    evidence_recency            NUMERIC(5,4) NOT NULL CHECK (evidence_recency BETWEEN 0 AND 1),
    final_score                 NUMERIC(6,5) NOT NULL CHECK (final_score BETWEEN 0 AND 1),
    final_rank                  INTEGER      NOT NULL CHECK (final_rank > 0),
    UNIQUE (query_id, chunk_id)
);
```

### Joins, constraints and indexes

```mermaid
erDiagram
    documents ||--o{ evidence_chunks : document_id
    evidence_chunks ||--o| chunk_embeddings : chunk_id
    patient_profiles ||--o{ patient_context : patient_id
    patient_profiles o|--o{ clinical_queries : patient_id
    clinical_queries ||--o{ retrieval_results : query_id
    clinical_queries ||--o{ evidence_ranking : query_id
    evidence_chunks ||--o{ retrieval_results : chunk_id
    evidence_chunks ||--o{ evidence_ranking : chunk_id
```

```sql
CREATE INDEX IF NOT EXISTS idx_evidence_chunks_document_id
    ON evidence_chunks (document_id);

CREATE INDEX IF NOT EXISTS idx_chunk_embeddings_hnsw_cosine
    ON chunk_embeddings USING hnsw (embedding vector_cosine_ops);

CREATE INDEX IF NOT EXISTS idx_patient_context_patient_id
    ON patient_context (patient_id);

CREATE INDEX IF NOT EXISTS idx_clinical_queries_patient_id
    ON clinical_queries (patient_id);

CREATE INDEX IF NOT EXISTS idx_retrieval_results_query_chunk
    ON retrieval_results (query_id, chunk_id);

CREATE INDEX IF NOT EXISTS idx_evidence_ranking_query_rank
    ON evidence_ranking (query_id, final_rank);
```

- The vector column uses 768 dimensions. Semantic SQL uses cosine distance (`<=>`), returns one minus distance and filters by similarity. The HNSW search breadth is set transaction-locally when supplied. No model name is stored in this table.
- SQL allows an absent publication year; `DocumentMetadata` requires one. SQL `sex` and runtime `gender` do not imply an automatic mapping. `PatientContext.raw_input` is a storage field, distinct from the loader's `raw_json`.
- Runtime string query IDs cannot be inserted into BIGINT FKs. `QueryIdRegistry` maps known IDs in memory, not by inserting a query. The five patient/query/result tables exist in the schema but this workflow has no dedicated write pipeline for them.
- `evidence_quality_available` defaults to true in SQL, independently of nullable quality. No database column represents the complete `missing_criteria` list, active weights or near-duplicate groups. The numeric SQL fields alone cannot reconstruct availability. No migration is implied.

## Neo4j graph

`Neo4jConnectionConfig.from_settings` uses `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD` and `NEO4J_DATABASE`. Generic defaults include `bolt://localhost:7687` and `neo4j`. The test runner checks a pinned `neo4j+s` Aura URI/database identity and confirmation before graph use. Do not rely on a separate `NEO4J_ENCRYPTED` setting to select TLS.

| Label | Unique property | Explicit index |
|---|---|---|
| `Disease` | `disease_id` | `name` via `disease_name_idx` |
| `Symptom` | `symptom_id` | `name` via `symptom_name_idx` |
| `Medication` | `medication_id` | `name` via `medication_name_idx` |
| `Treatment` | `treatment_id` | `name` via `treatment_name_idx` |
| `RiskFactor` | `risk_id` | `name` via `risk_name_idx` |
| `DiagnosticTest` | `test_id` | `name` via `test_name_idx` |
| `ClinicalOutcome` | `outcome_id` | `name` via `outcome_name_idx` |
| `EvidenceChunk` | `chunk_id` | `document_id` via `evidence_chunk_doc_idx` |

The Cypher file declares uniqueness and indexes, **not** required-property constraints. The test initializer additionally prepares existence constraints for the eight IDs and seven medical names. The relationship comments are a reference; allowed endpoints and provenance checks are application logic. Existence-constraint compatibility outside the tested deployment is UNVERIFIED.

```text
(:Disease)-[:HAS_SYMPTOM]->(:Symptom)
(:Disease)-[:TREATED_BY]->(:Medication)
(:Disease)-[:HAS_TREATMENT]->(:Treatment)
(:Disease)-[:ASSOCIATED_WITH]->(:RiskFactor)
(:Disease)-[:DIAGNOSED_BY]->(:DiagnosticTest)
(:Treatment)-[:HAS_OUTCOME]->(:ClinicalOutcome)
(:Medication)-[:INTERACTS_WITH]->(:Medication)
(:Disease|Symptom|Medication|Treatment|RiskFactor|DiagnosticTest|ClinicalOutcome)-[:SUPPORTED_BY]->(:EvidenceChunk)
```

`GraphBuilder.upsert_evidence_chunk_nodes` merges evidence by `chunk_id` and sets `document_id`. Entity upserts merge by label-specific ID, set the name and link that entity to evidence via `SUPPORTED_BY` with `document_id`. A medical edge is merged between its endpoints using type, `chunk_id` and `document_id`; its properties include `supporting_sentence`, `validation_method` and `validation_status`. No cross-database FK exists. The graph is not the evidence-text store. Follow an evidence ID to PostgreSQL to recover content and document metadata.

## BM25 files

The configured general targets `storage/bm25/bm25_index.pkl` and `storage/bm25/chunk_mapping.json` are defaults, not bundled artifacts. The retrieval test configuration points to the corresponding files under `storage/test/bm25/`. The trusted pickle holds the index and tokenized corpus; the JSON `BM25ChunkMapping.index_to_chunk_id` array maps each zero-based position to its original chunk. Parent IDs resolve from the ID convention and database. `scripts/verify_knowledge_base_consistency.py` checks artifact hashes, mapping, tokens, vector fingerprints, graph provenance and cross-store identifiers without rebuilding the stores. Its historical reports must be available locally.
