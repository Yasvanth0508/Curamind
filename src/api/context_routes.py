"""Patient-context preview (B25): validate and normalize without storing anything."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from src.api.auth.service import current_user
from src.api.auth.tokens import AuthUser
from src.api.schemas import ContextPreview, identifier_fields
from src.contracts import StructuredPatientContext
from src.patient_context.context_processor import PatientContextProcessor
from src.services.runs import RunError

GROUPS = ('demographics', 'symptoms', 'medical_history', 'medication_history', 'clinical_measurements',
          'diagnostic_findings', 'lifestyle_and_risk_factors')


def build_router() -> APIRouter:
    router = APIRouter(prefix='/api/v1/context', tags=['context'])

    @router.post('/validate', response_model=ContextPreview, responses={422: {}})
    def validate(body: StructuredPatientContext,
                 user: Annotated[AuthUser, Depends(current_user)]) -> ContextPreview:
        blocked = identifier_fields(body)
        if blocked:
            error = RunError(422, 'IDENTIFIERS_NOT_ALLOWED',
                             'Remove names, record numbers, contact details and birth dates; use synthetic cases only.')
            error.fields = blocked
            raise error
        processed = PatientContextProcessor().process(body)
        missing = set(processed.missing_categories)
        return ContextPreview(
            normalized=processed.model_dump(mode='json', exclude_none=True,
                                            exclude={'missing_categories', 'missing_fields'}),
            bmi=processed.demographics.bmi,
            bmi_calculated=body.demographics.bmi is None and processed.demographics.bmi is not None,
            provided_groups=[g for g in GROUPS if g not in missing],
            missing_categories=list(processed.missing_categories),
            missing_fields=list(processed.missing_fields),
        )

    return router
