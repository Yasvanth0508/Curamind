import { Menu, X } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { useMe } from '../api/hooks'
import { Logo } from '../components/brand/Logo'
import { Drawer } from '../components/ui/Dialog'

const NAV = [
  { href: '/#how-it-works', label: 'How it works' },
  { href: '/#evidence', label: 'Evidence' },
  { href: '/#privacy', label: 'Privacy' },
  { href: '/terms', label: 'Research use' },
]

const primaryButton =
  'inline-flex min-h-11 items-center justify-center gap-2 rounded-[10px] bg-teal-700 px-5 text-[15px] font-semibold text-white shadow-[0_6px_16px_-6px_rgb(11_98_94/0.55)] transition-colors hover:bg-teal-800'

function AccountActions({ compact = false }: { compact?: boolean }) {
  const me = useMe()
  if (me.data) {
    return <Link to="/app" className={primaryButton}>Open workspace</Link>
  }
  return (
    <div className={`flex items-center ${compact ? 'flex-col items-stretch gap-3' : 'gap-2'}`}>
      <Link to="/login" className="inline-flex min-h-11 items-center justify-center rounded-[10px] px-4 text-[15px] font-semibold text-navy-950 hover:bg-subtle">
        Sign in
      </Link>
      <Link to="/signup" className={primaryButton}>Get started</Link>
    </div>
  )
}

function Header() {
  const [open, setOpen] = useState(false)
  const location = useLocation()
  useEffect(() => setOpen(false), [location.pathname, location.hash])
  return (
    <header className="sticky top-0 z-30 border-b border-border/70 bg-porcelain/85 backdrop-blur-md">
      <div className="mx-auto flex h-[72px] max-w-[1240px] items-center gap-10 px-5 sm:px-10">
        <Logo />
        <nav aria-label="Main" className="hidden gap-7 text-[15px] font-medium text-slate-700 lg:flex">
          {NAV.map((item) => (
            <a key={item.href} href={item.href} className="rounded py-2 hover:text-navy-950">{item.label}</a>
          ))}
        </nav>
        <div className="ml-auto hidden lg:block"><AccountActions /></div>
        <button onClick={() => setOpen(true)} aria-label="Open menu"
          className="ml-auto grid min-h-11 min-w-11 place-items-center rounded-lg text-navy-950 hover:bg-subtle lg:hidden">
          <Menu size={22} />
        </button>
      </div>
      <Drawer open={open} onClose={() => setOpen(false)} label="Menu">
        <div className="flex h-[72px] items-center justify-between px-5">
          <Logo />
          <button onClick={() => setOpen(false)} aria-label="Close menu" className="grid min-h-11 min-w-11 place-items-center rounded-lg hover:bg-subtle">
            <X size={20} />
          </button>
        </div>
        <nav aria-label="Main" className="flex flex-col px-3">
          {NAV.map((item) => (
            <a key={item.href} href={item.href} onClick={() => setOpen(false)} className="flex min-h-12 items-center rounded-lg px-3 font-medium hover:bg-subtle">
              {item.label}
            </a>
          ))}
        </nav>
        <div className="p-5"><AccountActions compact /></div>
      </Drawer>
    </header>
  )
}

function Footer() {
  return (
    <footer className="border-t border-border">
      <div className="mx-auto flex max-w-[1240px] flex-col gap-8 px-5 py-12 text-[13px] text-muted sm:px-10 lg:flex-row lg:items-start">
        <Logo />
        <p className="max-w-xl leading-relaxed">
          Research prototype. Not a medical device. Photo: Antoni Shkraba / Pexels.
        </p>
        <nav aria-label="Footer" className="flex gap-6 lg:ml-auto">
          <Link to="/privacy" className="hover:text-navy-950">Privacy</Link>
          <Link to="/terms" className="hover:text-navy-950">Terms of research use</Link>
          <Link to="/login" className="hover:text-navy-950">Sign in</Link>
        </nav>
      </div>
    </footer>
  )
}

/** Public pages: marketing header, content, footer. */
export function MarketingLayout({ children }: { children: ReactNode }) {
  const location = useLocation()
  // Scroll to in-page sections (e.g. /#privacy) after navigation.
  useEffect(() => {
    if (!location.hash) return
    document.getElementById(location.hash.slice(1))?.scrollIntoView()
  }, [location.hash])
  return (
    <div className="min-h-screen bg-porcelain">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-white focus:p-2">
        Skip to content
      </a>
      <Header />
      <main id="main">{children}</main>
      <Footer />
    </div>
  )
}
