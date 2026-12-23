import { Eye, EyeOff } from 'lucide-react'
import { forwardRef, useState, type InputHTMLAttributes, type ReactNode } from 'react'

interface FieldProps extends InputHTMLAttributes<HTMLInputElement> {
  label: string
  error?: string
  hint?: ReactNode
}

const inputBase =
  'w-full min-h-12 rounded-[10px] border bg-white px-3.5 text-base text-navy-950 shadow-card transition-[border-color,box-shadow] ' +
  'placeholder:text-muted/70 focus:outline-none focus:ring-4 disabled:bg-subtle disabled:text-muted'

/** Labelled input with error/hint wiring; password fields get a show/hide toggle. */
export const Field = forwardRef<HTMLInputElement, FieldProps>(function Field({ label, error, hint, id, type, ...props }, ref) {
  const [visible, setVisible] = useState(false)
  const inputId = id ?? props.name
  const describedBy = error ? `${inputId}-error` : hint ? `${inputId}-hint` : undefined
  const isPassword = type === 'password'
  const tone = error
    ? 'border-danger focus:border-danger focus:ring-danger-soft'
    : 'border-border-strong focus:border-teal-700 focus:ring-teal-100'
  return (
    <div className="space-y-1.5">
      <label htmlFor={inputId} className="block text-sm font-semibold text-navy-950">{label}</label>
      <div className="relative">
        <input
          ref={ref} id={inputId} type={isPassword && visible ? 'text' : type}
          aria-invalid={!!error} aria-describedby={describedBy} {...props}
          className={`${inputBase} ${tone} ${isPassword ? 'pr-12' : ''}`}
        />
        {isPassword && (
          <button
            type="button" onClick={() => setVisible(!visible)} aria-pressed={visible}
            aria-label={visible ? `Hide ${label.toLowerCase()}` : `Show ${label.toLowerCase()}`}
            className="absolute inset-y-0 right-1 my-auto grid h-10 w-10 place-items-center rounded-lg text-muted hover:bg-subtle hover:text-navy-950"
          >
            {visible ? <EyeOff size={18} aria-hidden="true" /> : <Eye size={18} aria-hidden="true" />}
          </button>
        )}
      </div>
      {error ? (
        <p id={`${inputId}-error`} className="text-sm text-danger">{error}</p>
      ) : hint ? (
        <p id={`${inputId}-hint`} className="text-xs text-muted">{hint}</p>
      ) : null}
    </div>
  )
})

export function Spinner({ className = 'h-4 w-4' }: { className?: string }) {
  return (
    <svg className={`animate-spin motion-reduce:animate-none ${className}`} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle cx="12" cy="12" r="10" stroke="currentColor" strokeOpacity=".25" strokeWidth="3" />
      <path d="M22 12a10 10 0 0 0-10-10" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
    </svg>
  )
}

interface SubmitProps {
  pending: boolean
  pendingLabel: string
  children: ReactNode
  disabled?: boolean
}

export function SubmitButton({ pending, pendingLabel, children, disabled }: SubmitProps) {
  return (
    <button
      type="submit" disabled={pending || disabled} aria-busy={pending}
      className="flex min-h-12 w-full items-center justify-center gap-2 rounded-[10px] bg-teal-700 px-4 text-[15px] font-semibold text-white shadow-[0_6px_16px_-6px_rgb(11_98_94/0.55)] transition-colors hover:bg-teal-800 disabled:cursor-not-allowed disabled:opacity-60"
    >
      {pending && <Spinner />}
      {pending ? pendingLabel : children}
    </button>
  )
}

export function Notice({ tone = 'info', children }: { tone?: 'info' | 'error' | 'success'; children: ReactNode }) {
  const styles = {
    info: 'border-border bg-subtle text-navy-950',
    error: 'border-danger/25 bg-danger-soft text-danger',
    success: 'border-teal-200 bg-teal-50 text-teal-800',
  }[tone]
  return (
    <div role={tone === 'error' ? 'alert' : 'status'} className={`rounded-[10px] border px-3.5 py-3 text-sm leading-relaxed ${styles}`}>
      {children}
    </div>
  )
}
