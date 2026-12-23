"""Local stand-in for Supabase Auth, for manual/E2E checks without a real project.

Run: .venv\\Scripts\\python.exe -m uvicorn tests.fake_supabase_server:app --port 8020
Then start the API with SUPABASE_URL=http://127.0.0.1:8020 and
SUPABASE_PUBLISHABLE_KEY=publishable-test-key. Test account: alice@example.org / correct-horse-1.
Never use against real users; tokens are signed with an ephemeral key.
"""
import os

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

import tests.auth_fakes as fakes

PORT_URL = 'http://127.0.0.1:8020'
fakes.ISSUER = PORT_URL + '/auth/v1'
fake = fakes.FakeSupabase()
alice = fake.add_user('alice@example.org', 'correct-horse-1')
if os.getenv('FAKE_ALICE_ID'):  # match a real auth.users row so runs can be stored
    alice['id'] = os.environ['FAKE_ALICE_ID']


async def proxy(request: Request) -> Response:
    body = await request.body()
    outgoing = httpx.Request(request.method, str(request.url), headers=request.headers.raw, content=body)
    if request.url.path == '/auth/v1/authorize':
        # Simulate Google consent: redirect straight back with a PKCE code for alice.
        params = request.query_params
        code = fake.issue_code('alice@example.org', params['code_challenge'], 'oauth')
        return Response(status_code=302, headers={'location': f"{params['redirect_to']}?code={code}"})
    result = fake.handler(outgoing)
    return Response(result.content, status_code=result.status_code, headers={'content-type': 'application/json'})


app = Starlette(routes=[Route('/{path:path}', proxy, methods=['GET', 'POST', 'PUT'])])
