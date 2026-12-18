"""Shared data contracts, conventions, and module interfaces for CuraMind.

Establishes common Pydantic v2 models, ID conventions, validation rules,
error classes, JSON/JSONL exchange utilities, and module I/O contracts so
Part 1 (Data Processing) and Part 2 (Retrieval and Ranking) interoperate
cleanly while staying aligned with Docs/DB-design.md.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Annotated, Any, TypeVar
from uuid import UUID, uuid4

import yaml

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

# ---------------------------------------------------------------------------
# Constants, ID Patterns, and Shared Conventions
# ---------------------------------------------------------------------------

DOCUMENT_ID_PATTERN = re.compile(r"^CAD_DOC_\d{3,}$")
CHUNK_ID_PATTERN = re.compile(r"^CAD_DOC_\d{3,}_CHUNK_\d{3,}$")

SCORE_MIN = 0.0
SCORE_MAX = 1.0

RANKING_WEIGHTS: dict[str, float] = {
    "query_relevance": 0.30,
    "patient_relevance": 0.30,
    "graph_relevance": 0.15,
    "evidence_quality": 0.15,
    "evidence_recency": 0.10,
}

NormalizedScore = Annotated[float, Field(ge=SCORE_MIN, le=SCORE_MAX)]
PositiveInt = Annotated[int, Field(gt=0)]
NonNegativeInt = Annotated[int, Field(ge=0)]

TModel = TypeVar("TModel", bound=BaseModel)


# ---------------------------------------------------------------------------
# Common Error-Handling Conventions
# ---------------------------------------------------------------------------


class CuraMindError(Exception):
    """Base exception for all CuraMind pipeline errors."""


class ContractValidationError(CuraMindError):
    """Raised when input or output data violates a shared data contract."""


class IDConsistencyError(ContractValidationError):
    """Raised when document_id, chunk_id, or entity ID invariants fail."""


class DataExchangeError(CuraMindError):
    """Raised when reading or writing JSON/JSONL exchange files fails."""


class StorageAlignmentError(CuraMindError):
    """Raised when data fails PostgreSQL, pgvector, BM25, or Neo4j alignment checks."""


class ConfigurationError(CuraMindError):
    """Raised when configuration files or environment variables are missing or invalid."""


class DatabaseConnectionError(CuraMindError):
    """Raised when PostgreSQL or Neo4j connection setup fails."""


class LLMServiceError(CuraMindError):
    """Raised when Gemini LLM requests or structured output parsing fail."""


class RetrievalError(CuraMindError):
    """Raised when BM25, semantic, or knowledge graph retrieval fails."""


class RankingError(CuraMindError):
    """Raised when evidence deduplication or weighted ranking fails."""


class ExportError(CuraMindError):
    """Raised when exporting ranked clinical evidence fails."""


# ---------------------------------------------------------------------------
# Shared Enumerations
# ---------------------------------------------------------------------------


class DocumentType(str, Enum):
    """Supported CAD clinical evidence document categories."""

    CLINICAL_GUIDELINE = "Clinical Guideline"
    ORIGINAL_RESEARCH = "Original Research"
    SYSTEMATIC_REVIEW = "Systematic Review"
    RCT = "RCT"
    CLINICAL_TRIAL = "Clinical Trial"


class PatientContextCategory(str, Enum):
    """Seven patient context categories defined in Docs/DB-design.md."""

    DEMOGRAPHICS = "Demographics"
    SYMPTOMS = "Symptoms"
    MEDICAL_HISTORY = "Medical History"
    MEDICATION_HISTORY = "Medication History"
    CLINICAL_MEASUREMENTS = "Clinical Measurements"
    DIAGNOSTIC_FINDINGS = "Diagnostic Findings"
    LIFESTYLE_AND_RISK_FACTORS = "Lifestyle and Risk Factors"


class RetrievalMethod(str, Enum):
    """Allowed retrieval methods defined in Docs/DB-design.md."""

    BM25 = "BM25"
    SEMANTIC = "SEMANTIC"
    GRAPH = "GRAPH"


class Neo4jNodeLabel(str, Enum):
    """Node labels defined in Docs/DB-design.md."""

    DISEASE = "Disease"
    SYMPTOM = "Symptom"
    MEDICATION = "Medication"
    TREATMENT = "Treatment"
    RISK_FACTOR = "RiskFactor"
    DIAGNOSTIC_TEST = "DiagnosticTest"
    CLINICAL_OUTCOME = "ClinicalOutcome"
    EVIDENCE_CHUNK = "EvidenceChunk"


class Neo4jRelationshipType(str, Enum):
    """Relationship types defined in Docs/DB-design.md."""

    HAS_SYMPTOM = "HAS_SYMPTOM"
    TREATED_BY = "TREATED_BY"
    HAS_TREATMENT = "HAS_TREATMENT"
    ASSOCIATED_WITH = "ASSOCIATED_WITH"
    DIAGNOSED_BY = "DIAGNOSED_BY"
    HAS_OUTCOME = "HAS_OUTCOME"
    INTERACTS_WITH = "INTERACTS_WITH"
    SUPPORTED_BY = "SUPPORTED_BY"


# ---------------------------------------------------------------------------
# ID Formatting and Validation Helpers
# ---------------------------------------------------------------------------


def format_document_id(index: int) -> str:
    """Format a zero-padded CuraMind document identifier (e.g. CAD_DOC_001)."""
    if index <= 0:
        raise IDConsistencyError(f"Document index must be positive, got {index}.")
    return f"CAD_DOC_{index:03d}"


def format_chunk_id(document_id: str, chunk_index: int) -> str:
    """Format a zero-padded chunk identifier tied to its parent document_id."""
    if not DOCUMENT_ID_PATTERN.match(document_id):
        raise IDConsistencyError(f"Invalid document_id format: {document_id!r}")
    if chunk_index <= 0:
        raise IDConsistencyError(f"Chunk index must be positive, got {chunk_index}.")
    chunk_id = f"{document_id}_CHUNK_{chunk_index:03d}"
    if len(chunk_id) > 80:
        raise IDConsistencyError(f"chunk_id exceeds VARCHAR(80) limit: {chunk_id!r}")
    return chunk_id


def generate_patient_id() -> UUID:
    """Generate a new UUID v4 patient identifier."""
    return uuid4()


def extract_document_id_from_chunk_id(chunk_id: str) -> str:
    """Extract the parent document_id prefix from a valid chunk_id."""
    if not CHUNK_ID_PATTERN.match(chunk_id):
        raise IDConsistencyError(f"Invalid chunk_id format: {chunk_id!r}")
    return chunk_id.split("_CHUNK_", 1)[0]


def validate_chunk_belongs_to_document(chunk_id: str, document_id: str) -> None:
    """Ensure chunk_id matches the parent document_id prefix."""
    expected_prefix = f"{document_id}_CHUNK_"
    if not chunk_id.startswith(expected_prefix):
        raise IDConsistencyError(
            f"chunk_id {chunk_id!r} does not match document_id {document_id!r}."
        )


def _validate_non_empty_str(value: str, field_name: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{field_name} must not be empty or whitespace.")
    return stripped


# ---------------------------------------------------------------------------
# Base Contract Configuration
# ---------------------------------------------------------------------------


class ContractBaseModel(BaseModel):
    """Shared Pydantic configuration for all CuraMind data contracts."""

    model_config = ConfigDict(
        str_strip_whitespace=True,
        validate_assignment=True,
        use_enum_values=True,
        populate_by_name=True,
    )


# ---------------------------------------------------------------------------
# Core Shared Data Contracts (Phase 3: A through F)
# ---------------------------------------------------------------------------


class DocumentMetadata(ContractBaseModel):
    """Contract A: Clinical document metadata aligned with PostgreSQL `documents`."""

    document_id: str = Field(..., max_length=50)
    title: str = Field(..., min_length=1)
    document_type: DocumentType
    source: str = Field(default="Unknown", max_length=100)
    publication_year: int = Field(..., gt=1900, le=2100)
    doi: str | None = Field(default=None, max_length=255)
    source_url: str = Field(..., min_length=1)
    created_at: datetime | None = None

    @field_validator("document_id")
    @classmethod
    def check_document_id(cls, value: str) -> str:
        if not DOCUMENT_ID_PATTERN.match(value):
            raise ValueError(
                f"document_id must match pattern CAD_DOC_XXX (e.g. CAD_DOC_001), got {value!r}"
            )
        return value

    @field_validator("title", "source", "source_url")
    @classmethod
    def check_required_text(cls, value: str, info: Any) -> str:
        return _validate_non_empty_str(value, info.field_name)

    @field_validator("source_url")
    @classmethod
    def check_source_url(cls, value: str) -> str:
        if not (value.startswith("http://") or value.startswith("https://")):
            raise ValueError(f"source_url must start with http:// or https://, got {value!r}")
        return value


class EvidenceChunk(ContractBaseModel):
    """Contract B: Preprocessed clinical evidence chunk aligned with `evidence_chunks`."""

    chunk_id: str = Field(..., max_length=80)
    document_id: str = Field(..., max_length=50)
    content: str = Field(
        ...,
        min_length=1,
        validation_alias=AliasChoices("content", "text"),
    )

    # Optional metadata-enriched fields produced during Part 1 JSONL export
    document_type: DocumentType | None = None
    source: str | None = Field(default=None, max_length=100)
    title: str | None = None
    section: str | None = None
    publication_year: int | None = Field(default=None, gt=1900, le=2100)
    doi: str | None = Field(default=None, max_length=255)
    source_url: str | None = None
    chunk_index: NonNegativeInt | None = None
    token_count: PositiveInt | None = None

    @field_validator("document_id")
    @classmethod
    def check_document_id(cls, value: str) -> str:
        if not DOCUMENT_ID_PATTERN.match(value):
            raise ValueError(f"Invalid document_id format: {value!r}")
        return value

    @field_validator("chunk_id")
    @classmethod
    def check_chunk_id(cls, value: str) -> str:
        if not CHUNK_ID_PATTERN.match(value):
            raise ValueError(
                f"chunk_id must match pattern CAD_DOC_XXX_CHUNK_YYY, got {value!r}"
            )
        return value

    @field_validator("content")
    @classmethod
    def check_content(cls, value: str) -> str:
        return _validate_non_empty_str(value, "content")

    @model_validator(mode="after")
    def check_id_consistency(self) -> EvidenceChunk:
        if not self.chunk_id.startswith(f"{self.document_id}_CHUNK_"):
            raise ValueError(
                f"chunk_id {self.chunk_id!r} must belong to document_id {self.document_id!r}"
            )
        return self


class PatientProfile(ContractBaseModel):
    """Patient demographic profile aligned with PostgreSQL `patient_profiles`."""

    patient_id: UUID = Field(default_factory=generate_patient_id)
    age: int | None = Field(default=None, ge=0, le=120)
    sex: str | None = Field(default=None, max_length=20)
    height_cm: float | None = Field(default=None, gt=0)
    weight_kg: float | None = Field(default=None, gt=0)
    bmi: float | None = Field(default=None, gt=0)
    created_at: datetime | None = None


class PatientContext(ContractBaseModel):
    """Contract C: Patient clinical context aligned with PostgreSQL `patient_context`."""

    context_id: PositiveInt | None = None
    patient_id: UUID
    raw_input: str = Field(..., min_length=1)
    category: PatientContextCategory | None = None
    structured_context: dict[str, Any] | None = None
    recorded_at: datetime | None = None

    @field_validator("raw_input")
    @classmethod
    def check_raw_input(cls, value: str) -> str:
        return _validate_non_empty_str(value, "raw_input")


class ClinicalQuery(ContractBaseModel):
    """Contract D: Clinical query record aligned with PostgreSQL `clinical_queries`."""

    query_id: PositiveInt
    patient_id: UUID | None = None
    original_query: str = Field(..., min_length=1)
    patient_aware_query: str | None = None
    created_at: datetime | None = None

    @field_validator("original_query")
    @classmethod
    def check_original_query(cls, value: str) -> str:
        return _validate_non_empty_str(value, "original_query")


class RetrievalResult(ContractBaseModel):
    """Contract E: Single retriever hit aligned with PostgreSQL `retrieval_results`."""

    retrieval_id: PositiveInt | None = None
    query_id: PositiveInt
    chunk_id: str = Field(..., max_length=80)
    document_id: str | None = Field(default=None, max_length=50)
    retrieval_method: RetrievalMethod
    retrieval_score: NormalizedScore | None = None
    retrieval_rank: PositiveInt
    retrieved_at: datetime | None = None

    @field_validator("chunk_id")
    @classmethod
    def check_chunk_id(cls, value: str) -> str:
        if not CHUNK_ID_PATTERN.match(value):
            raise ValueError(f"Invalid chunk_id format: {value!r}")
        return value

    @model_validator(mode="after")
    def check_optional_document_id(self) -> RetrievalResult:
        if self.document_id is not None:
            if not DOCUMENT_ID_PATTERN.match(self.document_id):
                raise ValueError(f"Invalid document_id format: {self.document_id!r}")
            validate_chunk_belongs_to_document(self.chunk_id, self.document_id)
        return self


class EvidenceRanking(ContractBaseModel):
    """Contract F: Multi-criteria evidence ranking aligned with `evidence_ranking`."""

    ranking_id: PositiveInt | None = None
    query_id: PositiveInt
    chunk_id: str = Field(..., max_length=80)
    query_relevance: NormalizedScore
    patient_relevance: NormalizedScore
    graph_relevance: NormalizedScore
    evidence_quality: NormalizedScore
    evidence_recency: NormalizedScore
    final_score: NormalizedScore
    final_rank: PositiveInt

    @field_validator("chunk_id")
    @classmethod
    def check_chunk_id(cls, value: str) -> str:
        if not CHUNK_ID_PATTERN.match(value):
            raise ValueError(f"Invalid chunk_id format: {value!r}")
        return value

    def compute_weighted_score(self) -> float:
        """Compute weighted score using the approved 30/30/15/15/10 formula."""
        score = (
            RANKING_WEIGHTS["query_relevance"] * self.query_relevance
            + RANKING_WEIGHTS["patient_relevance"] * self.patient_relevance
            + RANKING_WEIGHTS["graph_relevance"] * self.graph_relevance
            + RANKING_WEIGHTS["evidence_quality"] * self.evidence_quality
            + RANKING_WEIGHTS["evidence_recency"] * self.evidence_recency
        )
        return round(score, 5)


# ---------------------------------------------------------------------------
# Storage Alignment Contracts (pgvector, BM25, Neo4j)
# ---------------------------------------------------------------------------


class ChunkEmbeddingRecord(ContractBaseModel):
    """Aligned with PostgreSQL `chunk_embeddings` (pgvector)."""

    embedding_id: PositiveInt | None = None
    chunk_id: str = Field(..., max_length=80)
    embedding: list[float] = Field(..., min_length=1)

    @field_validator("chunk_id")
    @classmethod
    def check_chunk_id(cls, value: str) -> str:
        if not CHUNK_ID_PATTERN.match(value):
            raise ValueError(f"Invalid chunk_id format: {value!r}")
        return value


class BM25ChunkMapping(ContractBaseModel):
    """Aligned with `storage/bm25/chunk_mapping.json`."""

    index_to_chunk_id: list[str]

    @field_validator("index_to_chunk_id")
    @classmethod
    def check_all_chunk_ids(cls, values: list[str]) -> list[str]:
        seen: set[str] = set()
        for cid in values:
            if not CHUNK_ID_PATTERN.match(cid):
                raise ValueError(f"Invalid chunk_id in BM25 mapping: {cid!r}")
            if cid in seen:
                raise ValueError(f"Duplicate chunk_id in BM25 mapping: {cid!r}")
            seen.add(cid)
        return values


class GraphEntityNode(ContractBaseModel):
    """Aligned with Neo4j medical entity node definitions."""

    label: Neo4jNodeLabel
    entity_id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)


class GraphEvidenceLink(ContractBaseModel):
    """Aligned with Neo4j `SUPPORTED_BY` traceability link to `chunk_id`."""

    entity_label: Neo4jNodeLabel
    entity_id: str = Field(..., min_length=1)
    chunk_id: str = Field(..., max_length=80)
    document_id: str = Field(..., max_length=50)

    @model_validator(mode="after")
    def check_ids(self) -> GraphEvidenceLink:
        if not DOCUMENT_ID_PATTERN.match(self.document_id):
            raise ValueError(f"Invalid document_id format: {self.document_id!r}")
        if not CHUNK_ID_PATTERN.match(self.chunk_id):
            raise ValueError(f"Invalid chunk_id format: {self.chunk_id!r}")
        validate_chunk_belongs_to_document(self.chunk_id, self.document_id)
        return self


# ---------------------------------------------------------------------------
# Module Interface Contracts (Handoff Payloads Between Modules)
# ---------------------------------------------------------------------------


class CollectedDocumentRecord(ContractBaseModel):
    """Interface: Document Collection -> Document Preprocessing."""

    metadata: DocumentMetadata
    raw_file_path: str = Field(..., min_length=1)
    file_format: str = Field(..., pattern=r"^(pdf|html|xml|json)$")


class PreprocessedCorpusBatch(ContractBaseModel):
    """Interface: Document Preprocessing -> Medical Knowledge Base Construction."""

    documents: list[DocumentMetadata]
    chunks: list[EvidenceChunk]

    @model_validator(mode="after")
    def check_referential_integrity(self) -> PreprocessedCorpusBatch:
        known_doc_ids = {doc.document_id for doc in self.documents}
        for chunk in self.chunks:
            if chunk.document_id not in known_doc_ids:
                raise ValueError(
                    f"Chunk {chunk.chunk_id!r} references missing document_id {chunk.document_id!r}"
                )
        return self


class StructuredPatientBundle(ContractBaseModel):
    """Interface: Patient Context Processing -> Clinical Query Processing."""

    profile: PatientProfile
    contexts: list[PatientContext] = Field(default_factory=list)
    missing_categories: list[PatientContextCategory] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_patient_consistency(self) -> StructuredPatientBundle:
        for ctx in self.contexts:
            if ctx.patient_id != self.profile.patient_id:
                raise ValueError(
                    f"PatientContext patient_id {ctx.patient_id} does not match profile {self.profile.patient_id}"
                )
        return self


class RetrievalQueryBundle(ContractBaseModel):
    """Interface: Query Processing -> Hybrid Evidence Retrieval."""

    clinical_query: ClinicalQuery
    clinical_intent: str = Field(..., min_length=1)
    selected_patient_attributes: dict[str, Any] = Field(default_factory=dict)
    bm25_query: str = Field(..., min_length=1)
    semantic_query: str = Field(..., min_length=1)
    graph_entities: list[str] = Field(default_factory=list)
    cypher_conditions: dict[str, Any] = Field(default_factory=dict)


class ConsolidatedCandidate(ContractBaseModel):
    """Consolidated candidate passed from Hybrid Retrieval / Deduplication to Ranking."""

    query_id: PositiveInt
    chunk_id: str = Field(..., max_length=80)
    document_id: str = Field(..., max_length=50)
    retrieval_methods: list[RetrievalMethod] = Field(..., min_length=1)
    method_scores: dict[RetrievalMethod, NormalizedScore] = Field(default_factory=dict)
    near_duplicate_group_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_ids(self) -> ConsolidatedCandidate:
        if not DOCUMENT_ID_PATTERN.match(self.document_id):
            raise ValueError(f"Invalid document_id format: {self.document_id!r}")
        if not CHUNK_ID_PATTERN.match(self.chunk_id):
            raise ValueError(f"Invalid chunk_id format: {self.chunk_id!r}")
        validate_chunk_belongs_to_document(self.chunk_id, self.document_id)
        return self


class ExportedEvidenceRecord(ContractBaseModel):
    """Interface: Evidence Ranking -> Evidence Export (JSON/CSV)."""

    ranking: EvidenceRanking
    document: DocumentMetadata
    content: str = Field(..., min_length=1)
    section: str | None = None
    retrieval_methods: list[RetrievalMethod] = Field(..., min_length=1)

    @model_validator(mode="after")
    def check_traceability(self) -> ExportedEvidenceRecord:
        validate_chunk_belongs_to_document(self.ranking.chunk_id, self.document.document_id)
        return self


# ---------------------------------------------------------------------------
# JSON / JSONL Data Exchange Helpers
# ---------------------------------------------------------------------------


def read_json_models(path: Path | str, model_cls: type[TModel]) -> list[TModel]:
    """Read a JSON array (or single JSON object) and validate into Pydantic models."""
    file_path = Path(path)
    try:
        raw = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DataExchangeError(f"Failed to read JSON file {file_path}: {exc}") from exc

    items = raw if isinstance(raw, list) else [raw]
    try:
        return [model_cls.model_validate(item) for item in items]
    except ValidationError as exc:
        raise ContractValidationError(
            f"Schema validation failed for {file_path} ({model_cls.__name__}): {exc}"
        ) from exc


def write_json_models(path: Path | str, models: list[BaseModel]) -> Path:
    """Serialize a list of Pydantic models to a formatted JSON file."""
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    payload = [model.model_dump(mode="json") for model in models]
    try:
        file_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except OSError as exc:
        raise DataExchangeError(f"Failed to write JSON file {file_path}: {exc}") from exc
    return file_path


def read_jsonl_models(path: Path | str, model_cls: type[TModel]) -> list[TModel]:
    """Read a JSONL file line-by-line and validate each record into a Pydantic model."""
    file_path = Path(path)
    records: list[TModel] = []
    try:
        with file_path.open("r", encoding="utf-8") as handle:
            for line_num, raw_line in enumerate(handle, start=1):
                line = raw_line.strip()
                if not line:
                    continue
                parsed = json.loads(line)
                records.append(model_cls.model_validate(parsed))
    except (OSError, json.JSONDecodeError) as exc:
        raise DataExchangeError(f"Failed to read JSONL file {file_path}: {exc}") from exc
    except ValidationError as exc:
        raise ContractValidationError(
            f"Schema validation failed in {file_path} at line {line_num} ({model_cls.__name__}): {exc}"
        ) from exc
    return records


def write_jsonl_models(path: Path | str, models: list[BaseModel]) -> Path:
    """Serialize a list of Pydantic models to a JSONL file."""
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with file_path.open("w", encoding="utf-8") as handle:
            for model in models:
                handle.write(model.model_dump_json() + "\n")
    except OSError as exc:
        raise DataExchangeError(f"Failed to write JSONL file {file_path}: {exc}") from exc
    return file_path


# ---------------------------------------------------------------------------
# Part 2 Configuration Contracts and YAML Loader
# ---------------------------------------------------------------------------


class EmbeddingConfig(ContractBaseModel):
    """Validated embedding configuration from config/settings.yaml."""

    model_family: str = Field(..., min_length=1)
    model_name: str = Field(..., min_length=1)
    dimension: PositiveInt
    distance_metric: str = Field(..., pattern=r"^(cosine|l2|inner_product)$")
    normalize_embeddings: bool = True
    batch_size: PositiveInt = 32
    device: str = "auto"


class LLMConfig(ContractBaseModel):
    """Validated LLM configuration from config/settings.yaml."""

    provider: str = Field(..., min_length=1)
    model: str = Field(..., min_length=1)
    model_env: str = Field(..., min_length=1)
    api_key_env: str = Field(..., min_length=1)
    temperature: float = Field(default=0.1, ge=0.0, le=2.0)
    max_output_tokens: PositiveInt = 1024
    structured_output: bool = True
    timeout_seconds: PositiveInt = 30


class RetrievalSettingsConfig(ContractBaseModel):
    """Validated retrieval settings from config/retrieval.yaml."""

    parallel_execution: bool = True
    default_top_k: PositiveInt = 10
    methods: list[RetrievalMethod] = Field(..., min_length=1)
    bm25: dict[str, Any]
    semantic: dict[str, Any]
    graph: dict[str, Any]


class RankingWeightsConfig(ContractBaseModel):
    """Validated 5-criteria weights summing to 1.0."""

    query_relevance: NormalizedScore
    patient_relevance: NormalizedScore
    graph_relevance: NormalizedScore
    evidence_quality: NormalizedScore
    evidence_recency: NormalizedScore

    @model_validator(mode="after")
    def check_weights_sum(self) -> RankingWeightsConfig:
        total = (
            self.query_relevance
            + self.patient_relevance
            + self.graph_relevance
            + self.evidence_quality
            + self.evidence_recency
        )
        if abs(total - 1.0) > 1e-6:
            raise ValueError(f"Ranking weights must sum to 1.0, got {total:.6f}")
        return self


class RankingSettingsConfig(ContractBaseModel):
    """Validated ranking & deduplication settings from config/ranking.yaml."""

    score_range: dict[str, float]
    normalization_method: str = Field(..., min_length=1)
    weights: RankingWeightsConfig
    evidence_quality_scores: dict[str, NormalizedScore]
    recency: dict[str, Any]


def load_yaml_config(path: Path | str) -> dict[str, Any]:
    """Load and parse a YAML configuration file, raising ConfigurationError on failure."""
    config_path = Path(path)
    if not config_path.exists():
        raise ConfigurationError(f"Configuration file not found: {config_path}")
    try:
        parsed = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigurationError(f"Failed to load YAML configuration {config_path}: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ConfigurationError(f"Configuration file must contain a YAML mapping: {config_path}")
    return parsed

