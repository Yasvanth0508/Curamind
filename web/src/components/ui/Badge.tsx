import type { HTMLAttributes, ReactNode } from 'react'

export type Tone = 'neutral' | 'brand' | 'warn' | 'danger' | 'info'

const TONES: Record<Tone, string> = {
  neutral: 'bg-subtle text-slate-700 border-transparent',
  brand: 'bg-teal-50 text-teal-800 border-teal-100',
  warn: 'bg-warn-soft text-warn border-warn/20',
  danger: 'bg-danger-soft text-danger border-danger/20',
  info: 'bg-info-soft text-info border-info/20',
}

/** Status label. Always carries text (and optionally an icon): never colour alone. */
export function Badge({ tone = 'neutral', icon, children, className = '', ...props }:
  HTMLAttributes<HTMLSpanElement> & { tone?: Tone; icon?: ReactNode }) {
  return (
    <span className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs font-medium ${TONES[tone]} ${className}`} {...props}>
      {icon}
      {children}
    </span>
  )
}

export function Card({ className = '', children, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={`rounded-2xl border border-border bg-white shadow-card ${className}`} {...props}>{children}</div>
}

interface NoticeProps {
  tone?: Tone
  title?: ReactNode
  children?: ReactNode
  action?: ReactNode
}

/** Inline message block. Errors are announced (role=alert), others politely (role=status). */
export function Notice({ tone = 'neutral', title, children, action }: NoticeProps) {
  const surface = {
    neutral: 'border-border bg-white text-navy-950',
    brand: 'border-teal-100 bg-teal-50 text-teal-800',
    warn: 'border-warn/30 bg-warn-soft text-warn',
    danger: 'border-danger/30 bg-danger-soft text-danger',
    info: 'border-info/30 bg-info-soft text-info',
  }[tone]
  return (
    <div role={tone === 'danger' ? 'alert' : 'status'} className={`rounded-xl border px-4 py-3.5 text-sm leading-relaxed ${surface}`}>
      {title && <p className="font-semibold">{title}</p>}
      {children && <div className={title ? 'mt-1' : ''}>{children}</div>}
      {action && <div className="mt-3 flex flex-wrap gap-2">{action}</div>}
    </div>
  )
}
