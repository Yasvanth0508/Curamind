"""CuraMind API application. Run: uvicorn src.api.main:app --reload"""
import threading
import uuid
from contextlib import asynccontextmanager
from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse

from src.api import errors
from src.api.auth import session as auth_cookies
from src.api.auth.routes import Me, build_router as build_auth_router, me_from
from src.api.auth.service import AuthService, current_user
from src.api.auth.tokens import AuthUser
from src.api.schemas import DevSearchRequest, LiveStatus, ReadyStatus, SearchResponse
from src.api.context_routes import build_router as build_context_router
from src.api.patients_routes import build_router as build_patients_router
from src.api.runs_routes import build_bookmarks_router, build_router as build_runs_router
from src.api.settings import ApiSettings
from src.api.web import install_security_headers, install_static_app
from src.logging_config import get_logger
from src.services import stores
from src.services.app_db import AppDatabase
from src.services.bookmarks import BookmarkStore, EvidenceCatalog
from src.services.patients import PatientStore
from src.services.runs import RunHistory, RunRepository
from src.services.search_service import EvidenceSearchService, SearchEngine

logger = get_logger('api.main')


@lru_cache(maxsize=1)
def active_snapshot() -> stores.Snapshot:
    return stores.verify_snapshot()


def active_snapshot_hash() -> str:
    return active_snapshot().manifest_sha256


def default_runs(settings: ApiSettings) -> RunRepository | None:
    """Repository for the confirmed test project; None when not configured (routes answer 503)."""
    if settings.env_file is None:
        return None
    try:
        return RunRepository(AppDatabase.from_env_file(settings.env_file), active_snapshot_hash)
    except stores.StoreConfigurationError as exc:
        logger.warning('Run storage disabled: %s', exc)
        return None

API_VERSION = '0.1.0'


def create_app(service: SearchEngine | None = None, settings: ApiSettings | None = None,
               auth: AuthService | None = None, runs: RunRepository | None = None,
               bookmarks: BookmarkStore | None = None) -> FastAPI:
    settings = settings or ApiSettings.from_environment()
    engine = service or EvidenceSearchService(env_file=settings.env_file)
    auth = auth or AuthService(settings)
    runs = runs if runs is not None else default_runs(settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        stop = threading.Event()
        worker_thread = None
        if settings.embedded_worker and runs is not None:
            from src.workers.run_worker import RunWorker
            worker = RunWorker(runs.db, engine, active_snapshot_hash())
            worker_thread = threading.Thread(target=worker.run_forever, args=(stop,), name='curamind-worker', daemon=True)
            worker_thread.start()
        yield
        stop.set()
        if worker_thread is not None:
            worker_thread.join(timeout=5)
        if auth.client is not None:
            await auth.client.aclose()
        if runs is not None:
            runs.db.close()

    production = settings.cookie_secure
    app = FastAPI(title='CuraMind API', version=API_VERSION, lifespan=lifespan,
                  docs_url=None if production else '/docs', redoc_url=None,
                  openapi_url=None if production else '/openapi.json',
                  description='Clinical evidence retrieval for research use. Not a diagnostic or prescribing tool.')
    app.state.settings = settings
    app.state.auth = auth
    app.state.runs = runs
    app.state.history = RunHistory(runs) if runs is not None else None
    app.state.patients = PatientStore(runs.db) if runs is not None else None
    app.state.bookmarks = bookmarks or (BookmarkStore(runs.db, EvidenceCatalog(lambda: (active_snapshot_hash(), active_snapshot().directory)))
                           if runs is not None else None)
    errors.install(app)

    @app.middleware('http')
    async def csrf_and_origin(request: Request, call_next):
        """Cookie-authenticated mutations need a trusted Origin and the double-submit CSRF token."""
        path = request.url.path
        if request.method not in auth_cookies.SAFE_METHODS and (path.startswith('/api/') or path.startswith('/auth/')):
            if not auth_cookies.origin_allowed(request, settings):
                return errors.envelope(request, 403, 'ORIGIN_REJECTED', 'Request origin is not allowed.')
            if not auth_cookies.csrf_valid(request):
                return errors.envelope(request, 403, 'CSRF_FAILED', 'Your session form expired. Reload the page and try again.',
                                       retryable=True)
        return await call_next(request)

    @app.middleware('http')
    async def add_request_id(request: Request, call_next):
        request.state.request_id = uuid.uuid4().hex
        response = await call_next(request)
        response.headers['X-Request-ID'] = request.state.request_id
        response.headers.setdefault('Cache-Control', 'no-store')
        return response

    def get_engine() -> SearchEngine:
        return engine

    router = APIRouter(prefix='/api/v1')

    @router.get('/health/live', response_model=LiveStatus, tags=['health'])
    def live() -> LiveStatus:
        return LiveStatus(status='ok', version=API_VERSION)

    @router.get('/health/ready', response_model=ReadyStatus, tags=['health'],
                responses={503: {'model': ReadyStatus}})
    async def ready(svc: Annotated[SearchEngine, Depends(get_engine)]):
        report = await run_in_threadpool(svc.readiness)
        return JSONResponse(report, status_code=200 if report['ready'] else 503)

    @router.get('/me', response_model=Me, tags=['auth'])
    async def me(user: Annotated[AuthUser, Depends(current_user)]) -> Me:
        return me_from(user)

    @router.post('/dev/search', response_model=SearchResponse, tags=['development'])
    async def dev_search(body: DevSearchRequest, request: Request,
                         svc: Annotated[SearchEngine, Depends(get_engine)],
                         user: Annotated[AuthUser, Depends(current_user)]):
        host = request.client.host if request.client else ''
        if not settings.enable_dev_search or host not in settings.allowed_dev_hosts:
            raise HTTPException(status_code=404, detail='Not found')
        context = body.patient_context.model_dump(mode='json', exclude_none=True) if body.patient_context else None
        return await run_in_threadpool(svc.search, body.question, context, body.top_k)

    app.include_router(router)
    app.include_router(build_auth_router())
    app.include_router(build_runs_router())
    app.include_router(build_bookmarks_router())
    app.include_router(build_patients_router())
    app.include_router(build_context_router())
    install_security_headers(app, settings)
    app.add_middleware(GZipMiddleware, minimum_size=1024)  # JS/CSS/JSON over ~1 KB
    if settings.web_dist is not None:
        install_static_app(app, settings.web_dist)  # registered last: API and auth routes win
    return app


app = create_app()
