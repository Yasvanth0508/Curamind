import { zodResolver } from '@hookform/resolvers/zod'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useForm } from 'react-hook-form'
import { Link, Navigate, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { z } from '../../lib/zod'
import { api, ApiError } from '../../api/client'
import { EXPIRED_KEY, ME_KEY, useAuthConfig, useMe } from '../../api/hooks'
import { AuthShell, Divider, GoogleButton } from '../../components/AuthShell'
import { Field, Notice, SubmitButton } from '../../components/Form'

const schema = z.object({
  email: z.string().trim().min(1, 'Enter your email').email('Enter a valid email address'),
  password: z.string().min(1, 'Enter your password').max(72, 'Password is too long'),
})
type Values = z.infer<typeof schema>

const LINK_ERRORS: Record<string, string> = {
  oauth_cancelled: 'Google sign-in was cancelled.',
  link_expired: 'That link has expired or was already used. Sign in or request a new link.',
  link_other_browser: 'Your email is confirmed. Sign in below to continue.',
  not_approved: 'This account is not approved for the CuraMind pilot yet.',
  session_expired: 'Your session ended. Sign in again to continue where you left off.',
}

/** Only in-app destinations are allowed after sign-in. */
export function safeNext(value: string | null | undefined): string {
  if (!value || !value.startsWith('/app') || value.startsWith('//')) return '/app'
  return value
}

export function LoginPage() {
  const [params] = useSearchParams()
  const location = useLocation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const me = useMe()
  const config = useAuthConfig()
  const next = safeNext(params.get('next'))
  const linkError = LINK_ERRORS[params.get('error') ?? '']
  const notice = (location.state as { notice?: string } | null)?.notice
  const form = useForm<Values>({ resolver: zodResolver(schema), defaultValues: { email: '', password: '' } })

  const login = useMutation({
    mutationFn: api.login,
    onSuccess: (status) => {
      // Session is known before navigating, so /app renders immediately (no blank or loading flash).
      queryClient.setQueryData(EXPIRED_KEY, false)
      queryClient.setQueryData(ME_KEY, status.user ?? null)
      navigate(next, { replace: true })
    },
    onError: (error) => {
      if (error instanceof ApiError && error.body.fields.length) {
        for (const field of error.body.fields) {
          if (field === 'email' || field === 'password') form.setError(field, { message: error.message })
        }
      }
    },
  })
  const google = useMutation({
    mutationFn: () => api.google(next),
    onSuccess: ({ url }) => window.location.assign(url), // stays in "Opening Google…" until the browser leaves
  })

  // Already signed in (e.g. opened /login in a new tab): go straight to the app.
  if (me.data && !login.isPending) return <Navigate to={next} replace />

  const disabled = config.data?.configured === false
  const error = login.error ?? google.error
  return (
    <AuthShell
      title="Sign in"
      subtitle="Welcome back to your evidence workspace."
      footer={<>New to CuraMind? <Link to="/signup" className="font-semibold text-teal-700 hover:underline">Create an account</Link></>}
    >
      <div className="space-y-4">
        {notice && <Notice tone="success">{notice}</Notice>}
        {linkError && !error && <Notice tone={params.get('error') === 'link_other_browser' ? 'success' : params.get('error') === 'session_expired' ? 'info' : 'error'}>{linkError}</Notice>}
        {error instanceof ApiError && !error.body.fields.length && (
          <Notice tone="error">
            {error.message}
            {error.body.code === 'EMAIL_NOT_CONFIRMED' && ' Check your inbox for the confirmation link.'}
          </Notice>
        )}
        {config.data?.providers.includes('google') && <GoogleButton pending={google.isPending || google.isSuccess} onClick={() => google.mutate()} disabled={disabled || login.isPending} />}
      </div>
      {config.data?.providers.includes('google') && <Divider />}
      <form noValidate onSubmit={form.handleSubmit((values) => login.mutate(values))} className="space-y-4">
        <fieldset disabled={login.isPending || disabled} className="space-y-4">
          <Field label="Email" type="email" autoComplete="email" {...form.register('email')} error={form.formState.errors.email?.message} />
          <Field label="Password" type="password" autoComplete="current-password" {...form.register('password')} error={form.formState.errors.password?.message} />
        </fieldset>
        <div className="flex justify-end">
          <Link to="/forgot-password" className="text-sm font-semibold text-teal-700 hover:underline">Forgot password?</Link>
        </div>
        <SubmitButton pending={login.isPending} pendingLabel="Signing in…" disabled={disabled}>Sign in</SubmitButton>
      </form>
    </AuthShell>
  )
}
