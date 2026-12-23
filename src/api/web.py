"""Production web serving and security headers (B36/B38).

In production the API serves the built React app from the same origin, so session cookies stay
first-party and no CORS is needed. Every response carries hardening headers; the SPA gets a strict
Content-Security-Policy (no inline scripts, no third-party origins).
"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, Response

from src.api.settings import ApiSettings

CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self'",
    "style-src-attr 'unsafe-inline'",   # React style={{...}} attributes only; no inline <style>/<script>
    "img-src 'self' data:",
    "font-src 'self'",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
])
BASE_HEADERS = {
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'strict-origin-when-cross-origin',
    'X-Frame-Options': 'DENY',
    'Cross-Origin-Opener-Policy': 'same-origin',
    'Cross-Origin-Resource-Policy': 'same-origin',
    'Permissions-Policy': 'camera=(), microphone=(), geolocation=(), payment=(), usb=()',
    'Content-Security-Policy': CSP,
}
SERVER_PREFIXES = ('/api/', '/auth/', '/docs', '/redoc', '/openapi.json')


def install_security_headers(app: FastAPI, settings: ApiSettings) -> None:
    @app.middleware('http')
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        for name, value in BASE_HEADERS.items():
            response.headers.setdefault(name, value)
        if settings.cookie_secure:
            response.headers.setdefault('Strict-Transport-Security', 'max-age=31536000; includeSubDomains')
        return response


def install_static_app(app: FastAPI, dist: Path) -> None:
    """Serve web/dist: hashed assets cached for a year, index.html never cached, SPA route fallback."""
    dist = dist.resolve()
    index = dist / 'index.html'
    if not index.is_file():
        raise RuntimeError(f'Built web app not found at {dist}; run "npm run build" in web/')

    @app.get('/assets/{path:path}', include_in_schema=False)
    async def assets(path: str):
        target = (dist / 'assets' / path).resolve()
        if dist / 'assets' not in target.parents or not target.is_file():
            return Response(status_code=404)
        return FileResponse(target, headers={'Cache-Control': 'public, max-age=31536000, immutable'})

    @app.get('/{path:path}', include_in_schema=False)
    async def spa(path: str, request: Request):
        if ('/' + path).startswith(SERVER_PREFIXES):
            return Response(status_code=404)
        candidate = (dist / path).resolve()
        if path and dist in candidate.parents and candidate.is_file() and candidate.name != 'index.html':
            return FileResponse(candidate, headers={'Cache-Control': 'public, max-age=3600'})
        return FileResponse(index, headers={'Cache-Control': 'no-cache'})
