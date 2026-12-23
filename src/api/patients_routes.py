"""Patient and session endpoints: a patient context is entered once and reused by every session query."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from src.api.auth.service import current_user
from src.api.auth.tokens import AuthUser
from src.api.runs_routes import to_summary
from src.api.schemas import (Patient, PatientCreate, PatientList, PatientUpdate, PreviewItem, RunErrorInfo,
                             SessionCreate, SessionDetail, SessionList, SessionQuery, SessionRename, SessionSummary)
from src.services.patients import PatientStore, context_groups_of
from src.services.runs import RunError, error_of

User = Annotated[AuthUser, Depends(current_user)]
ERRORS = {404: {'description': 'Not found (or owned by someone else)'}}


def get_patients(request: Request) -> PatientStore:
    store = getattr(request.app.state, 'patients', None)
    if store is None:
        raise RunError(503, 'PATIENTS_UNAVAILABLE', 'Patients are not available on this server.', retryable=True)
    return store


Store = Annotated[PatientStore, Depends(get_patients)]


def context_json(model) -> dict:
    return model.model_dump(mode='json', exclude_none=True)


def to_patient(row: dict) -> Patient:
    return Patient(patient_id=str(row['id']), label=row['label'], patient_context=row['context'] or {},
                   context_version=row['context_version'], context_groups=context_groups_of(row['context']),
                   sessions=int(row.get('sessions') or 0), created_at=row['created_at'], updated_at=row['updated_at'],
                   last_activity_at=row.get('last_activity_at') or row['updated_at'])


def to_session(row: dict) -> SessionSummary:
    return SessionSummary(session_id=str(row['id']), patient_id=str(row['patient_id']), title=row.get('title'),
                          queries=int(row.get('queries') or 0), created_at=row['created_at'], updated_at=row['updated_at'])


def to_query(run: dict, preview: list[dict]) -> SessionQuery:
    summary = to_summary(run)
    error = error_of(run)
    return SessionQuery(**summary.model_dump(), context_version=run.get('context_version'),
                        error=RunErrorInfo(**error) if error else None,
                        preview=[PreviewItem(rank=p['rank'], chunk_id=p['chunk_id'], title=p['item'].get('title'),
                                             publication_year=p['item'].get('publication_year'),
                                             document_type=p['item'].get('document_type')) for p in preview])


def build_router() -> APIRouter:
    router = APIRouter(prefix='/api/v1', tags=['patients'])

    @router.get('/patients', response_model=PatientList)
    async def list_patients(user: User, store: Store) -> PatientList:
        rows = await run_in_threadpool(store.list, user.id)
        return PatientList(items=[to_patient(r) for r in rows])

    @router.post('/patients', response_model=Patient, status_code=201, responses={422: {}})
    async def create_patient(body: PatientCreate, user: User, store: Store) -> Patient:
        row = await run_in_threadpool(store.create, user.id, label=body.label, context=context_json(body.patient_context))
        return to_patient(row)

    @router.get('/patients/{patient_id}', response_model=Patient, responses=ERRORS)
    async def get_patient(patient_id: str, user: User, store: Store) -> Patient:
        return to_patient(await run_in_threadpool(store.get, user.id, patient_id))

    @router.patch('/patients/{patient_id}', response_model=Patient, responses={**ERRORS, 422: {}})
    async def update_patient(patient_id: str, body: PatientUpdate, user: User, store: Store) -> Patient:
        context = context_json(body.patient_context) if body.patient_context is not None else None
        return to_patient(await run_in_threadpool(store.update, user.id, patient_id, label=body.label, context=context))

    @router.delete('/patients/{patient_id}', status_code=204, responses={**ERRORS, 409: {}})
    async def delete_patient(patient_id: str, user: User, store: Store) -> Response:
        await run_in_threadpool(store.delete, user.id, patient_id)
        return Response(status_code=204)

    @router.get('/patients/{patient_id}/sessions', response_model=SessionList, responses=ERRORS)
    async def list_sessions(patient_id: str, user: User, store: Store) -> SessionList:
        rows = await run_in_threadpool(store.list_sessions, user.id, patient_id)
        return SessionList(items=[to_session(r) for r in rows])

    @router.post('/patients/{patient_id}/sessions', response_model=SessionSummary, status_code=201, responses=ERRORS)
    async def create_session(patient_id: str, body: SessionCreate, user: User, store: Store) -> SessionSummary:
        return to_session(await run_in_threadpool(store.create_session, user.id, patient_id, body.title))

    @router.get('/sessions/{session_id}', response_model=SessionDetail, responses=ERRORS)
    async def get_session(session_id: str, user: User, store: Store) -> SessionDetail:
        session, patient, runs, previews = await run_in_threadpool(store.get_session, user.id, session_id)
        return SessionDetail(**to_session(session).model_dump(), patient=to_patient(patient),
                             items=[to_query(r, previews.get(str(r['id']), [])) for r in runs])

    @router.patch('/sessions/{session_id}', response_model=SessionSummary, responses=ERRORS)
    async def rename_session(session_id: str, body: SessionRename, user: User, store: Store) -> SessionSummary:
        return to_session(await run_in_threadpool(store.rename_session, user.id, session_id, body.title))

    @router.delete('/sessions/{session_id}', status_code=204, responses={**ERRORS, 409: {}})
    async def delete_session(session_id: str, user: User, store: Store) -> Response:
        await run_in_threadpool(store.delete_session, user.id, session_id)
        return Response(status_code=204)

    return router
