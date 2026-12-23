import type { ReactNode } from 'react'
import { Check } from 'lucide-react'
import { Link } from 'react-router-dom'
// Dark-panel variant: matte tightened and edges decontaminated so no light fringe shows on navy.
import clinician480 from '../assets/landing/clinician-dark-480.webp'
import clinician720 from '../assets/landing/clinician-dark-720.webp'
import { Logo } from './brand/Logo'
import { useAuthConfig } from '../api/hooks'
import { Notice, Spinner } from './Form'

interface AuthShellProps {
  title: string
  subtitle?: ReactNode
  children: ReactNode
  footer?: ReactNode
}

const PROOF = [
  'Linked to source and DOI',
  'Transparent ranking',
  'Synthetic cases only',
]

/** Navy brand panel (desktop only): short proof of traceability and the clinician portrait. */
function BrandPanel() {
  return (
    <aside aria-label="About CuraMind" className="cm-dark relative hidden overflow-hidden bg-navy-950 text-white lg:flex lg:flex-col">
      <div aria-hidden="true" className="pointer-events-none absolute -right-40 -top-40 h-[520px] w-[520px] rounded-full bg-teal-700/25 blur-3xl" />
      <div className="relative z-10 max-w-[460px] px-14 pt-20">
        <p className="text-[13px] font-bold uppercase tracking-[0.12em] text-gold-300">Every passage cited</p>
        <p className="mt-4 font-serif text-[34px] font-semibold leading-[1.15] tracking-[-0.015em]">
          Evidence you can verify, not just trust.
        </p>
        <ul className="mt-7 space-y-3 text-[15px] leading-relaxed text-[#B7C6D3]">
          {PROOF.map((line) => (
            <li key={line} className="flex gap-3">
              <Check size={18} className="mt-1 shrink-0 text-teal-300" aria-hidden="true" />
              {line}
            </li>
          ))}
        </ul>
      </div>
      <img
        src={clinician720} srcSet={`${clinician480} 480w, ${clinician720} 720w`} sizes="300px"
        width={720} height={1341} alt="" loading="lazy" decoding="async"
        className="pointer-events-none absolute bottom-0 right-10 z-0 h-[62%] w-auto max-w-none select-none object-contain object-bottom"
      />
    </aside>
  )
}

/** Split-screen auth layout: form column (left) and brand panel (right, desktop). */
export function AuthShell({ title, subtitle, children, footer }: AuthShellProps) {
  const config = useAuthConfig()
  return (
    <div className="min-h-screen bg-porcelain lg:grid lg:grid-cols-2">
      <div className="flex min-h-screen flex-col px-6 py-7 sm:px-12">
        <Logo />
        <main className="mx-auto my-auto w-full max-w-[400px] py-12">
          <h1 className="font-serif text-[32px] font-semibold leading-tight tracking-[-0.015em] text-navy-950">{title}</h1>
          {subtitle && <p className="mt-2 text-[15px] text-muted">{subtitle}</p>}
          {config.data && !config.data.configured && (
            <div className="mt-5">
              <Notice tone="error">Sign-in is not configured on this server yet (missing Supabase publishable key).</Notice>
            </div>
          )}
          <div className="mt-8">{children}</div>
          {footer && <div className="mt-8 text-sm text-muted">{footer}</div>}
        </main>
        <p className="text-xs leading-relaxed text-muted">
          Research use only.{' '}
          <Link to="/terms" className="underline hover:text-navy-950">Terms</Link> ·{' '}
          <Link to="/privacy" className="underline hover:text-navy-950">Privacy</Link>
        </p>
      </div>
      <BrandPanel />
    </div>
  )
}

function GoogleMark() {
  return (
    <svg viewBox="0 0 24 24" className="h-4 w-4" aria-hidden="true">
      <path fill="#4285F4" d="M23.5 12.3c0-.8-.1-1.6-.2-2.3H12v4.4h6.5a5.6 5.6 0 0 1-2.4 3.6v3h3.9c2.3-2.1 3.5-5.2 3.5-8.7z" />
      <path fill="#34A853" d="M12 24c3.2 0 6-1.1 7.9-2.9l-3.9-3c-1.1.7-2.4 1.2-4 1.2-3.1 0-5.7-2.1-6.6-4.9h-4v3.1A12 12 0 0 0 12 24z" />
      <path fill="#FBBC05" d="M5.4 14.3a7.2 7.2 0 0 1 0-4.6V6.6h-4a12 12 0 0 0 0 10.8l4-3.1z" />
      <path fill="#EA4335" d="M12 4.8c1.7 0 3.3.6 4.5 1.8l3.4-3.4A12 12 0 0 0 1.4 6.6l4 3.1C6.3 6.9 8.9 4.8 12 4.8z" />
    </svg>
  )
}

export function GoogleButton({ pending, onClick, disabled }: { pending: boolean; onClick: () => void; disabled?: boolean }) {
  return (
    <button
      type="button" onClick={onClick} disabled={pending || disabled} aria-busy={pending}
      className="flex min-h-12 w-full items-center justify-center gap-2 rounded-[10px] border border-border-strong bg-white px-4 text-[15px] font-semibold text-navy-950 shadow-card hover:bg-subtle disabled:cursor-not-allowed disabled:opacity-60"
    >
      {pending ? <Spinner /> : <GoogleMark />}
      {pending ? 'Opening Google…' : 'Continue with Google'}
    </button>
  )
}

export function Divider() {
  return (
    <div className="my-5 flex items-center gap-3 text-xs uppercase tracking-wide text-muted">
      <span className="h-px flex-1 bg-border" /> or <span className="h-px flex-1 bg-border" />
    </div>
  )
}
