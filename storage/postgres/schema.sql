-- =============================================================================
-- CuraMind PostgreSQL + pgvector Schema Definition
-- Aligned with Docs/DB-design.md (Static definition for Phase 3 alignment;
-- executed during Phase 8 Knowledge Base Construction).
-- 2026-12-24: legacy tables patient_profiles, patient_context, clinical_queries, retrieval_results and
-- evidence_ranking removed (unused; the web app stores its data in the private `curamind` schema).
-- Restore: supabase/maintenance/20261224_drop_legacy_public_tables.restore.sql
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

-- 4. PostgreSQL Indexes
CREATE INDEX IF NOT EXISTS idx_evidence_chunks_document_id
    ON evidence_chunks (document_id);

CREATE INDEX IF NOT EXISTS idx_chunk_embeddings_hnsw_cosine
    ON chunk_embeddings USING hnsw (embedding vector_cosine_ops);
