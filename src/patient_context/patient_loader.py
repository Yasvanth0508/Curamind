"""Structured patient JSON loader and Pydantic validator for CuraMind (Part 2, Step 2).

Supports loading patient context payloads from file paths, JSON strings, or
decoded Python dictionaries while preserving the original input separately from
the validated StructuredPatientContext model.

Scope (Rectification Part 1): loading, structural/Pydantic validation, and
original input preservation only. Does not calculate BMI, normalize clinical
terms/units, detect missing attributes, or persist to databases.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from src.contracts import (
    ContractValidationError,
    DataExchangeError,
    StructuredPatientContext,
)
from src.logging_config import get_logger

logger = get_logger("patient_context.patient_loader")

DEMOGRAPHICS_KEY = "demographics"
CLINICAL_CATEGORY_KEYS: frozenset[str] = frozenset(
    {
        "symptoms",
        "medical_history",
        "medication_history",
        "clinical_measurements",
        "diagnostic_findings",
        "lifestyle_and_risk_factors",
    }
)
ALL_PATIENT_CATEGORY_KEYS: frozenset[str] = frozenset({DEMOGRAPHICS_KEY}) | CLINICAL_CATEGORY_KEYS
ALLOWED_PATIENT_TOP_LEVEL_KEYS: frozenset[str] = (
    ALL_PATIENT_CATEGORY_KEYS
    | {"patient_id", "missing_categories", "missing_fields"}
)
LEGACY_PATIENT_KEYS: frozenset[str] = frozenset({"profile", "contexts"})


@dataclass(frozen=True)
class LoadedPatientInput:
    """Validated patient context paired with preserved original input artifacts."""

    patient_context: StructuredPatientContext
    raw_json: str
    original_dict: dict[str, Any]
    source_type: Literal["file", "json_str", "dict"]
    source_path: Path | None = None


class PatientInputLoader:
    """Loads and validates seven-category structured patient JSON inputs."""

    def __init__(self) -> None:
        self._last_loaded: LoadedPatientInput | None = None

    @property
    def last_loaded(self) -> LoadedPatientInput | None:
        """Most recently loaded and preserved patient input bundle."""
        return self._last_loaded

    @staticmethod
    def _check_top_level_structure(payload: dict[str, Any]) -> None:
        if not payload:
            raise ContractValidationError(
                "Patient JSON object must not be empty; provide at least one patient category or patient_id."
            )

        keys = set(payload.keys())
        legacy_hits = sorted(keys & LEGACY_PATIENT_KEYS)
        if legacy_hits:
            raise ContractValidationError(
                "Incompatible legacy patient JSON structure detected "
                f"(unexpected keys: {legacy_hits}). Expected revised seven-category format "
                "(demographics, symptoms, medical_history, medication_history, "
                "clinical_measurements, diagnostic_findings, lifestyle_and_risk_factors)."
            )

        unknown_keys = sorted(keys - ALLOWED_PATIENT_TOP_LEVEL_KEYS)
        if unknown_keys:
            raise ContractValidationError(
                f"Incompatible patient JSON top-level keys: {unknown_keys}. "
                f"Allowed keys: {sorted(ALLOWED_PATIENT_TOP_LEVEL_KEYS)}."
            )

        # Ensure at least one recognized patient-data key (not solely metadata lists)
        data_keys = keys & (ALL_PATIENT_CATEGORY_KEYS | {"patient_id"})
        if not data_keys:
            raise ContractValidationError(
                "Patient JSON must include patient_id or at least one of the seven patient categories."
            )

    @staticmethod
    def _prepare_validation_copy(original_dict: dict[str, Any]) -> dict[str, Any]:
        """Create an isolated copy for Pydantic validation without mutating original_dict."""
        validation_copy = copy.deepcopy(original_dict)
        for cat_key in ALL_PATIENT_CATEGORY_KEYS:
            if cat_key in validation_copy and validation_copy[cat_key] is None:
                validation_copy[cat_key] = {}
        return validation_copy

    def _validate_decoded_dict(
        self,
        decoded: Any,
        raw_json: str,
        source_type: Literal["file", "json_str", "dict"],
        source_path: Path | None = None,
    ) -> LoadedPatientInput:
        if not isinstance(decoded, dict):
            raise ContractValidationError(
                f"Patient JSON input must decode to a JSON object (dict), got {type(decoded).__name__}."
            )

        self._check_top_level_structure(decoded)
        preserved_dict = copy.deepcopy(decoded)
        validation_copy = self._prepare_validation_copy(preserved_dict)

        try:
            validated = StructuredPatientContext.model_validate(validation_copy)
        except ValidationError as exc:
            raise ContractValidationError(
                f"Patient context validation failed: {exc}"
            ) from exc

        loaded = LoadedPatientInput(
            patient_context=validated,
            raw_json=raw_json,
            original_dict=preserved_dict,
            source_type=source_type,
            source_path=source_path,
        )
        self._last_loaded = loaded
        logger.info(
            "Validated structured patient input (source=%s, categories_present=%d)",
            source_type,
            len(set(preserved_dict.keys()) & ALL_PATIENT_CATEGORY_KEYS),
        )
        return loaded

    def load_with_original_from_file(self, file_path: Path | str) -> LoadedPatientInput:
        """Load patient JSON from a file path while preserving exact raw file text."""
        path = Path(file_path)
        if not path.exists():
            raise DataExchangeError(f"Patient JSON file not found: {path}")
        if not path.is_file():
            raise DataExchangeError(f"Patient JSON path is not a file: {path}")

        try:
            raw_text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise DataExchangeError(f"Failed to read patient JSON file {path}: {exc}") from exc

        if not raw_text.strip():
            raise DataExchangeError(f"Patient JSON file is empty: {path}")

        try:
            decoded = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise DataExchangeError(f"Invalid JSON syntax in patient file {path}: {exc}") from exc

        return self._validate_decoded_dict(
            decoded=decoded,
            raw_json=raw_text,
            source_type="file",
            source_path=path,
        )

    def load_with_original_from_json(self, raw_json: str) -> LoadedPatientInput:
        """Load patient JSON from a JSON string while preserving the original string."""
        if not isinstance(raw_json, str):
            raise ContractValidationError(
                f"Expected JSON string input, got {type(raw_json).__name__}."
            )
        if not raw_json.strip():
            raise DataExchangeError("Patient JSON string must not be empty or whitespace.")

        try:
            decoded = json.loads(raw_json)
        except json.JSONDecodeError as exc:
            raise DataExchangeError(f"Invalid patient JSON string: {exc}") from exc

        return self._validate_decoded_dict(
            decoded=decoded,
            raw_json=raw_json,
            source_type="json_str",
        )

    def load_with_original_from_dict(self, payload: dict[str, Any]) -> LoadedPatientInput:
        """Validate a decoded Python dictionary while preserving an untouched copy and JSON string."""
        if not isinstance(payload, dict):
            raise ContractValidationError(
                f"Patient input dictionary must be a dict, got {type(payload).__name__}."
            )
        preserved = copy.deepcopy(payload)
        try:
            serialized = json.dumps(preserved, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise ContractValidationError(
                f"Patient dictionary is not JSON-serializable: {exc}"
            ) from exc

        return self._validate_decoded_dict(
            decoded=preserved,
            raw_json=serialized,
            source_type="dict",
        )

    def load_from_file(self, file_path: Path | str) -> StructuredPatientContext:
        """Load and validate structured patient JSON from a file path."""
        return self.load_with_original_from_file(file_path).patient_context

    def load_from_json(self, raw_json: str) -> StructuredPatientContext:
        """Load and validate structured patient JSON from a JSON string."""
        return self.load_with_original_from_json(raw_json).patient_context

    def load_from_dict(self, payload: dict[str, Any]) -> StructuredPatientContext:
        """Load and validate structured patient JSON from a Python dictionary."""
        return self.load_with_original_from_dict(payload).patient_context

    def load(
        self,
        source: Path | str | dict[str, Any] | StructuredPatientContext,
    ) -> StructuredPatientContext:
        """Dispatch loading/validation for dict, JSON string, file path, or model."""
        if isinstance(source, StructuredPatientContext):
            return source
        if isinstance(source, dict):
            return self.load_from_dict(source)
        if isinstance(source, Path):
            return self.load_from_file(source)
        if isinstance(source, str):
            stripped = source.strip()
            if stripped.startswith("{") or stripped.startswith("["):
                return self.load_from_json(source)
            return self.load_from_file(source)
        raise ContractValidationError(
            f"Unsupported patient input source type: {type(source).__name__}."
        )
