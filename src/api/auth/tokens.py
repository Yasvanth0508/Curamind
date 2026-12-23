"""Access-token verification.

Asymmetric Supabase signing keys are verified locally against the project's JWKS
(signature, issuer, audience, expiry, subject). Projects still on the legacy
shared-secret (HS256) key cannot be verified locally without the secret, so the
token is checked with Supabase Auth `GET /user` instead — never decode-only.
"""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass

import jwt

from src.api.auth.supabase import AuthError, SupabaseAuth

ASYMMETRIC = {'RS256', 'ES256', 'EdDSA'}
JWKS_TTL = 600
USER_CACHE_TTL = 30


class TokenExpired(Exception):
    pass


@dataclass(frozen=True)
class AuthUser:
    id: str
    email: str | None
    provider: str | None
    session_id: str | None
    display_name: str | None
    amr: tuple[str, ...] = ()


def _user_from_claims(claims: dict) -> AuthUser:
    meta = claims.get('user_metadata') or {}
    app_meta = claims.get('app_metadata') or {}
    amr = tuple(str(a.get('method')) for a in claims.get('amr') or [] if isinstance(a, dict))
    return AuthUser(id=claims['sub'], email=claims.get('email'), provider=app_meta.get('provider'),
                    session_id=claims.get('session_id'),
                    display_name=meta.get('full_name') or meta.get('name'), amr=amr)


def _user_from_api(user: dict, claims: dict) -> AuthUser:
    merged = dict(claims)
    merged.update(sub=user.get('id') or claims.get('sub'), email=user.get('email') or claims.get('email'),
                  user_metadata=user.get('user_metadata') or claims.get('user_metadata'),
                  app_metadata=user.get('app_metadata') or claims.get('app_metadata'))
    return _user_from_claims(merged)


class TokenVerifier:
    def __init__(self, auth: SupabaseAuth, audience: str = 'authenticated', leeway: int = 30):
        self.auth, self.audience, self.leeway = auth, audience, leeway
        self._keys: dict[str, jwt.PyJWK] = {}
        self._keys_at = 0.0
        self._user_cache: dict[str, tuple[float, AuthUser]] = {}

    async def _load_keys(self, force: bool = False) -> None:
        if not force and self._keys and time.monotonic() - self._keys_at < JWKS_TTL:
            return
        data = await self.auth.jwks()
        keys = {}
        for raw in data.get('keys', []):
            if raw.get('alg') in ASYMMETRIC and raw.get('kid'):
                keys[raw['kid']] = jwt.PyJWK(raw)
        self._keys, self._keys_at = keys, time.monotonic()

    async def verify(self, token: str) -> AuthUser:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise AuthError(401, 'UNAUTHENTICATED', 'Sign in to continue.') from exc
        alg, kid = header.get('alg'), header.get('kid')
        if alg in ASYMMETRIC:
            await self._load_keys()
            if kid not in self._keys:
                await self._load_keys(force=True)
            key = self._keys.get(kid)
            if key is None:
                raise AuthError(401, 'UNAUTHENTICATED', 'Sign in to continue.')
            try:
                claims = jwt.decode(token, key=key, algorithms=[alg], audience=self.audience,
                                    issuer=self.auth.issuer, leeway=self.leeway,
                                    options={'require': ['exp', 'sub', 'iss', 'aud']})
            except jwt.ExpiredSignatureError as exc:
                raise TokenExpired() from exc
            except jwt.PyJWTError as exc:
                raise AuthError(401, 'UNAUTHENTICATED', 'Sign in to continue.') from exc
            return _user_from_claims(claims)
        if alg == 'HS256':
            return await self._verify_remote(token)
        raise AuthError(401, 'UNAUTHENTICATED', 'Sign in to continue.')

    async def _verify_remote(self, token: str) -> AuthUser:
        # Claims are read only to detect expiry early; identity comes from Supabase.
        claims = jwt.decode(token, options={'verify_signature': False})
        if float(claims.get('exp') or 0) < time.time() - self.leeway:
            raise TokenExpired()
        digest = hashlib.sha256(token.encode()).hexdigest()
        cached = self._user_cache.get(digest)
        if cached and cached[0] > time.monotonic():
            return cached[1]
        user = _user_from_api(await self.auth.get_user(token), claims)
        if len(self._user_cache) > 1000:
            self._user_cache.clear()
        self._user_cache[digest] = (time.monotonic() + USER_CACHE_TTL, user)
        return user
