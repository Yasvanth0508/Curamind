import { ArrowRight, BookOpen, Check, Clock, Lock, MessageSquareText, Search, ShieldCheck, UserRoundCheck } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { useMe } from '../api/hooks'
import clinician480 from '../assets/landing/clinician-480.webp'
import clinician720 from '../assets/landing/clinician-720.webp'
import clinician960 from '../assets/landing/clinician-960.webp'
import { MarketingLayout } from './MarketingLayout'

const container = 'mx-auto max-w-[1240px] px-5 sm:px-10'
const primary =
  'inline-flex min-h-[52px] items-center justify-center gap-2 rounded-[10px] bg-teal-700 px-6 text-[15.5px] font-semibold text-white shadow-[0_6px_16px_-6px_rgb(11_98_94/0.55)] transition-colors hover:bg-teal-800'
const secondary =
  'inline-flex min-h-[52px] items-center justify-center rounded-[10px] border border-border-strong bg-white px-6 text-[15.5px] font-semibold text-navy-950 transition-colors hover:bg-subtle'

const METRICS = [
  { value: '30', label: 'publications' },
  { value: '1,408', label: 'passages' },
  { value: '3', label: 'search methods' },
  { value: '100%', label: 'cited with DOI' },
]

function Kicker({ children, tone = 'teal' }: { children: ReactNode; tone?: 'teal' | 'gold' }) {
  return (
    <p className={`text-[13px] font-bold uppercase tracking-[0.12em] ${tone === 'gold' ? 'text-gold-300' : 'text-teal-700'}`}>{children}</p>
  )
}

function Hero() {
  const me = useMe()
  const signedIn = !!me.data
  return (
    // Exactly one screen on desktop: viewport height minus the 72 px sticky header (svh avoids mobile toolbar jumps).
    // Type and spacing scale with screen height (vh) so the content always fits; phones stack and scroll as usual.
    <section aria-labelledby="hero-title"
      className="flex min-h-[calc(100svh-72px)] flex-col overflow-hidden border-b border-border lg:h-[calc(100svh-72px)] lg:min-h-[520px]">
      <div className={`${container} grid w-full flex-1 items-center gap-10 pt-12 lg:min-h-0 lg:grid-cols-[1.1fr_0.9fr] lg:gap-12 lg:pt-0`}>
        <div className="cm-rise pb-4 lg:pb-[3vh]">
          <span className="inline-flex items-center gap-2 rounded-full border border-border bg-white py-1.5 pl-2 pr-3 text-[13px] font-semibold text-teal-800 shadow-card">
            <span aria-hidden="true" className="grid h-[18px] w-[18px] place-items-center rounded-full bg-teal-100">
              <span className="h-[7px] w-[7px] rounded-full bg-teal-600" />
            </span>
            Evidence retrieval for coronary care
          </span>
          <h1 id="hero-title" className="mt-6 font-serif text-[42px] font-semibold leading-[1.06] tracking-[-0.022em] text-navy-950 sm:text-[52px] lg:mt-[2.6vh] lg:text-[clamp(34px,min(6vh,4.1vw),60px)]">
            Clinical evidence, <em className="text-teal-700">ranked</em> and cited in seconds.
          </h1>
          <p className="mt-6 max-w-[560px] text-[18px] leading-relaxed text-slate-700 lg:mt-[2.2vh] lg:text-[clamp(15px,2.1vh,18px)]">
            Search curated cardiology guidelines and trials. Every passage is ranked, explained and linked to its source.
          </p>
          <div className="mt-9 flex flex-wrap gap-3.5 lg:mt-[3.2vh]">
            <Link to={signedIn ? '/app' : '/signup'} className={primary}>
              {signedIn ? 'Open workspace' : 'Start searching'} <ArrowRight size={17} aria-hidden="true" />
            </Link>
            <a href="#how-it-works" className={secondary}>See how it works</a>
          </div>
          <dl className="mt-10 grid grid-cols-2 gap-6 border-t border-border pt-7 sm:grid-cols-4 lg:mt-[3.4vh] lg:pt-[2.6vh]">
            {METRICS.map((m) => (
              <div key={m.label}>
                <dt className="sr-only">{m.label}</dt>
                <dd className="font-serif text-[28px] font-semibold tracking-[-0.01em] text-navy-950 lg:text-[clamp(22px,3.2vh,28px)]">{m.value}</dd>
                <dd className="text-[13px] text-muted">{m.label}</dd>
              </div>
            ))}
          </dl>
        </div>
        {/* The clinician only: transparent cut-out, no frame, background, cards or text over her. */}
        <div className="flex h-[440px] items-end justify-center self-end sm:h-[560px] lg:h-[min(700px,calc(100svh-72px-4vh))]">
          <img
            src={clinician720}
            srcSet={`${clinician480} 480w, ${clinician720} 720w, ${clinician960} 960w`}
            sizes="(min-width: 1024px) 376px, (min-width: 640px) 301px, 236px"
            width={720}
            height={1341}
            fetchPriority="high"
            alt="Smiling female doctor in a white coat with a stethoscope"
            className="block h-full w-auto max-w-full object-contain object-bottom"
          />
        </div>
      </div>
    </section>
  )
}

const STEPS = [
  { icon: MessageSquareText, title: 'Ask a clinical question',
    body: 'Plain language, with optional case context.' },
  { icon: Search, title: 'Three retrieval methods',
    body: 'Semantic, lexical and knowledge-graph search in parallel.' },
  { icon: ShieldCheck, title: 'Verify every passage',
    body: 'Full text, source, DOI and why it ranked.' },
]

function HowItWorks() {
  return (
    <section id="how-it-works" aria-labelledby="how-title" className="scroll-mt-20 border-b border-border bg-white py-20 lg:py-24">
      <div className={container}>
        <Kicker>How it works</Kicker>
        <h2 id="how-title" className="mt-3 font-serif text-[34px] font-semibold leading-tight tracking-[-0.018em] lg:text-[42px]">
          From question to traceable evidence
        </h2>
        <ol className="mt-12 grid gap-6 md:grid-cols-3">
          {STEPS.map((step, i) => (
            <li key={step.title} className="rounded-[18px] border border-border bg-white p-7 shadow-card">
              <div className="flex items-start justify-between">
                <span className="grid h-11 w-11 place-items-center rounded-xl bg-teal-50 text-teal-700"><step.icon size={22} aria-hidden="true" /></span>
                <span className="font-serif text-sm text-muted">0{i + 1}</span>
              </div>
              <h3 className="mt-5 text-[18px] font-semibold tracking-tight">{step.title}</h3>
              <p className="mt-2 text-[15px] leading-relaxed text-slate-700">{step.body}</p>
            </li>
          ))}
        </ol>
      </div>
    </section>
  )
}

const CHECKS = [
  ['Whole sentences.', 'Qualifiers are never cut.'],
  ['Transparent ranking.', 'Every factor and weight shown.'],
  ['Consensus labelled.', 'Kept apart from formal guidelines.'],
  ['Save and export.', 'CSV or JSON, in on-screen order.'],
]

function Evidence() {
  return (
    <section id="evidence" aria-labelledby="evidence-title" className="scroll-mt-20 py-20 lg:py-24">
      <div className={`${container} grid items-center gap-14 lg:grid-cols-[1.1fr_0.9fr]`}>
        {/* Minimal, editorial citation: one ranked passage and its source; no mock UI chrome. */}
        <figure className="rounded-[20px] border border-border bg-white px-8 py-9 shadow-card sm:px-11 sm:py-11">
          <div className="flex items-baseline gap-4">
            <span className="font-serif text-[40px] font-semibold leading-none text-teal-700">01</span>
            <span className="text-[12px] font-semibold uppercase tracking-[0.14em] text-muted">Clinical guideline · 2025</span>
          </div>
          <blockquote className="mt-7 font-serif text-[21px] leading-[1.6] text-navy-950 sm:text-[23px]">
            “…the drug-eluting stent was shown to be noninferior in terms of safety and efficacy at 1‑year follow-up.”
          </blockquote>
          <figcaption className="mt-8 border-t border-border pt-5 text-[14px] leading-relaxed">
            <span className="block font-semibold text-navy-950">Guideline for Chronic Coronary Syndrome</span>
            <span className="text-muted">Section 21.1 · Original source and DOI linked</span>
          </figcaption>
        </figure>
        <div>
          <Kicker>Evidence you can trace</Kicker>
          <h2 id="evidence-title" className="mt-3 font-serif text-[34px] font-semibold leading-tight tracking-[-0.018em] lg:text-[42px]">
            Ranked for relevance. Never a black box.
          </h2>
          <ul className="mt-7 grid gap-4">
            {CHECKS.map(([title, body]) => (
              <li key={title} className="flex gap-3 text-[15.5px] leading-relaxed text-slate-700">
                <Check size={22} className="mt-0.5 shrink-0 text-teal-600" aria-hidden="true" />
                <span><b className="font-semibold text-navy-950">{title}</b> {body}</span>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </section>
  )
}

const TRUST = [
  { icon: Lock, title: 'Private by default', body: 'Only you can see your searches.' },
  { icon: UserRoundCheck, title: 'Synthetic cases only', body: 'Identifiers are rejected.' },
  { icon: Clock, title: 'Short retention', body: '24 hours, or 30 days if saved.' },
  { icon: BookOpen, title: 'Curated corpus', body: '30 peer-reviewed CAD publications.' },
]

function Privacy() {
  return (
    <section id="privacy" aria-labelledby="privacy-title" className="scroll-mt-20 bg-navy-950 py-20 text-white lg:py-24">
      <div className={container}>
        <Kicker tone="gold">Privacy &amp; responsible use</Kicker>
        <h2 id="privacy-title" className="mt-3 font-serif text-[34px] font-semibold leading-tight tracking-[-0.018em] lg:text-[42px]">
          Designed for research rigour
        </h2>
        <p className="mt-3.5 max-w-[640px] text-[17px] leading-relaxed text-[#B7C6D3]">
          Retrieves published evidence. Does not diagnose or prescribe.
        </p>
        <ul className="mt-11 grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
          {TRUST.map((item) => (
            <li key={item.title} className="rounded-2xl bg-navy-900 p-6">
              <item.icon size={24} className="text-gold-300" aria-hidden="true" />
              <h3 className="mt-3.5 text-base font-semibold text-white">{item.title}</h3>
              <p className="mt-1.5 text-sm leading-relaxed text-[#B7C6D3]">{item.body}</p>
            </li>
          ))}
        </ul>
      </div>
    </section>
  )
}

function CallToAction() {
  const me = useMe()
  return (
    <section aria-labelledby="cta-title" className="py-20 lg:py-24">
      <div className={container}>
        <div className="flex flex-col gap-8 rounded-[28px] bg-gradient-to-r from-teal-800 to-navy-900 p-10 text-white shadow-lift lg:flex-row lg:items-center lg:p-14">
          <div className="flex-1">
            <h2 id="cta-title" className="font-serif text-[30px] font-semibold leading-tight lg:text-[36px]">Start with a question.</h2>
            <p className="mt-2.5 text-base text-[#CFE3E1]">Free for research use.</p>
          </div>
          <Link to={me.data ? '/app' : '/signup'}
            className="inline-flex min-h-[52px] items-center justify-center gap-2 rounded-[10px] bg-white px-6 text-[15.5px] font-semibold text-navy-950 hover:bg-teal-50">
            {me.data ? 'Open workspace' : 'Create your account'} <ArrowRight size={17} aria-hidden="true" />
          </Link>
        </div>
      </div>
    </section>
  )
}

export function LandingPage() {
  return (
    <MarketingLayout>
      <Hero />
      <HowItWorks />
      <Evidence />
      <Privacy />
      <CallToAction />
    </MarketingLayout>
  )
}
