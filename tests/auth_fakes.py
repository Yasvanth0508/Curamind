"""Fake Supabase Auth (GoTrue) server for API tests. Issues real ES256-signed JWTs."""
from __future__ import annotations

import base64
import hashlib
import json
import time
import uuid

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import ec

from src.api.auth.service import AuthService
from src.api.auth.supabase import SupabaseAuth
from src.api.settings import ApiSettings

BASE = 'https://example-ref.supabase.co'
ISSUER = BASE + '/auth/v1'
ORIGIN = 'http://localhost:5173'


class FakeSupabase:
    def __init__(self, confirm_required: bool = True, legacy_hs256: bool = False):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.kid = 'test-kid'
        self.confirm_required = confirm_required
        self.legacy = legacy_hs256
        self.users: dict[str, dict] = {}          # email -> user
        self.refresh_tokens: dict[str, tuple[str, str]] = {}  # refresh -> (user id, session id)
        self.codes: dict[str, tuple[str, str, str]] = {}    # code -> (challenge, email, kind)
        self.revoked_sessions: set[str] = set()
        self.calls: list[tuple[str, str, dict]] = []
        self.access_ttl = 3600
        self.google_enabled = True

    # --- helpers -----------------------------------------------------------------
    def add_user(self, email: str, password: str, confirmed: bool = True, provider: str = 'email') -> dict:
        user = dict(id=str(uuid.uuid4()), email=email, password=password, confirmed=confirmed,
                    app_metadata={'provider': provider}, user_metadata={'full_name': 'Test User'})
        self.users[email] = user
        return user

    def token_for(self, user: dict, session_id: str, ttl: int | None = None, amr: str = 'password') -> str:
        now = int(time.time())
        claims = dict(sub=user['id'], email=user['email'], aud='authenticated', iss=ISSUER, role='authenticated',
                      iat=now, exp=now + (self.access_ttl if ttl is None else ttl), session_id=session_id,
                      app_metadata=user['app_metadata'], user_metadata=user['user_metadata'],
                      amr=[{'method': amr, 'timestamp': now}])
        if self.legacy:
            return jwt.encode(claims, 'legacy-secret-not-known-to-api', algorithm='HS256')
        return jwt.encode(claims, self.key, algorithm='ES256', headers={'kid': self.kid})

    def session(self, user: dict, amr: str = 'password', session_id: str | None = None) -> dict:
        session_id = session_id or str(uuid.uuid4())
        refresh = uuid.uuid4().hex
        self.refresh_tokens[refresh] = (user['id'], session_id)
        public = {k: v for k, v in user.items() if k != 'password'}
        return dict(access_token=self.token_for(user, session_id, amr=amr), refresh_token=refresh,
                    expires_in=self.access_ttl, token_type='bearer', user=public)

    def issue_code(self, email: str, challenge: str, kind: str) -> str:
        code = uuid.uuid4().hex
        self.codes[code] = (challenge, email, kind)
        return code

    def user_by_id(self, user_id: str) -> dict | None:
        return next((u for u in self.users.values() if u['id'] == user_id), None)

    def _bearer_user(self, request: httpx.Request) -> tuple[dict, dict] | None:
        token = request.headers.get('authorization', '').removeprefix('Bearer ').strip()
        try:
            if self.legacy:
                claims = jwt.decode(token, 'legacy-secret-not-known-to-api', algorithms=['HS256'],
                                    audience='authenticated')
            else:
                claims = jwt.decode(token, self.key.public_key(), algorithms=['ES256'], audience='authenticated')
        except jwt.PyJWTError:
            return None
        if claims['session_id'] in self.revoked_sessions:
            return None
        user = self.user_by_id(claims['sub'])
        return (user, claims) if user else None

    @staticmethod
    def _err(status: int, code: str, msg: str = 'error') -> httpx.Response:
        return httpx.Response(status, json={'code': status, 'error_code': code, 'msg': msg})

    # --- transport ---------------------------------------------------------------
    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix('/auth/v1')
        params = dict(request.url.params)
        body = json.loads(request.content or b'{}') if request.content else {}
        self.calls.append((request.method, path, {**params, **body}))
        assert request.headers.get('apikey') == 'publishable-test-key'

        if path == '/settings':
            return httpx.Response(200, json={'external': {'email': True, 'google': self.google_enabled}})

        if path == '/.well-known/jwks.json':
            if self.legacy:
                return httpx.Response(200, json={'keys': []})
            jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(self.key.public_key()))
            jwk.update(kid=self.kid, alg='ES256', use='sig')
            return httpx.Response(200, json={'keys': [jwk]})

        if path == '/signup':
            email = body['email']
            if email in self.users:
                if not self.confirm_required:  # confirmation off: Supabase reports the duplicate
                    return self._err(422, 'user_already_exists', 'User already registered')
                # Supabase obfuscates existing users when confirmation is on.
                return httpx.Response(200, json={'id': str(uuid.uuid4()), 'email': email, 'identities': []})
            if len(body['password']) < 10:
                return self._err(422, 'weak_password', 'Password should be at least 10 characters.')
            user = self.add_user(email, body['password'], confirmed=not self.confirm_required)
            user['user_metadata'].update(body.get('data') or {})
            if not self.confirm_required:
                return httpx.Response(200, json=self.session(user))
            self.last_signup_code = self.issue_code(email, body['code_challenge'], 'signup')
            return httpx.Response(200, json={'id': user['id'], 'email': email})

        if path == '/token':
            grant = params.get('grant_type')
            if grant == 'password':
                user = self.users.get(body['email'])
                if not user or user['password'] != body['password']:
                    return self._err(400, 'invalid_credentials', 'Invalid login credentials')
                if not user['confirmed']:
                    return self._err(400, 'email_not_confirmed', 'Email not confirmed')
                return httpx.Response(200, json=self.session(user))
            if grant == 'refresh_token':
                entry = self.refresh_tokens.pop(body['refresh_token'], None)
                if not entry or entry[1] in self.revoked_sessions:
                    return self._err(400, 'refresh_token_not_found', 'Invalid Refresh Token')
                return httpx.Response(200, json=self.session(self.user_by_id(entry[0]), session_id=entry[1]))
            if grant == 'pkce':
                entry = self.codes.pop(body['auth_code'], None)
                if not entry:
                    return self._err(404, 'flow_state_not_found', 'invalid flow state')
                challenge, email, kind = entry
                digest = base64.urlsafe_b64encode(hashlib.sha256(body['code_verifier'].encode()).digest())
                if digest.rstrip(b'=').decode() != challenge:
                    return self._err(400, 'bad_code_verifier', 'code challenge does not match')
                user = self.users[email]
                user['confirmed'] = True
                return httpx.Response(200, json=self.session(user, amr='recovery' if kind == 'recovery' else 'oauth'))

        if path == '/verify':
            if body.get('token_hash') != 'good-hash':
                return self._err(403, 'otp_expired', 'Email link is invalid or has expired')
            user = next(iter(self.users.values()))
            user['confirmed'] = True
            return httpx.Response(200, json=self.session(user, amr='otp'))

        if path == '/recover':
            if body['email'] in self.users:
                self.last_recovery_code = self.issue_code(body['email'], body['code_challenge'], 'recovery')
            return httpx.Response(200, json={})

        if path == '/user':
            found = self._bearer_user(request)
            if not found:
                return self._err(401, 'bad_jwt', 'invalid JWT')
            user, _claims = found
            if request.method == 'PUT':
                user['password'] = body['password']
            return httpx.Response(200, json={k: v for k, v in user.items() if k != 'password'})

        if path == '/logout':
            found = self._bearer_user(request)
            if not found:
                return self._err(401, 'bad_jwt', 'invalid JWT')
            user, claims = found
            scope = params.get('scope', 'global')
            sessions = {sid for (uid, sid) in self.refresh_tokens.values() if uid == user['id']}
            if scope == 'local':
                self.revoked_sessions.add(claims['session_id'])
            elif scope == 'others':
                self.revoked_sessions.update(sessions - {claims['session_id']})
            else:
                self.revoked_sessions.update(sessions | {claims['session_id']})
            return httpx.Response(204)

        return httpx.Response(404, json={'msg': 'not found'})


def auth_settings(**overrides) -> ApiSettings:
    values = dict(env_file=None, enable_dev_search=True, supabase_url=BASE, supabase_key='publishable-test-key',
                  app_origin=ORIGIN, allowed_origins=(ORIGIN,))
    values.update(overrides)
    return ApiSettings(**values)


def auth_service(fake: FakeSupabase, settings: ApiSettings) -> AuthService:
    client = SupabaseAuth(BASE, 'publishable-test-key', transport=httpx.MockTransport(fake.handler))
    return AuthService(settings, client=client)
