# Shared contracts and module interfaces

Use [the declarations](../src/contracts.py) for validation and the [module guide](Module-Wise-Split.md) for execution. A Pydantic record does not imply a SQL insert. Paths below are relative to the repository root.

## Which object belongs where?

| Boundary | Accepted input | Output and checks |
|---|---|---|
| Prepared corpus | `PreprocessedCorpusBatch` | Every chunk must reference a known document; fixture validation separately enforces uniqueness. `CollectedDocumentRecord` is a planned Part 1 handoff, not an implemented collector. |
| Patient input | One seven-section object, not the whole JSON array | `PatientInputLoader.load_with_original_from_dict` returns `LoadedPatientInput`; its `patient_context` is `StructuredPatientContext`. The dictionary is copied and serialized; raw characters of a dict cannot be recovered. |
| Processed patient | `LoadedPatientInput` or `StructuredPatientContext` | `PatientContextProcessor.process` copies the model, preserves supplied BMI and merges existing missing lists. `PatientProfile`, `PatientContext` and `StructuredPatientBundle` model a separate profile/row representation. |
| Generation | Nonblank question plus optional patient input | `QueryProcessor.process_query` returns `QueryProcessingResult`. `to_retrieval_payload()` strips original, intent and selected attributes from the typed `GeneratedQueryPayload` handoff. Generated text may still include clinical attributes. |
| Retrieval | Payload or processing result for hybrid; specific inputs for individual methods | Per-method `RetrievalResult` lists, wrapped by `HybridRetrievalOutput`. `RetrievalQueryBundle` is not the hybrid input. |
| Deduplication and scoring | Hybrid output or sequence of hits; metadata and vectors keyed by chunk ID | `DeduplicationResult` contains `ConsolidatedCandidate` values and groups, not merged clinical statements. `CriterionScores` carries availability, effective weights and assessment. |
| Ranking and export | `RankingPipelineOutput`, including aligned `rankings` and `ranked_details` | `ResultExporter.build_export_bundle` produces `ExportBundle` of `ExportedRankedEvidenceItem`, not the older `ExportedEvidenceRecord`. |

## Validation and serialization

- IDs follow `^CAD_DOC_\d{3,}$` and `^CAD_DOC_\d{3,}_CHUNK_\d{3,}$`. The chunk prefix must match the supplied parent where validated. Document URL validation checks the HTTP(S) prefix, not availability. `EvidenceChunk` accepts `content` or `text`; export uses `content`. The embedding record requires a nonempty list; dimension and finite checks are performed separately by the embedding generator and vector formatting code.
- `ContractBaseModel` strips string whitespace, validates assignment, uses enum values and permits population by field name. `StructuredPatientContext` and `CategoryContext` forbid extras; `DemographicContext` folds additional fields into `additional_attributes`. The loader rejects an empty object and legacy `profile`/`contexts` input, accepts partial categories and replaces null sections with empty objects on a validation copy. Missing means unknown. A runtime patient identifier may be a string, UUID or absent. SQL rows use UUIDs; `PatientProfile` supplies a UUID by default. The test audit independently checks fixture UUIDs.
- `ClinicalQuery.query_id` is a strict positive integer. `RetrievalResult` and `EvidenceRanking` synchronize runtime/string or database/integer IDs and reject inconsistent corresponding IDs. `require_db_query_id` can use an in-memory `QueryIdRegistry`; it does not allocate database IDs. The runner uses its own runtime IDs. `QueryProcessor` additionally restricts runtime key characters for temporary storage.
- The Gemini wire schema uses keyword and parameter lists. The parser also accepts a flexible response, normalizes graph parameters into a dict and validates typed entities and relationship enums. `BM25Query` strips, drops blanks and removes case-insensitive duplicates. `GraphQuery` can be empty at construction, but `GraphRetriever` requires an entity. Parameter keys and string values have a Cypher-token check; this is not authorization to execute values. Only application-built, allow-listed templates are used.
- `EvidenceRanking.missing_criteria` tracks unavailable signals even where numeric placeholders are required. An empty mask is omitted on serialization. `evidence_quality_available` is derived and excluded from the ranking model dump but explicitly included on export. The rank model's `compute_weighted_score` uses standard constants, **not** arbitrary custom settings. Use the actual `RankedEvidenceDetail.effective_weights` for custom scores.
- `ExportBundle` wraps the rows with query metadata, count, timestamp and optional disclaimer. JSON uses null for unavailable scores. Detailed CSV uses blank cells, a JSON list of missing keys, pipe-separated methods and a JSON object of method scores, rounded to six places. The default CSV has 22 columns. There is no CSV `db_query_id`, bundle timestamp or disclaimer column. Disabling detailed scores removes the detailed CSV columns; JSON still has the missing list and availability flag but no component values. Neither format contains the complete effective weights, rubric assessment, DOI, section or duplicate-group history.

## Real synthetic examples

Minimal patient input from profile 4, restricted to the symptom section. Pass a single object; no direct identifier is needed.

```json
{
  "symptoms": {
    "text": "Breathlessness during a walk on level ground."
  }
}
```

Separately, the recorded profile 1 run supplied this retrieval payload. This is a historical example, not a deterministic prediction or a response to profile 4.

```json
{
  "query_id": "AUDIT_1",
  "bm25_query": {
    "keywords": [
      "coronary artery disease",
      "CAD",
      "exertional angina",
      "chest pain",
      "stable angina"
    ]
  },
  "semantic_query": "What is the clinical significance of exertional chest pain in a 61-year-old female with a history of coronary artery disease?",
  "graph_query": {
    "entities": [
      {
        "name": "Coronary Artery Disease",
        "type": "Disease"
      },
      {
        "name": "Angina",
        "type": "Symptom"
      },
      {
        "name": "Chest Pain",
        "type": "Symptom"
      }
    ],
    "relationships": [
      "HAS_SYMPTOM",
      "ASSOCIATED_WITH"
    ],
    "parameters": {}
  }
}
```

First exported JSON item from that same profile 1 run. Scores are technical retrieval values, not medical advice.

```json
{
  "query_id": "AUDIT_1",
  "db_query_id": null,
  "original_query": "coronary artery disease CAD chest pain exertion angina",
  "patient_aware_query": "What is the clinical significance of exertional chest pain in a 61-year-old female with a history of coronary artery disease?",
  "document_id": "CAD_DOC_007",
  "chunk_id": "CAD_DOC_007_CHUNK_001",
  "title": "[SYNTHETIC TEST DATA – NOT CLINICAL EVIDENCE] Comparing Route Diaries and Resting Tracings in Coronary Follow-Up",
  "document_type": "Original Research",
  "source": "CuraMind Synthetic Test Archive",
  "publication_year": 2024,
  "source_url": "https://example.invalid/curamind/test/CAD_DOC_007",
  "content": "[SYNTHETIC TEST DATA – NOT CLINICAL EVIDENCE]\nIn the fictional stair-climbing diary, coronary artery disease presents with chest pain during exertion. The entry records the flight of stairs, the onset of discomfort and the pause at the upper landing.",
  "retrieval_methods": [
    "BM25",
    "SEMANTIC",
    "GRAPH"
  ],
  "individual_retrieval_scores": {
    "BM25": 0.815173,
    "SEMANTIC": 0.93558,
    "GRAPH": 0.666667
  },
  "query_relevance": 0.7707,
  "patient_relevance": 0.24,
  "graph_relevance": 0.6667,
  "evidence_quality": null,
  "evidence_quality_available": false,
  "evidence_recency": 0.8667,
  "missing_criteria": [
    "evidence_quality"
  ],
  "final_score": 0.57634,
  "final_rank": 1
}
```

## Field reference

Snapshot of actual annotated declarations, grouped by defining file. A field without a default, or `Field(...)` without `default`/`default_factory`, is required. `None` in a type permits null; a default controls omission. `exclude=True` concerns serialization, not attribute access. `default_factory` creates a fresh value. These are declarations, not a second runtime schema. Dataclasses are marked and are not Pydantic validators.

### `src/contracts.py`

```python
NormalizedScore = Annotated[float, Field(ge=SCORE_MIN, le=SCORE_MAX)]
PositiveInt = Annotated[int, Field(gt=0)]
NonNegativeInt = Annotated[int, Field(ge=0)]
RuntimeQueryId = Annotated[str, Field(min_length=1)]
DatabaseQueryId = Annotated[int, Field(gt=0, strict=True)]
QueryId = DatabaseQueryId | RuntimeQueryId
```

`DocumentType`: `Clinical Guideline`, `Original Research`, `Systematic Review`, `RCT`, `Clinical Trial`

`PatientContextCategory`: `Demographics`, `Symptoms`, `Medical History`, `Medication History`, `Clinical Measurements`, `Diagnostic Findings`, `Lifestyle and Risk Factors`

`RetrievalMethod`: `BM25`, `SEMANTIC`, `GRAPH`

`Neo4jNodeLabel`: `Disease`, `Symptom`, `Medication`, `Treatment`, `RiskFactor`, `DiagnosticTest`, `ClinicalOutcome`, `EvidenceChunk`

`Neo4jRelationshipType`: `HAS_SYMPTOM`, `TREATED_BY`, `HAS_TREATMENT`, `ASSOCIATED_WITH`, `DIAGNOSED_BY`, `HAS_OUTCOME`, `INTERACTS_WITH`, `SUPPORTED_BY`

`MedicalEntityType`: `Disease`, `Symptom`, `Medication`, `Treatment`, `RiskFactor`, `DiagnosticTest`, `ClinicalOutcome`

#### `DocumentMetadata` · Pydantic

```python
document_id: str = Field(..., max_length=50)
title: str = Field(..., min_length=1)
document_type: DocumentType
source: str = Field(default='Unknown', max_length=100)
publication_year: int = Field(..., gt=1900, le=2100)
doi: str | None = Field(default=None, max_length=255)
source_url: str = Field(..., min_length=1)
created_at: datetime | None = None
```

#### `EvidenceChunk` · Pydantic

```python
chunk_id: str = Field(..., max_length=80)
document_id: str = Field(..., max_length=50)
content: str = Field(..., min_length=1, validation_alias=AliasChoices('content', 'text'))
document_type: DocumentType | None = None
source: str | None = Field(default=None, max_length=100)
title: str | None = None
section: str | None = None
publication_year: int | None = Field(default=None, gt=1900, le=2100)
doi: str | None = Field(default=None, max_length=255)
source_url: str | None = None
chunk_index: NonNegativeInt | None = None
token_count: PositiveInt | None = None
```

#### `PatientProfile` · Pydantic

```python
patient_id: UUID = Field(default_factory=generate_patient_id)
age: int | None = Field(default=None, ge=0, le=120)
sex: str | None = Field(default=None, max_length=20)
height_cm: float | None = Field(default=None, gt=0)
weight_kg: float | None = Field(default=None, gt=0)
bmi: float | None = Field(default=None, gt=0)
created_at: datetime | None = None
```

#### `PatientContext` · Pydantic

```python
context_id: PositiveInt | None = None
patient_id: UUID
raw_input: str = Field(..., min_length=1)
category: PatientContextCategory | None = None
structured_context: dict[str, Any] | None = None
recorded_at: datetime | None = None
```

#### `ClinicalQuery` · Pydantic

```python
query_id: DatabaseQueryId
runtime_query_id: RuntimeQueryId | None = None
patient_id: UUID | None = None
original_query: str = Field(..., min_length=1)
patient_aware_query: str | None = None
created_at: datetime | None = None
```

#### `RetrievalResult` · Pydantic

```python
retrieval_id: PositiveInt | None = None
query_id: QueryId
runtime_query_id: RuntimeQueryId | None = Field(default=None, exclude=True)
db_query_id: DatabaseQueryId | None = Field(default=None, exclude=True)
chunk_id: str = Field(..., max_length=80)
document_id: str | None = Field(default=None, max_length=50)
retrieval_method: RetrievalMethod
retrieval_score: NormalizedScore | None = None
retrieval_rank: PositiveInt
retrieved_at: datetime | None = None
```

#### `EvidenceRanking` · Pydantic

```python
ranking_id: PositiveInt | None = None
query_id: QueryId
runtime_query_id: RuntimeQueryId | None = Field(default=None, exclude=True)
db_query_id: DatabaseQueryId | None = Field(default=None, exclude=True)
chunk_id: str = Field(..., max_length=80)
query_relevance: NormalizedScore
patient_relevance: NormalizedScore
graph_relevance: NormalizedScore
evidence_quality: NormalizedScore | None = None
evidence_quality_available: bool = Field(default=True, exclude=True)
evidence_recency: NormalizedScore
final_score: NormalizedScore
final_rank: PositiveInt
missing_criteria: tuple[str, ...] = ()
```

#### `ChunkEmbeddingRecord` · Pydantic

```python
embedding_id: PositiveInt | None = None
chunk_id: str = Field(..., max_length=80)
embedding: list[float] = Field(..., min_length=1)
```

#### `BM25ChunkMapping` · Pydantic

```python
index_to_chunk_id: list[str]
```

#### `GraphEntityNode` · Pydantic

```python
label: Neo4jNodeLabel
entity_id: str = Field(..., min_length=1)
name: str = Field(..., min_length=1)
```

#### `GraphEvidenceLink` · Pydantic

```python
entity_label: Neo4jNodeLabel
entity_id: str = Field(..., min_length=1)
chunk_id: str = Field(..., max_length=80)
document_id: str = Field(..., max_length=50)
```

#### `CollectedDocumentRecord` · Pydantic

```python
metadata: DocumentMetadata
raw_file_path: str = Field(..., min_length=1)
file_format: str = Field(..., pattern='^(pdf|html|xml|json)$')
```

#### `PreprocessedCorpusBatch` · Pydantic

```python
documents: list[DocumentMetadata]
chunks: list[EvidenceChunk]
```

#### `StructuredPatientBundle` · Pydantic

```python
profile: PatientProfile
contexts: list[PatientContext] = Field(default_factory=list)
missing_categories: list[PatientContextCategory] = Field(default_factory=list)
```

#### `RetrievalQueryBundle` · Pydantic

```python
clinical_query: ClinicalQuery
clinical_intent: str = Field(..., min_length=1)
selected_patient_attributes: dict[str, Any] = Field(default_factory=dict)
bm25_query: str = Field(..., min_length=1)
semantic_query: str = Field(..., min_length=1)
graph_entities: list[str] = Field(default_factory=list)
cypher_conditions: dict[str, Any] = Field(default_factory=dict)
```

#### `ConsolidatedCandidate` · Pydantic

```python
query_id: QueryId
chunk_id: str = Field(..., max_length=80)
document_id: str = Field(..., max_length=50)
retrieval_methods: list[RetrievalMethod] = Field(..., min_length=1)
method_scores: dict[RetrievalMethod, NormalizedScore] = Field(default_factory=dict)
near_duplicate_group_ids: list[str] = Field(default_factory=list)
```

#### `HybridRetrievalOutput` · Pydantic

```python
query_id: QueryId
db_query_id: DatabaseQueryId | None = None
results: list[RetrievalResult] = Field(default_factory=list)
succeeded_methods: list[RetrievalMethod] = Field(default_factory=list)
failed_methods: dict[str, str] = Field(default_factory=dict)
warnings: list[str] = Field(default_factory=list)
method_latency_ms: dict[str, float] = Field(default_factory=dict)
```

#### `QueryIdentifierMapping` · Pydantic

```python
runtime_query_id: RuntimeQueryId
db_query_id: DatabaseQueryId
original_query: str = Field(..., min_length=1)
patient_aware_query: str | None = None
patient_id: UUID | None = None
```

#### `ExportedEvidenceRecord` · Pydantic

```python
ranking: EvidenceRanking
document: DocumentMetadata
content: str = Field(..., min_length=1)
section: str | None = None
retrieval_methods: list[RetrievalMethod] = Field(..., min_length=1)
```

#### `EmbeddingConfig` · Pydantic

```python
model_family: str = Field(..., min_length=1)
model_name: str = Field(..., min_length=1)
dimension: PositiveInt
distance_metric: str = Field(..., pattern='^(cosine|l2|inner_product)$')
normalize_embeddings: bool = True
batch_size: PositiveInt = 32
device: str = 'auto'
```

#### `LLMConfig` · Pydantic

```python
provider: str = Field(..., min_length=1)
model: str = Field(..., min_length=1)
model_env: str = Field(..., min_length=1)
api_key_env: str = Field(..., min_length=1)
temperature: float = Field(default=0.1, ge=0.0, le=2.0)
max_output_tokens: PositiveInt = 1024
structured_output: bool = True
timeout_seconds: PositiveInt = 30
```

#### `RetrievalSettingsConfig` · Pydantic

```python
parallel_execution: bool = True
default_top_k: PositiveInt = 10
methods: list[RetrievalMethod] = Field(..., min_length=1)
bm25: dict[str, Any]
semantic: dict[str, Any]
graph: dict[str, Any]
```

#### `RankingWeightsConfig` · Pydantic

```python
query_relevance: NormalizedScore
patient_relevance: NormalizedScore
graph_relevance: NormalizedScore
evidence_quality: NormalizedScore
evidence_recency: NormalizedScore
```

#### `NearDuplicateConfig` · Pydantic

```python
enabled: bool = True
similarity_metric: str = Field(default='cosine', pattern='^(cosine)$')
similarity_threshold: NormalizedScore = 0.98
keep_highest_score: bool = True
```

#### `DeduplicationSettingsConfig` · Pydantic

```python
exact_match_key: str = 'chunk_id'
preserve_all_methods: bool = True
same_document_distinct_chunks: bool = True
near_duplicate: NearDuplicateConfig = Field(default_factory=NearDuplicateConfig)
```

#### `MissingValuesConfig` · Pydantic

```python
default_query_relevance: NormalizedScore = 0.0
default_patient_relevance: NormalizedScore = 0.0
default_graph_relevance: NormalizedScore = 0.0
default_evidence_quality: NormalizedScore = 0.0
default_evidence_recency: NormalizedScore = 0.0
```

#### `RankingSettingsConfig` · Pydantic

```python
score_range: dict[str, float]
normalization_method: str = Field(..., min_length=1)
weights: RankingWeightsConfig
missing_quality_policy: Literal['renormalize_available_weights', 'use_missing_default'] = 'renormalize_available_weights'
evidence_quality_rubric: dict[str, dict[str, dict[str, NormalizedScore]]] = Field(default_factory=dict)
recency: dict[str, Any]
missing_values: MissingValuesConfig = Field(default_factory=MissingValuesConfig)
scoring: dict[str, float] = Field(default_factory=dict)
```

#### `ExportSettingsConfig` · Pydantic

```python
output_dir: str = Field(default='results/ranked_evidence', min_length=1)
formats: list[Literal['json', 'csv']] = Field(default_factory=lambda: ['json', 'csv'], min_length=1)
filename_template: str = Field(default='{query_id}_ranked_evidence_{timestamp}', min_length=1)
include_timestamp: bool = True
top_k: PositiveInt | None = None
include_detailed_scores: bool = True
include_clinical_disclaimer: bool = True
clinical_disclaimer: str = Field(default='Clinical evidence support only; does not replace clinical judgment.', min_length=1)
```

#### `ExportedRankedEvidenceItem` · Pydantic

```python
query_id: QueryId
db_query_id: DatabaseQueryId | None = None
original_query: str | None = None
patient_aware_query: str | None = None
document_id: str = Field(..., max_length=50)
chunk_id: str = Field(..., max_length=80)
title: str | None = None
document_type: str | None = None
source: str | None = None
publication_year: int | None = Field(default=None, gt=1900, le=2100)
source_url: str | None = None
content: str | None = None
retrieval_methods: list[RetrievalMethod] = Field(default_factory=list)
individual_retrieval_scores: dict[str, NormalizedScore] | None = None
query_relevance: NormalizedScore | None = None
patient_relevance: NormalizedScore | None = None
graph_relevance: NormalizedScore | None = None
evidence_quality: NormalizedScore | None = None
evidence_quality_available: bool = False
evidence_recency: NormalizedScore | None = None
missing_criteria: list[str] = Field(default_factory=list)
final_score: NormalizedScore
final_rank: PositiveInt
```

#### `ExportBundle` · Pydantic

```python
query_id: QueryId
db_query_id: DatabaseQueryId | None = None
original_query: str | None = None
patient_aware_query: str | None = None
total_results: NonNegativeInt
exported_at: datetime
clinical_disclaimer: str | None = None
results: list[ExportedRankedEvidenceItem] = Field(default_factory=list)
```

#### `DemographicContext` · Pydantic

```python
name: str | None = None
age: int | None = Field(default=None, ge=0, le=120)
gender: str | None = Field(default=None, max_length=50)
height_cm: float | None = Field(default=None, gt=0)
weight_kg: float | None = Field(default=None, gt=0)
bmi: float | None = Field(default=None, gt=0)
additional_attributes: dict[str, Any] = Field(default_factory=dict)
```

#### `CategoryContext` · Pydantic

```python
attributes: dict[str, Any] | None = None
text: str | None = None
```

#### `StructuredPatientContext` · Pydantic

```python
patient_id: UUID | str | None = None
demographics: DemographicContext = Field(default_factory=DemographicContext)
symptoms: CategoryContext = Field(default_factory=CategoryContext)
medical_history: CategoryContext = Field(default_factory=CategoryContext)
medication_history: CategoryContext = Field(default_factory=CategoryContext)
clinical_measurements: CategoryContext = Field(default_factory=CategoryContext)
diagnostic_findings: CategoryContext = Field(default_factory=CategoryContext)
lifestyle_and_risk_factors: CategoryContext = Field(default_factory=CategoryContext)
missing_categories: list[str] = Field(default_factory=list)
missing_fields: list[str] = Field(default_factory=list)
```

#### `BM25Query` · Pydantic

```python
keywords: list[str] = Field(..., min_length=1)
```

#### `GraphQueryEntity` · Pydantic

```python
name: str = Field(..., min_length=1)
type: MedicalEntityType
```

#### `GraphQuery` · Pydantic

```python
entities: list[GraphQueryEntity] = Field(default_factory=list)
relationships: list[Neo4jRelationshipType] = Field(default_factory=list)
parameters: dict[str, Any] = Field(default_factory=dict)
```

#### `GeneratedQueryPayload` · Pydantic

```python
query_id: RuntimeQueryId
db_query_id: DatabaseQueryId | None = Field(default=None, exclude=True)
bm25_query: BM25Query
semantic_query: str = Field(..., min_length=1)
graph_query: GraphQuery
```

#### `QueryProcessingResult` · Pydantic

```python
query_id: RuntimeQueryId
db_query_id: DatabaseQueryId | None = None
patient_id: UUID | str | None = None
original_query: str = Field(..., min_length=1)
cleaned_query: str = Field(..., min_length=1)
clinical_intent: str = Field(..., min_length=1)
selected_patient_attributes: dict[str, Any] = Field(default_factory=dict)
bm25_query: BM25Query
semantic_query: str = Field(..., min_length=1)
graph_query: GraphQuery
```

### `src/knowledge_base/bm25_builder.py`

#### `BM25Config` · dataclass

```python
k1: float
b: float
lowercase: bool
remove_punctuation: bool
min_token_length: int
index_path: Path
mapping_path: Path
```

#### `BM25ArtifactBundle` · dataclass

```python
index: BM25Okapi
tokenized_corpus: list[list[str]]
mapping: BM25ChunkMapping
```

### `src/knowledge_base/database_loader.py`

#### `PostgresConnectionConfig` · dataclass

```python
host: str
port: int
database: str
user: str | None
password: str | None = field(repr=False)
sslmode: str
dsn: str | None = field(repr=False)
min_connections: int
max_connections: int
connect_timeout: int
schema_path: Path
```

### `src/knowledge_base/entity_extractor.py`

#### `ExtractedEntity` · Pydantic

```python
entity_id: str = Field(..., min_length=1)
name: str = Field(..., min_length=1)
label: MedicalEntityType
chunk_id: str = Field(..., max_length=80)
document_id: str = Field(..., max_length=50)
source_method: str = 'pattern'
```

### `src/knowledge_base/graph_builder.py`

#### `Neo4jConnectionConfig` · dataclass

```python
uri: str
user: str | None
password: str | None
database: str
connection_timeout: float
max_connection_lifetime: float
schema_path: Path
```

### `src/knowledge_base/knowledge_base_pipeline.py`

#### `KnowledgeBaseSummary` · dataclass

```python
documents_loaded: int
chunks_loaded: int
embeddings_loaded: int
bm25_indexed_chunks: int
graph_entities_loaded: int
graph_relationships_loaded: int
```

### `src/knowledge_base/relationship_extractor.py`

#### `ExtractedRelationship` · Pydantic

```python
source_label: MedicalEntityType
source_id: str = Field(..., min_length=1)
relationship_type: Neo4jRelationshipType
target_label: MedicalEntityType
target_id: str = Field(..., min_length=1)
chunk_id: str = Field(..., max_length=80)
document_id: str = Field(..., max_length=50)
supporting_sentence: str = Field(..., min_length=1)
validation_method: str = Field(default='sentence_cue_rule_v1', min_length=1)
validation_status: Literal['validated'] = 'validated'
```

### `src/patient_context/patient_loader.py`

#### `LoadedPatientInput` · dataclass

```python
patient_context: StructuredPatientContext
raw_json: str
original_dict: dict[str, Any]
source_type: Literal['file', 'json_str', 'dict']
source_path: Path | None = None
```

### `src/query_processing/patient_aware_query_generator.py`

#### `GeminiQuerySchema` · Pydantic

```python
clinical_intent: str = Field(..., min_length=1)
selected_patient_attributes: list[_GeminiSelectedAttribute] = Field(default_factory=list)
bm25_keywords: list[str] = Field(..., min_length=1)
semantic_query: str = Field(..., min_length=1)
graph_query: _GeminiStructuredGraphQuery
```

### `src/ranking/evidence_deduplicator.py`

#### `SuppressedDuplicateRef` · dataclass

```python
chunk_id: str
document_id: str
similarity_score: float
retrieval_methods: list[RetrievalMethod]
method_scores: dict[RetrievalMethod, float]
source_url: str | None = None
title: str | None = None
```

#### `NearDuplicateGroup` · dataclass

```python
representative_chunk_id: str
representative_document_id: str
suppressed: list[SuppressedDuplicateRef] = field(default_factory=list)
```

#### `DeduplicationResult` · dataclass

```python
query_id: QueryId
candidates: list[ConsolidatedCandidate]
exact_duplicates_merged: int
near_duplicates_suppressed: int
duplicate_groups: list[NearDuplicateGroup] = field(default_factory=list)
```

### `src/ranking/ranking_pipeline.py`

#### `RankedEvidenceDetail` · dataclass

```python
ranking: EvidenceRanking
candidate: ConsolidatedCandidate
title: str | None = None
document_type: str | None = None
source: str | None = None
publication_year: int | None = None
doi: str | None = None
source_url: str | None = None
section: str | None = None
content: str | None = None
quality_assessment: QualityAssessment | None = None
effective_weights: dict[str, float] = field(default_factory=dict)
```

#### `RankingPipelineOutput` · dataclass

```python
query_id: QueryId
rankings: list[EvidenceRanking]
ranked_details: list[RankedEvidenceDetail]
exact_duplicates_merged: int
near_duplicates_suppressed: int
duplicate_groups: list[NearDuplicateGroup] = field(default_factory=list)
original_query: str | None = None
patient_aware_query: str | None = None
db_query_id: int | None = None
```

### `src/ranking/relevance_scorer.py`

#### `QualityIndicatorDetail` · dataclass

```python
indicator_name: str
raw_value: Any
mapped_score: float
source: str
```

#### `QualityAssessment` · dataclass

```python
score: float | None
available: bool
method: str
indicators_used: list[QualityIndicatorDetail] = field(default_factory=list)
descriptive_metadata: dict[str, Any] = field(default_factory=dict)
```

#### `CriterionScores` · dataclass

```python
chunk_id: str
query_relevance: float
patient_relevance: float
graph_relevance: float
evidence_quality: float | None
evidence_recency: float
final_score: float
missing_criteria: tuple[str, ...] = ()
evidence_quality_available: bool = True
quality_assessment: QualityAssessment | None = None
effective_weights: dict[str, float] = field(default_factory=dict)
```


## Module 13 — synthetic integration validation

Integration uses StructuredPatientContext, QueryProcessingResult, HybridRetrievalOutput and ExportBundle. A graph query can succeed with zero matches. Ranking scores are not clinical probabilities.
