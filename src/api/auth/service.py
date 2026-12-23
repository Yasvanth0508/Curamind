"""Request authentication: verify the cookie session, refresh it when needed."""
from __future__ import annotations

import asyncio
import hashlib
import time

from fastapi import Request, Response

from src.api.auth.session import ACCESS_COOKIE, REFRESH_COOKIE, LoginThrottle, set_session
from src.api.auth.supabase import AuthError, Session, SupabaseAuth
from src.api.auth.tokens import AuthUser, TokenExpired, TokenVerifier
from src.api.settings import ApiSettings

REFRESH_REUSE_SECONDS = 10


def signed_out(message: str = 'Sign in to continue.') -> AuthError:
    error = AuthError(401, 'UNAUTHENTICATED', message)
    error.clear_cookies = True
    return error


class AuthService:
    def __init__(self, settings: ApiSettings, client: SupabaseAuth | None = None):
        self.settings = settings
        self.client = client or (SupabaseAuth(settings.supabase_url, settings.supabase_key)
                                 if settings.auth_configured else None)
        self.verifier = TokenVerifier(self.client) if self.client else None
        self.throttle = LoginThrottle()
        self._refresh_lock = asyncio.Lock()
        self._recent_refresh: dict[str, tuple[float, Session]] = {}
        self._providers: tuple[float, list[str]] | None = None

    async def providers(self) -> list[str]:
        """Sign-in methods enabled in Supabase (cached 5 min); email only if the lookup fails."""
        if self.client is None:
            return []
        now = time.monotonic()
        if self._providers and self._providers[0] > now:
            return self._providers[1]
        try:
            external = (await self.client.settings()).get('external') or {}
            enabled = [name for name in ('email', 'google') if external.get(name)]
        except AuthError:
            enabled = ['email']
        self._providers = (now + 300, enabled)
        return enabled

    def require_client(self) -> SupabaseAuth:
        if self.client is None:
            raise AuthError(503, 'AUTH_NOT_CONFIGURED',
                            'Sign-in is not configured on this server yet. Add the Supabase publishable key.')
        return self.client

    async def refresh(self, refresh_token: str) -> Session:
        """Refresh once per token; parallel requests share the rotated session."""
        digest = hashlib.sha256(refresh_token.encode()).hexdigest()
        async with self._refresh_lock:
            now = time.monotonic()
            self._recent_refresh = {k: v for k, v in self._recent_refresh.items() if v[0] > now}
            if digest in self._recent_refresh:
                return self._recent_refresh[digest][1]
            session = await self.require_client().refresh(refresh_token)
            self._recent_refresh[digest] = (now + REFRESH_REUSE_SECONDS, session)
            return session

    async def authenticate(self, request: Request, response: Response) -> AuthUser:
        self.require_client()
        access = request.cookies.get(ACCESS_COOKIE)
        refresh = request.cookies.get(REFRESH_COOKIE)
        if not access and not refresh:
            raise AuthError(401, 'UNAUTHENTICATED', 'Sign in to continue.')
        user = None
        if access:
            try:
                user = await self.verifier.verify(access)
            except TokenExpired:
                user = None
            except AuthError as exc:
                if exc.status != 401:
                    raise
                user = None
        if user is None:
            if not refresh:
                raise signed_out('Your session has ended. Sign in again.')
            try:
                session = await self.refresh(refresh)
            except AuthError as exc:
                if exc.status == 401:
                    raise signed_out('Your session has ended. Sign in again.') from exc
                raise
            set_session(response, self.settings, session)
            access = session.access_token
            user = await self.verifier.verify(access)
        self.check_pilot(user)
        request.state.user = user
        request.state.access_token = access
        return user

    def check_pilot(self, user: AuthUser) -> None:
        allowed = self.settings.pilot_emails
        if allowed and (user.email or '').lower() not in allowed:
            raise AuthError(403, 'PILOT_NOT_AUTHORIZED', 'This account is not approved for the pilot yet.')


async def current_user(request: Request, response: Response) -> AuthUser:
    """FastAPI dependency: verified user for this request, or 401."""
    return await request.app.state.auth.authenticate(request, response)
