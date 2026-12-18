# CURAMIND – COMPLETE IMPLEMENTATION ROADMAP

## Agent Development Specification

**Project:** CuraMind – Knowledge Graph-Centric Patient-Aware Clinical Evidence Retrieval and Decision Support

**Implementation Scope:** Python-based document collection, preprocessing, evidence chunking, medical Knowledge Graph construction, hybrid retrieval, patient-aware query generation, evidence deduplication, ranking and evaluation.

**Excluded:** React frontend, FastAPI application, authentication, patient registration interface and deployment.

**Development Strategy:** Project Setup → GitHub Initialization → Shared Data Contracts → Parallel Development of Part 1 and Part 2 → Integration → Evaluation → Final Release.

---

# PHASE 1 – PROJECT INITIALIZATION AND ENVIRONMENT SETUP

**Objective:** Establish the project foundation and development environment.

### Responsibilities

- Python environment setup.
- Virtual environment creation.
- Dependency management.
- Git initialization.
- Environment variable configuration.
- Initial project directory creation.
- Logging configuration.
- Database connectivity preparation.

### Essential Starting Structure

```text
CuraMind/
├── config/
├── data/
│   ├── raw/
│   ├── processed/
│   └── sample/
├── storage/
├── src/
├── scripts/
├── tests/
├── results/
├── .env.example
├── .gitignore
├── requirements.txt
└── README.md
```

### Essential Starting Files

| File                 | Responsibility                                      |
| -------------------- | --------------------------------------------------- |
| requirements.txt     | Python dependencies                                 |
| .env.example         | Database and LLM credentials template               |
| .gitignore           | Exclude credentials, datasets and generated indexes |
| README.md            | Project overview and setup instructions             |
| config/settings.yaml | Central configuration                               |

### Technologies

Python, venv, Git, PyYAML, python-dotenv.

### Deliverables

- Development environment.
- Initial project structure.
- Essential configuration files.

---

# PHASE 2 – GITHUB REPOSITORY SETUP

**Objective:** Establish version control and remote repository.

### Responsibilities

1. Create GitHub repository – CuraMind.
2. Initialize local Git repository.
3. Configure `.gitignore`.
4. Commit initial project structure.
5. Connect remote repository.
6. Push initial commit.
7. Create development branches.

### Branch Structure

| Branch                  | Responsibility                        |
| ----------------------- | ------------------------------------- |
| main                    | Stable project version                |
| part1-data-processing   | Collection and preprocessing          |
| part2-retrieval-ranking | Knowledge base, retrieval and ranking |

### Deliverables

- GitHub repository.
- Initial commit.
- Development branches.

**Restriction:** No API credentials, patient data, large model weights or downloaded source documents in GitHub.

---

# PHASE 3 – SHARED DATA CONTRACTS AND ARCHITECTURAL DEFINITIONS

**Objective:** Establish common data structures before parallel development.

### Responsibilities

- Document metadata schema.
- Evidence chunk schema.
- Common document ID and chunk ID format.
- PostgreSQL table definitions.
- pgvector embedding format.
- BM25 index mapping.
- Neo4j node and relationship schema.
- Retrieval result schema.
- Ranking result schema.
- Configuration conventions.

### Standard Evidence Chunk Schema

```json
{
  "chunk_id": "CAD_DOC_001_CHUNK_001",
  "document_id": "CAD_DOC_001",
  "document_type": "Clinical Guideline",
  "source": "ESC",
  "text": "Clinical evidence text...",
}
```

### Standard Retrieval Result Schema

```json
{
  "chunk_id": "CAD_DOC_001_CHUNK_001",
  "document_id": "CAD_DOC_001",
  "retrieval_method": "BM25",
  "retrieval_score": 0.85
}
```

### Deliverables

- Common JSON schemas.
- Database design.
- Module interface definitions.
- Data exchange conventions.

---

# PART 1 – DATA COLLECTION, PREPROCESSING AND EVIDENCE CHUNK GENERATION

**Objective:** Collect CAD clinical documents and convert them into structured, metadata-enriched evidence chunks.

# PHASE 4 – MEDICAL DOCUMENT COLLECTION

**Responsibilities**

- ESC clinical guideline collection.
- PubMed Central research paper collection.
- Cochrane systematic review collection.
- PubMed RCT publication collection.
- ClinicalTrials.gov record collection.
- CAD relevance filtering.
- Document metadata extraction.
- Unique document ID generation.
- Original document storage.
- Source URL preservation.
- Duplicate document prevention.

### Sources and Technologies

| Category               | Source             | Technology                  |
| ---------------------- | ------------------ | --------------------------- |
| Clinical Guidelines    | ESC                | Python Requests             |
| Original Research      | PMC                | NCBI E-utilities, BioC API  |
| Systematic Reviews     | Cochrane Library   | Permitted retrieval, Python |
| RCT Publications       | PubMed / PMC       | NCBI E-utilities, BioC API  |
| Clinical Trial Records | ClinicalTrials.gov | API v2                      |

### Main Files

- `esc_collector.py`
- `pmc_collector.py`
- `cochrane_collector.py`
- `pubmed_collector.py`
- `clinical_trials_collector.py`

### Deliverables

- Raw CAD documents.
- Document metadata.
- Collection inventory.

---

# PHASE 5 – DOCUMENT EXTRACTION AND CLEANING

**Responsibilities**

- PDF text extraction.
- HTML parsing.
- XML parsing.
- JSON extraction.
- Text normalization.
- Header and footer removal.
- Formatting artifact removal.
- Clinical terminology preservation.
- Numerical value preservation.
- Extraction error handling.

### Technologies

- PyMuPDF.
- BeautifulSoup4.
- Python ElementTree.
- Python JSON.
- Regular Expressions.

### Main Files

- `document_loader.py`
- `text_extractor.py`
- `text_cleaner.py`

### Deliverables

- Extracted document text.
- Cleaned clinical documents.

---

# PHASE 6 – DOCUMENT STRUCTURING AND SECTION IDENTIFICATION

**Responsibilities**

- Document type identification.
- Heading extraction.
- Section identification.
- Section hierarchy preservation.
- Guideline recommendation identification.
- Research section identification.
- Clinical trial field organization.
- Table and outcome association preservation.

### Technologies

- Python.
- Regular Expressions.
- Custom heading-based parsing.

### Main File

- `section_parser.py`

### Deliverables

- Section-structured clinical documents.

---

# PHASE 7 – METADATA EXTRACTION AND EVIDENCE CHUNK GENERATION

**Responsibilities**

**Metadata Extraction**

- Title.
- Document type.
- Source.
- Publication year.
- DOI when available.
- Source URL.
- Document ID.
- Chunk ID.

**Evidence Chunking**

- Section-aware chunking.
- Category-specific chunk sizes.
- Token counting.
- Chunk-size validation.
- Overlap configuration.
- Clinical recommendation preservation.
- Numerical outcome preservation.
- Chunk metadata association.
- JSONL output generation.

### Chunking Configuration

| Document Category      |     Chunk Size |   Overlap |
| ---------------------- | -------------: | --------: |
| Clinical Guidelines    |     500 tokens | 75 tokens |
| Original Research      |     500 tokens | 75 tokens |
| Systematic Reviews     |     500 tokens | 75 tokens |
| RCT Publications       |     450 tokens | 60 tokens |
| Clinical Trial Records | 250–350 tokens |  0 tokens |

### Technologies

- Python.
- tiktoken.
- Pydantic.

### Main Files

- `metadata_extractor.py`
- `chunk_generator.py`
- `preprocessing_pipeline.py`

### Deliverables

- Cleaned documents.
- Structured evidence chunks.
- Metadata-enriched JSONL dataset.
- Common document and chunk identifiers.

### Part 1 Completion Criteria

- All five document categories represented.
- Supported formats extracted.
- Sections correctly identified.
- Chunking configuration applied.
- Metadata validated.
- Source traceability preserved.

---

# PART 2 – KNOWLEDGE BASE, PATIENT-AWARE RETRIEVAL AND EVIDENCE RANKING

**Objective:** Construct the three retrieval systems and implement patient-aware evidence retrieval, deduplication, ranking and evaluation.

# PHASE 8 – MEDICAL KNOWLEDGE BASE CONSTRUCTION

**Objective:** Load processed evidence into PostgreSQL, pgvector, BM25 and Neo4j.

### A. PostgreSQL Storage

**Responsibilities**

- Database schema creation.
- Document metadata storage.
- Evidence chunk storage.
- Document–chunk relationships.
- Unique ID constraints.
- Database indexing.

**Technology:** PostgreSQL.

### B. Biomedical Vector Storage

**Responsibilities**

- Biomedical embedding model loading.
- Evidence chunk embedding generation.
- Embedding dimension validation.
- Chunk-to-embedding mapping.
- Vector storage.
- Cosine similarity indexing.

**Technologies:** Sentence-Transformers, pgvector.

### C. BM25 Index Construction

**Responsibilities**

- Evidence tokenization.
- BM25 corpus construction.
- Keyword indexing.
- Chunk ID mapping.
- Index serialization.

**Technology:** `rank_bm25`.

### D. Knowledge Graph Construction

**Responsibilities**

- Medical entity extraction.
- Disease, symptom, medication, treatment and risk factor identification.
- Clinical relationship extraction using predefined rules and entity patterns.
- Node and relationship definition.
- Graph construction.
- Evidence chunk linking.
- Graph data loading.
- Graph connectivity validation.

**Technologies:** ScispaCy, Python, Neo4j Community Edition, Cypher.

### Main Files

- `database_loader.py`
- `embedding_generator.py`
- `bm25_builder.py`
- `entity_extractor.py`
- `relationship_extractor.py`
- `graph_builder.py`
- `knowledge_base_pipeline.py`
- `schema.sql`
- `graph_schema.cypher`

### Deliverables

- PostgreSQL evidence database.
- pgvector index.
- BM25 index.
- Neo4j Medical Knowledge Graph.

### Completion Criteria

- All evidence chunks loaded.
- Embeddings generated and stored.
- BM25 index searchable.
- Graph entities and relationships created.
- Common chunk IDs maintained.

---

# PHASE 9 – PATIENT CONTEXT PROCESSING

**Objective:** Ingest structured JSON patient data from an external source, validate it with Pydantic, normalize all seven clinical categories, calculate BMI when available, and produce a standardized patient context output.

### Responsibilities

**Patient Loader (`patient_loader.py`)**

- Load structured JSON patient payloads from an external source or file.
- Validate JSON structure and types using Pydantic models.
- Handle missing or optional categories and optional fields (`attributes`, `text`, optional demographics) without failing on partial patient records.
- Preserve the original JSON input (`raw_input`) for traceability and database persistence.

**Context Processor (`context_processor.py`)**

- Validate and normalize `Demographics` predefined fields (`name`, `age`, `gender`, `height_cm`, `weight_kg`) and optional additional key-value attributes (`additional_attributes`).
- Automatically calculate `bmi = round(weight_kg / ((height_cm / 100) ** 2), 2)` when both `height_cm` and `weight_kg` are available and positive; leave `bmi` as `null` when either measurement is missing.
- Process the remaining six clinical categories (`Symptoms`, `Medical History`, `Medication History`, `Clinical Measurements`, `Diagnostic Findings`, `Lifestyle and Risk Factors`), each supporting optional `attributes` (key-value pairs) and optional `text` (free-text clinical information) provided together or independently.
- Normalize clinical terms, units, and key-value structures while preserving original `text`.
- Identify missing categories and missing demographic/clinical fields.
- Generate the standardized structured patient context output for PostgreSQL (`patient_profiles`, `patient_context`) and Phase 10 query processing.

### Patient Categories and Input Schema

1. **Demographics** (`demographics`):
   - Predefined fields: `name`, `age`, `gender`, `height_cm`, `weight_kg` (all optional/nullable except when provided, validated for valid ranges).
   - Additional attributes: `additional_attributes` (optional key-value dictionary for extra demographic fields).
2. **Symptoms** (`symptoms`): `{ "attributes": { ... } | null, "text": "..." | null }`
3. **Medical History** (`medical_history`): `{ "attributes": { ... } | null, "text": "..." | null }`
4. **Medication History** (`medication_history`): `{ "attributes": { ... } | null, "text": "..." | null }`
5. **Clinical Measurements** (`clinical_measurements`): `{ "attributes": { ... } | null, "text": "..." | null }`
6. **Diagnostic Findings** (`diagnostic_findings`): `{ "attributes": { ... } | null, "text": "..." | null }`
7. **Lifestyle and Risk Factors** (`lifestyle_and_risk_factors`): `{ "attributes": { ... } | null, "text": "..." | null }`

### Standardized Patient Context JSON Structure

```json
{
  "patient_id": "550e8400-e29b-41d4-a716-446655440000",
  "demographics": {
    "name": "John Doe",
    "age": 62,
    "gender": "Male",
    "height_cm": 172.0,
    "weight_kg": 81.5,
    "bmi": 27.55,
    "additional_attributes": {
      "ethnicity": "South Asian"
    }
  },
  "symptoms": {
    "attributes": { "chest_pain": true, "breathlessness": true },
    "text": "Exertional chest pain and mild breathlessness on climbing stairs."
  },
  "medical_history": {
    "attributes": { "hypertension": true, "diabetes": true },
    "text": "History of hypertension and type 2 diabetes mellitus."
  },
  "medication_history": {
    "attributes": { "current_medications": ["Aspirin 75 mg"], "allergies": [] },
    "text": "Currently taking aspirin 75 mg daily; no known drug allergies."
  },
  "clinical_measurements": {
    "attributes": { "blood_pressure": "146/88 mmHg", "heart_rate_bpm": 78 },
    "text": "BP 146/88 mmHg, HR 78 bpm."
  },
  "diagnostic_findings": {
    "attributes": { "ecg": "nonspecific ST-T changes", "lvef_pct": 55 },
    "text": "Resting ECG shows nonspecific ST-T changes; echocardiography LVEF 55%."
  },
  "lifestyle_and_risk_factors": {
    "attributes": { "smoking": "current", "family_history_cad": true },
    "text": "Current smoker with family history of CAD."
  },
  "missing_categories": [],
  "missing_fields": []
}
```

### Technologies

Python, Pydantic, JSON.

### Main Files

- `patient_loader.py`
- `context_processor.py`

### Deliverables

- Pydantic-validated patient input loader.
- Standardized structured patient context output (with computed BMI and missing-field metadata).

---

# PHASE 10 – CLINICAL QUERY PROCESSING AND PATIENT-AWARE QUERY GENERATION

**Objective:** Use the Gemini LLM to transform the original clinical query and validated structured patient JSON into three validated retrieval-specific queries with temporary per-query storage.

**Responsibilities**

**Query Processing (`query_processor.py`)**

- Accept natural-language clinical query alongside patient JSON file path, JSON string, decoded `dict`, `LoadedPatientInput`, or already-processed `StructuredPatientContext` (avoiding re-processing already-processed contexts).
- Route raw patient inputs through `PatientInputLoader` (preserving `raw_json` and `original_dict` locally) and optional `PatientContextProcessor` before invoking Gemini.
- Clean and normalize the original clinical query while preserving it verbatim.
- Coordinate patient-aware query generation and validate outputs with Pydantic.
- Manage temporary per-query storage (`TemporaryQueryStore`: local per-query JSON file or in-memory store keyed by `query_id`, e.g., `QUERY_001`) without persisting generated retrieval queries permanently in PostgreSQL.
- Delete temporary query files after all retrieval operations complete, including during error handling (`retrieval_session`).

**Patient Context Selection & Patient-Aware Query Generation (`patient_aware_query_generator.py`)**

- Strip direct patient identifiers (`patient_id`, `demographics.name`, and PII keys via `sanitize_patient_context_for_llm`) before transmitting context to Gemini, and never log patient-identifying data or complete patient payloads.
- Send the clinical query and sanitized clinical context (including calculated BMI when present and missing-category/field indicators) to the configurable Gemini LLM (`gemini-3.1-flash-lite` default).
- Classify the clinical intent.
- Select only patient attributes relevant to the query (excluding irrelevant attributes, never treating missing information as a negative clinical finding, and never inventing patient attributes — enforced via `_verify_selected_attributes_grounded`).
- Generate three retrieval-specific representations without generating diagnosis/treatment recommendations or unrestricted executable Cypher:
  - **BM25 Query:** `{"keywords": [...]}` containing relevant medical keywords, clinical terms, and important phrases.
  - **Semantic Query:** Patient-aware natural-language query preserving the original clinical question and incorporating relevant patient context.
  - **Graph Query:** Structured parameters (`entities`: list of `{"name", "type"}`, `relationships`: list of allowed Neo4j relationship types, `parameters`: structured dictionary) — never unrestricted Cypher generated directly by Gemini.
- Validate Gemini output with Pydantic and handle incomplete or invalid LLM responses safely.

### Output Structure

```json
{
  "query_id": "QUERY_001",
  "bm25_query": {
    "keywords": ["coronary artery disease", "chest pain"]
  },
  "semantic_query": "Patient-aware natural-language query...",
  "graph_query": {
    "entities": [
      {
        "name": "Coronary Artery Disease",
        "type": "Disease"
      },
      {
        "name": "Chest Pain",
        "type": "Symptom"
      }
    ],
    "relationships": ["HAS_SYMPTOM"],
    "parameters": {}
  }
}
```

### Technologies

- Python.
- Gemini 2.5 Flash-Lite API (`google-genai`, configurable model).
- Pydantic.

### Main Files

- `query_processor.py`
- `patient_aware_query_generator.py`

### Deliverables

- Processed clinical query with original query preserved.
- Clinical intent and selected relevant patient attributes.
- Validated BM25, semantic, and structured Graph queries.
- Temporary per-query storage and cleanup lifecycle.

---

# PHASE 11 – HYBRID EVIDENCE RETRIEVAL

**Responsibilities**

### A. BM25 Retrieval

- Keyword query processing.
- BM25 scoring.
- Top-K evidence retrieval.

### B. Semantic Retrieval

- Query embedding generation.
- pgvector similarity search.
- Cosine similarity scoring.
- Top-K evidence retrieval.

### C. Knowledge Graph Retrieval

- Medical entity identification.
- Cypher query execution.
- Entity and relationship matching.
- Supporting evidence retrieval.

### D. Hybrid Retrieval

- Retrieval execution.
- Candidate evidence collection.
- Retrieval score preservation.
- Chunk ID preservation.
- Result consolidation.

### Technologies

- rank_bm25.
- Sentence-Transformers.
- pgvector.
- Neo4j.
- Cypher.
- Python.

### Main Files

- `bm25_retriever.py`
- `semantic_retriever.py`
- `graph_retriever.py`
- `hybrid_retriever.py`

### Deliverables

- BM25 results.
- Semantic results.
- Graph results.
- Combined candidate evidence.

---

# PHASE 12 – EVIDENCE DEDUPLICATION AND FUSION

**Responsibilities**

**Exact Duplicate Detection**

- Common chunk ID comparison.
- Duplicate record removal.
- Retrieval method preservation.
- Retrieval score preservation.

**Near-Duplicate Detection**

- Different chunk ID comparison.
- Embedding similarity calculation.
- Configurable similarity threshold.
- Overlapping evidence identification.
- Duplicate grouping or suppression.
- Original source preservation.

**Evidence Fusion**

- Retrieval result consolidation.
- Unique evidence collection.
- Metadata preservation.
- Source reference preservation.

### Technologies

Python, Sentence-Transformers, Cosine Similarity.

### Main File

- `evidence_deduplicator.py`

### Deliverables

- Consolidated evidence records.
- Duplicate-free evidence list.
- Near-duplicate identification records.

---

# PHASE 13 – PATIENT-AWARE EVIDENCE RANKING

**Objective:** Calculate weighted relevance scores and generate final evidence ordering.

### Ranking Criteria

| Criterion                 | Weight | Responsibility                               |
| ------------------------- | -----: | -------------------------------------------- |
| Query Relevance           |    30% | Query-to-evidence relevance                  |
| Patient Context Relevance |    30% | Patient attribute matching                   |
| Knowledge Graph Relevance |    15% | Entity and relationship relevance            |
| Evidence Quality          |    15% | Source type and available quality indicators |
| Evidence Recency          |    10% | Publication and update dates                 |

### Responsibilities

- Query relevance calculation.
- Patient context relevance calculation.
- Graph relevance calculation.
- Evidence quality scoring.
- Publication recency scoring.
- Score normalization between 0 and 1.
- Weighted score calculation.
- Descending score sorting.
- Individual score preservation.
- Final ranking generation.

### Scoring Formula

Final Score = (0.30 × Q) + (0.30 × P) + (0.15 × G) + (0.15 × C) + (0.10 × R)

### Technologies

Python, Scikit-learn, Sentence-Transformers, Neo4j, PostgreSQL.

### Main Files

- `relevance_scorer.py`
- `ranking_pipeline.py`

### Deliverables

- Individual criterion scores.
- Final weighted scores.
- Patient-aware ranked evidence.

---

# PHASE 14 – EVIDENCE EXPORT

**Objective:** Export Step 6 ranked clinical evidence (`RankingPipelineOutput`) to validated JSON and CSV files with source traceability and configurable output options.

**Responsibilities**

- Accept Step 6 `RankingPipelineOutput` directly without manual field conversion.
- Manage export output directory (`config/settings.yaml` `export.output_dir`, default `results/ranked_evidence`) and sanitized timestamped filenames.
- Enforce optional `top_k` export limits and `include_detailed_scores` / `include_clinical_disclaimer` configuration flags.
- Include query context (`query_id`, `original_query`, `patient_aware_query`), document metadata (`document_id`, `chunk_id`, `title`, `document_type`, `source`, `publication_year`, `source_url`), and evidence scoring (`content`, `retrieval_methods`, `individual_retrieval_scores`, five criterion scores, `final_score`, `final_rank`).
- Represent unavailable metadata/scores consistently as `null` (JSON) or empty string (CSV) without inventing values.
- Validate exported JSON and CSV files post-write (`ExportBundle` Pydantic validation and CSV header/row verification).

### Export Output Structure

**JSON Export (`ExportBundle`):**
- Top-level fields: `query_id`, `original_query`, `patient_aware_query`, `total_results`, `exported_at`, `clinical_disclaimer`, `results` (`list[ExportedRankedEvidenceItem]`).
- Per-item fields: `query_id`, `original_query`, `patient_aware_query`, `document_id`, `chunk_id`, `title`, `document_type`, `source`, `publication_year`, `source_url`, `content`, `retrieval_methods`, `individual_retrieval_scores`, `query_relevance`, `patient_relevance`, `graph_relevance`, `evidence_quality`, `evidence_recency`, `final_score`, `final_rank`.

**CSV Export Columns:**
- `query_id, original_query, patient_aware_query, document_id, chunk_id, title, document_type, source, publication_year, source_url, content, retrieval_methods` + (when `include_detailed_scores: true`: `individual_retrieval_scores, query_relevance, patient_relevance, graph_relevance, evidence_quality, evidence_recency`) + `final_score, final_rank`.

### Technologies

Python, JSON, CSV, Pydantic.

### Main File

- `src/output/result_exporter.py` (`ResultExporter`)

### Deliverables

- Ranked evidence JSON (`ExportBundle`).
- Ranked evidence CSV.
- Export configuration in `config/settings.yaml` (`export:` section).
- Source traceability records.

---

# PHASE 15 – RETRIEVAL AND RANKING EVALUATION

**Responsibilities**

**Evaluation Dataset**

- CAD clinical query preparation.
- Patient profile preparation.
- Manual evidence relevance labelling.
- Relevance grade definition.
- Ground-truth dataset creation.

**Retrieval Evaluation**

1. BM25-only retrieval.
2. Semantic-only retrieval.
3. Knowledge Graph-only retrieval.
4. Hybrid retrieval without patient context.
5. Patient-aware hybrid retrieval.

**Ranking Evaluation**

- Patient-aware ranking comparison.
- Ranking with and without patient context.
- Deduplication impact analysis.
- Ranking weight comparison.

**Evaluation Metrics**

- Precision\@K.
- Recall\@K.
- MRR.
- MAP.
- nDCG.
- Patient-context relevance.

**Result Analysis**

- Retrieval comparison.
- Ranking comparison.
- Metric calculation.
- Performance tables.
- Experimental reporting.

### Main Files

- `test_queries.json`
- `relevance_labels.json`
- `retrieval_evaluator.py`
- `ranking_evaluator.py`
- `metrics.py`

### Deliverables

- Retrieval evaluation results.
- Ranking evaluation results.
- Experimental comparison reports.

---

# PHASE 16 – INTEGRATION AND FINAL GITHUB RELEASE

**Objective:** Integrate both development parts and finalize the repository.

### Responsibilities

- Validate Part 1 output against the shared schema.
- Connect Part 1 and Part 2.
- Load actual evidence chunks into all retrieval resources.
- Verify common chunk IDs.
- Execute end-to-end retrieval.
- Execute deduplication and ranking.
- Validate final evidence exports.
- Run automated tests.
- Merge development branches.
- Resolve Git conflicts.
- Update README.
- Remove temporary files.
- Verify dependency and configuration files.
- Push stable implementation to `main`.

### Deliverables

- Integrated CuraMind retrieval system.
- Verified source code.
- Final GitHub repository.
- Technical documentation.
- Evaluation reports.

---

# DEVELOPMENT EXECUTION ORDER

| Order | Phase                                | Execution            |
| ----: | ------------------------------------ | -------------------- |
|     1 | Project Initialization               | Sequential           |
|     2 | GitHub Setup                         | Sequential           |
|     3 | Shared Data Contracts                | Sequential           |
|   4–7 | Part 1: Collection and Preprocessing | Parallel with Part 2 |
|  8–15 | Part 2: Retrieval and Ranking        | Parallel with Part 1 |
|    16 | Integration and Final Release        | Sequential           |

## Parallel Development Arrangement

**Part 1 – Data Preparation**

- Document collection.
- Document extraction.
- Text cleaning.
- Section identification.
- Metadata extraction.
- Evidence chunking.
- Chunk validation.

**Part 2 – Retrieval and Ranking**

- Database setup.
- Embedding generation implementation.
- BM25 construction.
- Knowledge Graph construction.
- Patient context processing.
- Patient-aware query generation.
- Hybrid retrieval.
- Deduplication.
- Weighted ranking.
- Evaluation framework.

**Parallel Development Rule:** Part 2 must use sample evidence chunks conforming to the shared schema until Part 1 produces the actual dataset. Final database loading and end-to-end integration must use validated Part 1 outputs.

---

# AGENT DEVELOPMENT RULES

1. Create folders and files dynamically as each phase begins.
2. Do not generate the complete project structure upfront.
3. Implement one phase at a time.
4. Verify each phase before proceeding.
5. Maintain shared data schemas across both development parts.
6. Use common `document_id` and `chunk_id`.
7. Use JSON/JSONL for structured data exchange.
8. Keep configuration values outside implementation files.
9. Use environment variables for credentials.
10. Preserve original source references throughout the pipeline.
11. Separate one-time document ingestion from repeated query execution.
12. Avoid frontend, FastAPI and deployment implementation.
13. Run relevant tests before marking a phase complete.
14. Commit completed milestones to the appropriate Git branch.
15. Do not claim successful implementation without execution and validation.

---

# FINAL PROJECT OUTPUT

- CAD clinical document dataset.
- Cleaned and structured documents.
- Evidence chunk dataset.
- PostgreSQL evidence database.
- pgvector semantic index.
- BM25 retrieval index.
- Neo4j Medical Knowledge Graph.
- Patient-aware query generation.
- Hybrid evidence retrieval.
- Evidence deduplication.
- Patient-aware weighted ranking.
- Ranked evidence JSON and CSV.
- Retrieval and ranking evaluation reports.
- GitHub source repository and documentation.

**Final Architecture:**

**Project Setup → GitHub → Shared Data Contracts → Part 1 and Part 2 Parallel Development → Integration → Evaluation → Final Release.**
