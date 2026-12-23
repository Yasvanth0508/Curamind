import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ErrorBoundary } from '../../components/ErrorBoundary'
import { LoginPage, safeNext } from './LoginPage'

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

function renderLogin(path = '/login') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/app/*" element={<p>Workspace loaded</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

let signedIn = false
beforeEach(() => {
  signedIn = false
  document.cookie = 'cm_csrf=t'
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = String(input)
    if (url === '/auth/config') return json(200, { configured: true, providers: ['email'] })
    if (url === '/auth/session') return json(200, { user: signedIn ? { id: '1', email: 'a@b.co', provider: 'email', display_name: null } : null })
    if (url === '/auth/login') {
      const body = JSON.parse(String(init?.body))
      if (body.password !== 'right-password-1') {
        return json(401, { error: { code: 'INVALID_CREDENTIALS', message: 'Email or password is incorrect.', fields: [], retryable: false, request_id: '' } })
      }
      await new Promise((r) => setTimeout(r, 400)) // slow server: the form must stay visible meanwhile
      signedIn = true
      return json(200, { status: 'signed_in', user: { id: '1', email: 'a@b.co', provider: 'email', display_name: null } })
    }
    return json(404, {})
  })
})
afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('login page', () => {
  it('only allows in-app destinations after sign-in', () => {
    expect(safeNext('/app/runs/1')).toBe('/app/runs/1')
    for (const bad of ['https://evil.example', '//evil.example', '/login', null]) expect(safeNext(bad)).toBe('/app')
  })

  it('hides Google when Supabase has it disabled', async () => {
    renderLogin()
    await screen.findByRole('heading', { name: 'Sign in' })
    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalledWith('/auth/config', expect.anything()))
    expect(screen.queryByRole('button', { name: /google/i })).toBeNull()
  })

  it('validates input before calling the server', async () => {
    renderLogin()
    await userEvent.type(await screen.findByLabelText('Email'), 'not-an-email')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByText('Enter a valid email address')).toBeTruthy()
    expect(screen.getByText('Enter your password')).toBeTruthy()
    expect(globalThis.fetch).not.toHaveBeenCalledWith('/auth/login', expect.anything())
  })

  it('shows the server error for a wrong password', async () => {
    renderLogin()
    await userEvent.type(await screen.findByLabelText('Email'), 'a@b.co')
    await userEvent.type(screen.getByLabelText('Password'), 'wrong-password')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByText('Email or password is incorrect.')).toBeTruthy()
  })

  it('stays on the form with a spinner while signing in, then opens the app (never blank)', async () => {
    renderLogin('/login?next=%2Fapp%2Fsaved')
    await userEvent.type(await screen.findByLabelText('Email'), 'a@b.co')
    await userEvent.type(screen.getByLabelText('Password'), 'right-password-1')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByRole('button', { name: /Signing in/ })).toBeTruthy()
    expect(screen.getByLabelText('Email')).toBeTruthy() // form still rendered while pending
    expect(await screen.findByText('Workspace loaded')).toBeTruthy()
  })

  it('shows the session-expired notice', async () => {
    renderLogin('/login?error=session_expired')
    expect(await screen.findByText(/Your session ended/)).toBeTruthy()
  })
})

describe('error boundary', () => {
  it('replaces a crashed screen with a recovery message instead of a blank page', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
    const Boom = () => { throw new Error('render failed') }
    render(<ErrorBoundary><Boom /></ErrorBoundary>)
    expect(screen.getByRole('alert').textContent).toContain('Something went wrong')
    expect(screen.getByRole('button', { name: 'Reload' })).toBeTruthy()
  })
})
