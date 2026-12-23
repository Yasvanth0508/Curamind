import { zodResolver } from '@hookform/resolvers/zod'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useForm } from 'react-hook-form'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { z } from '../../lib/zod'
import { api, ApiError } from '../../api/client'
import { ME_KEY } from '../../api/hooks'
import { AuthShell } from '../../components/AuthShell'
import { Field, Notice, SubmitButton } from '../../components/Form'
import { passwordRule } from './SignupPage'

const backToSignIn = <Link to="/login" className="font-semibold text-teal-700 hover:underline">Back to sign in</Link>

export function CheckEmailPage() {
  const state = useLocation().state as { email?: string; kind?: 'signup' | 'recovery' } | null
  const recovery = state?.kind === 'recovery'
  return (
    <AuthShell title="Check your email" footer={backToSignIn}>
      <div className="space-y-3 text-sm text-ink">
        <p>
          {recovery ? 'If an account exists for ' : 'We sent a confirmation link to '}
          <strong>{state?.email ?? 'your email address'}</strong>
          {recovery ? ', a password reset link is on its way.' : '.'}
        </p>
        <p className="text-muted">
          Open the link in this browser to continue. It may take a minute to arrive; check your spam folder too.
        </p>
      </div>
    </AuthShell>
  )
}

const emailSchema = z.object({ email: z.string().trim().min(1, 'Enter your email').email('Enter a valid email address') })

export function ForgotPasswordPage() {
  const navigate = useNavigate()
  const form = useForm<z.infer<typeof emailSchema>>({ resolver: zodResolver(emailSchema), defaultValues: { email: '' } })
  const forgot = useMutation({
    mutationFn: ({ email }: { email: string }) => api.forgotPassword(email),
    onSuccess: (_status, { email }) => navigate('/check-email', { replace: true, state: { email, kind: 'recovery' } }),
  })
  return (
    <AuthShell title="Reset your password" subtitle="We'll email you a link to choose a new password." footer={backToSignIn}>
      <form noValidate onSubmit={form.handleSubmit((values) => forgot.mutate(values))} className="space-y-4">
        {forgot.error instanceof ApiError && <Notice tone="error">{forgot.error.message}</Notice>}
        <fieldset disabled={forgot.isPending}>
          <Field label="Email" type="email" autoComplete="email" {...form.register('email')} error={form.formState.errors.email?.message} />
        </fieldset>
        <SubmitButton pending={forgot.isPending} pendingLabel="Sending link…">Send reset link</SubmitButton>
      </form>
    </AuthShell>
  )
}

const resetSchema = z
  .object({ password: passwordRule, confirm: z.string() })
  .refine((v) => v.password === v.confirm, { path: ['confirm'], message: 'Passwords do not match' })

export function ResetPasswordPage() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const form = useForm<z.infer<typeof resetSchema>>({ resolver: zodResolver(resetSchema), defaultValues: { password: '', confirm: '' } })
  const reset = useMutation({
    mutationFn: ({ password }: { password: string }) => api.resetPassword(password),
    onSuccess: (status) => {
      queryClient.setQueryData(ME_KEY, status.user ?? null)
      navigate('/app', { replace: true })
    },
    onError: (error) => {
      if (error instanceof ApiError && ['WEAK_PASSWORD', 'SAME_PASSWORD'].includes(error.body.code)) {
        form.setError('password', { message: error.message })
      }
    },
  })
  const expired = reset.error instanceof ApiError && [401, 403].includes(reset.error.status)
  const errors = form.formState.errors
  return (
    <AuthShell title="Choose a new password" subtitle="Other signed-in devices will be signed out." footer={backToSignIn}>
      <form noValidate onSubmit={form.handleSubmit((values) => reset.mutate(values))} className="space-y-4">
        {expired && (
          <Notice tone="error">
            This reset link is no longer valid. <Link to="/forgot-password" className="font-medium underline">Request a new one</Link>.
          </Notice>
        )}
        {reset.error instanceof ApiError && !expired && !['WEAK_PASSWORD', 'SAME_PASSWORD'].includes(reset.error.body.code) && (
          <Notice tone="error">{reset.error.message}</Notice>
        )}
        <fieldset disabled={reset.isPending} className="space-y-4">
          <Field label="New password" type="password" autoComplete="new-password" {...form.register('password')}
            error={errors.password?.message} hint="At least 8 characters with a letter and a number." />
          <Field label="Confirm new password" type="password" autoComplete="new-password" {...form.register('confirm')} error={errors.confirm?.message} />
        </fieldset>
        <SubmitButton pending={reset.isPending} pendingLabel="Saving…">Save password</SubmitButton>
      </form>
    </AuthShell>
  )
}
