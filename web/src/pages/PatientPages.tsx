import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, ArrowUp, ChevronRight, MessageSquarePlus, Pencil, Trash2, UserPlus, Users } from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, ApiError, newIdempotencyKey, type Patient, type SessionQuery } from '../api/client'
import { PATIENTS_KEY, usePatient, usePatients, useSession, useSessions } from '../api/hooks'
import {
  ContextPanel, contextChips, contextErrors, EMPTY_CONTEXT, filledGroups, fromPatientContext, serverFieldErrors,
  toPatientContext, type ContextForm,
} from '../components/ContextPanel'
import { ResultSkeleton } from '../components/Loading'
import { Badge, Card, Notice } from '../components/ui/Badge'
import { Button, LinkButton } from '../components/ui/Button'
import { Dialog } from '../components/ui/Dialog'
import { Checkbox, TextInput } from '../components/ui/Fields'
import { Spinner } from '../components/ui/Spinner'
import { useToast } from '../components/ui/Toast'
import { formatDateTime } from '../lib/format'

function Heading({ title, subtitle, action }: { title: string; subtitle?: string; action?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-end gap-4">
      <div className="min-w-0 flex-1">
        <h1 className="font-serif text-[28px] font-semibold tracking-[-0.01em] text-navy-950">{title}</h1>
        {subtitle && <p className="mt-1 text-sm text-muted">{subtitle}</p>}
      </div>
      {action}
    </div>
  )
}

function Chips({ patient, max = 6 }: { patient: Pick<Patient, 'patient_context'>; max?: number }) {
  const chips = contextChips(patient.patient_context)
  if (!chips.length) return <span className="text-xs text-muted">No context yet</span>
  return (
    <span className="flex flex-wrap gap-1.5">
      {chips.slice(0, max).map((chip) => <Badge key={chip}>{chip}</Badge>)}
      {chips.length > max && <Badge>+{chips.length - max}</Badge>}
    </span>
  )
}

// ---------------------------------------------------------------------------- patient list
export function PatientsPage() {
  const patients = usePatients()
  const items = patients.data?.items ?? []
  return (
    <div className="max-w-[960px] space-y-6">
      <Heading title="Patients" subtitle="Enter a case once, then ask as many questions as you need."
        action={<LinkButton to="/app/patients/new"><UserPlus size={16} aria-hidden="true" />New patient</LinkButton>} />
      {patients.isPending ? (
        <div className="space-y-3" aria-busy="true"><ResultSkeleton /><ResultSkeleton /></div>
      ) : patients.isError ? (
        <Notice tone="danger" title="Patients could not be loaded." action={<Button variant="secondary" onClick={() => patients.refetch()}>Try again</Button>}>
          {patients.error.message}
        </Notice>
      ) : items.length === 0 ? (
        <Card className="flex flex-col items-center gap-3 px-6 py-14 text-center">
          <span className="grid h-12 w-12 place-items-center rounded-2xl bg-teal-50 text-teal-700"><Users size={22} aria-hidden="true" /></span>
          <p className="font-semibold text-navy-950">No patients yet</p>
          <p className="max-w-sm text-sm text-muted">Create a synthetic patient case to start asking questions about it.</p>
          <LinkButton to="/app/patients/new" className="mt-2">New patient</LinkButton>
        </Card>
      ) : (
        <ul aria-label="Patients" className="divide-y divide-border overflow-hidden rounded-2xl border border-border bg-white shadow-card">
          {items.map((patient) => (
            <li key={patient.patient_id}>
              <Link to={`/app/patients/${patient.patient_id}`} className="flex items-center gap-4 px-5 py-4 hover:bg-subtle">
                <span aria-hidden="true" className="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-navy-950 text-sm font-semibold text-white">
                  {patient.label.trim().charAt(0).toUpperCase()}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-semibold text-navy-950">{patient.label}</span>
                  <span className="mt-1.5 block"><Chips patient={patient} max={4} /></span>
                </span>
                <span className="hidden shrink-0 text-right text-xs text-muted sm:block">
                  {patient.sessions} session{patient.sessions === 1 ? '' : 's'}<br />{formatDateTime(patient.last_activity_at)}
                </span>
                <ChevronRight size={18} aria-hidden="true" className="shrink-0 text-muted" />
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------- create / edit form
function PatientForm({ initial, initialLabel = '', submitLabel, pendingLabel, onSubmit, pending, error, onCancel, requireConfirm }: {
  initial: ContextForm
  initialLabel?: string
  submitLabel: string
  pendingLabel: string
  onSubmit: (label: string, form: ContextForm) => void
  pending: boolean
  error: unknown
  onCancel?: () => void
  requireConfirm: boolean
}) {
  const [label, setLabel] = useState(initialLabel)
  const [form, setForm] = useState<ContextForm>(initial)
  const [confirmed, setConfirmed] = useState(!requireConfirm)
  const [touched, setTouched] = useState(false)
  const local = contextErrors(form)
  const errors = { ...serverFieldErrors(error), ...local }
  const empty = filledGroups(form).length === 0
  const labelError = touched && !label.trim() ? 'Enter a case label' : undefined

  function submit(event: FormEvent) {
    event.preventDefault()
    setTouched(true)
    if (!label.trim() || empty || !confirmed || Object.keys(local).length || pending) return
    onSubmit(label.trim(), form)
  }

  return (
    <form onSubmit={submit} noValidate className="space-y-5">
      <TextInput label="Case label" value={label} onChange={(e) => setLabel(e.target.value)} maxLength={80}
        placeholder="e.g. 62M, stable angina" hint="Synthetic label only — no names, IDs or dates." error={labelError} />
      <ContextPanel form={form} onChange={setForm} errors={errors} />
      {touched && empty && <p className="text-sm text-danger">Add at least one detail about the patient.</p>}
      {requireConfirm && (
        <Checkbox checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} label="Synthetic case — no real patient data"
          error={touched && !confirmed ? 'Confirm to continue' : undefined} />
      )}
      {error instanceof ApiError && <Notice tone="danger" title={error.message} />}
      <div className="flex gap-2">
        <Button type="submit" loading={pending} loadingLabel={pendingLabel}>{submitLabel}</Button>
        {onCancel && <Button variant="secondary" onClick={onCancel}>Cancel</Button>}
      </div>
    </form>
  )
}

export function NewPatientPage() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const create = useMutation({
    mutationFn: ({ label, form }: { label: string; form: ContextForm }) =>
      api.createPatient({ label, patient_context: toPatientContext(form) ?? {}, synthetic_confirmed: true }),
    onSuccess: (patient) => {
      queryClient.invalidateQueries({ queryKey: PATIENTS_KEY })
      navigate(`/app/patients/${patient.patient_id}`, { replace: true })
    },
  })
  return (
    <div className="max-w-[720px] space-y-6">
      <Heading title="New patient" subtitle="Entered once — every session for this patient uses it." />
      <PatientForm initial={EMPTY_CONTEXT} submitLabel="Create patient" pendingLabel="Creating…" requireConfirm
        pending={create.isPending} error={create.error}
        onSubmit={(label, form) => create.mutate({ label, form })} />
    </div>
  )
}

// ---------------------------------------------------------------------------- patient overview
export function PatientPage() {
  const { patientId = '' } = useParams()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const toast = useToast()
  const patient = usePatient(patientId)
  const sessions = useSessions(patientId)
  const [editing, setEditing] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)

  const update = useMutation({
    mutationFn: ({ label, form }: { label: string; form: ContextForm }) =>
      api.updatePatient(patientId, { label, patient_context: toPatientContext(form) ?? {} }),
    onSuccess: (next) => {
      queryClient.setQueryData(['patients', patientId], next)
      queryClient.invalidateQueries({ queryKey: PATIENTS_KEY })
      setEditing(false)
      toast('Patient updated. New questions use the updated context.', 'brand')
    },
  })
  const newSession = useMutation({
    mutationFn: () => api.createSession(patientId),
    onSuccess: (session) => navigate(`/app/patients/${patientId}/sessions/${session.session_id}`),
  })
  const remove = useMutation({
    mutationFn: () => api.deletePatient(patientId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: PATIENTS_KEY })
      toast('Patient deleted.', 'neutral')
      navigate('/app', { replace: true })
    },
    onError: (e) => toast(e.message, 'danger'),
  })

  if (patient.isPending) return <div className="max-w-[960px] space-y-3" aria-busy="true"><ResultSkeleton /><ResultSkeleton /></div>
  if (patient.isError) {
    return (
      <Notice tone="neutral" title={patient.error instanceof ApiError && patient.error.status === 404 ? 'Patient not found' : patient.error.message}
        action={<LinkButton to="/app">All patients</LinkButton>} />
    )
  }
  const p = patient.data
  const list = sessions.data?.items ?? []
  return (
    <div className="max-w-[960px] space-y-8">
      <div className="flex flex-wrap items-start gap-4">
        <div className="min-w-0 flex-1">
          <p className="text-xs font-semibold uppercase tracking-[0.1em] text-teal-700">Patient</p>
          <h1 className="mt-1 font-serif text-[28px] font-semibold tracking-[-0.01em] text-navy-950">{p.label}</h1>
          <div className="mt-2.5"><Chips patient={p} max={10} /></div>
          <p className="mt-2 text-xs text-muted">Context v{p.context_version} · updated {formatDateTime(p.updated_at)}</p>
        </div>
        {!editing && (
          <div className="flex items-center gap-2">
            <Button variant="secondary" size="sm" onClick={() => setEditing(true)} icon={<Pencil size={15} aria-hidden="true" />}>Edit context</Button>
            <button onClick={() => setConfirmDelete(true)} aria-label="Delete patient" title="Delete patient"
              className="grid h-9 w-9 place-items-center rounded-lg text-muted hover:bg-danger-soft hover:text-danger">
              <Trash2 size={17} aria-hidden="true" />
            </button>
          </div>
        )}
      </div>

      {editing ? (
        <Card className="p-5 sm:p-6">
          <PatientForm initial={fromPatientContext(p.patient_context)} initialLabel={p.label} submitLabel="Save changes"
            pendingLabel="Saving…" requireConfirm={false} pending={update.isPending} error={update.error}
            onCancel={() => setEditing(false)} onSubmit={(label, form) => update.mutate({ label, form })} />
        </Card>
      ) : (
        <section aria-labelledby="sessions-title" className="space-y-4">
          <div className="flex items-center gap-3">
            <h2 id="sessions-title" className="flex-1 text-[17px] font-semibold text-navy-950">Sessions</h2>
            <Button onClick={() => newSession.mutate()} loading={newSession.isPending} loadingLabel="Opening…"
              icon={<MessageSquarePlus size={16} aria-hidden="true" />}>New session</Button>
          </div>
          {sessions.isPending ? (
            <ResultSkeleton />
          ) : list.length === 0 ? (
            <Card className="px-6 py-10 text-center text-sm text-muted">No sessions yet. Start one to ask the first question.</Card>
          ) : (
            <ul aria-label="Sessions" className="divide-y divide-border overflow-hidden rounded-2xl border border-border bg-white shadow-card">
              {list.map((s) => (
                <li key={s.session_id}>
                  <Link to={`/app/patients/${patientId}/sessions/${s.session_id}`} className="flex items-center gap-4 px-5 py-4 hover:bg-subtle">
                    <span className="min-w-0 flex-1">
                      <span className="block truncate font-medium text-navy-950">{s.title ?? 'Untitled session'}</span>
                      <span className="mt-1 block text-xs text-muted">{s.queries} question{s.queries === 1 ? '' : 's'} · {formatDateTime(s.updated_at)}</span>
                    </span>
                    <ChevronRight size={18} aria-hidden="true" className="text-muted" />
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      <Dialog open={confirmDelete} onClose={() => setConfirmDelete(false)} title="Delete this patient?"
        description={<>“{p.label}”, its sessions and their results will be removed.</>}
        actions={<>
          <Button variant="secondary" onClick={() => setConfirmDelete(false)}>Keep</Button>
          <Button variant="danger" loading={remove.isPending} onClick={() => remove.mutate()}>Delete</Button>
        </>} />
    </div>
  )
}

// ---------------------------------------------------------------------------- session (chat)
const ACTIVE = new Set(['queued', 'running'])

function Answer({ query, currentVersion }: { query: SessionQuery; currentVersion: number }) {
  const expired = new Date(query.expires_at).getTime() <= Date.now()
  const outdated = query.context_version != null && query.context_version < currentVersion
  return (
    <div className="rounded-2xl border border-border bg-white p-5 shadow-card">
      {ACTIVE.has(query.state) ? (
        <p className="flex items-center gap-2.5 text-sm text-muted" role="status"><Spinner /> Searching the evidence…</p>
      ) : expired ? (
        <p className="text-sm text-muted">This answer has expired.</p>
      ) : query.state === 'failed' ? (
        <p className="text-sm text-danger">{query.error?.message ?? 'The search failed.'}</p>
      ) : query.state === 'cancelled' ? (
        <p className="text-sm text-muted">Cancelled.</p>
      ) : query.state === 'empty' || !query.preview?.length ? (
        <p className="text-sm text-muted">No matching evidence. Try broader wording.</p>
      ) : (
        <>
          <p className="text-sm font-semibold text-navy-950">{query.total_results} ranked passages</p>
          <ol className="mt-3 space-y-2.5">
            {(query.preview ?? []).map((item) => (
              <li key={item.chunk_id} className="flex gap-3 text-sm">
                <span className="w-6 shrink-0 font-serif font-semibold text-teal-700">{String(item.rank).padStart(2, '0')}</span>
                <span className="min-w-0">
                  <Link to={`/app/runs/${query.run_id}?evidence=${encodeURIComponent(item.chunk_id)}`}
                    className="font-medium text-navy-950 hover:text-teal-700 hover:underline">{item.title ?? item.chunk_id}</Link>
                  <span className="block text-xs text-muted">{[item.publication_year, item.document_type].filter(Boolean).join(' · ')}</span>
                </span>
              </li>
            ))}
          </ol>
        </>
      )}
      <div className="mt-4 flex flex-wrap items-center gap-3 border-t border-border pt-3 text-xs text-muted">
        <span>{formatDateTime(query.created_at)}</span>
        {outdated && <Badge tone="warn">Earlier context (v{query.context_version})</Badge>}
        {!expired && !ACTIVE.has(query.state) && (
          <Link to={`/app/runs/${query.run_id}`} className="ml-auto inline-flex items-center gap-1 font-semibold text-teal-700 hover:underline">
            Open results <ArrowRight size={14} aria-hidden="true" />
          </Link>
        )}
      </div>
    </div>
  )
}

export function SessionPage() {
  const { patientId = '', sessionId = '' } = useParams()
  const queryClient = useQueryClient()
  const session = useSession(sessionId)
  const [question, setQuestion] = useState('')
  const key = useRef<{ text: string; key: string } | null>(null)
  const bottom = useRef<HTMLDivElement>(null)
  const count = session.data?.items.length ?? 0

  useEffect(() => {
    bottom.current?.scrollIntoView({ block: 'end' })
  }, [count])

  const ask = useMutation({
    mutationFn: (text: string) => {
      if (key.current?.text !== text) key.current = { text, key: newIdempotencyKey() }
      return api.createRun({ question: text, synthetic_confirmed: true, top_k: 10, session_id: sessionId }, key.current.key)
    },
    onSuccess: () => {
      setQuestion('')
      key.current = null
      queryClient.invalidateQueries({ queryKey: ['sessions', sessionId] })
      queryClient.invalidateQueries({ queryKey: ['patients', patientId, 'sessions'] })
    },
  })

  const submit = (event?: FormEvent) => {
    event?.preventDefault()
    const text = question.trim()
    if (text && !ask.isPending) ask.mutate(text)
  }
  const onKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      submit()
    }
  }

  if (session.isPending) return <div className="max-w-[820px] space-y-3" aria-busy="true"><ResultSkeleton /><ResultSkeleton /></div>
  if (session.isError) {
    return (
      <Notice tone="neutral" title={session.error instanceof ApiError && session.error.status === 404 ? 'Session not found' : session.error.message}
        action={<LinkButton to={`/app/patients/${patientId}`}>Back to patient</LinkButton>} />
    )
  }
  const data = session.data
  const busy = data.items.some((q) => ACTIVE.has(q.state))
  return (
    <div className="lg:grid lg:grid-cols-[minmax(0,1fr)_280px] lg:items-start lg:gap-8">
      <div className="mx-auto flex min-h-[calc(100vh-9rem)] w-full max-w-[820px] flex-col">
        <div className="pb-5">
          <Link to={`/app/patients/${patientId}`} className="text-xs font-semibold uppercase tracking-[0.1em] text-teal-700 hover:underline">
            {data.patient.label}
          </Link>
          <h1 className="mt-1 line-clamp-2 font-serif text-[24px] font-semibold leading-snug text-navy-950">{data.title ?? 'New session'}</h1>
        </div>

        <ol aria-label="Questions" className="flex-1 space-y-6">
          {data.items.length === 0 && (
            <li className="rounded-2xl border border-dashed border-border-strong px-6 py-10 text-center text-sm text-muted">
              Ask your first question about {data.patient.label}. Their context is applied automatically.
            </li>
          )}
          {data.items.map((query) => (
            <li key={query.run_id} className="space-y-3">
              <p className="ml-auto w-fit max-w-[85%] rounded-2xl rounded-br-md bg-navy-950 px-4 py-3 text-[15px] leading-relaxed text-white">
                {query.question ?? 'Expired question'}
              </p>
              <Answer query={query} currentVersion={data.patient.context_version} />
            </li>
          ))}
        </ol>
        <div ref={bottom} />

        <form onSubmit={submit} className="sticky bottom-0 mt-6 bg-porcelain pb-4 pt-2">
          {ask.isError && <div className="mb-2"><Notice tone={ask.error instanceof ApiError && ask.error.status === 429 ? 'warn' : 'danger'} title={ask.error.message} /></div>}
          <div className="flex items-end gap-2 rounded-2xl border border-border bg-white p-2 shadow-float focus-within:border-teal-700 focus-within:ring-4 focus-within:ring-teal-100">
            <label htmlFor="session-question" className="sr-only">Question about this patient</label>
            <textarea id="session-question" rows={2} maxLength={2000} value={question} onChange={(e) => setQuestion(e.target.value)}
              onKeyDown={onKey} placeholder={`Ask about ${data.patient.label}…`}
              className="max-h-48 min-h-12 flex-1 resize-none bg-transparent px-3 py-2 text-[15px] leading-relaxed text-navy-950 placeholder:text-muted/70 focus:outline-none" />
            <Button type="submit" aria-label="Ask" loading={ask.isPending} disabled={!question.trim() || busy}
              title={busy ? 'Wait for the current search to finish' : 'Ask (Enter)'}>
              <ArrowUp size={18} aria-hidden="true" />
            </Button>
          </div>
          <p className="mt-1.5 px-1 text-xs text-muted">Enter to send · Shift + Enter for a new line</p>
        </form>
      </div>

      <aside aria-label="Patient context" className="hidden lg:sticky lg:top-24 lg:block">
        <Card className="p-5">
          <p className="text-xs font-semibold uppercase tracking-[0.1em] text-muted">Patient context</p>
          <p className="mt-1.5 font-semibold text-navy-950">{data.patient.label}</p>
          <div className="mt-3"><Chips patient={data.patient} max={12} /></div>
          <p className="mt-3 text-xs text-muted">Applied to every question in this session (v{data.patient.context_version}).</p>
          <Link to={`/app/patients/${patientId}`} className="mt-3 inline-flex text-sm font-semibold text-teal-700 hover:underline">Edit patient</Link>
        </Card>
      </aside>
    </div>
  )
}
