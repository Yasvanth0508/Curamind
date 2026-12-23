import type { components } from './schema'

type Schemas = components['schemas']
export type SearchRequest = Schemas['DevSearchRequest']
export type SearchResponse = Schemas['SearchResponse']
export type EvidenceItem = Schemas['EvidenceItem']
export type LiveStatus = Schemas['LiveStatus']
export type ReadyStatus = Schemas['ReadyStatus']
export type Me = Schemas['Me']
export type AuthStatus = Schemas['AuthStatus']
export type AuthConfig = Schemas['AuthConfig']
export type LoginRequest = Schemas['Credentials']
export type SignupRequest = Schemas['SignupRequest']
export type MethodStatus = Schemas['MethodStatus']
export type RunCreate = Schemas['RunCreate']
export type RunStatus = Schemas['RunStatus']
export type RunResults = Schemas['RunResults']
export type EvidenceDetail = Schemas['EvidenceDetail']
export type ContextPreview = Schemas['ContextPreview']
export type PatientContext = Schemas['StructuredPatientContext']
export type RunSummary = Schemas['RunSummary']
export type RunList = Schemas['RunList']
export type Bookmark = Schemas['Bookmark']
export type BookmarkList = Schemas['BookmarkList']
export type Patient = Schemas['Patient']
export type PatientList = Schemas['PatientList']
export type PatientCreate = Schemas['PatientCreate']
export type PatientUpdate = Schemas['PatientUpdate']
export type SessionSummary = Schemas['SessionSummary']
export type SessionList = Schemas['SessionList']
export type SessionDetail = Schemas['SessionDetail']
export type SessionQuery = Schemas['SessionQuery']

export interface ApiErrorBody {
  code: string
  message: string
  fields: string[]
  retryable: boolean
  request_id: string
}

export class ApiError extends Error {
  readonly status: number
  readonly body: ApiErrorBody
  /** Seconds from the Retry-After header (429/503), when the server sent one. */
  readonly retryAfter: number | null

  constructor(status: number, body: ApiErrorBody, retryAfter: number | null = null) {
    super(body.message)
    this.status = status
    this.body = body
    this.retryAfter = retryAfter
  }
}

const CSRF_COOKIE = 'cm_csrf'
const UNSAFE = new Set(['POST', 'PUT', 'PATCH', 'DELETE'])

function readCookie(name: string): string | null {
  const match = document.cookie.split('; ').find((part) => part.startsWith(name + '='))
  return match ? decodeURIComponent(match.slice(name.length + 1)) : null
}

async function csrfToken(refresh = false): Promise<string> {
  const existing = refresh ? null : readCookie(CSRF_COOKIE)
  if (existing) return existing
  const response = await fetch('/auth/csrf', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
  const data = (await response.json()) as { csrf_token: string }
  return readCookie(CSRF_COOKIE) ?? data.csrf_token
}

async function request<T>(path: string, init: RequestInit = {}, retried = false): Promise<T> {
  const method = (init.method ?? 'GET').toUpperCase()
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (init.body) headers['Content-Type'] = 'application/json'
  let response: Response
  try {
    if (UNSAFE.has(method)) headers['X-CSRF-Token'] = await csrfToken(retried)
    response = await fetch(path, { credentials: 'same-origin', ...init, headers: { ...headers, ...init.headers } })
  } catch {
    throw new ApiError(0, { code: 'OFFLINE', message: 'Cannot reach CuraMind. Check your connection and try again.', fields: [], retryable: true, request_id: '' })
  }
  const data: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    const body = (data as { error?: ApiErrorBody } | null)?.error ?? {
      code: 'HTTP_' + response.status, message: 'Request failed.', fields: [], retryable: response.status >= 500, request_id: '',
    }
    // A stale CSRF cookie (e.g. after signing out in another tab) is refreshed once automatically.
    if (body.code === 'CSRF_FAILED' && !retried) return request<T>(path, init, true)
    const retryAfter = Number(response.headers.get('Retry-After'))
    throw new ApiError(response.status, body, Number.isFinite(retryAfter) && retryAfter > 0 ? retryAfter : null)
  }
  return data as T
}

const post = <T,>(path: string, body: unknown = {}, headers?: Record<string, string>) =>
  request<T>(path, { method: 'POST', body: JSON.stringify(body), headers })

/** One key per user action; resending the same action (double click, network retry) reuses it. */
export const newIdempotencyKey = () => crypto.randomUUID().replace(/-/g, '')
const runPath = (id: string) => `/api/v1/runs/${encodeURIComponent(id)}`

export const api = {
  live: () => request<LiveStatus>('/api/v1/health/live'),
  // Readiness returns 503 with the same body when a component fails.
  ready: async (): Promise<ReadyStatus> => {
    const response = await fetch('/api/v1/health/ready', { headers: { Accept: 'application/json' } })
    return (await response.json()) as ReadyStatus
  },
  search: (body: SearchRequest) => post<SearchResponse>('/api/v1/dev/search', body),

  /** Signed-in user, or null when there is no valid session (200 either way; refreshes if needed). */
  me: async (): Promise<Me | null> => (await request<{ user: Me | null }>('/auth/session')).user ?? null,
  authConfig: () => request<AuthConfig>('/auth/config'),
  login: (body: LoginRequest) => post<AuthStatus>('/auth/login', body),
  signup: (body: SignupRequest) => post<AuthStatus>('/auth/signup', body),
  google: (next?: string) => post<{ url: string }>('/auth/google', { next: next ?? null }),
  forgotPassword: (email: string) => post<AuthStatus>('/auth/forgot-password', { email }),
  resetPassword: (password: string) => post<AuthStatus>('/auth/reset-password', { password }),
  logout: () => post<AuthStatus>('/auth/logout'),

  createRun: (body: RunCreate, key: string) => post<RunStatus>('/api/v1/runs', body, { 'Idempotency-Key': key }),
  getRun: (id: string) => request<RunStatus>(runPath(id)),
  getResults: (id: string, cursor = 0, limit = 20) =>
    request<RunResults>(`${runPath(id)}/results?cursor=${cursor}&limit=${limit}`),
  getResultItem: (id: string, chunkId: string) =>
    request<EvidenceDetail>(`${runPath(id)}/results/${encodeURIComponent(chunkId)}`),
  listRuns: (opts: { saved?: boolean; cursor?: string | null; limit?: number } = {}) => {
    const q = new URLSearchParams()
    if (opts.saved !== undefined) q.set('saved', String(opts.saved))
    if (opts.cursor) q.set('cursor', opts.cursor)
    q.set('limit', String(opts.limit ?? 20))
    return request<RunList>(`/api/v1/runs?${q}`)
  },
  saveRun: (id: string, saved: boolean) =>
    request<RunStatus>(runPath(id), { method: 'PATCH', body: JSON.stringify({ saved }) }),
  deleteRun: (id: string) => request<null>(runPath(id), { method: 'DELETE' }),
  exportUrl: (id: string, format: 'json' | 'csv') => `${runPath(id)}/export?format=${format}`,
  bookmarks: () => request<BookmarkList>('/api/v1/bookmarks'),
  addBookmark: (snapshot: string, chunkId: string) =>
    request<{ bookmarked: boolean }>(`/api/v1/bookmarks/${snapshot}/${encodeURIComponent(chunkId)}`, { method: 'PUT' }),
  removeBookmark: (snapshot: string, chunkId: string) =>
    request<null>(`/api/v1/bookmarks/${snapshot}/${encodeURIComponent(chunkId)}`, { method: 'DELETE' }),
  validateContext: (context: PatientContext) => post<ContextPreview>('/api/v1/context/validate', context),
  cancelRun: (id: string) => post<RunStatus>(`${runPath(id)}/cancel`),
  retryRun: (id: string, key: string) => post<RunStatus>(`${runPath(id)}/retry`, {}, { 'Idempotency-Key': key }),
  // Patients (context entered once) → sessions (chats) → runs (queries).
  patients: () => request<PatientList>('/api/v1/patients'),
  createPatient: (body: PatientCreate) => post<Patient>('/api/v1/patients', body),
  getPatient: (id: string) => request<Patient>(`/api/v1/patients/${encodeURIComponent(id)}`),
  updatePatient: (id: string, body: PatientUpdate) =>
    request<Patient>(`/api/v1/patients/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify(body) }),
  deletePatient: (id: string) => request<null>(`/api/v1/patients/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  sessions: (patientId: string) => request<SessionList>(`/api/v1/patients/${encodeURIComponent(patientId)}/sessions`),
  createSession: (patientId: string, title?: string) =>
    post<SessionSummary>(`/api/v1/patients/${encodeURIComponent(patientId)}/sessions`, title ? { title } : {}),
  getSession: (id: string) => request<SessionDetail>(`/api/v1/sessions/${encodeURIComponent(id)}`),
  renameSession: (id: string, title: string) =>
    request<SessionSummary>(`/api/v1/sessions/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify({ title }) }),
  deleteSession: (id: string) => request<null>(`/api/v1/sessions/${encodeURIComponent(id)}`, { method: 'DELETE' }),
}
