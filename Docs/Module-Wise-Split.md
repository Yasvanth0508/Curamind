# Part 2 module guide

[Setup and commands](../README.md) · [File inventory](Folder-Structure.md) · [Contracts](Shared-Contracts.md) · [Storage](DB-design.md)

Modules 1–2 of the old design (Part 1: collection and preprocessing) are **planned, not implemented**. The solid paths below are implemented. The dashed handoff is future work. The ingestion lane writes data and is **not** run during a normal search.

```mermaid
flowchart TD
    P[Part 1: planned only] -. future handoff .-> B[PreprocessedCorpusBatch]
    B --> K[KnowledgeBasePipeline.run: separate ingestion]
    K --> DB[(PostgreSQL and pgvector)]
    K --> I[(BM25 files)]
    K --> N[(Neo4j)]
    F[Synthetic fixtures] --> T[Separate test population scripts]
    T --> DB
    T --> I
    T --> N
    U[PatientInputLoader] --> C[PatientContextProcessor]
    C --> Q[QueryProcessor]
    A[Original question] --> Q
    Q --> G[PatientAwareQueryGenerator: Gemini]
    G --> H[HybridRetriever]
    H --> L[BM25Retriever]
    H --> V[SemanticRetriever]
    H --> R[GraphRetriever]
    I --> L
    DB --> V
    N --> R
    L --> O[HybridRetrievalOutput]
    V --> O
    R --> O
    DB --> M[Runner: evidence metadata and stored vectors]
    M --> D[RankingPipeline: EvidenceDeduplicator]
    O --> D
    D --> S[RelevanceScorer]
    C --> S
    G --> S
    M --> S
    S --> Z[RankingPipeline: sort and assign ranks]
    Z --> X[ResultExporter]
    X --> J[JSON and CSV]
```

## Orchestration and test coverage

There is no single production server entry point. `scripts/manual_functional_test.py` provides `Session.menu` (user-confirmed steps); `scripts/audit_part2.py` provides `main`, `foundation`, `execute` and `scenario`. Both use existing project libraries. The audit's `--preflight` includes selected unit tests and live readiness checks. A full run also generates three queries from fixture pairs (profiles 1, 4, 2 with queries 1, 8, 7), invokes methods independently **and again** through hybrid, compares their hits, inspects graph support, deduplicates and checks ranking and exports. Individual calls are not fed back into `HybridRetriever`.

| Component and source under `src/` | Input → output / dependency | Status and integration evidence |
|---|---|---|
| `patient_context/patient_loader.py` — `PatientInputLoader` | File, JSON text or dict → validated context; `load_with_original_*` returns `LoadedPatientInput` | Implemented; audit compares originals and IDs. |
| `patient_context/context_processor.py` — `PatientContextProcessor.process` | Loaded/structured input → copied `StructuredPatientContext` | Implemented for BMI and missing indicators, not comprehensive normalization. |
| `query_processing/query_processor.py` — `QueryProcessor`, `TemporaryQueryStore` | Question and optional context → `QueryProcessingResult` and retrieval payload | Implemented; `tests/test_query_processing.py` covers normal/exception cleanup. |
| `query_processing/patient_aware_query_generator.py` — `PatientAwareQueryGenerator` | Cleaned question and filtered context → typed Gemini response | Implemented; prior live synthetic runs and schema tests; grounding remains partial. |
| `knowledge_base/database_loader.py` — `DatabaseLoader` | Corpus upserts, relational reads and vector search through psycopg2 | Read path integrated; dedicated patient and ranking writes absent. |
| `knowledge_base/embedding_generator.py` — `EmbeddingGenerator` | Text batches → dimension-checked finite vectors | Query encoding integrated; existing corpus vectors read, not rebuilt by search. |
| `knowledge_base/bm25_builder.py` — `BM25IndexBuilder` | Chunks → serialized `BM25ArtifactBundle`; loading supplies the lexical retriever | Existing index checked in live workflow; temporary builder tests separate. |
| `knowledge_base/entity_extractor.py`, `relationship_extractor.py`, `graph_builder.py` in the same package | Text → `ExtractedEntity` mentions → `ExtractedRelationship` records → Neo4j via `GraphBuilder` | Rule-based ingestion; consistency check re-extracts in memory; graph reads integrated. |
| `knowledge_base/knowledge_base_pipeline.py` — `KnowledgeBasePipeline` | Prepared batch → `KnowledgeBaseSummary` | Write implementation exists. Generic full run UNVERIFIED; test scripts provision stores separately. |
| `retrieval/bm25_retriever.py`, `semantic_retriever.py`, `graph_retriever.py` in the same package | Method-specific query → list of `RetrievalResult` | Independently exercised and called by hybrid; `tests/test_retrieval.py` covers failure paths. |
| `retrieval/hybrid_retriever.py` — `HybridRetriever` | Generated payload or processing result → `HybridRetrievalOutput` | Implemented; historical audit includes live checks and controlled outage/empty cases. |
| `ranking/evidence_deduplicator.py` — `EvidenceDeduplicator` | Hybrid output or same-query hits → `DeduplicationResult` | Implemented; `tests/test_deduplication.py`, manual review and pipeline. |
| `ranking/relevance_scorer.py`, `ranking/ranking_pipeline.py` | Candidates, context and metadata → `CriterionScores` → `RankingPipelineOutput` | Implemented; `tests/test_ranking.py`, synthetic scoring checks and live integration. |
| `output/result_exporter.py` — `ResultExporter` | `RankingPipelineOutput` → bundle → format-to-path dictionary | Implemented; prior file round trips in `scripts/test_result_export.py` and live audit. |

## 3. Knowledge base: prepared inputs, not harvesting

`KnowledgeBasePipeline.run` calls `populate_relational_and_vectors`, `build_bm25_artifacts` and `populate_knowledge_graph` in that order. A previously prepared batch is required. Entity IDs use label and normalized name; each mention keeps its chunk and parent document. `RuleBasedEntityExtractor` uses a vocabulary, not automatic clinical entity discovery. `use_scispacy=True` attempts a spaCy model load; the rule matcher still determines the returned mentions. `RuleBasedRelationshipExtractor` checks same-chunk mentions, sentence cues, ordered endpoints, negation and speculation. It does not connect all co-occurring terms. Test graph preparation additionally filters reviewed rejections. Do not assume that calling generic ingestion reproduces those exclusions.

## 4–5. Patient and query path

- The loader checks supported top-level keys and retains original data separately. The processor derives BMI only when absent and both dimensions are present, rounded to two decimals. It merges missing category names and checks age, gender, height and weight. An additional demographic attribute can make that category nonempty even when all four fields are missing. `False` is not the same input as unreported. There is no general vocabulary or measurement conversion step.
- `QueryProcessor.prepare_patient_context` treats an existing structured model as already processed. Call the processor first if derived fields are needed. The query can omit context. Cleaning collapses whitespace/control characters; `original_query` retains the stripped original, not a generated replacement.
- `PatientAwareQueryGenerator` uses Google GenAI structured JSON, configured temperature 0.1 and output cap 1024 tokens. The normal constructor prefers explicit arguments over environment and settings. `timeout_seconds` in settings is not proof of an enforced per-call timeout. `_filter_grounded_attributes` discards ungrounded selections; generated text review produces warnings, not an independent clinical fact check. Selected fields, optional parameters and phrasing can vary.
- `sanitize_patient_context_for_llm` removes the top-level patient ID and demographic name and filters extra demographic attributes. Free text and arbitrary clinical attributes still require review. Do not supply real records. The model does not construct executable graph statements.
- `process_query` defaults to temporary storage. `retrieval_session` cleans up the per-query payload in `finally` after processing succeeds. Direct callers managing storage must invoke cleanup. The manual runner uses `persist_temp=False` and retains synthetic checkpoints. The audit records local intermediates separately. Neither implies permanent query insertion in PostgreSQL.

## 6. Independent retrieval and hybrid results

Both retrieval YAML files currently select parallel execution and ten hits per method. `top_k` is per method, not a combined limit. The test file changes the BM25 locations.

| Retriever | Actual behavior |
|---|---|
| `BM25Retriever.retrieve` | Reuses `BM25Tokenizer`: lowercase, remove punctuation while retaining word characters and hyphens, minimum length 2. Query tokens without alphanumerics are dropped. `BM25Okapi` uses k1 1.5 and b 0.75. Positive hits only; descending raw score then chunk ID. Returned scores are divided by the highest hit score, not raw BM25 values. |
| `SemanticRetriever.retrieve` | Encodes the nonblank question with `pritamdeka/S-PubMedBert-MS-MARCO` (768, normalized, batch 32, auto device). `DatabaseLoader.similarity_search` requests cosine similarity, minimum 0.0 and `ef_search` 64. Similarity is clamped to the contract range. A weakly related query can still return hits. |
| `GraphRetriever.retrieve` | Case-insensitive exact seed names and labels. Parameterized Cypher with allow-listed relationship types. Entity mode follows `SUPPORTED_BY`. Medical mode requires a direct validated edge with compatible directed endpoints and matching evidence support. Either endpoint can seed the match. No arbitrary multi-hop search. Optional graph parameters are recorded but not applied. More matched seeds and then more seed hits sort first, followed by chunk ID. Score is matched entities divided by the larger of the requested count, observed maximum and one, capped at one. |

`HybridRetriever.retrieve_async` runs enabled tasks concurrently or sequentially, concatenates hits in method order and records successes, failures, warnings and method latency. Empty hits are successful with a warning. A `CuraMindError` can become a method failure; unexpected exceptions propagate. All methods failing raises by default. Corpus membership checks belong to the runner, not `HybridRetriever`. No deduplication or final relevance score occurs here.

## 7. Evidence consolidation and ranking

`RankingPipeline.rank` performs deduplication itself. A preceding manual or audit deduplication is a review/check, not a replacement for that call. Callers must pass evidence metadata and vectors; the ranker does not fetch them. The audit reads joined source data; the manual runner uses fixture metadata after comparing IDs and content to the database.

1. Identical chunk IDs fuse, retaining methods and the maximum available score per method. Identical text with different IDs is not an exact-ID match.
2. Near suppression requires both cosine similarity at least 0.98 and text agreement. Whitespace and narrowly defined editorial/location variants are allowed. A missing text or vector keeps the item separate unless the supplied generator can produce the missing vector from text. Candidates are prioritized by best score, method count and chunk ID descending when `keep_highest_score` is enabled. Groups preserve references to suppressed items. Neither textual nor vector similarity demonstrates clinical equivalence.
3. `RelevanceScorer` computes the following components. The active settings come from `config/ranking.yaml`, not a hard-coded interpretation of project objectives.

| Criterion | Base weight | Signal |
|---|---:|---|
| Query | 30% | Mean available semantic and BM25 scores, otherwise graph/other fallback. Blend retrieval 70% with query-token coverage 30% when both exist; use a sole signal directly. |
| Patient | 30% | Clinical term coverage, with optional nonnegative patient/chunk cosine. If both exist, 70% term and 30% semantic. The audited runner supplies no patient embedding. Selected attributes and supplied context can both contribute. |
| Graph | 15% | Requires graph method and score. Measured zero stays zero. With positive graph score and available query entities, blend 70% graph score and 30% text entity overlap. No extra graph lookup in scoring. |
| Quality | 15% | Mean of explicit numeric quality and/or recognized rubric indicators. Category selects a rubric, not a score. Source labels are retained in the assessment, not independently authenticated. |
| Recency | 10% | Update year overrides publication year. Linear decay against reference 2026, maximum age 15 years, floor 0.10. Invalid/future years are rejected. |

For available criteria \(A\), the active policy uses \(w'_i=w_i/\sum_{j\in A}w_j\) for members and zero elsewhere. The final score is \(\sum_{i\in A} w'_i s_i\), rounded to five decimals. No available weight gives zero with missing flags. Genuine zero remains weighted. `missing_quality_policy` also supports a quality-specific default instead of exclusion. A normalization helper exists; ranking does not automatically min–max rescale the current candidate set. Sort descending by final, query and patient scores, then ascending by chunk ID; ranks start at one.

## 8. Export

`ResultExporter.export` accepts ranked details, validates alignment before limiting and emits the configured formats. Defaults: JSON and CSV, detailed scores, timestamp, no limit, JSON clinical disclaimer. Files are staged, parsed and published with no-replace hard links. Handled publication failures trigger rollback; crash-proof multi-file atomicity is UNVERIFIED. Methods are pipe-separated in CSV, score maps and missing criteria are JSON-encoded cells. Missing scores become JSON nulls or blank CSV cells, not measured zeros. See [wire contracts](Shared-Contracts.md) for omissions. No application UI, patient database write or autonomous clinical recommendation is part of export.
