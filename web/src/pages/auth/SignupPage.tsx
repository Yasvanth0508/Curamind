import { zodResolver } from '@hookform/resolvers/zod'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useForm } from 'react-hook-form'
import { Link, Navigate, useNavigate } from 'react-router-dom'
import { z } from '../../lib/zod'
import { api, ApiError } from '../../api/client'
import { ME_KEY, useAuthConfig, useMe } from '../../api/hooks'
import { AuthShell, Divider, GoogleButton } from '../../components/AuthShell'
import { Field, Notice, SubmitButton } from '../../components/Form'

export const passwordRule = z
  .string()
  .min(8, 'Use at least 8 characters')
  .max(72, 'Use at most 72 characters')
  .regex(/[A-Za-z]/, 'Include at least one letter')
  .regex(/[0-9]/, 'Include at least one number')

const schema = z
  .object({
    email: z.string().trim().min(1, 'Enter your email').email('Enter a valid email address'),
    password: passwordRule,
    confirm: z.string(),
    accept_terms: z.boolean().refine((v) => v, 'Accept the research-use terms to continue'),
  })
  .refine((v) => v.password === v.confirm, { path: ['confirm'], message: 'Passwords do not match' })
type Values = z.infer<typeof schema>

export function SignupPage() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const me = useMe()
  const config = useAuthConfig()
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { email: '', password: '', confirm: '', accept_terms: false },
  })

  const signup = useMutation({
    mutationFn: ({ email, password, accept_terms }: Values) => api.signup({ email, password, accept_terms }),
    onSuccess: (status, values) => {
      if (status.status === 'signed_in') {
        queryClient.setQueryData(ME_KEY, status.user ?? null)
        navigate('/app', { replace: true })
      } else {
        // Email stays in router state, not in the URL.
        navigate('/check-email', { replace: true, state: { email: values.email, kind: 'signup' } })
      }
    },
    onError: (error) => {
      if (error instanceof ApiError && error.body.code === 'WEAK_PASSWORD') form.setError('password', { message: error.message })
    },
  })
  const google = useMutation({ mutationFn: () => api.google('/app'), onSuccess: ({ url }) => window.location.assign(url) })

  if (me.data && !signup.isPending) return <Navigate to="/app" replace />

  const disabled = config.data?.configured === false
  const error = signup.error ?? google.error
  const errors = form.formState.errors
  return (
    <AuthShell
      title="Create your account"
      subtitle="Search curated coronary artery disease evidence."
      footer={<>Already have an account? <Link to="/login" className="font-semibold text-teal-700 hover:underline">Sign in</Link></>}
    >
      <div className="space-y-4">
        {error instanceof ApiError && error.body.code !== 'WEAK_PASSWORD' && (
          <Notice tone="error">
            {error.message}
            {error.body.code === 'ACCOUNT_EXISTS' && <> <Link to="/login" className="font-medium underline">Go to sign in</Link></>}
          </Notice>
        )}
        {config.data?.providers.includes('google') && <GoogleButton pending={google.isPending || google.isSuccess} onClick={() => google.mutate()} disabled={disabled || signup.isPending} />}
      </div>
      {config.data?.providers.includes('google') && <Divider />}
      <form noValidate onSubmit={form.handleSubmit((values) => signup.mutate(values))} className="space-y-4">
        <fieldset disabled={signup.isPending || disabled} className="space-y-4">
          <Field label="Email" type="email" autoComplete="email" {...form.register('email')} error={errors.email?.message} />
          <Field label="Password" type="password" autoComplete="new-password" {...form.register('password')}
            error={errors.password?.message} hint="At least 8 characters with a letter and a number." />
          <Field label="Confirm password" type="password" autoComplete="new-password" {...form.register('confirm')} error={errors.confirm?.message} />
          <div>
            <label className="flex items-start gap-2 text-sm text-muted">
              <input type="checkbox" {...form.register('accept_terms')} className="mt-0.5 h-4 w-4 accent-brand"
                aria-invalid={!!errors.accept_terms} aria-describedby={errors.accept_terms ? 'terms-error' : undefined} />
              <span>I will use CuraMind for research only, with synthetic cases and no real patient information.</span>
            </label>
            {errors.accept_terms && <p id="terms-error" className="mt-1 text-sm text-danger">{errors.accept_terms.message}</p>}
          </div>
        </fieldset>
        <SubmitButton pending={signup.isPending} pendingLabel="Creating account…" disabled={disabled}>Create account</SubmitButton>
      </form>
    </AuthShell>
  )
}
