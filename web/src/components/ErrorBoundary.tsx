import { Component, type ErrorInfo, type ReactNode } from 'react'

interface State {
  failed: boolean
}

/** Replaces a crashed screen with a recovery message instead of a blank white page. */
export class ErrorBoundary extends Component<{ children: ReactNode }, State> {
  state: State = { failed: false }

  static getDerivedStateFromError(): State {
    return { failed: true }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('CuraMind screen error', error, info.componentStack)
  }

  render() {
    if (!this.state.failed) return this.props.children
    return (
      <div className="flex min-h-screen items-center justify-center px-4">
        <div role="alert" className="max-w-md rounded-2xl border border-line bg-white p-6 text-center shadow-sm">
          <p className="text-lg font-semibold text-ink">Something went wrong on this screen.</p>
          <p className="mt-2 text-sm text-muted">Your session is safe. Reload to continue.</p>
          <div className="mt-5 flex justify-center gap-3">
            <button onClick={() => window.location.reload()}
              className="rounded-lg bg-brand px-4 py-2 text-sm font-semibold text-white hover:bg-brand-dark">Reload</button>
            <a href="/app" className="rounded-lg border border-line px-4 py-2 text-sm font-semibold text-ink hover:bg-canvas">Go to search</a>
          </div>
        </div>
      </div>
    )
  }
}
