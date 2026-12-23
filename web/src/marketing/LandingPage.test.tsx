import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { LandingPage } from './LandingPage'
import { NotFoundPage, PrivacyPage } from './PublicPages'

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

function mockSession(signedIn: boolean) {
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
    if (String(input) === '/auth/session') {
      return json(200, { user: signedIn ? { id: '1', email: 'a@b.co', provider: 'email', display_name: null } : null })
    }
    return json(404, {})
  })
}

function renderAt(element: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{element}</MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('LandingPage', () => {
  it('renders the hero heading, clinician image and sign-up actions when signed out', async () => {
    mockSession(false)
    renderAt(<LandingPage />)
    expect(screen.getByRole('heading', { level: 1 })).toBeTruthy()
    expect(screen.getByAltText(/doctor in a white coat/i)).toBeTruthy()
    expect((await screen.findAllByRole('link', { name: /get started/i })).length).toBeGreaterThan(0)
    expect(screen.getAllByText(/not a medical device/i).length).toBeGreaterThan(0)
  })

  it('offers the workspace instead of sign-up when signed in', async () => {
    mockSession(true)
    renderAt(<LandingPage />)
    const links = await screen.findAllByRole('link', { name: /open workspace/i })
    expect(links[0]!.getAttribute('href')).toBe('/app')
    expect(screen.queryByRole('link', { name: /get started/i })).toBeNull()
  })
})

describe('public pages', () => {
  it('renders privacy and not-found pages inside the marketing layout', () => {
    mockSession(false)
    renderAt(<PrivacyPage />)
    expect(screen.getByRole('heading', { level: 1, name: /handles your data/i })).toBeTruthy()
    cleanup()
    renderAt(<NotFoundPage />)
    expect(screen.getByRole('heading', { level: 1, name: /page not found/i })).toBeTruthy()
    expect(screen.getByRole('link', { name: /back to home/i }).getAttribute('href')).toBe('/')
  })
})
