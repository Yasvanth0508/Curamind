import { useMutation } from '@tanstack/react-query'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { api, ApiError, newIdempotencyKey, type RunCreate } from '../api/client'
import { ContextPanel, contextErrors, EMPTY_CONTEXT, filledGroups, serverFieldErrors, toPatientContext, type ContextForm } from '../components/ContextPanel'
import { ArrowRight, SlidersHorizontal } from 'lucide-react'
import { Badge, Notice } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'
import { Checkbox } from '../components/ui/Fields'

const EXAMPLES = [
  { label: 'DAPT duration after PCI', question: 'What is the evidence for dual antiplatelet therapy duration after PCI?' },
  { label: 'Secondary prevention', question: 'What evidence supports secondary prevention in coronary artery disease?' },
  { label: 'Diagnosing chronic coronary syndrome', question: 'Which diagnostic tests are recommended for suspected chronic coronary syndrome?' },
]

function useCountdown(seconds: number | null) {
  const [left, setLeft] = useState(0)
  useEffect(() => {
    if (!seconds) return
    setLeft(seconds)
    const timer = window.setInterval(() => setLeft((s) => (s <= 1 ? (window.clearInterval(timer), 0) : s - 1)), 1000)
    return () => window.clearInterval(timer)
  }, [seconds])
  return left
}

export function SearchPage() {
  const navigate = useNavigate()
  const location = useLocation()
  const handedOver = (location.state as { question?: string } | null)?.question
  const [question, setQuestion] = useState(handedOver ?? '')
  // Quick ask (Ctrl K) hands a question over via navigation state. Apply it once, then clear the state so a
  // reload or a later visit to this page does not bring the same question back.
  useEffect(() => {
    if (!handedOver) return
    setQuestion(handedOver)
    navigate('.', { replace: true, state: null })
  }, [handedOver, location.key]) // eslint-disable-line react-hooks/exhaustive-deps
  const [confirmed, setConfirmed] = useState(false)
  const [showContext, setShowContext] = useState(false)
  const [context, setContext] = useState<ContextForm>(EMPTY_CONTEXT)
  const [touched, setTouched] = useState(false)
  // Same key while the same request is resubmitted (double click, network retry) → one run.
  const submission = useRef<{ fingerprint: string; key: string } | null>(null)

  const create = useMutation({
    mutationFn: ({ body, key }: { body: RunCreate; key: string }) => api.createRun(body, key),
    onSuccess: (run) => navigate(`/app/runs/${run.run_id}`),
  })
  const rateLimited = create.error instanceof ApiError && create.error.status === 429
  const wait = useCountdown(rateLimited ? (create.error as ApiError).retryAfter ?? 30 : null)

  const trimmed = question.trim()
  const localErrors = contextErrors(context)
  const errors = { ...serverFieldErrors(create.error), ...localErrors }
  const groups = filledGroups(context)
  const questionError = touched && !trimmed ? 'Enter a question' : undefined
  const contextInvalid = Object.keys(localErrors).length > 0

  function submit(event: FormEvent) {
    event.preventDefault()
    setTouched(true)
    if (!trimmed || !confirmed || contextInvalid || create.isPending || wait > 0) {
      if (contextInvalid) setShowContext(true)
      return
    }
    const body: RunCreate = { question: trimmed, synthetic_confirmed: true, top_k: 10, patient_context: toPatientContext(context) }
    const fingerprint = JSON.stringify(body)
    if (submission.current?.fingerprint !== fingerprint) submission.current = { fingerprint, key: newIdempotencyKey() }
    create.mutate({ body, key: submission.current.key })
  }

  return (
    <div className={`mx-auto pt-2 lg:pt-8 ${showContext ? 'max-w-[1180px]' : 'max-w-[760px]'}`}>
      <form onSubmit={submit} noValidate className={showContext ? 'lg:grid lg:grid-cols-[minmax(0,1fr)_400px] lg:items-start lg:gap-8' : ''}>
        <div className="space-y-4">
          <div className="text-center">
            <h1 className="font-serif text-[30px] font-semibold tracking-[-0.015em] text-navy-950 sm:text-[34px]">Ask a clinical question</h1>
            <p className="mt-1.5 text-sm text-muted">Searches 30 curated coronary artery disease publications.</p>
          </div>

          <div className={`rounded-2xl border bg-white shadow-float transition-[border-color,box-shadow] focus-within:ring-4 ${
            questionError ? 'border-danger focus-within:ring-danger-soft' : 'border-border focus-within:border-teal-700 focus-within:ring-teal-100'}`}>
            <label htmlFor="question" className="sr-only">Clinical question</label>
            <textarea id="question" rows={4} maxLength={2000} value={question} onChange={(e) => setQuestion(e.target.value)}
              aria-invalid={!!questionError} aria-describedby={questionError ? 'question-error' : 'question-hint'}
              placeholder="e.g. How long should dual antiplatelet therapy continue after PCI?"
              className="block w-full resize-none rounded-t-2xl bg-transparent px-5 pt-5 font-serif text-[18px] leading-relaxed text-navy-950 placeholder:text-muted/70 focus:outline-none" />
            <div className="flex items-center gap-2 px-3 pb-3 pt-1">
              <Button variant="ghost" size="sm" aria-expanded={showContext} aria-controls="context-panel" onClick={() => setShowContext(!showContext)}
                icon={<SlidersHorizontal size={16} aria-hidden="true" />}>
                Case context
                {groups.length > 0 && <Badge tone="brand">{groups.length}</Badge>}
              </Button>
              {contextInvalid && <Badge tone="danger">Check fields</Badge>}
              <span id="question-hint" className="ml-auto text-xs tabular-nums text-muted">{trimmed.length}/2000</span>
              <Button type="submit" loading={create.isPending} loadingLabel="Starting…" disabled={wait > 0}>
                {wait > 0 ? `Wait ${wait}s` : <>Search <ArrowRight size={16} aria-hidden="true" /></>}
              </Button>
            </div>
          </div>
          {questionError && <p id="question-error" className="text-sm text-danger">{questionError}</p>}

          <Checkbox checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)}
            label="Synthetic case — no real patient data"
            error={touched && !confirmed ? 'Confirm to search' : undefined} />

          {!trimmed && (
            <div className="flex flex-wrap items-center justify-center gap-2 pt-2" aria-label="Example questions">
              {EXAMPLES.map((example) => (
                <button key={example.label} type="button" onClick={() => setQuestion(example.question)} title={example.question}
                  className="min-h-9 rounded-full border border-border bg-white px-3.5 text-sm text-slate-700 hover:border-teal-700 hover:text-navy-950">
                  {example.label}
                </button>
              ))}
            </div>
          )}

          {create.isError && (
            rateLimited ? (
              <Notice tone="warn" title={create.error.message}>{wait > 0 ? `Try again in ${wait} s.` : 'You can search again.'}</Notice>
            ) : create.error instanceof ApiError && create.error.status === 0 ? (
              <Notice tone="warn" title="You're offline.">Nothing was submitted.</Notice>
            ) : (
              <Notice tone="danger" title={create.error.message}>
                {create.error instanceof ApiError && create.error.body.fields.length > 0 && 'Check the highlighted fields.'}
              </Notice>
            )
          )}
        </div>

        <div id="context-panel" hidden={!showContext} className="mt-6 lg:sticky lg:top-24 lg:mt-0">
          <ContextPanel form={context} onChange={setContext} errors={errors} onClose={() => setShowContext(false)} />
        </div>
      </form>
    </div>
  )
}
