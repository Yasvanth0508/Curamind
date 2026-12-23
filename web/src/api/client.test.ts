import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from './client'

const json = (status: number, body: unknown, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } })

afterEach(() => {
  document.cookie = 'cm_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT'
})

describe('api client', () => {
  it('sends the CSRF cookie value as a header on mutations, never on reads', async () => {
    document.cookie = 'cm_csrf=abc123'
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(json(200, { status: 'signed_out' }))
    await api.logout()
    const [, init] = fetchMock.mock.calls[0]!
    expect((init!.headers as Record<string, string>)['X-CSRF-Token']).toBe('abc123')
    fetchMock.mockResolvedValue(json(200, { status: 'ok', version: '1' }))
    await api.live()
    const [, readInit] = fetchMock.mock.calls[1]!
    expect((readInit!.headers as Record<string, string>)['X-CSRF-Token']).toBeUndefined()
  })

  it('refreshes a stale CSRF token once and retries', async () => {
    document.cookie = 'cm_csrf=stale'
    const fetchMock = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(json(403, { error: { code: 'CSRF_FAILED', message: 'x', fields: [], retryable: true, request_id: 'r' } }))
      .mockResolvedValueOnce(json(200, { csrf_token: 'fresh' }))
      .mockResolvedValueOnce(json(200, { status: 'signed_out' }))
    await expect(api.logout()).resolves.toEqual({ status: 'signed_out' })
    expect(fetchMock).toHaveBeenCalledTimes(3)
    expect(fetchMock.mock.calls[1]![0]).toBe('/auth/csrf')
  })

  it('exposes error envelope and Retry-After', async () => {
    document.cookie = 'cm_csrf=t'
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      json(429, { error: { code: 'RATE_LIMITED', message: 'Too many', fields: [], retryable: true, request_id: 'r' } }, { 'Retry-After': '17' }))
    const error = await api.createRun({ question: 'q', synthetic_confirmed: true, top_k: 10 }, 'key-12345678').catch((e) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect(error.status).toBe(429)
    expect(error.retryAfter).toBe(17)
    expect(error.body.code).toBe('RATE_LIMITED')
  })

  it('treats "no session" as signed out, and network failure as offline', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(200, { user: null }))
    await expect(api.me()).resolves.toBeNull()
    vi.spyOn(globalThis, 'fetch').mockRejectedValueOnce(new TypeError('Failed to fetch'))
    const offline = await api.me().catch((e) => e)
    expect(offline.status).toBe(0)
    expect(offline.body.code).toBe('OFFLINE')
  })
})

