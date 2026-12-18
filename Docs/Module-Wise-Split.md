# CURAMIND – TECHNICAL DESIGN AND IMPLEMENTATION
## Finalized Module-Wise Architecture

### Module 1: Medical Document Collection

**Objective:** Collection of CAD-related clinical evidence from selected medical sources.

**Document Categories and Sources:**

- **Clinical Practice Guidelines**
  - Source: ESC Guidelines
  - Collection: CAD diagnosis, risk assessment, symptoms, treatment recommendations, medications, PCI, CABG, follow-up.
  - Technology: Python, Requests.

- **Original Clinical Research Papers**
  - Source: PubMed Central
  - Collection: Abstracts, methodology, patient population, findings, results, conclusions.
  - Technology: NCBI E-utilities, BioC API.

- **Systematic Reviews and Meta-Analyses**
  - Source: Cochrane Library
  - Collection: Review objectives, included studies, treatment comparisons, pooled results, evidence quality.
  - Technology: Manual retrieval, Python extraction.

- **Randomized Controlled Trials (RCTs)**
  - Source: PubMed / PubMed Central
  - Collection: Study design, patient characteristics, interventions, treatment groups, outcomes, results, adverse events.
  - Technology: NCBI E-utilities, BioC API.

- **Clinical Trial Records**
  - Source: ClinicalTrials.gov
  - Collection: Trial ID, objectives, eligibility criteria, interventions, study design, outcomes, status, posted results.
  - Technology: ClinicalTrials.gov API v2.

**Implementation Process:**
1. CAD document identification.
2. Source selection and retrieval.
3. Document downloading / API extraction.
4. Original format preservation.
5. Document ID assignment.
6. Metadata and source URL collection.
7. Raw document storage.

**Output:** CAD clinical documents in PDF, HTML, XML and JSON formats.

---

### Module 2: Document Preprocessing

**Objective:** Conversion of collected documents into structured clinical evidence chunks.

**Technologies:**
- PDF Extraction – PyMuPDF.
- HTML Extraction – BeautifulSoup4.
- XML Extraction – Python ElementTree.
- JSON Extraction – Python JSON.
- Text Cleaning – Python, Regular Expressions.
- Section Identification – Python, heading-based parsing.
- Chunking – Custom Python chunking pipeline.
- Tokenization and Token Counting – tiktoken.
- Metadata Validation – Pydantic.

**Chunking Configuration:**

| Document Category | Chunk Size | Overlap |
|---|---:|---:|
| Clinical Practice Guidelines | 500 tokens | 75 tokens |
| Original Research Papers | 500 tokens | 75 tokens |
| Systematic Reviews / Meta-Analyses | 500 tokens | 75 tokens |
| RCT Publications | 450 tokens | 60 tokens |
| Clinical Trial Records | 250–350 tokens | 0 tokens |

**Implementation Process:**
1. Document text extraction.
2. Formatting noise removal.
3. Document section identification.
4. Section-aware text chunking.
5. Token counting and chunk-size validation.
6. Preservation of clinical recommendations and supporting explanations.
7. Unique document ID and chunk ID generation.
8. Metadata association.
9. Structured chunk record generation.

**Chunk Metadata:**
- chunk_id
- document_id
- title
- document_type
- section
- publication_year
- source
- DOI (when available)
- text
- chunk_index
- token_count
- source_url

**Output:** Cleaned, structured and metadata-enriched clinical evidence chunks.

---

### Module 3: Medical Knowledge Base Construction

**Objective:** Construction of three complementary evidence retrieval resources.

**Technologies:**
- Relational Database – Supabase PostgreSQL.
- Vector Storage – pgvector.
- Embedding Generation – BioBERT-based Sentence-Transformers model.
- Keyword Retrieval – BM25 using rank_bm25.
- Knowledge Graph – Neo4j Community Edition.
- Medical Entity Extraction – ScispaCy.
- Graph Query Language – Cypher.

**Implementation Process:**

**1. Relational Evidence Storage**
- Document metadata storage.
- Chunk text storage.
- Document ID and chunk ID storage.
- Source reference storage.
- Technology: Supabase PostgreSQL.

**2. Vector Knowledge Storage**
- Clinical chunk embedding generation.
- Biomedical semantic representation.
- Embedding storage.
- Similarity search support.
- Technology: Sentence-Transformers, pgvector.

**3. BM25 Index Construction**
- Evidence text tokenization.
- Searchable text indexing.
- Keyword-based retrieval preparation.
- Technology: rank_bm25.

**4. Knowledge Graph Construction**
- Medical entity extraction.
- Disease, symptom, medication, treatment and risk factor identification.
- Clinical relationship extraction using predefined rules and entity patterns.
- Node and relationship creation.
- Supporting document and chunk ID linking.
- Technology: ScispaCy, Python, Neo4j, Cypher.

**Proposed Graph Entities:**
- Disease
- Symptom
- Medication
- Treatment
- Risk Factor
- Diagnostic Test
- Clinical Outcome
- Document / Evidence Chunk

**Output:** Supabase PostgreSQL, pgvector index, BM25 index and Neo4j Medical Knowledge Graph.

---

### Module 4: Patient Context Processing

**Objective:** Ingestion, Pydantic validation, and standardization of structured JSON patient clinical information received from an external source.

**Patient Context Input Format:** Structured JSON containing seven categories:

**1. Demographics (`demographics`)**
- Predefined fields: `name`, `age`, `gender`, `height_cm`, `weight_kg`
- `bmi` – Automatically calculated when both `height_cm` and `weight_kg` are available (`weight_kg / ((height_cm / 100) ** 2)`); `null` otherwise
- `additional_attributes` – Optional key-value pairs for extra demographic attributes

**2–7. Clinical Categories (`symptoms`, `medical_history`, `medication_history`, `clinical_measurements`, `diagnostic_findings`, `lifestyle_and_risk_factors`)**

Each of the six remaining categories accepts an object containing two optional fields, which can be provided together or independently:
- `attributes` – Optional structured key-value pairs (e.g., `{"hypertension": true, "blood_pressure": "146/88 mmHg"}`)
- `text` – Optional free-text clinical information

Representative clinical content per category:
- **2. Symptoms (`symptoms`)** – Chest pain, breathlessness, fatigue, dizziness, palpitations
- **3. Medical History (`medical_history`)** – Previous CAD, myocardial infarction, heart failure, stroke, hypertension, diabetes, high cholesterol, kidney disease
- **4. Medication History (`medication_history`)** – Current medications, dosages, allergies, previous treatments
- **5. Clinical Measurements (`clinical_measurements`)** – Blood pressure, heart rate, cholesterol, blood glucose
- **6. Diagnostic Findings (`diagnostic_findings`)** – ECG, echocardiography, coronary angiography
- **7. Lifestyle and Risk Factors (`lifestyle_and_risk_factors`)** – Smoking, alcohol use, physical activity, family history of CAD

**Standardized Patient JSON Structure:**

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

**Technologies:**
- Patient Input Source – External Structured JSON.
- Data Validation – Pydantic.
- Patient Storage – Supabase PostgreSQL (`patient_profiles`, `patient_context`).
- BMI Calculation and Normalization – Python.

**Implementation Process:**
1. **Patient Loading (`patient_loader.py`):** Ingest structured JSON patient payload from external source, validate schema and types via Pydantic, and gracefully handle missing categories or optional `attributes`/`text` fields.
2. **Original Input Preservation:** Serialize and preserve the original JSON input in `patient_context.raw_input`.
3. **Demographic Processing & BMI Calculation (`context_processor.py`):** Validate predefined demographic fields (`name`, `age`, `gender`, `height_cm`, `weight_kg`) and optional `additional_attributes`; compute BMI when `height_cm` and `weight_kg` are available.
4. **Category Normalization:** Normalize structured `attributes` and preserve/clean optional `text` across the six remaining clinical categories (whether provided together or independently).
5. **Missing Attribute Identification:** Record absent categories or missing demographic/clinical fields in `missing_categories` / `missing_fields`.
6. **Patient Context Storage:** Persist demographic profile (`patient_profiles`) and structured category records (`patient_context.structured_context`) in PostgreSQL.
7. **Standardized Output:** Emit standardized `StructuredPatientContext` JSON/Pydantic output for Module 5 query processing.

**Output:** Standardized, Pydantic-validated structured patient context profile containing demographics (with computed BMI when height and weight are available), normalized `attributes` and `text` across all available categories, and missing-field metadata.

---

### Module 5: Clinical Query Processing and Patient-Aware Query Generation

**Objective:** Generation of patient-aware clinical queries for three retrieval methods using Gemini LLM and Pydantic validation.

**Technologies:**
- Query Preprocessing – Python.
- Clinical Intent Classification – Gemini 2.5 Flash-Lite API (configurable).
- Patient Attribute Selection – Gemini API, Pydantic/Python validation.
- Query Reformulation – Gemini API.
- Structured Output Validation – Pydantic.
- Temporary Query Storage – Local per-query JSON file or in-memory store (cleaned up after retrieval).

**Implementation Process:**
1. Accept natural-language clinical query alongside patient JSON file path, JSON string, decoded `dict`, `LoadedPatientInput`, or already-processed `StructuredPatientContext`.
2. Route raw patient inputs through `PatientInputLoader` (preserving `raw_json` and `original_dict` locally) and optional `PatientContextProcessor` before query generation (skipping re-processing for already-processed `StructuredPatientContext`).
3. Clean and normalize the clinical query while preserving the original query.
4. Strip direct patient identifiers (`patient_id`, `demographics.name`, and PII keys) via `sanitize_patient_context_for_llm` before sending clinical context to the configurable Gemini LLM.
5. Classify clinical intent and select only query-relevant clinical attributes (never interpreting missing information as a negative clinical finding, never inventing attributes, and never generating diagnosis/treatment recommendations).
6. Generate three retrieval-specific query representations (without generating unrestricted executable Cypher directly from Gemini).
7. Validate LLM structured JSON output using Pydantic (`GeneratedQueryPayload` / `QueryProcessingResult`), verify attribute grounding, and handle incomplete or invalid responses.
8. Store generated queries temporarily in a local per-query JSON file or in-memory structure keyed by `query_id` (not stored permanently in PostgreSQL), and delete temporary files after retrieval completes (including on error via `retrieval_session`).

**Three Retrieval Query Representations:**

**BM25 Query**
- `keywords`: List of relevant medical keywords, clinical terms, and important phrases.

**Semantic Query**
- Patient-aware natural-language query preserving the original clinical question and including relevant patient context.

**Knowledge Graph Query**
- Structured graph parameters (`entities` with `name` and `type`, `relationships` using allowed graph relationship types, and `parameters` dictionary) — no unrestricted Cypher generated directly by Gemini.

**Example:**

Original Query:

"What treatment options are available for coronary artery disease?"

Selected Patient Context:
- Age: 62
- Gender: Male
- Symptoms: Chest pain
- Conditions: Hypertension, diabetes
- Medication: Aspirin
- Lifestyle: Current smoker

Generated Output Structure:

```json
{
  "query_id": "QUERY_001",
  "bm25_query": {
    "keywords": [
      "coronary artery disease",
      "treatment",
      "chest pain",
      "hypertension",
      "diabetes",
      "aspirin",
      "smoking"
    ]
  },
  "semantic_query": "What treatment options are available for coronary artery disease in a 62-year-old male with chest pain, hypertension, diabetes, current aspirin use, and smoking history?",
  "graph_query": {
    "entities": [
      { "name": "Coronary Artery Disease", "type": "Disease" },
      { "name": "Chest Pain", "type": "Symptom" },
      { "name": "Aspirin", "type": "Medication" },
      { "name": "Smoking", "type": "RiskFactor" }
    ],
    "relationships": ["HAS_SYMPTOM", "TREATED_BY", "ASSOCIATED_WITH"],
    "parameters": {}
  }
}
```

**Output:** Validated patient-aware BM25, semantic, and structured Knowledge Graph queries stored temporarily per `query_id`.

---

### Module 6: Hybrid Evidence Retrieval

**Objective:** Retrieval of relevant clinical evidence from three complementary retrieval resources.

**Technologies:**
- Keyword Retrieval – rank_bm25.
- Semantic Retrieval – Sentence-Transformers, pgvector.
- Graph Retrieval – Neo4j, Cypher.
- Parallel Execution – Python asyncio.
- Backend Orchestration – FastAPI.

**Implementation Process:**

**1. BM25 Keyword Retrieval**
- BM25 query input.
- Tokenized query processing.
- Keyword matching.
- BM25 relevance scoring.
- Evidence chunk retrieval.

**2. Dense Semantic Retrieval**
- Semantic query input.
- Query embedding generation.
- pgvector similarity search.
- Cosine similarity scoring.
- Relevant evidence chunk retrieval.

**3. Knowledge Graph Retrieval**
- Medical entity identification.
- Relationship matching.
- Cypher query execution.
- Connected evidence identification.
- Supporting chunk retrieval.

**4. Candidate Evidence Collection**
- Three retrieval result collection.
- Common chunk ID preservation.
- Retrieval score preservation.
- Source metadata collection.
- Candidate evidence consolidation.

**Output:** Combined candidate evidence from BM25, semantic retrieval and Knowledge Graph retrieval.

---

### Module 7: Evidence Deduplication, Fusion and Patient-Aware Ranking

**Objective:** Duplicate removal, evidence consolidation and patient-aware evidence ranking.

#### A. Evidence Fusion and Deduplication

**Technologies:**
- Evidence Fusion – Python.
- Exact Duplicate Detection – Python Set / Dictionary.
- Near-Duplicate Detection – Sentence-Transformers.
- Similarity Calculation – Cosine Similarity.
- Metadata Retrieval – Supabase PostgreSQL.

**Implementation Process:**
1. Collect results from all three retrieval methods.
2. Merge candidate evidence into one list.
3. Group evidence using common chunk IDs.
4. Remove exact duplicate chunk records.
5. Preserve retrieval methods and associated scores.
6. Compare different chunk IDs using embedding similarity.
7. Identify substantially overlapping evidence.
8. Group or suppress near-duplicates while retaining source references.
9. Generate consolidated unique evidence list.

**Important Deduplication Rules:**
- Same chunk ID – Exact duplicate.
- Different chunk IDs with substantially overlapping text – Near-duplicate candidate.
- Different sections of the same document – Separate evidence unless substantially overlapping.
- Multiple retrieval methods returning the same chunk – One evidence record with all retrieval methods preserved.

#### B. Patient-Aware Evidence Ranking

**Ranking Criteria:**

| Criterion | Weight | Implementation |
|---|---:|---|
| Query Relevance | 30% | Normalized retrieval relevance |
| Patient Context Relevance | 30% | Patient attribute and clinical concept matching |
| Knowledge Graph Relevance | 15% | Graph entity and relationship matching |
| Evidence Quality | 15% | Source type and available quality indicators |
| Evidence Recency | 10% | Publication / update date |

**Technologies:**
- Ranking Engine – Python.
- Score Normalization – Scikit-learn.
- Semantic Similarity – Sentence-Transformers.
- Graph Relevance – Neo4j.
- Evidence Metadata – Supabase PostgreSQL.

**Weighted Scoring Formula:**

Final Score = (0.30 × Q) + (0.30 × P) + (0.15 × G) + (0.15 × C) + (0.10 × R)

Where:

- Q – Query Relevance.
- P – Patient Context Relevance.
- G – Knowledge Graph Relevance.
- C – Evidence Quality.
- R – Evidence Recency.

**Implementation Process:**
1. Query relevance score calculation.
2. Patient context relevance calculation.
3. Knowledge Graph relevance calculation.
4. Evidence quality scoring.
5. Evidence recency scoring.
6. Score normalization between 0 and 1.
7. Weighted score calculation.
8. Descending score-based sorting.
9. Final evidence ranking.
10. Source and score preservation.

**Output:** Deduplicated, consolidated and patient-aware ranked clinical evidence.

---

### Module 8: Evidence Presentation and Export

**Objective:** Export and presentation of ranked clinical evidence with full source traceability.

**Technologies:**
- Frontend (Full Stack Scope) – React.js.
- Backend API (Full Stack Scope) – FastAPI.
- Evidence Metadata – Supabase PostgreSQL.
- Evidence Organization & Export – Python (`src/output/result_exporter.py`), Pydantic, JSON, CSV.
- Configuration – `config/settings.yaml` (`export:` section).
- Source References – Original document URLs.

**Implementation Process:**
1. Accept final ranked evidence (`RankingPipelineOutput`) directly from Module 7 (`src/ranking/ranking_pipeline.py`).
2. Preserve query context (`query_id`, `original_query`, `patient_aware_query`), document metadata (`document_id`, `chunk_id`, `title`, `document_type`, `source`, `publication_year`, `source_url`), and evidence scoring (`content`, `retrieval_methods`, `individual_retrieval_scores`, five criterion scores, `final_score`, `final_rank`).
3. Apply configurable export settings (`output_dir`, `formats`, `filename_template`, optional `top_k`, `include_detailed_scores`, `include_clinical_disclaimer`).
4. Represent unavailable metadata or scores consistently as `null` (JSON) or empty cell (CSV) without inventing values.
5. Export validated JSON (`ExportBundle`) and CSV files and verify written output integrity.
6. Display clinical evidence support disclaimer.

**Output:** Validated JSON and CSV ranked clinical evidence files with relevance scores, document metadata, and source traceability.

---

# Final Technology Stack

| Layer | Technology |
|---|---|
| Frontend | React.js |
| Backend | Python, FastAPI |
| Data Validation | Pydantic |
| Relational Database | Supabase PostgreSQL |
| Vector Database | pgvector |
| Embedding Model | BioBERT-based Sentence-Transformers model |
| Keyword Retrieval | rank_bm25 |
| Medical NLP | ScispaCy |
| Knowledge Graph | Neo4j Community Edition |
| Graph Query | Cypher |
| LLM | Gemini 2.5 Flash-Lite API |
| PDF Extraction | PyMuPDF |
| HTML Extraction | BeautifulSoup4 |
| XML Processing | Python ElementTree |
| Tokenization | tiktoken |
| Similarity Calculation | Sentence-Transformers |
| Score Normalization | Scikit-learn |
| Parallel Retrieval | Python asyncio |
| API Testing | Postman |
| Development Languages | Python, JavaScript |

# Overall Architecture Flow

**Offline Knowledge Preparation Pipeline:**

Medical Document Collection → Document Preprocessing → Medical Knowledge Base Construction → BM25 Index + Vector Index + Neo4j Knowledge Graph.

**Online Patient-Aware Retrieval Pipeline:**

Patient Context Processing → Clinical Query Processing → Patient-Aware Query Generation → Hybrid Evidence Retrieval → Evidence Fusion and Deduplication → Patient-Aware Evidence Ranking → Evidence Presentation.

**Implementation Notes:**
- Common document IDs and chunk IDs across retrieval resources.
- Same processed clinical corpus for all retrieval methods.
- Section-aware evidence chunking.
- Relevance-based patient attribute selection.
- Structured LLM output with validation.
- Exact and near-duplicate detection.
- Weighted multi-criteria evidence ranking.
- Original source traceability.
- Initial model, chunking and scoring configurations subject to implementation testing and evaluation.

**System Boundary:** Clinical evidence retrieval and decision support; no autonomous diagnosis, treatment prescription or replacement of clinical judgment.