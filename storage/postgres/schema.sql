-- =============================================================================
-- CuraMind PostgreSQL + pgvector Schema Definition
-- Aligned with Docs/DB-design.md (Static definition for Phase 3 alignment;
-- executed during Phase 8 Knowledge Base Construction).
-- =============================================================================

CREATE EXTENSION IF NOT EXISTS vector;

-- 1.1 documents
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

-- 1.2 evidence_chunks
CREATE TABLE IF NOT EXISTS evidence_chunks (
    chunk_id          VARCHAR(80)  PRIMARY KEY,
    document_id       VARCHAR(50)  NOT NULL REFERENCES documents(document_id),
    content           TEXT         NOT NULL
);

-- 1.3 chunk_embeddings
-- Note: VECTOR(768) must match embedding.dimension in config/settings.yaml
-- for the selected BioBERT-based Sentence-Transformers model.
CREATE TABLE IF NOT EXISTS chunk_embeddings (
    embedding_id      BIGSERIAL    PRIMARY KEY,
    chunk_id          VARCHAR(80)  NOT NULL UNIQUE REFERENCES evidence_chunks(chunk_id),
    embedding         VECTOR(768)  NOT NULL
);

-- 1.4 patient_profiles
CREATE TABLE IF NOT EXISTS patient_profiles (
    patient_id        UUID         PRIMARY KEY,
    age               SMALLINT     CHECK (age BETWEEN 0 AND 120),
    sex               VARCHAR(20),
    height_cm         NUMERIC(5,2) CHECK (height_cm > 0),
    weight_kg         NUMERIC(5,2) CHECK (weight_kg > 0),
    bmi               NUMERIC(5,2),
    created_at        TIMESTAMP    DEFAULT CURRENT_TIMESTAMP
);

-- 1.5 patient_context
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

-- 1.6 clinical_queries
CREATE TABLE IF NOT EXISTS clinical_queries (
    query_id          BIGSERIAL    PRIMARY KEY,
    patient_id        UUID         REFERENCES patient_profiles(patient_id),
    original_query    TEXT         NOT NULL,
    patient_aware_query TEXT,
    created_at        TIMESTAMP    DEFAULT CURRENT_TIMESTAMP
);

-- 1.7 retrieval_results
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

-- 1.8 evidence_ranking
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

-- 4. PostgreSQL Indexes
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
