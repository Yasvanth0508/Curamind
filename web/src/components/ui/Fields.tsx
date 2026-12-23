import { forwardRef, useId, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from 'react'

const control = (error?: string) =>
  `w-full rounded-[10px] border bg-white px-3 py-2.5 text-base text-navy-950 placeholder:text-muted focus:outline-none focus:ring-4 disabled:bg-subtle ${
    error ? 'border-danger focus:border-danger focus:ring-danger-soft' : 'border-border-strong focus:border-teal-700 focus:ring-teal-100'
  }`

interface Wrap {
  label: string
  /** Keep the label for assistive tech only (e.g. when a section title already names the field). */
  hideLabel?: boolean
  error?: string
  hint?: ReactNode
  suffix?: string
}

function Frame({ id, label, hideLabel, error, hint, children }: Wrap & { id: string; children: ReactNode }) {
  return (
    <div className="space-y-1.5">
      <label htmlFor={id} className={hideLabel ? 'sr-only' : 'block text-sm font-medium text-navy-950'}>{label}</label>
      {children}
      {error ? <p id={`${id}-error`} className="text-sm text-danger">{error}</p>
        : hint ? <p id={`${id}-hint`} className="text-xs text-muted">{hint}</p> : null}
    </div>
  )
}

const described = (id: string, error?: string, hint?: ReactNode) => (error ? `${id}-error` : hint ? `${id}-hint` : undefined)

export const TextInput = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement> & Wrap>(function TextInput(
  { label, hideLabel, error, hint, suffix, id, ...props }, ref) {
  const auto = useId()
  const inputId = id ?? auto
  return (
    <Frame id={inputId} label={label} hideLabel={hideLabel} error={error} hint={hint}>
      <div className="relative">
        <input ref={ref} id={inputId} aria-invalid={!!error} aria-describedby={described(inputId, error, hint)}
          className={`${control(error)} ${suffix ? 'pr-14' : ''}`} {...props} />
        {suffix && <span className="pointer-events-none absolute inset-y-0 right-3 flex items-center text-sm text-muted">{suffix}</span>}
      </div>
    </Frame>
  )
})

export const TextArea = forwardRef<HTMLTextAreaElement, TextareaHTMLAttributes<HTMLTextAreaElement> & Wrap>(function TextArea(
  { label, hideLabel, error, hint, id, ...props }, ref) {
  const auto = useId()
  const inputId = id ?? auto
  return (
    <Frame id={inputId} label={label} hideLabel={hideLabel} error={error} hint={hint}>
      <textarea ref={ref} id={inputId} aria-invalid={!!error} aria-describedby={described(inputId, error, hint)}
        className={`${control(error)} resize-y`} {...props} />
    </Frame>
  )
})

export const Select = forwardRef<HTMLSelectElement, SelectHTMLAttributes<HTMLSelectElement> & Wrap>(function Select(
  { label, hideLabel, error, hint, id, children, ...props }, ref) {
  const auto = useId()
  const inputId = id ?? auto
  return (
    <Frame id={inputId} label={label} hideLabel={hideLabel} error={error} hint={hint}>
      <select ref={ref} id={inputId} aria-invalid={!!error} aria-describedby={described(inputId, error, hint)}
        className={`${control(error)} min-h-11`} {...props}>{children}</select>
    </Frame>
  )
})

export function Checkbox({ label, error, ...props }: InputHTMLAttributes<HTMLInputElement> & { label: ReactNode; error?: string }) {
  const id = useId()
  return (
    <div>
      <label htmlFor={id} className="flex min-h-11 cursor-pointer items-center gap-3 text-sm text-ink">
        <input id={id} type="checkbox" className="h-5 w-5 shrink-0 accent-brand" aria-invalid={!!error} {...props} />
        <span>{label}</span>
      </label>
      {error && <p className="text-sm text-danger">{error}</p>}
    </div>
  )
}
