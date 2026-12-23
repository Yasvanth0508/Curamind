# CuraMind authentication setup (Milestone M2)

Sign-in runs through the FastAPI backend-for-frontend. React never talks to Supabase and never
sees access or refresh tokens; FastAPI keeps them in HttpOnly cookies.

## 1. Add the Supabase key (required)

Supabase dashboard → **Project Settings → API Keys** → copy the **publishable** key
(`sb_publishable_…`, or the legacy `anon` key). Add to `.env.test`:

```
SUPABASE_PUBLISHABLE_KEY=sb_publishable_...
# Optional; derived from SUPABASE_TEST_PROJECT_REF when omitted
SUPABASE_URL=https://<project-ref>.supabase.co
```

Never put the `service_role`/secret key here. Until the key is present, the sign-in screens show
"Sign-in is not configured" and `/api/v1/me` returns `503 AUTH_NOT_CONFIGURED`.

## 2. Email + password

**Authentication → Sign In / Providers → Email**
- Enable email provider. **Confirm email: OFF** (owner decision 2026-12-23 — sign-up signs in immediately;
  applied by `scripts/supabase_auth_config.py apply-local`). Re-enable it before any wider release.
- Minimum password length 8 or more (the app requires 8+, a letter and a number).

**Authentication → URL Configuration**
- Site URL: `http://localhost:5173`
- Redirect URLs: `http://localhost:5173/auth/callback`, `http://127.0.0.1:5173/auth/callback`
  (add staging/production callbacks later, exact URLs only).

**Email delivery:** Supabase's built-in mailer is rate-limited (a few emails per hour) and meant for
testing. Configure custom SMTP under **Authentication → Emails → SMTP** before inviting testers.

**Optional (recommended):** to make email links work when opened on another device, change the
templates under **Authentication → Emails**:
- Confirm signup: `{{ .SiteURL }}/auth/confirm?token_hash={{ .TokenHash }}&type=email`
- Reset password: `{{ .SiteURL }}/auth/confirm?token_hash={{ .TokenHash }}&type=recovery`

With the default templates, links still work when opened in the same browser (PKCE code flow).
Opened elsewhere, a signup link confirms the email and the user is asked to sign in.

## 3. Google

1. Google Cloud Console → APIs & Services → Credentials → **Create OAuth client ID → Web application**.
   - Authorized JavaScript origins: `http://localhost:5173`
   - Authorized redirect URI: `https://<project-ref>.supabase.co/auth/v1/callback`
2. Supabase → **Authentication → Sign In / Providers → Google**: enable, paste client ID and secret.
   The secret lives only in Supabase.

## 4. Optional pilot allowlist

`CURAMIND_PILOT_EMAILS=a@uni.edu,b@uni.edu` limits access to listed, verified accounts
(others get `403 PILOT_NOT_AUTHORIZED`). Empty means any verified account.

## 5. Run

```powershell
$env:CURAMIND_ENABLE_DEV_SEARCH="1"
.\.venv\Scripts\python.exe -m uvicorn src.api.main:app --port 8010
cd web; $env:CURAMIND_API_URL="http://127.0.0.1:8010"; npm run dev
```

Open http://localhost:5173 → you are sent to `/login`.

**Without a Supabase project** (local checks only): run the fake auth server
`.\.venv\Scripts\python.exe -m uvicorn tests.fake_supabase_server:app --port 8020` and start the API with
`SUPABASE_URL=http://127.0.0.1:8020` and `SUPABASE_PUBLISHABLE_KEY=publishable-test-key`.
Test account: `alice@example.org` / `correct-horse-1`. "Continue with Google" signs in as that account.

## Security behaviour (summary)

| Item | Behaviour |
|---|---|
| Session | `cm_at`/`cm_rt` HttpOnly, SameSite=Lax, Secure when the app origin is HTTPS; refreshed server-side, rotated cookies returned. |
| Token check | ES256/RS256 tokens verified locally against the project JWKS (signature, issuer, audience, expiry). Legacy HS256 projects are verified with Supabase `GET /user`. |
| CSRF | Every POST/PUT/PATCH/DELETE on `/auth` and `/api` needs an allowed `Origin` and `X-CSRF-Token` matching the `cm_csrf` cookie. |
| PKCE | Verifier kept in an HttpOnly cookie scoped to `/auth` (never readable by JavaScript), cleared after use; codes are single-use. |
| Redirects | Post-login destinations limited to `/app…` paths. |
| Enumeration | Sign-up and forgot-password give the same reply whether or not the email exists. |
| Throttling | 5 failed sign-ins per client+email per 15 min → 429 with `Retry-After` (plus Supabase's own limits). |
| Reset | Requires the session created by the reset link; other sessions are revoked after the change. |
| Logout | Revokes the Supabase session, clears cookies and the React query cache; back/forward-cache pages reload. |

Known limit: an access token copied out of the browser stays valid until it expires (Supabase
default 1 hour) because it is verified locally. Shorten the JWT expiry in Supabase if needed.
