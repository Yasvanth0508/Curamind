"""Standard error envelope and exception handlers."""
from __future__ import annotations

import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.api.auth.supabase import AuthError
from src.contracts import ContractValidationError
from src.logging_config import get_logger
from src.services.app_db import DatabaseBusy
from src.services.runs import RunError
from src.services.search_service import SearchUnavailable

logger = get_logger('api.errors')
CODES = {400: 'BAD_REQUEST', 401: 'UNAUTHENTICATED', 403: 'FORBIDDEN', 404: 'NOT_FOUND',
         405: 'METHOD_NOT_ALLOWED', 409: 'CONFLICT', 422: 'INVALID_REQUEST', 429: 'RATE_LIMITED'}


def request_id(request: Request) -> str:
    return getattr(request.state, 'request_id', None) or uuid.uuid4().hex


def envelope(request: Request, status: int, code: str, message: str, *, fields=None, retryable=False) -> JSONResponse:
    body = {'error': {'code': code, 'message': message, 'fields': fields or [], 'retryable': retryable,
                      'request_id': request_id(request)}}
    return JSONResponse(body, status_code=status, headers={'X-Request-ID': request_id(request)})


def field_paths(errors) -> list[str]:
    paths = []
    for e in errors:
        loc = [str(p) for p in e.get('loc', ()) if p not in ('body',)]
        paths.append('.'.join(loc))
    return sorted(set(p for p in paths if p))


def install(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        message = exc.detail if isinstance(exc.detail, str) else 'Request failed'
        return envelope(request, exc.status_code, CODES.get(exc.status_code, 'HTTP_ERROR'), message)

    @app.exception_handler(RequestValidationError)
    async def request_invalid(request: Request, exc: RequestValidationError):
        return envelope(request, 422, 'INVALID_REQUEST', 'Check the highlighted fields.', fields=field_paths(exc.errors()))

    @app.exception_handler(ValidationError)
    async def model_invalid(request: Request, exc: ValidationError):
        fields = ['patient_context.' + p for p in field_paths(exc.errors())]
        return envelope(request, 422, 'INVALID_CONTEXT', 'Check the highlighted patient context fields.', fields=fields)

    @app.exception_handler(ContractValidationError)
    async def contract_invalid(request: Request, exc: ContractValidationError):
        return envelope(request, 422, 'INVALID_CONTEXT', 'Patient context or question is invalid.')

    @app.exception_handler(AuthError)
    async def auth_failed(request: Request, exc: AuthError):
        response = envelope(request, exc.status, exc.code, str(exc), fields=exc.fields, retryable=exc.retryable)
        if exc.retry_after:
            response.headers['Retry-After'] = str(exc.retry_after)
        if getattr(exc, 'clear_cookies', False):
            from src.api.auth.session import clear_session
            clear_session(response, request.app.state.settings)
        return response

    @app.exception_handler(RunError)
    async def run_failed(request: Request, exc: RunError):
        response = envelope(request, exc.status, exc.code, str(exc), fields=exc.fields, retryable=exc.retryable)
        if exc.retry_after:
            response.headers['Retry-After'] = str(exc.retry_after)
        return response

    @app.exception_handler(DatabaseBusy)
    async def database_busy(request: Request, exc: DatabaseBusy):
        response = envelope(request, 503, 'SERVICE_BUSY', 'CuraMind is busy right now. Try again in a moment.', retryable=True)
        response.headers['Retry-After'] = '2'
        return response

    @app.exception_handler(SearchUnavailable)
    async def unavailable(request: Request, exc: SearchUnavailable):
        return envelope(request, 503, exc.code, str(exc), retryable=True)

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception):
        logger.error('Unhandled error %s (request %s)', type(exc).__name__, request_id(request))
        return envelope(request, 500, 'INTERNAL_ERROR', 'Unexpected server error.', retryable=True)
