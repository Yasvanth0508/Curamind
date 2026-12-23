import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { Star } from 'lucide-react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { api, ApiError, newIdempotencyKey, type RunStatus } from '../api/client'
import { hasResults, isTerminal, useRun, useRunResults, useSaveRun } from '../api/hooks'
import { ExportLinks } from './HistoryPages'
import { EvidenceReader, MethodChips, ResultCard } from '../components/Evidence'
import { ResultSkeleton } from '../components/Loading'
import { RunProgress, StageSummary, stageLabel, useDisplayedStage } from '../components/RunProgress'
import { Notice } from '../components/ui/Badge'
import { Button, LinkButton } from '../components/ui/Button'
import { useToast } from '../components/ui/Toast'

function SaveButton({ run }: { run: RunStatus }) {
  const save = useSaveRun()
  const toast = useToast()
  return (
    <Button variant="secondary" size="sm" aria-pressed={run.saved} loading={save.isPending}
      onClick={() => save.mutate({ id: run.run_id, saved: !run.saved }, {
        onSuccess: (r) => toast(r.saved ? 'Saved for 30 days.' : 'Removed from saved.', 'brand'),
        onError: (e) => toast(e.message, 'danger'),
      })}
      icon={<Star size={15} aria-hidden="true" className={run.saved ? 'fill-gold-500 text-gold-500' : ''} />}>
      {run.saved ? 'Saved' : 'Save'}
    </Button>
  )
}

function Header({ run }: { run?: RunStatus }) {
  return (
    <div className="border-b border-border pb-5">
      <div className="flex flex-wrap items-start gap-x-6 gap-y-3">
        <div className="min-w-0 flex-1">
          {run?.session_id && run.patient_id && (
            <Link to={`/app/patients/${run.patient_id}/sessions/${run.session_id}`}
              className="mb-1.5 inline-flex text-xs font-semibold uppercase tracking-[0.1em] text-teal-700 hover:underline">
              ← Back to session
            </Link>
          )}
          <h1 className="line-clamp-2 font-serif text-[22px] font-semibold leading-snug tracking-[-0.01em] text-navy-950 sm:text-[26px]">
            {run?.question ?? 'Search'}
          </h1>
          {run?.methods && isTerminal(run) && <div className="mt-2.5 flex flex-wrap gap-1.5"><MethodChips methods={run.methods} /></div>}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {run && isTerminal(run) && <SaveButton run={run} />}
          {run && hasResults(run) && <ExportLinks runId={run.run_id} />}
        </div>
      </div>
    </div>
  )
}

function Results({ run }: { run: RunStatus }) {
  const results = useRunResults(run.run_id, true)
  const [params, setParams] = useSearchParams()
  const selectedId = params.get('evidence')
  const cards = useRef(new Map<string, HTMLButtonElement>())
  const readerRef = useRef<HTMLDivElement>(null)
  const items = results.data?.pages.flatMap((p) => p.items) ?? []
  const selected = items.find((i) => i.chunk_id === selectedId)

  // Focus follows the user: into the reader when it opens, back to the card when it closes.
  // Applied after the router has committed the new view (navigation updates are deferred).
  const pendingFocus = useRef<string | null>(null)
  useEffect(() => {
    const target = pendingFocus.current
    if (!target) return
    const element = target === 'reader'
      ? readerRef.current?.querySelector<HTMLElement>('#reader-title')
      : cards.current.get(target)
    if (element) {
      element.focus()
      pendingFocus.current = null
    }
  })

  const select = (chunkId: string | null) => {
    pendingFocus.current = chunkId ? 'reader' : selectedId
    const next = new URLSearchParams(params)
    if (chunkId) next.set('evidence', chunkId)
    else next.delete('evidence')
    setParams(next, { replace: !!chunkId && !!selectedId })
  }

  if (results.isPending) return <div className="space-y-3" aria-busy="true"><ResultSkeleton /><ResultSkeleton /><ResultSkeleton /></div>
  if (results.isError) {
    return <Notice tone="danger" title="Results could not be loaded." action={<Button variant="secondary" onClick={() => results.refetch()}>Try again</Button>}>{results.error.message}</Notice>
  }
  const first = results.data.pages[0]
  if (!first) return null

  const unavailable = Object.entries(first.methods).filter(([, s]) => s.status === 'unavailable')
    .map(([m]) => (m === 'BM25' ? 'Lexical' : m === 'SEMANTIC' ? 'Semantic' : 'Graph'))
  const notes = run.state === 'partial' && unavailable.length > 0 && (
    <Notice tone="warn">{unavailable.join(', ')} retrieval was unavailable — results may be incomplete.</Notice>
  )

  if (run.state === 'empty' || items.length === 0) {
    return (
      <div className="space-y-4">
        {notes}
        <Notice tone="neutral" title="No matching evidence"
          action={<LinkButton to="/app/search" variant="primary">Try another question</LinkButton>}>
          Try broader wording or fewer case details.
        </Notice>
      </div>
    )
  }

  return (
    <div className="space-y-4">
      <div className={`flex flex-wrap items-baseline gap-x-2 gap-y-1 text-sm ${selected ? 'hidden lg:flex' : ''}`}>
        <span className="font-semibold text-navy-950">{first.total_results} ranked passages</span>
        {first.duplicates_merged > 0 && <span className="text-muted">· {first.duplicates_merged} duplicates merged</span>}
        <span className="ml-auto"><StageSummary run={run} /></span>
      </div>
      {notes && <div className={selected ? 'hidden lg:block' : ''}>{notes}</div>}
      <div className="lg:grid lg:grid-cols-[minmax(0,0.95fr)_minmax(0,1.05fr)] lg:items-start lg:gap-6">
        {/* List stays mounted on mobile while the reader is open, so scroll position is kept. */}
        <section aria-label="Ranked evidence" className={selected ? 'hidden lg:block' : ''}>
          <ol className="space-y-3">
            {items.map((item) => (
              <ResultCard key={item.chunk_id} item={item} selected={item.chunk_id === selectedId}
                ref={(el) => { if (el) cards.current.set(item.chunk_id, el) }}
                onSelect={() => select(item.chunk_id)} />
            ))}
          </ol>
          {results.hasNextPage && (
            <Button variant="secondary" className="mt-4" loading={results.isFetchingNextPage} onClick={() => results.fetchNextPage()}>
              Show more results
            </Button>
          )}
          {first.notice && <p className="mt-4 text-xs text-muted">{first.notice}</p>}
        </section>
        <div ref={readerRef} className={selected ? '' : 'hidden lg:block'}>
          <div className="lg:sticky lg:top-20 lg:max-h-[calc(100vh-6rem)] lg:overflow-y-auto">
            {selected ? (
              <>
                <Button variant="ghost" size="sm" className="mb-3 lg:hidden" onClick={() => select(null)}>← Back to results</Button>
                <EvidenceReader runId={run.run_id} snapshot={run.snapshot_hash} item={selected} onClose={() => select(null)} />
              </>
            ) : (
              <div className="rounded-2xl border border-dashed border-border-strong p-10 text-center text-sm text-muted">
                Select a passage to read it in full.
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}

export function RunPage() {
  const { runId = '' } = useParams()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const toast = useToast()
  const run = useRun(runId)
  const displayed = useDisplayedStage(run.data)
  const retryKey = useRef(newIdempotencyKey())
  const lastStage = useRef<string | null>(null)
  const [announcement, setAnnouncement] = useState('')

  // Polite announcement on stage changes only (not on every poll).
  useEffect(() => {
    const stage = run.data ? displayed.stage : undefined
    if (stage && stage !== lastStage.current) {
      if (lastStage.current !== null) setAnnouncement(stage === 'done' ? `Search ${run.data!.state}` : stageLabel(stage))
      lastStage.current = stage
    }
  }, [run.data, displayed.stage])

  const cancel = useMutation({
    mutationFn: () => api.cancelRun(runId),
    onSuccess: (status) => {
      queryClient.setQueryData(['runs', runId], status)
      if (status.state === 'running') toast('Cancelling…', 'info')
    },
  })
  const retry = useMutation({
    mutationFn: () => api.retryRun(runId, retryKey.current),
    onSuccess: (child) => navigate(`/app/runs/${child.run_id}`),
  })

  const live = <p className="sr-only" aria-live="polite">{announcement}</p>

  if (run.isPending) {
    return <div className="space-y-6"><Header /><div aria-busy="true" className="space-y-3"><ResultSkeleton /><ResultSkeleton /></div></div>
  }
  if (run.isError) {
    const status = run.error instanceof ApiError ? run.error.status : -1
    return (
      <div className="space-y-6">
        <Header />
        {status === 410 ? (
          <Notice tone="neutral" title="This search has expired" action={<LinkButton to="/app/search">Start a new search</LinkButton>}>
            Unsaved searches are kept 24 hours; saved ones 30 days.
          </Notice>
        ) : status === 404 ? (
          <Notice tone="neutral" title="Search not found" action={<LinkButton to="/app/search">Start a new search</LinkButton>}>
            It was deleted or belongs to another account.
          </Notice>
        ) : status === 0 ? (
          <Notice tone="warn" title="You appear to be offline" action={<Button variant="secondary" onClick={() => run.refetch()}>Try again</Button>}>
            The search continues on the server.
          </Notice>
        ) : (
          <Notice tone="danger" title="This search could not be loaded" action={<Button variant="secondary" onClick={() => run.refetch()}>Try again</Button>}>
            {run.error.message}
          </Notice>
        )}
      </div>
    )
  }

  const data = run.data
  const cancelling = cancel.isPending || (cancel.isSuccess && data.state === 'running')
  // Keep the progress view until every stage the server went through has been shown.
  const showProgress = !isTerminal(data) || (hasResults(data) && displayed.catchingUp)
  return (
    <div className="space-y-6">
      {live}
      <Header run={data} />
      {showProgress && <RunProgress run={data} stage={displayed.stage} onCancel={() => cancel.mutate()} cancelling={cancelling} />}
      {cancel.isError && <Notice tone="danger" title="Cancel failed">{cancel.error.message}</Notice>}
      {run.isRefetchError && !isTerminal(data) && (
        <Notice tone="warn" title="Connection interrupted">Updates resume when you're back online.</Notice>
      )}
      {hasResults(data) && !showProgress && <Results run={data} />}
      {data.state === 'failed' && (
        <Notice tone="danger" title={data.error?.message ?? 'The search failed.'}
          action={data.error?.retryable !== false && (
            <Button onClick={() => retry.mutate()} loading={retry.isPending} loadingLabel="Starting…">Try again</Button>
          )}>
          No results were published. {data.error?.code && <span className="text-xs opacity-80">({data.error.code})</span>}
        </Notice>
      )}
      {data.state === 'cancelled' && (
        <Notice tone="neutral" title="Search cancelled"
          action={<Button variant="secondary" onClick={() => retry.mutate()} loading={retry.isPending} loadingLabel="Starting…">Run it again</Button>}>
          No results were saved.
        </Notice>
      )}
      {retry.isError && (
        <Notice tone={retry.error instanceof ApiError && retry.error.status === 429 ? 'warn' : 'danger'} title={retry.error.message}>
          {retry.error instanceof ApiError && retry.error.retryAfter ? `Try again in ${retry.error.retryAfter} seconds.` : null}
        </Notice>
      )}
    </div>
  )
}
