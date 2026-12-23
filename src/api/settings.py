"""API settings from environment variables and the env file.

Only public configuration is read here (Supabase URL and publishable/anon key,
origins, flags). Database passwords and model keys stay in the service layer.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
TRUE = {'1', 'true', 'yes', 'on'}


def _split(value: str | None) -> tuple[str, ...]:
    return tuple(v.strip() for v in (value or '').split(',') if v.strip())


@dataclass(frozen=True)
class ApiSettings:
    env_file: Path | None
    enable_dev_search: bool = False
    allowed_dev_hosts: tuple[str, ...] = ('127.0.0.1', '::1', 'localhost', 'testclient')
    # Authentication (Supabase Auth through the FastAPI BFF)
    supabase_url: str | None = None
    supabase_key: str | None = None
    app_origin: str = 'http://localhost:5173'
    allowed_origins: tuple[str, ...] = ('http://localhost:5173', 'http://127.0.0.1:5173')
    cookie_secure: bool = False
    session_days: int = 7
    pilot_emails: tuple[str, ...] = field(default_factory=tuple)
    terms_version: str = '2026-12-pilot'
    embedded_worker: bool = False
    web_dist: Path | None = None  # serve the built SPA from the API (production, same origin)

    @property
    def auth_configured(self) -> bool:
        return bool(self.supabase_url and self.supabase_key)

    @property
    def callback_url(self) -> str:
        return self.app_origin.rstrip('/') + '/auth/callback'

    @classmethod
    def from_environment(cls) -> 'ApiSettings':
        env_file = Path(os.getenv('CURAMIND_ENV_FILE', str(ROOT / '.env.test')))
        file_values = {k: v for k, v in dotenv_values(env_file).items() if v} if env_file.exists() else {}

        def get(name: str, default: str | None = None) -> str | None:
            return os.getenv(name) or file_values.get(name) or default

        url = get('SUPABASE_URL')
        ref = get('SUPABASE_TEST_PROJECT_REF')
        if not url and ref:
            url = f'https://{ref}.supabase.co'
        key = get('SUPABASE_PUBLISHABLE_KEY') or get('SUPABASE_ANON_KEY')
        app_origin = (get('CURAMIND_APP_ORIGIN', 'http://localhost:5173') or '').rstrip('/')
        origins = _split(get('CURAMIND_ALLOWED_ORIGINS')) or (app_origin, 'http://127.0.0.1:5173')
        return cls(
            env_file=env_file,
            enable_dev_search=(get('CURAMIND_ENABLE_DEV_SEARCH', '0') or '').lower() in TRUE,
            supabase_url=url.rstrip('/') if url else None,
            supabase_key=key,
            app_origin=app_origin,
            allowed_origins=tuple(dict.fromkeys(origins)),
            cookie_secure=(get('CURAMIND_COOKIE_SECURE', '0') or '').lower() in TRUE or app_origin.startswith('https://'),
            session_days=int(get('CURAMIND_SESSION_DAYS', '7') or 7),
            pilot_emails=tuple(e.lower() for e in _split(get('CURAMIND_PILOT_EMAILS'))),
            embedded_worker=(get('CURAMIND_EMBEDDED_WORKER', '1') or '').lower() in TRUE,
            web_dist=Path(get('CURAMIND_WEB_DIST')) if get('CURAMIND_WEB_DIST') else None,
        )
