import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { MarketingLayout } from './MarketingLayout'

function ProsePage({ eyebrow, title, updated, children }: { eyebrow: string; title: string; updated: string; children: ReactNode }) {
  return (
    <MarketingLayout>
      <article className="mx-auto max-w-[760px] px-5 py-16 sm:px-10 sm:py-20">
        <p className="text-[13px] font-semibold uppercase tracking-[0.14em] text-teal-700">{eyebrow}</p>
        <h1 className="mt-3 font-serif text-[40px] font-semibold leading-tight tracking-tight text-navy-950">{title}</h1>
        <p className="mt-3 text-sm text-muted">Last updated {updated}</p>
        <div className="mt-10 space-y-8 text-[16px] leading-relaxed text-slate-700 [&_h2]:font-serif [&_h2]:text-[22px] [&_h2]:font-semibold [&_h2]:text-navy-950 [&_li]:ml-5 [&_li]:list-disc [&_ul]:mt-3 [&_ul]:space-y-2 [&_p+p]:mt-3 [&_h2+*]:mt-3">
          {children}
        </div>
      </article>
    </MarketingLayout>
  )
}

export function PrivacyPage() {
  return (
    <ProsePage eyebrow="Privacy" title="How CuraMind handles your data" updated="December 2026">
      <section>
        <h2>What we store</h2>
        <ul>
          <li>Your account: email address and a password hash managed by our authentication provider (Supabase).</li>
          <li>Your research runs: the synthetic case text you submit, the retrieved evidence, bookmarks and exports.</li>
          <li>Security audit events (sign-in, sign-out, run created, export) with timestamps, used to protect accounts.</li>
        </ul>
      </section>
      <section>
        <h2>What you must not submit</h2>
        <p>
          CuraMind is a research prototype. Do not enter real patient information, names, record numbers or any other
          identifiable health data. Use synthetic or fully de-identified cases only.
        </p>
      </section>
      <section>
        <h2>How it is protected</h2>
        <p>
          Sessions use HttpOnly, Secure cookies with CSRF protection. Every run and bookmark is scoped to your account by
          row-level security, so other users cannot read it. Traffic is encrypted in transit.
        </p>
      </section>
      <section>
        <h2>Your choices</h2>
        <p>
          You can delete individual runs from your workspace at any time. To remove your account and all associated data,
          contact the project owner.
        </p>
      </section>
    </ProsePage>
  )
}

export function TermsPage() {
  return (
    <ProsePage eyebrow="Research use" title="Terms of research use" updated="December 2026">
      <section>
        <h2>Not a medical device</h2>
        <p>
          CuraMind retrieves and ranks published evidence about coronary artery disease. It does not diagnose, prescribe or
          recommend treatment, and it has not been cleared or approved by any regulator. Its output must not be used for
          clinical decisions.
        </p>
      </section>
      <section>
        <h2>Synthetic cases only</h2>
        <p>Inputs must be synthetic or fully de-identified. You are responsible for what you submit.</p>
      </section>
      <section>
        <h2>Check the source</h2>
        <p>
          Every result links to its original publication. Summaries and rankings can be incomplete or wrong; always read the
          cited source before relying on a finding.
        </p>
      </section>
      <section>
        <h2>Availability</h2>
        <p>This is a pilot. Features may change, and the service may be unavailable or reset without notice.</p>
      </section>
    </ProsePage>
  )
}

export function NotFoundPage() {
  return (
    <MarketingLayout>
      <section className="mx-auto flex max-w-[760px] flex-col items-start px-5 py-24 sm:px-10">
        <p className="text-[13px] font-semibold uppercase tracking-[0.14em] text-teal-700">404</p>
        <h1 className="mt-3 font-serif text-[40px] font-semibold tracking-tight text-navy-950">Page not found</h1>
        <p className="mt-3 text-muted">The page you are looking for does not exist or has moved.</p>
        <div className="mt-8 flex gap-3">
          <Link to="/" className="inline-flex min-h-11 items-center rounded-[10px] bg-teal-700 px-5 font-semibold text-white hover:bg-teal-800">
            Back to home
          </Link>
          <Link to="/app" className="inline-flex min-h-11 items-center rounded-[10px] px-4 font-semibold text-navy-950 hover:bg-subtle">
            Open workspace
          </Link>
        </div>
      </section>
    </MarketingLayout>
  )
}
