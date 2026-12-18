"""Patient context processing for CuraMind (Rectification Part 2).

Derives safe, explicit context from validated structured patient JSON before query
generation:

- BMI is calculated only when both height_cm and weight_kg are provided. A supplied BMI
  is kept as given; it is never overwritten.
- ``missing_fields`` lists predefined demographic fields that were not provided.
- ``missing_categories`` lists categories with no attributes and no text.

Missing information is only reported as missing. It is never converted into a negative
clinical finding, and no clinical values are inferred.
"""

from __future__ import annotations

from typing import Any

from src.contracts import CategoryContext, ContractValidationError, StructuredPatientContext
from src.logging_config import get_logger
from src.patient_context.patient_loader import LoadedPatientInput

logger = get_logger("patient_context.processor")

DEMOGRAPHIC_FIELDS: tuple[str, ...] = ("age", "gender", "height_cm", "weight_kg")
CLINICAL_CATEGORIES: tuple[str, ...] = (
    "symptoms",
    "medical_history",
    "medication_history",
    "clinical_measurements",
    "diagnostic_findings",
    "lifestyle_and_risk_factors",
)


def calculate_bmi(height_cm: float | None, weight_kg: float | None) -> float | None:
    """Return BMI (kg/m²) rounded to 2 decimals, or None unless both inputs are positive."""
    if not height_cm or not weight_kg or height_cm <= 0 or weight_kg <= 0:
        return None
    height_m = height_cm / 100.0
    return round(weight_kg / (height_m * height_m), 2)


def _category_is_empty(category: CategoryContext) -> bool:
    has_attributes = bool(category.attributes)
    has_text = bool(category.text and category.text.strip())
    return not (has_attributes or has_text)


def _merge(existing: list[str], derived: list[str]) -> list[str]:
    return list(dict.fromkeys([*existing, *derived]))


class PatientContextProcessor:
    """Adds calculated BMI and missing-information indicators to a validated patient context."""

    def process(
        self,
        patient_input: StructuredPatientContext | LoadedPatientInput | Any,
    ) -> StructuredPatientContext:
        if isinstance(patient_input, LoadedPatientInput):
            context = patient_input.patient_context
        elif isinstance(patient_input, StructuredPatientContext):
            context = patient_input
        else:
            raise ContractValidationError(
                "PatientContextProcessor expects a StructuredPatientContext or LoadedPatientInput, "
                f"got {type(patient_input).__name__}."
            )

        demographics = context.demographics
        demographic_updates: dict[str, Any] = {}
        calculated = calculate_bmi(demographics.height_cm, demographics.weight_kg)
        if demographics.bmi is None and calculated is not None:
            demographic_updates["bmi"] = calculated

        missing_fields = [
            f"demographics.{field}" for field in DEMOGRAPHIC_FIELDS if getattr(demographics, field) is None
        ]
        missing_categories: list[str] = []
        if all(getattr(demographics, field) is None for field in DEMOGRAPHIC_FIELDS) and not (
            demographics.additional_attributes
        ):
            missing_categories.append("demographics")
        missing_categories.extend(
            name for name in CLINICAL_CATEGORIES if _category_is_empty(getattr(context, name))
        )

        processed = context.model_copy(
            update={
                "demographics": demographics.model_copy(update=demographic_updates),
                "missing_fields": _merge(context.missing_fields, missing_fields),
                "missing_categories": _merge(context.missing_categories, missing_categories),
            },
            deep=True,
        )
        logger.info(
            "Processed patient context (bmi_calculated=%s, missing_fields=%d, missing_categories=%d)",
            "bmi" in demographic_updates,
            len(processed.missing_fields),
            len(processed.missing_categories),
        )
        return processed
