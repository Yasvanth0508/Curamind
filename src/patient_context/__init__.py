"""CuraMind Part 2: Patient Context Processing package."""

from src.contracts import (
    CategoryContext,
    ContractValidationError,
    CuraMindError,
    DataExchangeError,
    DemographicContext,
    StructuredPatientContext,
)
from src.patient_context.patient_loader import (
    ALL_PATIENT_CATEGORY_KEYS,
    ALLOWED_PATIENT_TOP_LEVEL_KEYS,
    CLINICAL_CATEGORY_KEYS,
    DEMOGRAPHICS_KEY,
    LoadedPatientInput,
    PatientInputLoader,
)
from src.patient_context.context_processor import PatientContextProcessor, calculate_bmi

__all__ = [
    "ALL_PATIENT_CATEGORY_KEYS",
    "ALLOWED_PATIENT_TOP_LEVEL_KEYS",
    "CLINICAL_CATEGORY_KEYS",
    "CategoryContext",
    "ContractValidationError",
    "CuraMindError",
    "DEMOGRAPHICS_KEY",
    "DataExchangeError",
    "DemographicContext",
    "LoadedPatientInput",
    "PatientContextProcessor",
    "PatientInputLoader",
    "StructuredPatientContext",
    "calculate_bmi",
]
