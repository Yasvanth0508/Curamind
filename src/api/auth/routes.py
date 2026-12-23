"""FastAPI BFF routes for Supabase Auth. React calls these; never Supabase directly."""
from __future__ import annotations

import re
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.api.auth import session as cookies
from src.api.auth.service import AuthService, current_user
from src.api.auth.supabase import AuthError, Session, pkce_pair
from src.api.auth.tokens import AuthUser
from src.logging_config import get_logger

logger = get_logger('api.auth')
EMAIL = re.compile(r'^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$')
CONFIRM_TYPES = {'signup', 'email', 'recovery', 'invite', 'magiclink', 'email_change'}


def _email(value: str) -> str:
    value = value.strip().lower()
    if not EMAIL.match(value):
        raise ValueError('Enter a valid email address')
    return value


class EmailRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    email: str = Field(max_length=320)

    @field_validator('email')
    @classmethod
    def normalise_email(cls, value: str) -> str:
        return _email(value)


class Credentials(EmailRequest):
    password: str = Field(min_length=1, max_length=72)


class SignupRequest(EmailRequest):
    password: str = Field(min_length=8, max_length=72)
    accept_terms: bool

    @field_validator('accept_terms')
    @classmethod
    def must_accept(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError('Accept the research-use terms to continue')
        return value


class PasswordRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    password: str = Field(min_length=8, max_length=72)


class GoogleRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    next: str | None = Field(default=None, max_length=200)


class CsrfToken(BaseModel):
    csrf_token: str


class Me(BaseModel):
    id: str
    email: str | None
    provider: str | None
    display_name: str | None


class AuthStatus(BaseModel):
    status: Literal['signed_in', 'check_email', 'signed_out', 'password_updated']
    user: Me | None = None


class RedirectUrl(BaseModel):
    url: str


class SessionState(BaseModel):
    user: Me | None = None


class AuthConfig(BaseModel):
    configured: bool
    providers: list[str]


def me_from(user: AuthUser) -> Me:
    return Me(id=user.id, email=user.email, provider=user.provider, display_name=user.display_name)


def get_auth(request: Request) -> AuthService:
    return request.app.state.auth


Svc = Annotated[AuthService, Depends(get_auth)]


def build_router() -> APIRouter:
    router = APIRouter(prefix='/auth', tags=['auth'])

    def client_key(request: Request) -> str:
        return request.client.host if request.client else 'unknown'

    def app_redirect(svc: AuthService, path: str) -> RedirectResponse:
        return RedirectResponse(svc.settings.app_origin + path, status_code=303)

    async def finish(svc: AuthService, response: Response, session: Session) -> AuthUser:
        user = await svc.verifier.verify(session.access_token)
        svc.check_pilot(user)
        cookies.set_session(response, svc.settings, session)
        cookies.issue_csrf(response, svc.settings)  # rotate on privilege change
        return user

    @router.get('/config', response_model=AuthConfig)
    async def config(svc: Svc) -> AuthConfig:
        return AuthConfig(configured=svc.settings.auth_configured, providers=await svc.providers())

    @router.get('/session', response_model=SessionState)
    async def session_state(request: Request, response: Response, svc: Svc) -> SessionState:
        """Signed-in user or null (200 either way): being signed out is a state, not an error."""
        if not svc.settings.auth_configured:
            return SessionState(user=None)
        try:
            user = await svc.authenticate(request, response)
        except AuthError as exc:
            if exc.status == 401:
                if getattr(exc, 'clear_cookies', False):
                    cookies.clear_session(response, svc.settings)
                return SessionState(user=None)
            raise
        return SessionState(user=me_from(user))

    @router.get('/csrf', response_model=CsrfToken)
    def csrf(request: Request, response: Response, svc: Svc) -> CsrfToken:
        token = request.cookies.get(cookies.CSRF_COOKIE)
        if not token:
            token = cookies.issue_csrf(response, svc.settings)
        return CsrfToken(csrf_token=token)

    @router.post('/signup', response_model=AuthStatus)
    async def signup(body: SignupRequest, response: Response, svc: Svc) -> AuthStatus:
        client = svc.require_client()
        verifier, challenge = pkce_pair()
        try:
            data = await client.sign_up(body.email, body.password, svc.settings.callback_url, challenge,
                                        {'terms_version': svc.settings.terms_version})
        except AuthError as exc:
            # ACCOUNT_EXISTS only occurs when email confirmation is off (Supabase hides it otherwise).
            if exc.code in ('WEAK_PASSWORD', 'RATE_LIMITED', 'SIGNUP_DISABLED', 'AUTH_UNAVAILABLE', 'ACCOUNT_EXISTS'):
                raise
            logger.info('Sign-up provider response hidden behind generic reply (%s)', exc.code)
            return AuthStatus(status='check_email')
        if data.get('access_token'):
            # Email confirmation is switched off in Supabase; the account is already active.
            user = await finish(svc, response, Session.from_payload(data))
            return AuthStatus(status='signed_in', user=me_from(user))
        cookies.set_flow(response, svc.settings, 'signup', verifier, '/app')
        return AuthStatus(status='check_email')

    @router.post('/login', response_model=AuthStatus)
    async def login(body: Credentials, request: Request, response: Response, svc: Svc) -> AuthStatus:
        client = svc.require_client()
        key = client_key(request)
        wait = svc.throttle.retry_after(key, body.email)
        if wait:
            raise AuthError(429, 'RATE_LIMITED', 'Too many failed attempts. Wait a few minutes and try again.',
                            retryable=True, retry_after=wait)
        try:
            session = await client.sign_in_password(body.email, body.password)
        except AuthError as exc:
            if exc.code == 'INVALID_CREDENTIALS':
                svc.throttle.failed(key, body.email)
            raise
        svc.throttle.succeeded(key, body.email)
        user = await finish(svc, response, session)
        return AuthStatus(status='signed_in', user=me_from(user))

    @router.post('/google', response_model=RedirectUrl)
    async def google(body: GoogleRequest, response: Response, svc: Svc) -> RedirectUrl:
        client = svc.require_client()
        if 'google' not in await svc.providers():
            raise AuthError(503, 'PROVIDER_DISABLED', 'Google sign-in is not enabled yet. Use email and password.')
        verifier, challenge = pkce_pair()
        cookies.set_flow(response, svc.settings, 'oauth', verifier, cookies.safe_next(body.next))
        return RedirectUrl(url=client.authorize_url('google', svc.settings.callback_url, challenge))

    @router.get('/callback', include_in_schema=False)
    async def callback(request: Request, svc: Svc, code: str | None = None, error: str | None = None,
                       error_code: str | None = None):
        if error or error_code:
            reason = 'oauth_cancelled' if error == 'access_denied' else 'link_expired'
            response = app_redirect(svc, f'/login?error={reason}')
            cookies.clear_flow(response, svc.settings)
            return response
        flow = cookies.read_flow(request)
        if not code or flow is None:
            # Supabase confirms the email before redirecting; only the sign-in step needs this browser.
            return app_redirect(svc, '/login?error=link_other_browser')
        kind, next_path, verifier = flow
        try:
            session = await svc.require_client().exchange_code(code, verifier)
        except AuthError as exc:
            logger.info('Auth callback exchange failed (%s)', exc.code)
            response = app_redirect(svc, '/login?error=link_expired')
            cookies.clear_flow(response, svc.settings)
            return response
        target = '/reset-password' if kind == 'recovery' else next_path
        response = app_redirect(svc, target)
        try:
            user = await finish(svc, response, session)
        except AuthError as exc:
            response = app_redirect(svc, '/login?error=' + ('not_approved' if exc.status == 403 else 'link_expired'))
            cookies.clear_session(response, svc.settings)
            return response
        cookies.clear_flow(response, svc.settings)
        if kind == 'recovery':
            cookies.set_recovery(response, svc.settings, user.session_id)
        return response

    @router.get('/confirm', include_in_schema=False)
    async def confirm(svc: Svc, token_hash: Annotated[str, Query(max_length=512)],
                      type: Annotated[str, Query(max_length=32)]):
        if type not in CONFIRM_TYPES:
            return app_redirect(svc, '/login?error=link_expired')
        try:
            session = await svc.require_client().verify_token_hash(token_hash, type)
        except AuthError:
            return app_redirect(svc, '/login?error=link_expired')
        recovery = type == 'recovery'
        response = app_redirect(svc, '/reset-password' if recovery else '/app')
        try:
            user = await finish(svc, response, session)
        except AuthError as exc:
            response = app_redirect(svc, '/login?error=' + ('not_approved' if exc.status == 403 else 'link_expired'))
            cookies.clear_session(response, svc.settings)
            return response
        if recovery:
            cookies.set_recovery(response, svc.settings, user.session_id)
        return response

    @router.post('/forgot-password', response_model=AuthStatus)
    async def forgot(body: EmailRequest, response: Response, svc: Svc) -> AuthStatus:
        client = svc.require_client()
        verifier, challenge = pkce_pair()
        try:
            await client.recover(body.email, svc.settings.callback_url, challenge)
        except AuthError as exc:
            if exc.code in ('RATE_LIMITED', 'AUTH_UNAVAILABLE'):
                raise
            logger.info('Recovery provider response hidden behind generic reply (%s)', exc.code)
        cookies.set_flow(response, svc.settings, 'recovery', verifier, '/app')
        return AuthStatus(status='check_email')

    @router.post('/reset-password', response_model=AuthStatus)
    async def reset(body: PasswordRequest, request: Request, response: Response, svc: Svc,
                    user: Annotated[AuthUser, Depends(current_user)]) -> AuthStatus:
        marker = request.cookies.get(cookies.RECOVERY_COOKIE)
        if not marker or marker != user.session_id:
            raise AuthError(403, 'RECOVERY_REQUIRED', 'Open the reset link from your email to set a new password.')
        token = request.state.access_token
        client = svc.require_client()
        await client.update_password(token, body.password)
        try:
            await client.sign_out(token, scope='others')
        except AuthError as exc:
            logger.warning('Could not revoke other sessions after reset (%s)', exc.code)
        response.delete_cookie(cookies.RECOVERY_COOKIE, path='/', secure=svc.settings.cookie_secure,
                               httponly=True, samesite='lax')
        return AuthStatus(status='password_updated', user=me_from(user))

    @router.post('/logout', response_model=AuthStatus)
    async def logout(request: Request, response: Response, svc: Svc) -> AuthStatus:
        token = request.cookies.get(cookies.ACCESS_COOKIE)
        if token and svc.client is not None:
            try:
                await svc.client.sign_out(token, scope='local')
            except AuthError:
                pass  # expired or already revoked; cookies are cleared regardless
        cookies.clear_session(response, svc.settings)
        cookies.issue_csrf(response, svc.settings)
        return AuthStatus(status='signed_out')

    return router
