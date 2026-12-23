"""Shared API request/response models (used for OpenAPI and generated TypeScript types)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.contracts import StructuredPatientContext

# Direct identifiers are never accepted in patient context (synthetic research cases only).
IDENTIFIER_KEYS = {'name', 'full_name', 'first_name', 'last_name', 'surname', 'patient_name', 'mrn',
                   'medical_record_number', 'email', 'phone', 'phone_number', 'address', 'postcode', 'zip',
                   'ssn', 'nhs_number', 'aadhaar', 'passport', 'dob', 'date_of_birth', 'birth_date'}


def identifier_fields(context: StructuredPatientContext) -> list[str]:
    """Paths of fields that look like direct identifiers (name, MRN, contact details, birth date)."""
    found = []
    if context.patient_id is not None:
        found.append('patient_id')
    if context.demographics.name:
        found.append('demographics.name')
    groups = {'demographics': context.demographics.additional_attributes}
    for group in ('symptoms', 'medical_history', 'medication_history', 'clinical_measurements',
                  'diagnostic_findings', 'lifestyle_and_risk_factors'):
        groups[group] = getattr(context, group).attributes or {}
    for group, attributes in groups.items():
        for key in attributes:
            if key.lower().replace('-', '_').replace(' ', '_') in IDENTIFIER_KEYS:
                found.append(f'{group}.{key}')
    return found


def reject_identifiers(context: StructuredPatientContext | None) -> StructuredPatientContext | None:
    if context is not None and identifier_fields(context):
        raise ValueError('Remove names, record numbers, contact details and birth dates; use synthetic cases only')
    return context


class LiveStatus(BaseModel):
    status: str
    version: str


class ComponentStatus(BaseModel):
    model_config = ConfigDict(extra='allow')
    ok: bool


class ReadyStatus(BaseModel):
    ready: bool
    components: dict[str, ComponentStatus]


class DevSearchRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    question: str = Field(min_length=1, max_length=2000)
    patient_context: StructuredPatientContext | None = None
    top_k: int = Field(default=10, ge=1, le=20)
    synthetic_confirmed: bool

    @field_validator('question')
    @classmethod
    def strip_question(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError('Question must not be blank')
        return value

    @field_validator('patient_context')
    @classmethod
    def no_identifiers(cls, value: StructuredPatientContext | None) -> StructuredPatientContext | None:
        return reject_identifiers(value)

    @field_validator('synthetic_confirmed')
    @classmethod
    def must_confirm(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError('Confirm that the case is synthetic')
        return value


class MethodStatus(BaseModel):
    status: str
    count: int


class EvidenceItem(BaseModel):
    model_config = ConfigDict(extra='allow')
    chunk_id: str
    document_id: str
    final_rank: int
    final_score: float
    title: str | None = None
    publication_year: int | None = None
    document_type: str | None = None
    source: str | None = None
    source_url: str | None = None
    section: str | None = None
    doi: str | None = None
    content: str | None = None
    retrieval_methods: list[str] = []


class SearchResponse(BaseModel):
    model_config = ConfigDict(extra='allow')
    run_id: str
    state: str
    question: str
    queries: dict
    methods: dict[str, MethodStatus]
    total_results: int
    results: list[EvidenceItem]
    duplicates_merged: int
    elapsed_ms: int
    notice: str
    disclaimer: str | None = None


RunState = Literal['queued', 'running', 'completed', 'partial', 'empty', 'failed', 'cancelled']
RunStage = Literal['queued', 'preparing', 'searching', 'ranking', 'done']


class RunCreate(DevSearchRequest):
    """Body of POST /api/v1/runs (same validation as the development search).

    With `session_id` the query runs on that session's patient: the stored patient context is used,
    so `patient_context` must be omitted.
    """
    session_id: str | None = Field(default=None, max_length=64)

    @model_validator(mode='after')
    def context_source(self) -> 'RunCreate':
        if self.session_id and self.patient_context is not None:
            raise ValueError('Omit patient_context when asking within a patient session; the patient\'s context is used')
        return self


class RunErrorInfo(BaseModel):
    code: str
    message: str
    retryable: bool


class StageEvent(BaseModel):
    stage: RunStage
    at: datetime


class RunStatus(BaseModel):
    run_id: str
    snapshot_hash: str
    stage_log: list[StageEvent] = Field(default_factory=list, description='Each stage with the time it started')
    parent_run_id: str | None = None
    state: RunState
    stage: RunStage
    revision: int
    question: str | None = None
    top_k: int
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    expires_at: datetime
    saved: bool
    methods: dict[str, MethodStatus] | None = None
    total_results: int | None = None
    error: RunErrorInfo | None = None
    poll_after_ms: int | None = Field(default=None, description='Suggested delay before the next poll; null when finished')
    session_id: str | None = None
    patient_id: str | None = None
    context_version: int | None = None


class EvidenceDetail(EvidenceItem):
    retrieval_scores: dict[str, float] | None = None
    ranking_factors: dict[str, float | None] | None = None
    effective_weights: dict[str, float] | None = None
    missing_criteria: list[str] = []


class RunResults(BaseModel):
    run_id: str
    state: RunState
    total_results: int
    items: list[EvidenceItem]
    next_cursor: int | None = None
    methods: dict[str, MethodStatus]
    queries: dict | None = None
    snapshot: dict | None = None
    duplicates_merged: int = 0
    elapsed_ms: int | None = None
    notice: str | None = None
    disclaimer: str | None = None


class ContextPreview(BaseModel):
    """Normalized patient context as the search will use it; nothing is stored."""
    normalized: dict
    bmi: float | None = None
    bmi_calculated: bool = False
    provided_groups: list[str]
    missing_categories: list[str]
    missing_fields: list[str]


class RunSummary(BaseModel):
    run_id: str
    question: str | None = None
    state: RunState
    created_at: datetime
    finished_at: datetime | None = None
    expires_at: datetime
    saved: bool
    total_results: int | None = None
    context_groups: int = 0
    session_id: str | None = None
    patient_id: str | None = None


class RunList(BaseModel):
    items: list[RunSummary]
    next_cursor: str | None = None


class SaveRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    saved: bool


class BookmarkEvidence(BaseModel):
    chunk_id: str
    document_id: str
    title: str | None = None
    document_type: str | None = None
    publication_year: int | None = None
    source: str | None = None
    source_url: str | None = None
    doi: str | None = None
    section: str | None = None
    content: str | None = None


class Bookmark(BaseModel):
    snapshot_hash: str
    chunk_id: str
    created_at: datetime
    available: bool
    evidence: BookmarkEvidence | None = None


class BookmarkList(BaseModel):
    items: list[Bookmark]


class BookmarkResult(BaseModel):
    bookmarked: bool
    created: bool = False


# ---------------------------------------------------------------------------- patients and sessions
class PatientCreate(BaseModel):
    """A synthetic patient case: label plus the structured context entered once for all its sessions."""
    model_config = ConfigDict(extra='forbid')
    label: str = Field(min_length=1, max_length=80, description='Synthetic case label, e.g. "62M, stable angina"')
    patient_context: StructuredPatientContext
    synthetic_confirmed: bool

    @field_validator('label')
    @classmethod
    def strip_label(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError('Label must not be blank')
        return value

    @field_validator('patient_context')
    @classmethod
    def no_identifiers(cls, value: StructuredPatientContext) -> StructuredPatientContext:
        return reject_identifiers(value)

    @field_validator('synthetic_confirmed')
    @classmethod
    def must_confirm(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError('Confirm that the case is synthetic')
        return value


class PatientUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    label: str | None = Field(default=None, min_length=1, max_length=80)
    patient_context: StructuredPatientContext | None = None

    @field_validator('patient_context')
    @classmethod
    def no_identifiers(cls, value: StructuredPatientContext | None) -> StructuredPatientContext | None:
        return reject_identifiers(value)


class Patient(BaseModel):
    patient_id: str
    label: str
    patient_context: dict
    context_version: int
    context_groups: int
    sessions: int
    created_at: datetime
    updated_at: datetime
    last_activity_at: datetime


class PatientList(BaseModel):
    items: list[Patient]


class SessionCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str | None = Field(default=None, max_length=160)


class SessionRename(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str = Field(min_length=1, max_length=160)


class SessionSummary(BaseModel):
    session_id: str
    patient_id: str
    title: str | None = None
    queries: int
    created_at: datetime
    updated_at: datetime


class SessionList(BaseModel):
    items: list[SessionSummary]


class PreviewItem(BaseModel):
    rank: int
    chunk_id: str
    title: str | None = None
    publication_year: int | None = None
    document_type: str | None = None


class SessionQuery(RunSummary):
    """One question asked in a session, with its first three ranked passages once finished."""
    context_version: int | None = None
    error: RunErrorInfo | None = None
    preview: list[PreviewItem] = Field(default_factory=list)


class SessionDetail(SessionSummary):
    patient: Patient
    items: list[SessionQuery]
