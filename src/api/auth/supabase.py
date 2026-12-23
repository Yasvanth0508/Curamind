"""Minimal async client for the Supabase Auth (GoTrue) REST API.

Only the server calls this. Tokens returned here are written to HttpOnly
cookies by the routes and are never sent to browser JavaScript.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass
from typing import Any

import httpx


class AuthError(Exception):
    """Error surfaced to the client with the standard error envelope."""

    def __init__(self, status: int, code: str, message: str, *, retryable: bool = False,
                 retry_after: int | None = None, fields: list[str] | None = None):
        super().__init__(message)
        self.status, self.code, self.retryable = status, code, retryable
        self.retry_after, self.fields = retry_after, fields or []


@dataclass(frozen=True)
class Session:
    access_token: str
    refresh_token: str
    expires_in: int
    user: dict

    @classmethod
    def from_payload(cls, data: dict) -> 'Session':
        return cls(data['access_token'], data['refresh_token'], int(data.get('expires_in') or 3600), data.get('user') or {})


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    return verifier, challenge


# Provider error codes → (HTTP status, public code, public message)
_KNOWN = {
    'invalid_credentials': (401, 'INVALID_CREDENTIALS', 'Email or password is incorrect.'),
    'email_not_confirmed': (403, 'EMAIL_NOT_CONFIRMED', 'Confirm your email address before signing in.'),
    'weak_password': (422, 'WEAK_PASSWORD', 'Choose a stronger password.'),
    'user_already_exists': (409, 'ACCOUNT_EXISTS', 'An account with this email already exists. Sign in instead.'),
    'email_exists': (409, 'ACCOUNT_EXISTS', 'An account with this email already exists. Sign in instead.'),
    'same_password': (422, 'SAME_PASSWORD', 'Choose a password you have not used before.'),
    'signup_disabled': (403, 'SIGNUP_DISABLED', 'New sign-ups are closed.'),
    'email_provider_disabled': (403, 'SIGNUP_DISABLED', 'Email sign-in is disabled.'),
    'over_request_rate_limit': (429, 'RATE_LIMITED', 'Too many attempts. Wait a moment and try again.'),
    'over_email_send_rate_limit': (429, 'RATE_LIMITED', 'Too many emails sent. Wait a few minutes and try again.'),
    'otp_expired': (400, 'LINK_EXPIRED', 'This link has expired or was already used. Request a new one.'),
    'flow_state_expired': (400, 'LINK_EXPIRED', 'This link has expired or was already used. Request a new one.'),
    'flow_state_not_found': (400, 'LINK_EXPIRED', 'This link has expired or was already used. Request a new one.'),
    'bad_code_verifier': (400, 'LINK_EXPIRED', 'Open the link in the same browser you used to request it.'),
    'session_not_found': (401, 'UNAUTHENTICATED', 'Your session has ended. Sign in again.'),
    'refresh_token_not_found': (401, 'UNAUTHENTICATED', 'Your session has ended. Sign in again.'),
    'refresh_token_already_used': (401, 'UNAUTHENTICATED', 'Your session has ended. Sign in again.'),
    'user_not_found': (401, 'UNAUTHENTICATED', 'Your session has ended. Sign in again.'),
    'bad_jwt': (401, 'UNAUTHENTICATED', 'Your session has ended. Sign in again.'),
}


def map_provider_error(status: int, body: Any) -> AuthError:
    body = body if isinstance(body, dict) else {}
    code = str(body.get('error_code') or body.get('code') or body.get('error') or '')
    if code in _KNOWN:
        http, public, message = _KNOWN[code]
        return AuthError(http, public, message, retryable=http == 429)
    text = str(body.get('msg') or body.get('error_description') or '').lower()
    if 'invalid login credentials' in text:
        return map_provider_error(status, {'error_code': 'invalid_credentials'})
    if 'already registered' in text:
        return map_provider_error(status, {'error_code': 'user_already_exists'})
    if 'email not confirmed' in text:
        return map_provider_error(status, {'error_code': 'email_not_confirmed'})
    if status == 429:
        return AuthError(429, 'RATE_LIMITED', 'Too many attempts. Wait a moment and try again.', retryable=True)
    if status in (401, 403):
        return AuthError(401, 'UNAUTHENTICATED', 'Your session has ended. Sign in again.')
    if status == 422 and 'password' in text:
        return AuthError(422, 'WEAK_PASSWORD', 'Choose a stronger password.', fields=['password'])
    return AuthError(502, 'AUTH_PROVIDER_ERROR', 'The sign-in service did not respond as expected. Try again.', retryable=True)


class SupabaseAuth:
    def __init__(self, base_url: str, api_key: str, transport: httpx.AsyncBaseTransport | None = None,
                 timeout: float = 15.0):
        self.base_url = base_url.rstrip('/')
        self.auth_url = self.base_url + '/auth/v1'
        self.issuer = self.auth_url
        self._client = httpx.AsyncClient(base_url=self.auth_url, timeout=timeout, transport=transport,
                                         headers={'apikey': api_key, 'Content-Type': 'application/json'})

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _call(self, method: str, path: str, *, params=None, json=None, token: str | None = None) -> dict:
        headers = {'Authorization': f'Bearer {token}'} if token else None
        try:
            response = await self._client.request(method, path, params=params, json=json, headers=headers)
        except httpx.HTTPError as exc:
            raise AuthError(503, 'AUTH_UNAVAILABLE', 'The sign-in service is unreachable. Try again shortly.',
                            retryable=True) from exc
        if response.status_code >= 400:
            try:
                body = response.json()
            except ValueError:
                body = {}
            raise map_provider_error(response.status_code, body)
        if not response.content:
            return {}
        return response.json()

    # --- flows -------------------------------------------------------------------
    async def sign_up(self, email: str, password: str, redirect_to: str, challenge: str, data: dict) -> dict:
        return await self._call('POST', '/signup', params={'redirect_to': redirect_to},
                                json={'email': email, 'password': password, 'data': data,
                                      'code_challenge': challenge, 'code_challenge_method': 's256'})

    async def sign_in_password(self, email: str, password: str) -> Session:
        data = await self._call('POST', '/token', params={'grant_type': 'password'},
                                json={'email': email, 'password': password})
        return Session.from_payload(data)

    async def refresh(self, refresh_token: str) -> Session:
        data = await self._call('POST', '/token', params={'grant_type': 'refresh_token'},
                                json={'refresh_token': refresh_token})
        return Session.from_payload(data)

    async def exchange_code(self, code: str, verifier: str) -> Session:
        data = await self._call('POST', '/token', params={'grant_type': 'pkce'},
                                json={'auth_code': code, 'code_verifier': verifier})
        return Session.from_payload(data)

    async def verify_token_hash(self, token_hash: str, kind: str) -> Session:
        data = await self._call('POST', '/verify', json={'type': kind, 'token_hash': token_hash})
        return Session.from_payload(data)

    async def recover(self, email: str, redirect_to: str, challenge: str) -> None:
        await self._call('POST', '/recover', params={'redirect_to': redirect_to},
                         json={'email': email, 'code_challenge': challenge, 'code_challenge_method': 's256'})

    async def get_user(self, access_token: str) -> dict:
        return await self._call('GET', '/user', token=access_token)

    async def update_password(self, access_token: str, password: str) -> dict:
        return await self._call('PUT', '/user', json={'password': password}, token=access_token)

    async def sign_out(self, access_token: str, scope: str = 'local') -> None:
        await self._call('POST', '/logout', params={'scope': scope}, token=access_token)

    async def settings(self) -> dict:
        """Public Auth settings, including which external providers are enabled."""
        return await self._call('GET', '/settings')

    async def jwks(self) -> dict:
        return await self._call('GET', '/.well-known/jwks.json')

    def authorize_url(self, provider: str, redirect_to: str, challenge: str) -> str:
        query = httpx.QueryParams({'provider': provider, 'redirect_to': redirect_to, 'code_challenge': challenge,
                                   'code_challenge_method': 's256', 'scopes': 'openid email profile'})
        return f'{self.auth_url}/authorize?{query}'
