"""Session cookies, CSRF, safe redirects and login throttling."""
from __future__ import annotations

import secrets
import threading
import time
from collections import deque
from urllib.parse import urlsplit

from fastapi import Request, Response

from src.api.auth.supabase import Session
from src.api.settings import ApiSettings

ACCESS_COOKIE = 'cm_at'
REFRESH_COOKIE = 'cm_rt'
CSRF_COOKIE = 'cm_csrf'
FLOW_COOKIE = 'cm_flow'          # PKCE verifier + flow kind + next path (HttpOnly, /auth only)
RECOVERY_COOKIE = 'cm_recovery'  # session id that completed a password-recovery link
CSRF_HEADER = 'X-CSRF-Token'
FLOW_TTL = 24 * 3600             # email links stay valid for Supabase's default 24 h
RECOVERY_TTL = 15 * 60
SAFE_METHODS = {'GET', 'HEAD', 'OPTIONS'}
NEXT_PREFIXES = ('/app',)
FLOW_KINDS = {'oauth', 'signup', 'recovery'}


def _cookie(response: Response, settings: ApiSettings, name: str, value: str, max_age: int, *,
            http_only: bool = True, path: str = '/') -> None:
    response.set_cookie(name, value, max_age=max_age, path=path, secure=settings.cookie_secure,
                        httponly=http_only, samesite='lax')


def set_session(response: Response, settings: ApiSettings, session: Session) -> None:
    lifetime = settings.session_days * 86400
    _cookie(response, settings, ACCESS_COOKIE, session.access_token, lifetime)
    _cookie(response, settings, REFRESH_COOKIE, session.refresh_token, lifetime)


def clear_session(response: Response, settings: ApiSettings) -> None:
    for name, path in ((ACCESS_COOKIE, '/'), (REFRESH_COOKIE, '/'), (RECOVERY_COOKIE, '/'), (FLOW_COOKIE, '/auth')):
        response.delete_cookie(name, path=path, secure=settings.cookie_secure, httponly=True, samesite='lax')


def issue_csrf(response: Response, settings: ApiSettings) -> str:
    token = secrets.token_urlsafe(32)
    # Readable by the SPA (double-submit); protected by SameSite and the Origin check.
    _cookie(response, settings, CSRF_COOKIE, token, settings.session_days * 86400, http_only=False)
    return token


def set_flow(response: Response, settings: ApiSettings, kind: str, verifier: str, next_path: str) -> None:
    _cookie(response, settings, FLOW_COOKIE, f'{kind}|{next_path}|{verifier}', FLOW_TTL, path='/auth')


def read_flow(request: Request) -> tuple[str, str, str] | None:
    raw = request.cookies.get(FLOW_COOKIE) or ''
    parts = raw.split('|', 2)
    if len(parts) != 3 or parts[0] not in FLOW_KINDS or not parts[2]:
        return None
    return parts[0], safe_next(parts[1]), parts[2]


def clear_flow(response: Response, settings: ApiSettings) -> None:
    response.delete_cookie(FLOW_COOKIE, path='/auth', secure=settings.cookie_secure, httponly=True, samesite='lax')


def set_recovery(response: Response, settings: ApiSettings, session_id: str | None) -> None:
    if session_id:
        _cookie(response, settings, RECOVERY_COOKIE, session_id, RECOVERY_TTL)


def safe_next(value: str | None, default: str = '/app') -> str:
    """Allow only same-origin app paths; reject absolute, protocol-relative and odd URLs."""
    if not value or not value.startswith('/') or value.startswith('//') or '\\' in value:
        return default
    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        return default
    if not any(parts.path == p or parts.path.startswith(p + '/') for p in NEXT_PREFIXES):
        return default
    return value


def origin_allowed(request: Request, settings: ApiSettings) -> bool:
    origin = request.headers.get('origin')
    if not origin:
        referer = request.headers.get('referer')
        if referer:
            parts = urlsplit(referer)
            origin = f'{parts.scheme}://{parts.netloc}'
    if not origin:
        return False
    return origin.rstrip('/') in settings.allowed_origins


def csrf_valid(request: Request) -> bool:
    cookie = request.cookies.get(CSRF_COOKIE)
    header = request.headers.get(CSRF_HEADER)
    return bool(cookie and header and secrets.compare_digest(cookie, header))


class LoginThrottle:
    """In-process limiter for failed sign-ins per client and email (Supabase also rate-limits)."""

    def __init__(self, max_failures: int = 5, window: int = 900):
        self.max_failures, self.window = max_failures, window
        self._failures: dict[str, deque] = {}
        self._lock = threading.Lock()

    def _key(self, client: str, email: str) -> str:
        return f'{client}|{email.lower()}'

    def retry_after(self, client: str, email: str) -> int | None:
        now = time.monotonic()
        with self._lock:
            hits = self._failures.get(self._key(client, email))
            if not hits:
                return None
            while hits and now - hits[0] > self.window:
                hits.popleft()
            if len(hits) >= self.max_failures:
                return int(self.window - (now - hits[0])) + 1
        return None

    def failed(self, client: str, email: str) -> None:
        with self._lock:
            self._failures.setdefault(self._key(client, email), deque()).append(time.monotonic())

    def succeeded(self, client: str, email: str) -> None:
        with self._lock:
            self._failures.pop(self._key(client, email), None)
