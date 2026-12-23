import { lazy, StrictMode, Suspense } from 'react'
import { createRoot } from 'react-dom/client'
import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { ApiError } from './api/client'
import { EXPIRED_KEY, ME_KEY } from './api/hooks'
import { ErrorBoundary } from './components/ErrorBoundary'
import { ToastProvider } from './components/ui/Toast'
import { LandingPage } from './marketing/LandingPage'
import '@fontsource-variable/inter'
import '@fontsource-variable/source-serif-4'
import '@fontsource-variable/source-serif-4/wght-italic.css'
import './index.css'

// Only the landing page is in the entry bundle. Sign-in screens (form + validation libraries) and the
// workspace load on demand; they are prefetched once the landing page is idle.
const loadAuth = () => import('./pages/auth/LoginPage')
const loadRecovery = () => import('./pages/auth/RecoveryPages')
const loadSignup = () => import('./pages/auth/SignupPage')
const loadLayout = () => import('./components/Layout')
const LoginPage = lazy(() => loadAuth().then((m) => ({ default: m.LoginPage })))
const SignupPage = lazy(() => loadSignup().then((m) => ({ default: m.SignupPage })))
const CheckEmailPage = lazy(() => loadRecovery().then((m) => ({ default: m.CheckEmailPage })))
const ForgotPasswordPage = lazy(() => loadRecovery().then((m) => ({ default: m.ForgotPasswordPage })))
const ResetPasswordPage = lazy(() => loadRecovery().then((m) => ({ default: m.ResetPasswordPage })))
const Layout = lazy(() => loadLayout().then((m) => ({ default: m.Layout })))

function prefetchAfterIdle() {
  const prefetch = () => {
    void loadAuth()
    void loadSignup()
    void loadLayout()
  }
  if ('requestIdleCallback' in window) window.requestIdleCallback(prefetch, { timeout: 4000 })
  else setTimeout(prefetch, 2500)
}
window.addEventListener('load', prefetchAfterIdle, { once: true })

const SearchPage = lazy(() => import('./pages/SearchPage').then((m) => ({ default: m.SearchPage })))
const RunPage = lazy(() => import('./pages/RunPage').then((m) => ({ default: m.RunPage })))
const StatusPage = lazy(() => import('./pages/StatusPage').then((m) => ({ default: m.StatusPage })))
const SavedPage = lazy(() => import('./pages/HistoryPages').then((m) => ({ default: m.SavedPage })))
const BookmarksPage = lazy(() => import('./pages/HistoryPages').then((m) => ({ default: m.BookmarksPage })))
const SettingsPage = lazy(() => import('./pages/WorkspacePages').then((m) => ({ default: m.SettingsPage })))
const PrivacyPage = lazy(() => import('./marketing/PublicPages').then((m) => ({ default: m.PrivacyPage })))
const TermsPage = lazy(() => import('./marketing/PublicPages').then((m) => ({ default: m.TermsPage })))
const NotFoundPage = lazy(() => import('./marketing/PublicPages').then((m) => ({ default: m.NotFoundPage })))
const PatientsPage = lazy(() => import('./pages/PatientPages').then((m) => ({ default: m.PatientsPage })))
const NewPatientPage = lazy(() => import('./pages/PatientPages').then((m) => ({ default: m.NewPatientPage })))
const PatientPage = lazy(() => import('./pages/PatientPages').then((m) => ({ default: m.PatientPage })))
const SessionPage = lazy(() => import('./pages/PatientPages').then((m) => ({ default: m.SessionPage })))
const DesignPage = lazy(() => import('./pages/DesignPage').then((m) => ({ default: m.DesignPage })))

// Any 401 from a protected call means the session ended: mark signed out so the app returns to /login.
function onApiError(error: unknown) {
  if (error instanceof ApiError && error.status === 401 && queryClient.getQueryData(ME_KEY)) {
    queryClient.setQueryData(EXPIRED_KEY, true)
    queryClient.setQueryData(ME_KEY, null)
  }
}

const queryClient: QueryClient = new QueryClient({
  queryCache: new QueryCache({ onError: onApiError }),
  mutationCache: new MutationCache({ onError: onApiError }),
  defaultOptions: { queries: { refetchOnWindowFocus: false } },
})

// Pages restored from the back/forward cache after sign-out must not show private data.
window.addEventListener('pageshow', (event) => {
  if (event.persisted) window.location.reload()
})

// Neutral full-height placeholder while a route chunk loads (keeps the page from flashing blank).
function RouteFallback() {
  return <div className="min-h-screen bg-porcelain" aria-busy="true" />
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ErrorBoundary>
      <QueryClientProvider client={queryClient}>
        <ToastProvider>
        <BrowserRouter>
          <Suspense fallback={<RouteFallback />}>
          <Routes>
            <Route index element={<LandingPage />} />
            <Route path="privacy" element={<PrivacyPage />} />
            <Route path="terms" element={<TermsPage />} />
            <Route path="login" element={<LoginPage />} />
            <Route path="signup" element={<SignupPage />} />
            <Route path="check-email" element={<CheckEmailPage />} />
            <Route path="forgot-password" element={<ForgotPasswordPage />} />
            <Route path="reset-password" element={<ResetPasswordPage />} />
            <Route path="app" element={<Layout />}>
              <Route index element={<PatientsPage />} />
              <Route path="patients" element={<Navigate to="/app" replace />} />
              <Route path="patients/new" element={<NewPatientPage />} />
              <Route path="patients/:patientId" element={<PatientPage />} />
              <Route path="patients/:patientId/sessions/:sessionId" element={<SessionPage />} />
              <Route path="search" element={<SearchPage />} />
              <Route path="runs/:runId" element={<RunPage />} />
              <Route path="status" element={<StatusPage />} />
              <Route path="saved" element={<SavedPage />} />
              <Route path="bookmarks" element={<BookmarksPage />} />
              <Route path="settings" element={<SettingsPage />} />
              <Route path="design" element={<DesignPage />} />
            </Route>
            <Route path="status" element={<Navigate to="/app/status" replace />} />
            <Route path="*" element={<NotFoundPage />} />
          </Routes>
          </Suspense>
        </BrowserRouter>
        </ToastProvider>
      </QueryClientProvider>
    </ErrorBoundary>
  </StrictMode>,
)
