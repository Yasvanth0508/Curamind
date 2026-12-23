"""Gemini-based patient-aware clinical query generator for CuraMind (Part 2, Step 3).

Transforms a cleaned clinical query and validated structured patient JSON
into three retrieval-specific query representations (BM25, Semantic, Graph)
using Google Gemini and strict Pydantic validation.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Callable

from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import Field, ValidationError

from src.contracts import (
    BM25Query,
    ContractBaseModel,
    ContractValidationError,
    GraphQuery,
    GraphQueryEntity,
    LLMConfig,
    LLMServiceError,
    MedicalEntityType,
    Neo4jRelationshipType,
    QueryProcessingResult,
    StructuredPatientContext,
    load_yaml_config,
)
from src.logging_config import get_logger

DEFAULT_SETTINGS_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "settings.yaml"

logger = get_logger("query_processing.generator")

SYSTEM_INSTRUCTION = """You are a clinical evidence retrieval query generator for CuraMind (Coronary Artery Disease evidence search).

Your ONLY role is to reformulate a clinical question and validated patient context into structured search queries for three retrieval engines: BM25 keyword search, dense semantic search, and a Neo4j medical Knowledge Graph.

STRICT SAFETY & GROUNDING RULES:
1. NEVER provide a medical diagnosis, treatment recommendation, prescription, or clinical advice.
2. NEVER invent, infer, or assume patient attributes that are NOT explicitly present in the provided patient JSON. If the patient JSON has no relevant attributes, return an empty object `{}` for `selected_patient_attributes`.
3. Missing categories or missing fields mean the information was not provided — NEVER interpret missing information as a negative clinical finding or absence of a condition.
4. Preserve the intent and medical meaning of the original clinical question in `semantic_query`, integrating only relevant clinical facts (including calculated BMI when provided) that are actually present.
5. Direct patient identifiers (name, patient_id, etc.) are excluded and must NEVER appear in generated queries.
6. NEVER generate raw or unrestricted Cypher queries. Populate `graph_query` ONLY with structured `entities` (with `name` and `type`), `relationships`, and safe key-value `parameters`.
7. Allowed `entities[].type` values: Disease, Symptom, Medication, Treatment, RiskFactor, DiagnosticTest, ClinicalOutcome.
8. Allowed `relationships` values: HAS_SYMPTOM, TREATED_BY, HAS_TREATMENT, ASSOCIATED_WITH, DIAGNOSED_BY, HAS_OUTCOME, INTERACTS_WITH.
9. Output ONLY valid JSON matching the exact schema requested."""

DIRECT_IDENTIFIER_KEYS: frozenset[str] = frozenset(
    {
        "name",
        "full_name",
        "first_name",
        "last_name",
        "middle_name",
        "patient_id",
        "mrn",
        "medical_record_number",
        "ssn",
        "national_id",
        "passport",
        "insurance_id",
        "email",
        "phone",
        "phone_number",
        "mobile",
        "address",
        "street",
        "zip_code",
        "postal_code",
        "dob",
        "date_of_birth",
        "birth_date",
    }
)


def sanitize_patient_context_for_llm(
    patient_context: StructuredPatientContext | None,
) -> dict[str, Any]:
    """Strip direct patient identifiers (name, patient_id, PII) before LLM transmission."""
    if patient_context is None:
        return {}

    dumped = patient_context.model_dump(exclude={"patient_id"}, exclude_none=True)
    demographics = dumped.get("demographics")
    if isinstance(demographics, dict):
        demographics.pop("name", None)
        extra = demographics.get("additional_attributes")
        if isinstance(extra, dict):
            # Only allow-listed clinical attributes leave the system; other personal or
            # administrative fields (language, work schedule, record flags) are withheld.
            cleaned_extra = {
                k: v
                for k, v in extra.items()
                if str(k).strip().lower() in CLINICAL_ADDITIONAL_ATTRIBUTE_KEYS
                and str(k).strip().lower() not in DIRECT_IDENTIFIER_KEYS
            }
            if cleaned_extra:
                demographics["additional_attributes"] = cleaned_extra
            else:
                demographics.pop("additional_attributes", None)
        if not demographics:
            dumped.pop("demographics", None)

    for empty_key in ("missing_categories", "missing_fields"):
        if empty_key in dumped and not dumped[empty_key]:
            dumped.pop(empty_key)

    return dumped


class _GeminiSelectedAttribute(ContractBaseModel):
    category: str = Field(..., min_length=1)
    key: str = Field(..., min_length=1)
    value: str = Field(..., min_length=1)


class _GeminiGraphParameter(ContractBaseModel):
    key: str = Field(..., min_length=1)
    value: str = Field(..., min_length=1)


class _GeminiStructuredGraphQuery(ContractBaseModel):
    entities: list[GraphQueryEntity] = Field(default_factory=list)
    relationships: list[Neo4jRelationshipType] = Field(default_factory=list)
    parameters: list[_GeminiGraphParameter] = Field(default_factory=list)


class GeminiQuerySchema(ContractBaseModel):
    """Schema enforced on Gemini API structured JSON output."""

    clinical_intent: str = Field(..., min_length=1)
    selected_patient_attributes: list[_GeminiSelectedAttribute] = Field(default_factory=list)
    bm25_keywords: list[str] = Field(..., min_length=1)
    semantic_query: str = Field(..., min_length=1)
    graph_query: _GeminiStructuredGraphQuery


class _FlexibleLLMResponse(ContractBaseModel):
    """Accepts either strict GeminiQuerySchema or direct nested dict JSON."""

    clinical_intent: str = Field(..., min_length=1)
    selected_patient_attributes: dict[str, Any] | list[_GeminiSelectedAttribute] = Field(
        default_factory=dict
    )
    bm25_query: BM25Query | None = None
    bm25_keywords: list[str] | None = None
    semantic_query: str = Field(..., min_length=1)
    graph_query: GraphQuery | _GeminiStructuredGraphQuery


def _strip_markdown_fences(raw_text: str) -> str:
    cleaned = raw_text.strip()
    fence_match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, re.DOTALL | re.IGNORECASE)
    if fence_match:
        return fence_match.group(1).strip()
    return cleaned


def _collect_patient_corpus_tokens(patient_context: StructuredPatientContext | None) -> tuple[set[str], str]:
    """Flatten sanitized clinical patient attributes and text for grounding checks."""
    if patient_context is None:
        return set(), ""

    dumped = sanitize_patient_context_for_llm(patient_context)
    dumped.pop("missing_categories", None)
    dumped.pop("missing_fields", None)
    tokens: set[str] = set()
    fragments: list[str] = []

    def _walk(obj: Any) -> None:
        if obj is None:
            return
        if isinstance(obj, dict):
            for k, v in obj.items():
                if v is None or v == {} or v == []:
                    continue
                k_str = str(k).strip().lower()
                if k_str not in {"attributes", "text", "additional_attributes"}:
                    tokens.add(k_str)
                    fragments.append(k_str.replace("_", " "))
                _walk(v)
        elif isinstance(obj, list):
            for item in obj:
                _walk(item)
        else:
            val_str = str(obj).strip().lower()
            if val_str:
                tokens.add(val_str)
                fragments.append(val_str)

    _walk(dumped)
    joined_text = " ".join(fragments)
    for word in re.findall(r"[a-z0-9]+", joined_text):
        tokens.add(word)
    return tokens, joined_text


_STRUCTURAL_CONTEXT_KEYS = frozenset({"attributes", "text", "additional_attributes"})
_FLAG_VALUES = frozenset({"true", "false", "yes", "no", "present", "absent", "positive", "negative"})


def _same_recorded_value(selected: Any, recorded: Any) -> bool:
    """Compare an LLM-selected value with the recorded value (booleans, numbers or text)."""
    left = str(selected).strip().lower()
    right = str(recorded).strip().lower()
    if left == right:
        return True
    try:
        return float(left) == float(right)
    except ValueError:
        return False


def _verify_selected_attributes_grounded(
    selected: dict[str, Any],
    patient_context: StructuredPatientContext | None,
) -> None:
    """Ensure LLM-selected patient attributes actually originate from the patient JSON.

    Structural keys ("text", "attributes") are not patient values. When a selected key matches a
    recorded attribute in the same category, the selected value must match the recorded value, so a
    recorded ``False`` cannot be reported as ``true``.
    """
    if not selected:
        return
    if patient_context is None:
        raise ContractValidationError(
            "LLM selected patient attributes even though no patient context was provided."
        )

    tokens, joined_text = _collect_patient_corpus_tokens(patient_context)
    if not tokens:
        raise ContractValidationError(
            "LLM selected patient attributes even though the patient context is empty."
        )

    def _check_value(val: Any) -> None:
        if isinstance(val, dict):
            for sub_v in val.values():
                _check_value(sub_v)
        elif isinstance(val, list):
            for item in val:
                _check_value(item)
        elif isinstance(val, bool) or val is None:
            return
        else:
            text_val = str(val).strip().lower()
            if not text_val:
                return
            if text_val in tokens or text_val in joined_text:
                return
            words = [w for w in re.findall(r"[a-z0-9]+", text_val) if len(w) > 2]
            if words and all(w in tokens or w in joined_text for w in words):
                return
            raise ContractValidationError(
                f"LLM invented ungrounded patient attribute value not present in input: {val!r}"
            )

    sanitized = sanitize_patient_context_for_llm(patient_context)
    for category, entries in selected.items():
        source = sanitized.get(_category_key(category))
        if not isinstance(entries, dict):
            _check_value(entries)
            continue
        recorded: dict[str, Any] = {}
        if isinstance(source, dict):
            recorded.update(source.get("attributes") or {})
            recorded.update({k: v for k, v in source.items() if k not in _STRUCTURAL_CONTEXT_KEYS})
            recorded.update(source.get("additional_attributes") or {})
        for key, value in entries.items():
            key_text = str(key).strip().lower()
            _check_value(value)
            actual = recorded.get(key)
            if actual is not None and not isinstance(actual, (dict, list)) and not isinstance(value, (dict, list)):
                if not _same_recorded_value(value, actual):
                    raise ContractValidationError(
                        f"LLM-selected patient attribute {category}.{key} contradicts the recorded value."
                    )
                continue
            # A flag-style value (true/present/...) asserts the key itself as a patient fact, so the key
            # must be grounded. Descriptive values are grounded above; their label is not a patient fact.
            if key_text not in _STRUCTURAL_CONTEXT_KEYS and str(value).strip().lower() in _FLAG_VALUES:
                _check_value(key)


CLINICAL_ADDITIONAL_ATTRIBUTE_KEYS: frozenset[str] = frozenset(
    {"ethnicity", "race", "menopausal_status", "pregnancy_status", "bmi"}
)

_ASSUMED_NEGATIVE_PATTERN = re.compile(
    r"\b(non-?smoker|never smoked|no history of|without (?:a )?history of|denies|absence of|"
    r"no (?:known )?(?:diabetes|hypertension|family history|allergies))\b",
    re.IGNORECASE,
)


def _category_key(category: Any) -> str:
    """Normalize LLM category labels such as "Medical History" to "medical_history"."""
    return re.sub(r"[\s-]+", "_", str(category).strip().lower())


def _filter_grounded_attributes(
    selected: dict[str, Any],
    patient_context: StructuredPatientContext | None,
) -> tuple[dict[str, Any], list[str]]:
    """Keep grounded selections and drop each ungrounded one, instead of failing the response."""
    kept: dict[str, Any] = {}
    dropped: list[str] = []
    for category, entries in selected.items():
        items = entries.items() if isinstance(entries, dict) else [(None, entries)]
        for key, value in items:
            candidate = {category: {key: value}} if key is not None else {category: value}
            try:
                _verify_selected_attributes_grounded(candidate, patient_context)
            except ContractValidationError:
                dropped.append(f"{category}.{key}" if key is not None else str(category))
                continue
            if key is None:
                kept[category] = value
            else:
                kept.setdefault(category, {})[key] = value
    return kept, dropped


def _review_generated_text_grounding(
    result: QueryProcessingResult,
    patient_context: StructuredPatientContext | None,
    cleaned_query: str,
) -> list[str]:
    """Non-blocking review of generated text for invented numbers or assumed negatives."""
    allowed = cleaned_query.lower()
    if patient_context is not None:
        allowed += " " + json.dumps(sanitize_patient_context_for_llm(patient_context)).lower()
    fields = {
        "semantic_query": result.semantic_query,
        "bm25_query": " | ".join(result.bm25_query.keywords),
        "graph_query": " | ".join(entity.name for entity in result.graph_query.entities),
    }
    warnings: list[str] = []
    for field, text in fields.items():
        for number in re.findall(r"\b\d+(?:\.\d+)?\b", text):
            if not re.search(rf"(?<![\d.]){re.escape(number)}(?![\d])", allowed):
                warnings.append(f"{field}: number {number!r} not found in the query or patient context")
        for match in _ASSUMED_NEGATIVE_PATTERN.finditer(text):
            if match.group(0).lower() not in allowed:
                warnings.append(f"{field}: possible assumed negative finding {match.group(0)!r}")
    return warnings


def _normalize_selected_attributes(
    raw_attrs: dict[str, Any] | list[_GeminiSelectedAttribute],
) -> dict[str, Any]:
    if isinstance(raw_attrs, dict):
        return raw_attrs
    grouped: dict[str, Any] = {}
    for entry in raw_attrs:
        cat_bucket = grouped.setdefault(entry.category, {})
        cat_bucket[entry.key] = entry.value
    return grouped


def _normalize_graph_query(
    raw_graph: GraphQuery | _GeminiStructuredGraphQuery,
) -> GraphQuery:
    if isinstance(raw_graph, GraphQuery):
        return raw_graph
    params = {item.key: item.value for item in raw_graph.parameters}
    return GraphQuery(
        entities=raw_graph.entities,
        relationships=raw_graph.relationships,
        parameters=params,
    )


class PatientAwareQueryGenerator:
    """Generates validated BM25, Semantic, and Graph queries via Gemini LLM."""

    def __init__(
        self,
        settings_path: Path | str | None = None,
        model_name: str | None = None,
        api_key: str | None = None,
        client: Any | None = None,
        llm_caller: Callable[[str, str], str] | None = None,
    ) -> None:
        load_dotenv()
        cfg_path = Path(settings_path) if settings_path else DEFAULT_SETTINGS_PATH
        settings = load_yaml_config(cfg_path)
        llm_section = settings.get("llm")
        if not isinstance(llm_section, dict):
            raise LLMServiceError("Missing 'llm' section in settings.yaml.")

        self.llm_config = LLMConfig.model_validate(llm_section)
        env_model = os.getenv(self.llm_config.model_env)
        self.model_name = model_name or env_model or self.llm_config.model
        self._api_key = api_key or os.getenv(self.llm_config.api_key_env)
        self._client = client
        self._llm_caller = llm_caller
        # Diagnostics from the most recent response (category.key strings and warning texts).
        self.last_dropped_attributes: list[str] = []
        self.last_grounding_warnings: list[str] = []

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self._api_key:
            raise LLMServiceError(
                f"Missing Gemini API key. Set environment variable {self.llm_config.api_key_env}."
            )
        self._client = genai.Client(api_key=self._api_key)
        return self._client

    def build_prompt(
        self,
        cleaned_query: str,
        patient_context: StructuredPatientContext | None,
    ) -> str:
        """Build the structured prompt containing the query and sanitized clinical context."""
        patient_json = sanitize_patient_context_for_llm(patient_context)
        allowed_entities = ", ".join(e.value for e in MedicalEntityType)
        allowed_rels = ", ".join(r.value for r in Neo4jRelationshipType if r != Neo4jRelationshipType.SUPPORTED_BY)

        return (
            f"Original Clinical Query:\n{cleaned_query}\n\n"
            f"Processed Patient Clinical Context (Identifiers Removed):\n{json.dumps(patient_json, indent=2)}\n\n"
            "Instructions:\n"
            "1. Preserve the stated `clinical_intent`. For keyword-only input, use descriptive evidence lookup; do not add a new objective such as prognosis, diagnosis, or treatment unless requested.\n"
            "2. Select ONLY clinical attributes explicitly present above that are relevant to the query. Do NOT treat missing categories/fields as negative findings.\n"
            "3. Produce `bm25_keywords`: concise list of medical keywords, clinical terms, and relevant phrases.\n"
            "4. Produce `semantic_query`: natural-language patient-aware query preserving the original clinical question and incorporating relevant clinical context (never include patient names or IDs).\n"
            "Do not add graph parameter filters: the retriever does not apply them. Use an empty parameters list.\n"
            f"5. Produce `graph_query` with:\n"
            f"   - `entities`: objects with `name` and `type` (allowed types: {allowed_entities})\n"
            f"   - `relationships`: list from ({allowed_rels})\n"
            "   - `parameters`: structured filter key-value pairs only (NEVER Cypher syntax).\n"
        )

    def _call_gemini(self, prompt: str) -> str:
        if self._llm_caller is not None:
            return self._llm_caller(SYSTEM_INSTRUCTION, prompt)

        client = self._get_client()
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            temperature=self.llm_config.temperature,
            max_output_tokens=self.llm_config.max_output_tokens,
            response_mime_type="application/json",
            response_schema=GeminiQuerySchema,
        )
        try:
            response = client.models.generate_content(
                model=self.model_name,
                contents=prompt,
                config=config,
            )
        except Exception as exc:  # pragma: no cover - network/SDK failure path
            raise LLMServiceError(f"Gemini API call failed ({self.model_name}): {exc}") from exc

        text = getattr(response, "text", None)
        if not text or not str(text).strip():
            raise LLMServiceError("Gemini API returned an empty response.")
        return str(text)

    def parse_and_validate_response(
        self,
        raw_response: str,
        query_id: str,
        original_query: str,
        cleaned_query: str,
        patient_context: StructuredPatientContext | None,
    ) -> QueryProcessingResult:
        """Parse raw LLM JSON output, validate with Pydantic, and verify grounding."""
        cleaned_json = _strip_markdown_fences(raw_response)
        if not cleaned_json:
            raise LLMServiceError("LLM returned empty JSON output.")

        try:
            parsed_dict = json.loads(cleaned_json)
        except json.JSONDecodeError as exc:
            raise LLMServiceError(f"LLM returned malformed JSON: {exc}") from exc

        try:
            flexible = _FlexibleLLMResponse.model_validate(parsed_dict)
            if flexible.bm25_query is not None:
                bm25_query = flexible.bm25_query
            elif flexible.bm25_keywords:
                bm25_query = BM25Query(keywords=flexible.bm25_keywords)
            else:
                raise ValueError("Missing bm25_query / bm25_keywords in LLM output.")

            selected_attrs = _normalize_selected_attributes(flexible.selected_patient_attributes)
            selected_attrs, dropped = _filter_grounded_attributes(selected_attrs, patient_context)
            self.last_dropped_attributes = dropped
            if dropped:
                logger.warning(
                    "Dropped %d ungrounded patient attribute(s) for query %s: %s",
                    len(dropped), query_id, dropped,
                )
            graph_query = _normalize_graph_query(flexible.graph_query)

            result = QueryProcessingResult(
                query_id=query_id,
                patient_id=patient_context.patient_id if patient_context else None,
                original_query=original_query,
                cleaned_query=cleaned_query,
                clinical_intent=flexible.clinical_intent,
                selected_patient_attributes=selected_attrs,
                bm25_query=bm25_query,
                semantic_query=flexible.semantic_query,
                graph_query=graph_query,
            )
        except ValidationError as exc:
            raise ContractValidationError(
                f"LLM output failed Pydantic validation for query {query_id}: {exc}"
            ) from exc
        except ValueError as exc:
            raise ContractValidationError(
                f"Incomplete or invalid LLM output for query {query_id}: {exc}"
            ) from exc

        self.last_grounding_warnings = _review_generated_text_grounding(result, patient_context, cleaned_query)
        if self.last_grounding_warnings:
            logger.warning(
                "Generated query text for %s has %d grounding warning(s) for review.",
                query_id, len(self.last_grounding_warnings),
            )
        return result

    def generate(
        self,
        query_id: str,
        original_query: str,
        cleaned_query: str,
        patient_context: StructuredPatientContext | None = None,
    ) -> QueryProcessingResult:
        """Generate and validate BM25, Semantic, and Graph queries via Gemini."""
        prompt = self.build_prompt(cleaned_query=cleaned_query, patient_context=patient_context)
        logger.info("Generating patient-aware queries for %s using model=%s", query_id, self.model_name)
        raw_response = self._call_gemini(prompt)
        return self.parse_and_validate_response(
            raw_response=raw_response,
            query_id=query_id,
            original_query=original_query,
            cleaned_query=cleaned_query,
            patient_context=patient_context,
        )
