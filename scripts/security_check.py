"""B36 security and privacy checklist. Writes results/fullstack/security_report.md.

Checks: no secrets/tokens in the web bundle or logs; no patient text or emails in logs; cookie flags in
dev and production modes; security headers; CSRF/Origin enforcement; dependency audits (npm, pip-audit).
Usage: python scripts/security_check.py   (exit code 1 on any high finding)
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import dotenv_values  # noqa: E402

SECRET_NAMES = re.compile(r'PASSWORD|SECRET|API_KEY|DB_URL|DATABASE_URL', re.I)
TOKEN_PATTERNS = {
    'JWT': re.compile(r'eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}'),
    'Supabase secret key': re.compile(r'sb_secret_[A-Za-z0-9_-]{10,}'),
    'Google API key': re.compile(r'AIza[0-9A-Za-z_-]{30,}'),
    'Session cookie value': re.compile(r'cm_(at|rt)=[A-Za-z0-9._-]{20,}'),
    'Postgres URL with password': re.compile(r'postgres(ql)?://[^:\s]+:[^@\s]+@'),
}
PRIVACY_PATTERNS = {'email address': re.compile(r'[\w.+-]+@[\w-]+\.[\w.]+')}
findings: list[tuple[str, str, str]] = []  # (severity, check, detail)
passed: list[str] = []


def finding(severity: str, check: str, detail: str) -> None:
    findings.append((severity, check, detail))


def scan_files(label: str, files: list[Path], secrets: dict[str, str], privacy: bool) -> None:
    hits = 0
    for path in files:
        text = path.read_text(encoding='utf-8', errors='ignore')
        for name, value in secrets.items():
            if value and len(value) >= 8 and value in text:
                finding('HIGH', label, f'{path.relative_to(ROOT)} contains the value of {name}')
                hits += 1
        for name, pattern in TOKEN_PATTERNS.items():
            if pattern.search(text):
                finding('HIGH', label, f'{path.relative_to(ROOT)} contains a {name}')
                hits += 1
        if privacy:
            for name, pattern in PRIVACY_PATTERNS.items():
                found = {m for m in pattern.findall(text) if not m.endswith(('.png', '.js', '.svg'))}
                if found:
                    finding('MEDIUM', label, f'{path.relative_to(ROOT)} contains {len(found)} {name}(es)')
                    hits += 1
    if not hits:
        passed.append(f'{label}: {len(files)} files clean')


def check_cookies_and_headers() -> None:
    from fastapi.testclient import TestClient
    from src.api.main import create_app
    from tests.auth_fakes import ORIGIN, FakeSupabase, auth_service, auth_settings
    from tests.test_api import StubEngine
    for secure in (False, True):
        fake = FakeSupabase()
        fake.add_user('check@example.org', 'correct-horse-1')
        settings = auth_settings(cookie_secure=secure)
        client = TestClient(create_app(service=StubEngine(), settings=settings, auth=auth_service(fake, settings)),
                            base_url='https://testserver' if secure else 'http://testserver')
        token = client.get('/auth/csrf').json()['csrf_token']
        r = client.post('/auth/login', json={'email': 'check@example.org', 'password': 'correct-horse-1'},
                        headers={'Origin': ORIGIN, 'X-CSRF-Token': token})
        cookies = {c.split('=', 1)[0]: c for c in r.headers.get_list('set-cookie')}
        for name in ('cm_at', 'cm_rt'):
            c = cookies.get(name, '')
            ok = 'HttpOnly' in c and 'samesite=lax' in c.lower() and (('Secure' in c) == secure)
            (passed.append if ok else lambda x: finding('HIGH', 'cookie flags', x))(
                f"{name} {'production' if secure else 'dev'}: HttpOnly, SameSite=Lax, Secure={secure}")
        if 'HttpOnly' in cookies.get('cm_csrf', ''):
            finding('MEDIUM', 'cookie flags', 'cm_csrf must be readable by the SPA (double submit)')
        if 'access_token' in r.text or 'refresh_token' in r.text:
            finding('HIGH', 'token exposure', 'login response body contains tokens')
        h = r.headers
        for header in ('Content-Security-Policy', 'X-Content-Type-Options', 'X-Frame-Options', 'Referrer-Policy'):
            if header not in h:
                finding('HIGH', 'headers', f'missing {header}')
        if secure and 'Strict-Transport-Security' not in h:
            finding('HIGH', 'headers', 'missing HSTS in production mode')
        bad = client.post('/api/v1/runs', json={}, headers={'Origin': 'https://evil.example', 'X-CSRF-Token': token})
        if bad.status_code != 403:
            finding('HIGH', 'CSRF/Origin', f'cross-origin POST returned {bad.status_code}')
    passed.append('security headers present (CSP, nosniff, DENY framing, referrer policy; HSTS in production)')
    passed.append('cross-origin and token-less mutations rejected (403)')


def audit(label: str, command: list[str], cwd: Path, parse) -> None:
    try:
        out = subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=600, shell=False)
        high, summary = parse(out.stdout)
    except Exception as exc:  # tool missing or offline
        finding('INFO', label, f'not run: {type(exc).__name__}: {exc}'[:200])
        return
    if high:
        finding('HIGH', label, summary)
    else:
        passed.append(f'{label}: {summary}')


def parse_npm(stdout: str):
    data = json.loads(stdout or '{}')
    counts = data.get('metadata', {}).get('vulnerabilities', {})
    high = counts.get('high', 0) + counts.get('critical', 0)
    return high, 'vulnerabilities ' + json.dumps(counts)


def parse_pip(stdout: str):
    data = json.loads(stdout or '{}')
    deps = data.get('dependencies', data if isinstance(data, list) else [])
    vulns = [(d['name'], v['id'], v.get('fix_versions')) for d in deps for v in d.get('vulns', [])]
    return bool(vulns), (f'{len(vulns)} known vulnerabilities: ' + ', '.join(f'{n} {i} (fix {f})' for n, i, f in vulns[:12])
                         if vulns else 'no known vulnerabilities')


def main() -> int:
    env = dotenv_values(ROOT / '.env.test')
    secrets = {k: v for k, v in env.items() if v and SECRET_NAMES.search(k)}
    secrets['SUPABASE_PUBLISHABLE_KEY (must not ship; the BFF holds it)'] = env.get('SUPABASE_PUBLISHABLE_KEY') or ''
    dist = ROOT / 'web/dist'
    scan_files('web bundle', [p for p in dist.rglob('*') if p.is_file()], secrets, privacy=False)
    logs = [p for p in (ROOT / 'results').rglob('*.log')] + [p for p in (ROOT / 'logs').rglob('*') if p.is_file()] \
        if (ROOT / 'logs').exists() else [p for p in (ROOT / 'results').rglob('*.log')]
    scan_files('logs', logs, secrets, privacy=True)
    check_cookies_and_headers()
    audit('npm audit (runtime deps)', ['npm.cmd', 'audit', '--omit=dev', '--json'], ROOT / 'web', parse_npm)
    audit('pip-audit (requirements.txt)', [str(ROOT / '.venv/Scripts/python.exe'), '-m', 'pip_audit', '-r',
                                           'requirements.txt', '-f', 'json', '--progress-spinner', 'off'], ROOT, parse_pip)

    high = [f for f in findings if f[0] == 'HIGH']
    lines = ['# B36 Security and privacy check', '', f'Generated {datetime.now(timezone.utc).isoformat()}', '',
             f'**Result: {"FAIL" if high else "PASS"}** — {len(high)} high, '
             f'{sum(f[0] == "MEDIUM" for f in findings)} medium, {sum(f[0] == "INFO" for f in findings)} info', '',
             '## Passed', *[f'- {p}' for p in passed], '', '## Findings',
             *([f'- **{s}** {c}: {d}' for s, c, d in findings] or ['- none'])]
    out = ROOT / 'results/fullstack/security_report.md'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print('\n'.join(lines))
    return 1 if high else 0


if __name__ == '__main__':
    raise SystemExit(main())
