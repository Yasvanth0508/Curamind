"""Run endpoints (B18, B20): create, status, results, evidence detail, cancel, retry."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response

from src.api.auth.service import current_user
from src.api.auth.tokens import AuthUser
from src.api.schemas import (Bookmark, BookmarkList, BookmarkResult, EvidenceDetail, EvidenceItem, MethodStatus, RunCreate,
                             RunErrorInfo, RunList, RunResults, RunStatus, RunSummary, SaveRequest)
from src.services import exports
from src.services.bookmarks import BookmarkStore
from src.services.runs import RunError, RunHistory, RunRepository, context_groups, error_of, poll_after_ms

User = Annotated[AuthUser, Depends(current_user)]
IdempotencyKey = Annotated[str | None, Header(alias='Idempotency-Key', max_length=128)]
ERRORS = {404: {'description': 'Not found (or owned by someone else)'}, 410: {'description': 'Expired'}}


def get_runs(request: Request) -> RunRepository:
    repo = request.app.state.runs
    if repo is None:
        raise RunError(503, 'RUNS_UNAVAILABLE', 'Saved searches are not available on this server.', retryable=True)
    return repo


Repo = Annotated[RunRepository, Depends(get_runs)]


def get_history(request: Request) -> RunHistory:
    get_runs(request)
    return request.app.state.history


def get_bookmarks(request: Request) -> BookmarkStore:
    get_runs(request)
    return request.app.state.bookmarks


History = Annotated[RunHistory, Depends(get_history)]
Bookmarks = Annotated[BookmarkStore, Depends(get_bookmarks)]


def to_status(run: dict) -> RunStatus:
    meta = run.get('result_meta') or {}
    error = error_of(run)
    return RunStatus(
        run_id=str(run['id']), snapshot_hash=run['snapshot_hash'], stage_log=run.get('stage_log') or [], parent_run_id=str(run['parent_run_id']) if run.get('parent_run_id') else None,
        state=run['state'], stage=run['stage'], revision=run['revision'], question=run.get('question'),
        top_k=run['top_k'], created_at=run['created_at'], started_at=run.get('started_at'),
        finished_at=run.get('finished_at'), expires_at=run['expires_at'], saved=run.get('saved_at') is not None,
        methods={k: MethodStatus(**v) for k, v in (run.get('method_status') or {}).items()} or None,
        total_results=meta.get('total_results'), error=RunErrorInfo(**error) if error else None,
        poll_after_ms=poll_after_ms(run),
        session_id=str(run['session_id']) if run.get('session_id') else None,
        patient_id=str(run['patient_id']) if run.get('patient_id') else None,
        context_version=run.get('context_version'))


def to_item(row: dict) -> dict:
    item = dict(row['item'])
    item.update(chunk_id=row['chunk_id'], document_id=row['document_id'], final_rank=row['rank'],
                final_score=row['final_score'], retrieval_methods=row['retrieval_methods'])
    return item


def accepted(run: dict, created: bool) -> JSONResponse:
    body = to_status(run).model_dump(mode='json')
    return JSONResponse(body, status_code=202, headers={'Location': f"/api/v1/runs/{run['id']}",
                                                         'Idempotent-Replayed': 'false' if created else 'true'})


def to_summary(run: dict) -> RunSummary:
    return RunSummary(run_id=str(run['id']), question=run.get('question'), state=run['state'],
                      created_at=run['created_at'], finished_at=run.get('finished_at'), expires_at=run['expires_at'],
                      saved=run.get('saved_at') is not None,
                      total_results=(run.get('result_meta') or {}).get('total_results'),
                      context_groups=context_groups(run),
                      session_id=str(run['session_id']) if run.get('session_id') else None,
                      patient_id=str(run['patient_id']) if run.get('patient_id') else None)


def build_router() -> APIRouter:
    router = APIRouter(prefix='/api/v1/runs', tags=['runs'])

    @router.get('', response_model=RunList)
    async def list_runs(user: User, history: History, saved: bool | None = None,
                        cursor: Annotated[str | None, Query(max_length=100)] = None,
                        limit: Annotated[int, Query(ge=1, le=50)] = 20) -> RunList:
        rows, next_cursor = await run_in_threadpool(history.list, user.id, saved=saved, cursor=cursor, limit=limit)
        return RunList(items=[to_summary(r) for r in rows], next_cursor=next_cursor)

    @router.post('', response_model=RunStatus, status_code=202, responses={409: {}, 429: {}})
    async def create_run(body: RunCreate, request: Request, user: User, repo: Repo, idempotency_key: IdempotencyKey = None):
        context = body.patient_context.model_dump(mode='json', exclude_none=True) if body.patient_context else None
        session_id = version = None
        if body.session_id:
            # Patient session: the patient's stored context (current version) is used for this query.
            patients = getattr(request.app.state, 'patients', None)
            if patients is None:
                raise RunError(503, 'PATIENTS_UNAVAILABLE', 'Patients are not available on this server.', retryable=True)
            session_id, _patient_id, context, version = await run_in_threadpool(
                patients.context_for_session, user.id, body.session_id)
            context = context or None
        run, created = await run_in_threadpool(repo.create, user.id, question=body.question, patient_context=context,
                                               top_k=body.top_k, request_key=idempotency_key,
                                               session_id=session_id, context_version=version)
        return accepted(run, created)

    @router.get('/{run_id}', response_model=RunStatus, responses=ERRORS)
    async def get_run(run_id: str, user: User, repo: Repo) -> RunStatus:
        return to_status(await run_in_threadpool(repo.get, user.id, run_id))

    @router.patch('/{run_id}', response_model=RunStatus, responses=ERRORS)
    async def update_run(run_id: str, body: SaveRequest, user: User, history: History) -> RunStatus:
        return to_status(await run_in_threadpool(history.set_saved, user.id, run_id, body.saved))

    @router.delete('/{run_id}', status_code=204, responses={**ERRORS, 409: {}})
    async def delete_run(run_id: str, user: User, history: History) -> Response:
        await run_in_threadpool(history.delete, user.id, run_id)
        return Response(status_code=204)

    @router.get('/{run_id}/export', responses={**ERRORS, 409: {}, 200: {'content': {'application/json': {}, 'text/csv': {}}}})
    async def export_run(run_id: str, user: User, history: History,
                         format: Annotated[str, Query(pattern='^(json|csv)$')] = 'json') -> Response:
        run, items = await run_in_threadpool(history.export_snapshot, user.id, run_id)
        body = exports.to_csv(run, items) if format == 'csv' else exports.to_json(run, items)
        media = 'text/csv; charset=utf-8' if format == 'csv' else 'application/json'
        return Response(body, media_type=media, headers={
            'Content-Disposition': f'attachment; filename="{exports.filename(run, format)}"',
            'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})

    @router.get('/{run_id}/results', response_model=RunResults, responses={**ERRORS, 409: {}})
    async def get_results(run_id: str, user: User, repo: Repo,
                          cursor: Annotated[int, Query(ge=0, le=100)] = 0,
                          limit: Annotated[int, Query(ge=1, le=50)] = 20) -> RunResults:
        run, rows, next_cursor = await run_in_threadpool(repo.results, user.id, run_id, cursor, limit)
        meta = run.get('result_meta') or {}
        return RunResults(
            run_id=str(run['id']), state=run['state'], total_results=meta.get('total_results') or 0,
            items=[EvidenceItem(**to_item(r)) for r in rows], next_cursor=next_cursor,
            methods={k: MethodStatus(**v) for k, v in (run.get('method_status') or {}).items()},
            queries=run.get('query_payload'), snapshot=meta.get('snapshot'),
            duplicates_merged=meta.get('duplicates_merged') or 0, elapsed_ms=meta.get('elapsed_ms'),
            notice=meta.get('notice'), disclaimer=meta.get('disclaimer'))

    @router.get('/{run_id}/results/{chunk_id}', response_model=EvidenceDetail, responses={**ERRORS, 409: {}})
    async def get_result_item(run_id: str, chunk_id: str,
                              user: User, repo: Repo) -> EvidenceDetail:
        _run, row = await run_in_threadpool(repo.item, user.id, run_id, chunk_id)
        item = to_item(row)
        item.update(retrieval_scores=row.get('retrieval_scores'), ranking_factors=row.get('ranking_factors'),
                    effective_weights=row.get('effective_weights') or item.get('effective_weights'),
                    missing_criteria=item.get('missing_criteria') or [])
        return EvidenceDetail(**item)

    @router.post('/{run_id}/cancel', response_model=RunStatus, status_code=202, responses=ERRORS)
    async def cancel_run(run_id: str, user: User, repo: Repo):
        run = await run_in_threadpool(repo.cancel, user.id, run_id)
        return JSONResponse(to_status(run).model_dump(mode='json'), status_code=202)

    @router.post('/{run_id}/retry', response_model=RunStatus, status_code=202, responses={**ERRORS, 409: {}, 429: {}})
    async def retry_run(run_id: str, user: User, repo: Repo, idempotency_key: IdempotencyKey = None):
        run, created = await run_in_threadpool(repo.retry, user.id, run_id, idempotency_key)
        return accepted(run, created)

    return router


def build_bookmarks_router() -> APIRouter:
    router = APIRouter(prefix='/api/v1/bookmarks', tags=['bookmarks'])

    @router.get('', response_model=BookmarkList)
    async def list_bookmarks(user: User, store: Bookmarks) -> BookmarkList:
        rows = await run_in_threadpool(store.list, user.id)
        return BookmarkList(items=[Bookmark(**r) for r in rows])

    @router.put('/{snapshot_hash}/{chunk_id}', response_model=BookmarkResult, responses={404: {}, 410: {}})
    async def add_bookmark(snapshot_hash: str, chunk_id: str, user: User, store: Bookmarks) -> BookmarkResult:
        created = await run_in_threadpool(store.add, user.id, snapshot_hash, chunk_id)
        return BookmarkResult(bookmarked=True, created=created)

    @router.delete('/{snapshot_hash}/{chunk_id}', status_code=204)
    async def remove_bookmark(snapshot_hash: str, chunk_id: str, user: User, store: Bookmarks) -> Response:
        await run_in_threadpool(store.remove, user.id, snapshot_hash, chunk_id)
        return Response(status_code=204)

    return router
