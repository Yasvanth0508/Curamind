"""Read or update Supabase Auth settings of the CuraMind TEST project via the Management API.

Uses the Supabase CLI login token from Windows Credential Manager (run `supabase login` first);
the token is used in memory only and never printed or stored.

Usage:
  python scripts/supabase_auth_config.py show
  python scripts/supabase_auth_config.py apply-local     # email confirmation, redirects for localhost
  python scripts/supabase_auth_config.py add-origin https://staging.example.org   # + that origin's callback
  python scripts/supabase_auth_config.py set-site https://staging.example.org     # email links point here
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import sys
import urllib.request
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
SHOWN = ['site_url', 'uri_allow_list', 'disable_signup', 'external_email_enabled', 'mailer_autoconfirm',
         'password_min_length', 'password_required_characters', 'external_google_enabled', 'jwt_exp',
         'refresh_token_rotation_enabled', 'security_refresh_token_reuse_interval', 'smtp_host',
         'rate_limit_email_sent', 'mailer_otp_exp', 'security_update_password_require_reauthentication']

# Local development settings applied by `apply-local` (Docs/Auth-Setup.md §2).
LOCAL = {
    'site_url': 'http://localhost:5173',
    'uri_allow_list': 'http://localhost:5173/auth/callback,http://127.0.0.1:5173/auth/callback',
    'external_email_enabled': True,
    'mailer_autoconfirm': True,           # owner decision 2026-12-23: no email confirmation; sign-up signs in directly
    'password_min_length': 8,
    'refresh_token_rotation_enabled': True,
}


class CREDENTIAL(ctypes.Structure):
    _fields_ = [('Flags', wt.DWORD), ('Type', wt.DWORD), ('TargetName', wt.LPWSTR), ('Comment', wt.LPWSTR),
                ('LastWritten', wt.FILETIME), ('CredentialBlobSize', wt.DWORD),
                ('CredentialBlob', ctypes.POINTER(ctypes.c_char)), ('Persist', wt.DWORD),
                ('AttributeCount', wt.DWORD), ('Attributes', ctypes.c_void_p), ('TargetAlias', wt.LPWSTR),
                ('UserName', wt.LPWSTR)]


def cli_token() -> str:
    advapi = ctypes.WinDLL('advapi32', use_last_error=True)
    pointer = ctypes.POINTER(CREDENTIAL)()
    if not advapi.CredReadW('Supabase CLI:supabase', 1, 0, ctypes.byref(pointer)):
        raise SystemExit('No Supabase CLI login found. Run: tools\\supabase-cli\\node_modules\\.bin\\supabase login')
    try:
        cred = pointer.contents
        raw = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize).decode('utf-8')
    finally:
        advapi.CredFree(pointer)
    if raw.startswith('go-keyring-base64:'):
        import base64
        raw = base64.b64decode(raw.split(':', 1)[1]).decode('utf-8')
    return raw.strip()


def call(method: str, path: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(
        'https://api.supabase.com' + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={'Authorization': f'Bearer {cli_token()}', 'Content-Type': 'application/json',
                 'User-Agent': 'curamind-setup'})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read() or b'{}')


def main(action: str) -> int:
    env = dotenv_values(ROOT / '.env.test')
    ref = env['SUPABASE_TEST_PROJECT_REF']
    path = f'/v1/projects/{ref}/config/auth'
    if action == 'apply-local':
        call('PATCH', path, LOCAL)
        print('applied:', ', '.join(LOCAL))
    elif action in ('add-origin', 'set-site'):
        origin = sys.argv[2].rstrip('/')
        if not origin.startswith('https://'):
            raise SystemExit('Use an https:// origin for deployed environments')
        current = [u for u in (call('GET', path).get('uri_allow_list') or '').split(',') if u]
        callback = origin + '/auth/callback'
        update = {'uri_allow_list': ','.join(dict.fromkeys(current + [callback]))}
        if action == 'set-site':
            update['site_url'] = origin
        call('PATCH', path, update)
        print('updated:', ', '.join(update))
    config = call('GET', path)
    for key in SHOWN:
        print(f'{key}: {config.get(key)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else 'show'))

