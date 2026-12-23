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
from typing import Annotated, Any, Literal, TypeVar
from uuid import UUID, uuid4

import yaml

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_serializer,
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
RuntimeQueryId = Annotated[str, Field(min_length=1)]
DatabaseQueryId = Annotated[int, Field(gt=0, strict=True)]
QueryId = DatabaseQueryId | RuntimeQueryId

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


def _sync_runtime_and_db_query_ids(model: Any) -> None:
    """Synchronize and validate query_id, runtime_query_id, and db_query_id."""
    qid = model.query_id
    if isinstance(qid, bool):
        raise ValueError("query_id must not be a boolean.")
    if isinstance(qid, int):
        if model.db_query_id is None:
            model.__dict__["db_query_id"] = qid
        elif model.db_query_id != qid:
            raise ValueError(
                f"Conflicting query_id ({qid}) and db_query_id ({model.db_query_id})."
            )
    elif isinstance(qid, str):
        stripped = qid.strip()
        if not stripped:
            raise ValueError("runtime query_id must not be empty or whitespace.")
        if model.runtime_query_id is None:
            model.__dict__["runtime_query_id"] = stripped
        elif model.runtime_query_id != stripped:
            raise ValueError(
                f"Conflicting query_id ({stripped!r}) and runtime_query_id ({model.runtime_query_id!r})."
            )


class ClinicalQuery(ContractBaseModel):
    """Contract D: Clinical query record aligned with PostgreSQL `clinical_queries` (BIGSERIAL)."""

    query_id: DatabaseQueryId
    runtime_query_id: RuntimeQueryId | None = None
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
    query_id: QueryId
    runtime_query_id: RuntimeQueryId | None = Field(default=None, exclude=True)
    db_query_id: DatabaseQueryId | None = Field(default=None, exclude=True)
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
    def check_optional_document_id_and_query_ids(self) -> RetrievalResult:
        _sync_runtime_and_db_query_ids(self)
        if self.document_id is not None:
            if not DOCUMENT_ID_PATTERN.match(self.document_id):
                raise ValueError(f"Invalid document_id format: {self.document_id!r}")
            validate_chunk_belongs_to_document(self.chunk_id, self.document_id)
        return self

    def require_db_query_id(self, registry: QueryIdRegistry | None = None) -> int:
        """Resolve strict BIGINT database query_id or raise IDConsistencyError."""
        if self.db_query_id is not None:
            return self.db_query_id
        if registry is not None and self.runtime_query_id is not None:
            return registry.resolve_db_query_id(self.runtime_query_id)
        raise IDConsistencyError(
            f"RetrievalResult for chunk {self.chunk_id!r} lacks a database BIGINT query_id "
            f"(runtime_query_id={self.runtime_query_id!r}); persist clinical_queries first."
        )


class EvidenceRanking(ContractBaseModel):
    """Contract F: Multi-criteria evidence ranking aligned with `evidence_ranking`."""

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
    # Numeric defaults keep the SQL-facing fields non-null. This sidecar preserves
    # the difference between those defaults and actual measured zeros in memory.
    missing_criteria: tuple[str, ...] = ()

    @model_serializer(mode="wrap")
    def serialize_ranking(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        if not self.missing_criteria:
            data.pop("missing_criteria", None)
        return data

    @field_validator("chunk_id")
    @classmethod
    def check_chunk_id(cls, value: str) -> str:
        if not CHUNK_ID_PATTERN.match(value):
            raise ValueError(f"Invalid chunk_id format: {value!r}")
        return value

    @model_validator(mode="after")
    def check_query_ids(self) -> EvidenceRanking:
        _sync_runtime_and_db_query_ids(self)
        missing = set(self.missing_criteria)
        if missing.difference(RANKING_WEIGHTS):
            raise ValueError("Unknown missing ranking criterion.")
        if self.evidence_quality is None:
            missing.add("evidence_quality")
        self.__dict__["missing_criteria"] = tuple(k for k in RANKING_WEIGHTS if k in missing)
        self.__dict__["evidence_quality_available"] = "evidence_quality" not in missing
        return self

    def require_db_query_id(self, registry: QueryIdRegistry | None = None) -> int:
        """Resolve strict BIGINT database query_id or raise IDConsistencyError."""
        if self.db_query_id is not None:
            return self.db_query_id
        if registry is not None and self.runtime_query_id is not None:
            return registry.resolve_db_query_id(self.runtime_query_id)
        raise IDConsistencyError(
            f"EvidenceRanking for chunk {self.chunk_id!r} lacks a database BIGINT query_id "
            f"(runtime_query_id={self.runtime_query_id!r}); persist clinical_queries first."
        )

    def compute_weighted_score(self) -> float:
        """Recheck the standard weighted mean, excluding unavailable criteria."""
        active = {
            k: w for k, w in RANKING_WEIGHTS.items()
            if k not in self.missing_criteria or (k == 'evidence_quality' and self.evidence_quality is not None)
        }
        total = sum(active.values())
        if not total:
            return 0.0
        return round(sum(getattr(self, k) * (w / total) for k, w in active.items()), 5)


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

    query_id: QueryId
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


class HybridRetrievalOutput(ContractBaseModel):
    """Unified output of Hybrid Evidence Retrieval (no deduplication or ranking fusion)."""

    query_id: QueryId
    db_query_id: DatabaseQueryId | None = None
    results: list[RetrievalResult] = Field(default_factory=list)
    succeeded_methods: list[RetrievalMethod] = Field(default_factory=list)
    failed_methods: dict[str, str] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    method_latency_ms: dict[str, float] = Field(default_factory=dict)

    @property
    def is_partial_failure(self) -> bool:
        return bool(self.failed_methods and self.succeeded_methods)


class QueryIdentifierMapping(ContractBaseModel):
    """Explicit bijective mapping between runtime string query_id and DB BIGINT query_id."""

    runtime_query_id: RuntimeQueryId
    db_query_id: DatabaseQueryId
    original_query: str = Field(..., min_length=1)
    patient_aware_query: str | None = None
    patient_id: UUID | None = None

    @field_validator("runtime_query_id", "original_query")
    @classmethod
    def check_required(cls, value: str, info: Any) -> str:
        return _validate_non_empty_str(value, info.field_name)


class QueryIdRegistry:
    """In-memory bijective registry correlating runtime query IDs and PostgreSQL BIGINT IDs."""

    def __init__(self) -> None:
        self._runtime_to_mapping: dict[str, QueryIdentifierMapping] = {}
        self._db_to_runtime: dict[int, str] = {}

    def register(
        self,
        runtime_query_id: str,
        db_query_id: int,
        original_query: str,
        patient_aware_query: str | None = None,
        patient_id: UUID | None = None,
    ) -> QueryIdentifierMapping:
        """Register a verified mapping; rejects conflicting IDs or implicit string coercion."""
        if isinstance(db_query_id, bool) or not isinstance(db_query_id, int) or db_query_id <= 0:
            raise IDConsistencyError(
                f"db_query_id must be a positive integer BIGINT, got {db_query_id!r}."
            )
        mapping = QueryIdentifierMapping(
            runtime_query_id=runtime_query_id,
            db_query_id=db_query_id,
            original_query=original_query,
            patient_aware_query=patient_aware_query,
            patient_id=patient_id,
        )
        existing_runtime = self._runtime_to_mapping.get(mapping.runtime_query_id)
        if existing_runtime is not None and existing_runtime.db_query_id != mapping.db_query_id:
            raise IDConsistencyError(
                f"Conflicting mapping for runtime_query_id {mapping.runtime_query_id!r}: "
                f"already mapped to {existing_runtime.db_query_id}, cannot remap to {mapping.db_query_id}."
            )
        existing_db = self._db_to_runtime.get(mapping.db_query_id)
        if existing_db is not None and existing_db != mapping.runtime_query_id:
            raise IDConsistencyError(
                f"Conflicting mapping for db_query_id {mapping.db_query_id}: "
                f"already mapped to {existing_db!r}, cannot remap to {mapping.runtime_query_id!r}."
            )
        self._runtime_to_mapping[mapping.runtime_query_id] = mapping
        self._db_to_runtime[mapping.db_query_id] = mapping.runtime_query_id
        return mapping

    def resolve_db_query_id(self, query_id: QueryId) -> int:
        """Resolve a runtime or DB query_id into a strict positive BIGINT database ID."""
        if isinstance(query_id, int) and not isinstance(query_id, bool):
            if query_id <= 0:
                raise IDConsistencyError(f"Database query_id must be positive, got {query_id}.")
            return query_id
        if isinstance(query_id, str):
            mapping = self._runtime_to_mapping.get(query_id.strip())
            if mapping is None:
                raise IDConsistencyError(
                    f"No PostgreSQL BIGINT db_query_id registered for runtime_query_id {query_id!r}."
                )
            return mapping.db_query_id
        raise IDConsistencyError(f"Invalid query_id type: {type(query_id).__name__}")

    def resolve_runtime_query_id(self, db_query_id: int) -> str:
        """Lookup runtime_query_id for a persisted PostgreSQL BIGINT query_id."""
        if db_query_id not in self._db_to_runtime:
            raise IDConsistencyError(
                f"No runtime_query_id registered for db_query_id {db_query_id}."
            )
        return self._db_to_runtime[db_query_id]

    def get_mapping(self, runtime_query_id: str) -> QueryIdentifierMapping:
        if runtime_query_id not in self._runtime_to_mapping:
            raise IDConsistencyError(f"Unknown runtime_query_id: {runtime_query_id!r}")
        return self._runtime_to_mapping[runtime_query_id]

    def to_clinical_query(self, runtime_query_id: str) -> ClinicalQuery:
        """Produce a PostgreSQL-aligned ClinicalQuery record for a mapped runtime query."""
        m = self.get_mapping(runtime_query_id)
        return ClinicalQuery(
            query_id=m.db_query_id,
            runtime_query_id=m.runtime_query_id,
            patient_id=m.patient_id,
            original_query=m.original_query,
            patient_aware_query=m.patient_aware_query,
        )

    def bind_retrieval_result(self, result: RetrievalResult) -> RetrievalResult:
        """Return a copy of RetrievalResult bound with the mapped db_query_id."""
        db_id = result.require_db_query_id(self)
        runtime_id = result.runtime_query_id or self._db_to_runtime.get(db_id)
        return result.model_copy(update={"db_query_id": db_id, "runtime_query_id": runtime_id})

    def bind_evidence_ranking(self, ranking: EvidenceRanking) -> EvidenceRanking:
        """Return a copy of EvidenceRanking bound with the mapped db_query_id."""
        db_id = ranking.require_db_query_id(self)
        runtime_id = ranking.runtime_query_id or self._db_to_runtime.get(db_id)
        return ranking.model_copy(update={"db_query_id": db_id, "runtime_query_id": runtime_id})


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


class NearDuplicateConfig(ContractBaseModel):
    """Near-duplicate detection settings."""

    enabled: bool = True
    similarity_metric: str = Field(default="cosine", pattern=r"^(cosine)$")
    similarity_threshold: NormalizedScore = 0.98
    keep_highest_score: bool = True


class DeduplicationSettingsConfig(ContractBaseModel):
    """Validated deduplication settings from config/ranking.yaml."""

    exact_match_key: str = "chunk_id"
    preserve_all_methods: bool = True
    same_document_distinct_chunks: bool = True
    near_duplicate: NearDuplicateConfig = Field(default_factory=NearDuplicateConfig)


class MissingValuesConfig(ContractBaseModel):
    """Explicit fallback scores when evidence metadata or context is missing."""

    default_query_relevance: NormalizedScore = 0.0
    default_patient_relevance: NormalizedScore = 0.0
    default_graph_relevance: NormalizedScore = 0.0
    default_evidence_quality: NormalizedScore = 0.0
    default_evidence_recency: NormalizedScore = 0.0


class RankingSettingsConfig(ContractBaseModel):
    """Validated ranking & deduplication settings from config/ranking.yaml."""

    score_range: dict[str, float]
    normalization_method: str = Field(..., min_length=1)
    weights: RankingWeightsConfig
    missing_quality_policy: Literal["renormalize_available_weights", "use_missing_default"] = (
        "renormalize_available_weights"
    )
    evidence_quality_rubric: dict[str, dict[str, dict[str, NormalizedScore]]] = Field(
        default_factory=dict
    )
    recency: dict[str, Any]
    missing_values: MissingValuesConfig = Field(default_factory=MissingValuesConfig)
    scoring: dict[str, float] = Field(default_factory=dict)


class ExportSettingsConfig(ContractBaseModel):
    """Validated evidence export settings from config/settings.yaml."""

    output_dir: str = Field(default="results/ranked_evidence", min_length=1)
    formats: list[Literal["json", "csv"]] = Field(default_factory=lambda: ["json", "csv"], min_length=1)
    filename_template: str = Field(default="{query_id}_ranked_evidence_{timestamp}", min_length=1)
    include_timestamp: bool = True
    top_k: PositiveInt | None = None
    include_detailed_scores: bool = True
    include_clinical_disclaimer: bool = True
    clinical_disclaimer: str = Field(
        default="Clinical evidence support only; does not replace clinical judgment.",
        min_length=1,
    )


class ExportedRankedEvidenceItem(ContractBaseModel):
    """Standardized Step 7 ranked evidence export record (JSON item / CSV row)."""

    # Query Information
    query_id: QueryId
    db_query_id: DatabaseQueryId | None = None
    original_query: str | None = None
    patient_aware_query: str | None = None

    # Document Information
    document_id: str = Field(..., max_length=50)
    chunk_id: str = Field(..., max_length=80)
    title: str | None = None
    document_type: str | None = None
    source: str | None = None
    publication_year: int | None = Field(default=None, gt=1900, le=2100)
    source_url: str | None = None

    # Evidence Information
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

    @model_validator(mode="after")
    def check_document_chunk_link(self) -> ExportedRankedEvidenceItem:
        if not DOCUMENT_ID_PATTERN.match(self.document_id):
            raise ValueError(f"Invalid document_id format: {self.document_id!r}")
        if not CHUNK_ID_PATTERN.match(self.chunk_id):
            raise ValueError(f"Invalid chunk_id format: {self.chunk_id!r}")
        validate_chunk_belongs_to_document(self.chunk_id, self.document_id)
        for criterion in self.missing_criteria:
            if criterion not in RANKING_WEIGHTS or getattr(self, criterion) is not None:
                raise ValueError('Missing criteria must be valid, unscored ranking components.')
        return self


class ExportBundle(ContractBaseModel):
    """Top-level JSON export payload produced by ResultExporter."""

    query_id: QueryId
    db_query_id: DatabaseQueryId | None = None
    original_query: str | None = None
    patient_aware_query: str | None = None
    total_results: NonNegativeInt
    exported_at: datetime
    clinical_disclaimer: str | None = None
    results: list[ExportedRankedEvidenceItem] = Field(default_factory=list)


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


# ---------------------------------------------------------------------------
# Step 2/3 Revised Patient Context & Query Generation Contracts
# ---------------------------------------------------------------------------

CYPHER_FORBIDDEN_TOKENS = re.compile(
    r"\b(MATCH|OPTIONAL\s+MATCH|CREATE|MERGE|DELETE|DETACH|DROP|SET|REMOVE|CALL|RETURN|UNWIND|FOREACH)\b",
    re.IGNORECASE,
)


class MedicalEntityType(str, Enum):
    """Allowed medical entity types in the Neo4j Knowledge Graph."""

    DISEASE = "Disease"
    SYMPTOM = "Symptom"
    MEDICATION = "Medication"
    TREATMENT = "Treatment"
    RISK_FACTOR = "RiskFactor"
    DIAGNOSTIC_TEST = "DiagnosticTest"
    CLINICAL_OUTCOME = "ClinicalOutcome"


class DemographicContext(ContractBaseModel):
    """Demographics section of the structured patient JSON."""

    name: str | None = None
    age: int | None = Field(default=None, ge=0, le=120)
    gender: str | None = Field(default=None, max_length=50)
    height_cm: float | None = Field(default=None, gt=0)
    weight_kg: float | None = Field(default=None, gt=0)
    bmi: float | None = Field(default=None, gt=0)
    additional_attributes: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def fold_extra_attributes(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        known = {"name", "age", "gender", "height_cm", "weight_kg", "bmi", "additional_attributes"}
        normalized = dict(data)
        extra = dict(normalized.get("additional_attributes") or {})
        for key in list(normalized.keys()):
            if key not in known:
                extra[key] = normalized.pop(key)
        normalized["additional_attributes"] = extra
        return normalized


class CategoryContext(ContractBaseModel):
    """Structure for each of the six non-demographic patient categories."""

    model_config = ConfigDict(
        str_strip_whitespace=True,
        validate_assignment=True,
        use_enum_values=True,
        populate_by_name=True,
        extra="forbid",
    )

    attributes: dict[str, Any] | None = None
    text: str | None = None


class StructuredPatientContext(ContractBaseModel):
    """Revised 7-category structured patient JSON contract consumed by Step 3."""

    model_config = ConfigDict(
        str_strip_whitespace=True,
        validate_assignment=True,
        use_enum_values=True,
        populate_by_name=True,
        extra="forbid",
    )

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


class BM25Query(ContractBaseModel):
    """Structured keyword query for BM25 retrieval."""

    keywords: list[str] = Field(..., min_length=1)

    @field_validator("keywords")
    @classmethod
    def clean_keywords(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for kw in values:
            item = kw.strip()
            if item and item.lower() not in seen:
                seen.add(item.lower())
                cleaned.append(item)
        if not cleaned:
            raise ValueError("bm25_query.keywords must contain at least one non-empty keyword.")
        return cleaned


class GraphQueryEntity(ContractBaseModel):
    """Structured medical entity reference for Knowledge Graph retrieval."""

    name: str = Field(..., min_length=1)
    type: MedicalEntityType

    @field_validator("name")
    @classmethod
    def check_name(cls, value: str) -> str:
        return _validate_non_empty_str(value, "entity.name")


class GraphQuery(ContractBaseModel):
    """Structured Knowledge Graph query parameters (no unrestricted Cypher)."""

    entities: list[GraphQueryEntity] = Field(default_factory=list)
    relationships: list[Neo4jRelationshipType] = Field(default_factory=list)
    parameters: dict[str, Any] = Field(default_factory=dict)

    @field_validator("parameters")
    @classmethod
    def reject_raw_cypher(cls, params: dict[str, Any]) -> dict[str, Any]:
        for key, value in params.items():
            if CYPHER_FORBIDDEN_TOKENS.search(str(key)):
                raise ValueError(f"Unsafe Cypher keyword detected in graph_query.parameters key: {key!r}")
            if isinstance(value, str) and CYPHER_FORBIDDEN_TOKENS.search(value):
                raise ValueError(
                    f"Unsafe Cypher statement detected in graph_query.parameters[{key!r}]."
                )
        return params


class GeneratedQueryPayload(ContractBaseModel):
    """Exact Step 3 output structure for temporary storage and retrieval handoff."""

    query_id: RuntimeQueryId
    db_query_id: DatabaseQueryId | None = Field(default=None, exclude=True)
    bm25_query: BM25Query
    semantic_query: str = Field(..., min_length=1)
    graph_query: GraphQuery

    @field_validator("query_id", "semantic_query")
    @classmethod
    def check_non_empty(cls, value: str, info: Any) -> str:
        return _validate_non_empty_str(value, info.field_name)


class QueryProcessingResult(ContractBaseModel):
    """Full validated Step 3 query processing result."""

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

    def to_retrieval_payload(self) -> GeneratedQueryPayload:
        """Return the exact retrieval-handoff JSON payload without extra metadata."""
        return GeneratedQueryPayload(
            query_id=self.query_id,
            db_query_id=self.db_query_id,
            bm25_query=self.bm25_query,
            semantic_query=self.semantic_query,
            graph_query=self.graph_query,
        )


