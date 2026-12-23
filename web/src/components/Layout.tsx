import { useQuery } from '@tanstack/react-query'
import {
  Bookmark, LogOut, Menu, PanelLeftClose, PanelLeftOpen, Search, Settings, Star, UserPlus, Users, X,
} from 'lucide-react'
import { Suspense, useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { Link, NavLink, Navigate, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { ApiError, type Me } from '../api/client'
import { EXPIRED_KEY, useLive, useLogout, useMe, usePatients } from '../api/hooks'
import { Logo, LogoMark } from './brand/Logo'
import { ResultSkeleton } from './Loading'
import { Button } from './ui/Button'
import { Notice } from './ui/Badge'
import { Drawer } from './ui/Dialog'
import { Spinner } from './ui/Spinner'

const NAV = [
  { to: '/app', label: 'Patients', icon: Users, end: true },
  { to: '/app/search', label: 'Quick search', icon: Search, end: false },
  { to: '/app/saved', label: 'Saved searches', icon: Star },
  { to: '/app/bookmarks', label: 'Bookmarks', icon: Bookmark },
  { to: '/app/settings', label: 'Settings', icon: Settings },
]

const PAGE_TITLES: [RegExp, string][] = [
  [/^\/app\/?$/, 'Patients'],
  [/^\/app\/patients\/new/, 'New patient'],
  [/^\/app\/patients\/[^/]+\/sessions\//, 'Session'],
  [/^\/app\/patients\//, 'Patient'],
  [/^\/app\/search/, 'Quick search'],
  [/^\/app\/runs\//, 'Search results'],
  [/^\/app\/saved/, 'Saved searches'],
  [/^\/app\/bookmarks/, 'Bookmarks'],
  [/^\/app\/settings/, 'Settings'],
  [/^\/app\/status/, 'System status'],
  [/^\/app\/design/, 'Design system'],
]
const pageTitle = (path: string) => PAGE_TITLES.find(([re]) => re.test(path))?.[1] ?? 'Workspace'

const COLLAPSE_KEY = 'cm.sidebar.collapsed'

function useOnline() {
  const [online, setOnline] = useState(() => navigator.onLine)
  useEffect(() => {
    const up = () => setOnline(true)
    const down = () => setOnline(false)
    window.addEventListener('online', up)
    window.addEventListener('offline', down)
    return () => {
      window.removeEventListener('online', up)
      window.removeEventListener('offline', down)
    }
  }, [])
  return online
}

function useCollapsed(): [boolean, () => void] {
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem(COLLAPSE_KEY) === '1')
  const toggle = () => {
    setCollapsed((value) => {
      localStorage.setItem(COLLAPSE_KEY, value ? '0' : '1')
      return !value
    })
  }
  return [collapsed, toggle]
}

const navItemClass = (active: boolean, collapsed: boolean) =>
  `flex min-h-11 items-center gap-3 rounded-[10px] text-[14.5px] font-medium transition-colors ${collapsed ? 'justify-center px-0' : 'px-3'} ${
    active ? 'bg-white/10 text-white' : 'text-[#B7C6D3] hover:bg-white/5 hover:text-white'}`

/** Most recently active patients, linked to their overview. */
function RecentPatients({ onNavigate }: { onNavigate?: () => void }) {
  const patients = usePatients()
  const items = patients.data?.items.slice(0, 6) ?? []
  if (!items.length) return null
  return (
    <div className="mt-6">
      <p className="px-3 text-[11.5px] font-bold uppercase tracking-[0.12em] text-[#7F93A6]">Recent patients</p>
      <ul className="mt-2 space-y-0.5">
        {items.map((patient) => (
          <li key={patient.patient_id}>
            <NavLink to={`/app/patients/${patient.patient_id}`} onClick={onNavigate} title={patient.label}
              className={({ isActive }) => `flex min-h-10 items-center gap-2.5 rounded-lg px-3 text-[13.5px] ${
                isActive ? 'bg-white/10 text-white' : 'text-[#B7C6D3] hover:bg-white/5 hover:text-white'}`}>
              <span aria-hidden="true" className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-white/10 text-[10px] font-semibold">
                {patient.label.trim().charAt(0).toUpperCase()}
              </span>
              <span className="truncate">{patient.label}</span>
            </NavLink>
          </li>
        ))}
      </ul>
    </div>
  )
}

function SidebarContent({ collapsed = false, onNavigate, onToggle }: { collapsed?: boolean; onNavigate?: () => void; onToggle?: () => void }) {
  return (
    <div className="cm-dark flex h-full flex-col bg-navy-950 text-white">
      <div className={`flex shrink-0 items-center ${collapsed ? 'h-auto flex-col gap-2 pt-4' : 'h-16 justify-between pl-5 pr-3'}`}>
        {collapsed ? <Link to="/app" aria-label="CuraMind workspace" className="rounded-lg"><LogoMark size={32} tone="dark" /></Link> : <Logo to="/app" tone="dark" />}
        {onToggle && (
          <button onClick={onToggle} aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'} aria-expanded={!collapsed}
            title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            className="grid h-9 w-9 place-items-center rounded-lg text-[#B7C6D3] hover:bg-white/10 hover:text-white">
            {collapsed ? <PanelLeftOpen size={18} aria-hidden="true" /> : <PanelLeftClose size={18} aria-hidden="true" />}
          </button>
        )}
      </div>
      <div className={`flex min-h-0 flex-1 flex-col overflow-y-auto pb-4 ${collapsed ? 'px-3' : 'px-4'}`}>
        <NavLink to="/app/patients/new" onClick={onNavigate} aria-label={collapsed ? 'New patient' : undefined} title={collapsed ? 'New patient' : undefined}
          className={`mt-2 flex min-h-11 items-center gap-2.5 rounded-[10px] bg-teal-700 text-[14.5px] font-semibold text-white shadow-[0_6px_16px_-8px_rgb(95_211_199/0.6)] hover:bg-teal-600 ${collapsed ? 'justify-center' : 'px-3.5'}`}>
          <UserPlus size={18} aria-hidden="true" />
          {!collapsed && 'New patient'}
        </NavLink>
        <nav aria-label="Workspace" className="mt-5 flex flex-col gap-1">
          {NAV.map((item) => (
            <NavLink key={item.to} to={item.to} end={item.end ?? false} onClick={onNavigate}
              aria-label={collapsed ? item.label : undefined} title={collapsed ? item.label : undefined}
              className={({ isActive }) => navItemClass(isActive, collapsed)}>
              <item.icon size={18} aria-hidden="true" className="shrink-0" />
              {!collapsed && item.label}
            </NavLink>
          ))}
        </nav>
        {!collapsed && <RecentPatients onNavigate={onNavigate} />}
        {!collapsed && <p className="mt-auto px-3 pt-6 text-xs text-[#7F93A6]">Research use only</p>}
      </div>
    </div>
  )
}

function ApiIndicator() {
  const live = useLive()
  const label = live.isSuccess ? 'API connected' : live.isError ? 'API offline' : 'Connecting…'
  return (
    <Link to="/app/status" title="System status" className="hidden min-h-10 items-center gap-2 rounded-lg px-2 text-xs text-muted hover:bg-subtle sm:flex">
      <span aria-hidden="true" className={`h-2 w-2 rounded-full ${live.isSuccess ? 'bg-success' : live.isError ? 'bg-danger' : 'bg-border-strong'}`} />
      <span role="status" className="sr-only xl:not-sr-only">{label}</span>
    </Link>
  )
}

/** Ctrl/⌘ K or the top-bar field: type a question, then continue in the search composer. */
function QuickAsk() {
  const [open, setOpen] = useState(false)
  const [text, setText] = useState('')
  const dialog = useRef<HTMLDialogElement>(null)
  const navigate = useNavigate()
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        setOpen(true)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
  useEffect(() => {
    const node = dialog.current
    if (!node) return
    if (open && !node.open) node.showModal()
    if (!open && node.open) node.close()
  }, [open])
  const submit = (event: FormEvent) => {
    event.preventDefault()
    const question = text.trim()
    if (!question) return
    setOpen(false)
    setText('')
    navigate('/app/search', { state: { question } })
  }
  return (
    <>
      <button onClick={() => setOpen(true)}
        className="hidden min-h-10 w-full max-w-[420px] items-center gap-2.5 rounded-[10px] border border-border bg-subtle px-3 text-left text-sm text-muted hover:border-border-strong md:flex">
        <Search size={16} aria-hidden="true" />
        <span className="flex-1">Ask a clinical question…</span>
        <kbd className="rounded border border-border-strong bg-white px-1.5 py-0.5 font-sans text-[11px] text-muted">Ctrl K</kbd>
      </button>
      <dialog ref={dialog} onClose={() => setOpen(false)} aria-label="Quick ask"
        onClick={(event) => { if (event.target === dialog.current) setOpen(false) }}
        className="mx-auto mt-[12vh] w-[min(40rem,calc(100vw-2rem))] rounded-2xl border border-border bg-white p-0 text-navy-950 shadow-lift">
        <form onSubmit={submit} className="flex items-center gap-3 rounded-t-2xl px-4 focus-within:shadow-[inset_0_-2px_0_var(--color-teal-600)]">
          <Search size={20} aria-hidden="true" className="shrink-0 text-muted" />
          <label htmlFor="quick-ask" className="sr-only">Clinical question</label>
          <input id="quick-ask" autoFocus value={text} onChange={(event) => setText(event.target.value)} maxLength={2000}
            placeholder="Ask a coronary artery disease evidence question…"
            className="min-h-16 flex-1 bg-transparent font-serif text-[18px] placeholder:text-muted/70 focus:outline-none" />
          <kbd className="hidden rounded border border-border-strong px-1.5 py-0.5 text-[11px] text-muted sm:inline">Enter</kbd>
        </form>
        <p className="border-t border-border px-4 py-2.5 text-xs text-muted">Opens Quick search. For a patient, ask inside their session.</p>
      </dialog>
    </>
  )
}

function AccountMenu({ me }: { me: Me }) {
  const [open, setOpen] = useState(false)
  const logout = useLogout()
  const root = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const close = (event: MouseEvent | KeyboardEvent) => {
      if (event instanceof KeyboardEvent ? event.key === 'Escape' : !root.current?.contains(event.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', close)
    document.addEventListener('keydown', close)
    return () => {
      document.removeEventListener('mousedown', close)
      document.removeEventListener('keydown', close)
    }
  }, [open])
  const initial = (me.display_name ?? me.email ?? '?').trim().charAt(0).toUpperCase()
  return (
    <div ref={root} className="relative">
      <button onClick={() => setOpen(!open)} aria-expanded={open} aria-haspopup="menu"
        className="flex min-h-11 items-center gap-2 rounded-[10px] px-1.5 hover:bg-subtle">
        <span aria-hidden="true" className="grid h-8 w-8 place-items-center rounded-full bg-navy-950 text-sm font-semibold text-white">{initial}</span>
        <span className="sr-only">Account menu</span>
      </button>
      {open && (
        <div role="menu" className="cm-fade-in absolute right-0 z-30 mt-2 w-72 rounded-xl border border-border bg-white p-2 shadow-float">
          <div className="px-3 py-2.5">
            <p className="text-xs text-muted">Signed in as</p>
            <p className="truncate text-sm font-semibold text-navy-950">{me.email}</p>
          </div>
          <div className="my-1 h-px bg-border" />
          <NavLink role="menuitem" to="/app/settings" onClick={() => setOpen(false)}
            className="flex min-h-11 items-center gap-2.5 rounded-lg px-3 text-sm hover:bg-subtle">
            <Settings size={16} aria-hidden="true" className="text-muted" /> Settings
          </NavLink>
          <button role="menuitem" onClick={() => logout.mutate()} disabled={logout.isPending}
            className="flex min-h-11 w-full items-center gap-2.5 rounded-lg px-3 text-left text-sm hover:bg-subtle disabled:opacity-60">
            {logout.isPending ? <Spinner className="h-4 w-4" /> : <LogOut size={16} aria-hidden="true" className="text-muted" />}
            {logout.isPending ? 'Signing out…' : 'Sign out'}
          </button>
        </div>
      )}
    </div>
  )
}

function Shell({ me, children }: { me?: Me; children: ReactNode }) {
  const [drawer, setDrawer] = useState(false)
  const [collapsed, toggleCollapsed] = useCollapsed()
  const online = useOnline()
  const location = useLocation()
  useEffect(() => setDrawer(false), [location.pathname])
  const title = pageTitle(location.pathname)
  return (
    <div className={`min-h-screen bg-porcelain md:grid ${collapsed ? 'md:grid-cols-[72px_1fr]' : 'md:grid-cols-[248px_1fr]'}`}>
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-white focus:p-2">
        Skip to content
      </a>
      <aside className="hidden md:sticky md:top-0 md:block md:h-screen">
        {me ? <SidebarContent collapsed={collapsed} onToggle={toggleCollapsed} /> : <div className="h-full bg-navy-950" />}
      </aside>
      <Drawer open={drawer} onClose={() => setDrawer(false)} label="Navigation">
        <div className="relative h-full">
          <button onClick={() => setDrawer(false)} aria-label="Close navigation"
            className="absolute right-3 top-3 z-10 grid min-h-10 min-w-10 place-items-center rounded-lg text-[#B7C6D3] hover:bg-white/10">
            <X size={20} aria-hidden="true" />
          </button>
          {me && <SidebarContent onNavigate={() => setDrawer(false)} />}
        </div>
      </Drawer>
      <div className="flex min-w-0 flex-col">
        <header className="sticky top-0 z-20 flex h-16 items-center gap-3 border-b border-border bg-white/90 px-4 backdrop-blur-md md:px-8">
          <button onClick={() => setDrawer(true)} aria-label="Open navigation"
            className="grid min-h-11 min-w-11 place-items-center rounded-lg text-navy-950 hover:bg-subtle md:hidden">
            <Menu size={22} aria-hidden="true" />
          </button>
          <nav aria-label="Breadcrumb" className="min-w-0 shrink-0 text-sm">
            <ol className="flex items-center gap-2">
              <li className="hidden text-muted sm:block">Workspace</li>
              <li aria-hidden="true" className="hidden text-border-strong sm:block">/</li>
              <li aria-current="page" className="truncate font-semibold text-navy-950">{title}</li>
            </ol>
          </nav>
          <div className="flex flex-1 justify-center px-4">{me && <QuickAsk />}</div>
          <div className="flex items-center gap-2">
            <ApiIndicator />
            {me && <AccountMenu me={me} />}
          </div>
        </header>
        {!online && (
          <div className="border-b border-warn/30 bg-warn-soft px-4 py-2 text-sm text-warn md:px-8" role="status">
            You are offline. Searches already running continue on the server; reconnect to see progress.
          </div>
        )}
        {/* Same left edge as the breadcrumb (px-4 / md:px-8); pages set their own max width. */}
        <main id="main" className="w-full flex-1 px-4 py-6 md:px-8 md:py-8">{children}</main>
      </div>
    </div>
  )
}

/** Protected workspace: verifies the session before anything private renders. */
export function Layout() {
  const me = useMe()
  const expired = useQuery({ queryKey: EXPIRED_KEY, queryFn: () => false, staleTime: Infinity, initialData: false })
  const location = useLocation()

  if (me.isPending) {
    return (
      <Shell>
        <div aria-busy="true" className="space-y-4">
          <p className="flex items-center gap-2 text-sm text-muted" role="status"><Spinner /> Checking your session…</p>
          <ResultSkeleton /><ResultSkeleton />
        </div>
      </Shell>
    )
  }
  if (me.isError) {
    const offline = me.error instanceof ApiError && me.error.status === 0
    return (
      <Shell>
        <Notice tone="danger" title={offline ? 'Cannot reach CuraMind.' : 'We could not check your session.'}
          action={<Button variant="secondary" onClick={() => me.refetch()}>Try again</Button>}>
          {me.error.message}
        </Notice>
      </Shell>
    )
  }
  if (!me.data) {
    const next = encodeURIComponent(location.pathname + location.search)
    return <Navigate to={`/login?next=${next}${expired.data ? '&error=session_expired' : ''}`} replace />
  }
  return (
    <Shell me={me.data}>
      <Suspense fallback={<div aria-busy="true" className="space-y-3"><ResultSkeleton /><ResultSkeleton /></div>}>
        <Outlet />
      </Suspense>
    </Shell>
  )
}
