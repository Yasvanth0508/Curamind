import { useEffect, useState } from 'react'
import type { RunStatus } from '../api/client'
import { METHOD_LABEL, METHOD_ORDER } from '../lib/evidence'
import { LoadingDots, ResultSkeleton } from './Loading'
import { Badge } from './ui/Badge'
import { Button } from './ui/Button'

export const STAGES = [
  { key: 'queued', label: 'Checking context' },
  { key: 'preparing', label: 'Preparing search' },
  { key: 'searching', label: 'Searching evidence' },
  { key: 'ranking', label: 'Ranking' },
  { key: 'done', label: 'Ready' },
] as const

export const stageLabel = (stage: string) => STAGES.find((s) => s.key === stage)?.label ?? 'Working'

/** What the server is doing in each stage (shown under the progress dots). */
const STAGE_DETAIL: Record<string, string> = {
  queued: 'Checking your question and case context, waiting for a search worker',
  preparing: 'Gemini is turning your question into search queries (usually 2–30 s)',
  searching: 'Searching the semantic, lexical and knowledge-graph indexes',
  ranking: 'De-duplicating and ranking the evidence',
  done: 'Finishing up',
}
const MIN_STEP_MS = 450

const stageIndex = (stage: string) => Math.max(0, STAGES.findIndex((s) => s.key === stage))

/**
 * Stage shown on screen. Follows the server, but when several stages finished between two polls it
 * steps through each of them (MIN_STEP_MS apart) so every real stage is visible, in order.
 */
export function useDisplayedStage(run: RunStatus | undefined) {
  const target = run ? stageIndex(run.stage) : 0
  const [shown, setShown] = useState(target)
  useEffect(() => {
    if (shown >= target) {
      if (shown > target) setShown(target) // e.g. retry back to queued
      return
    }
    const timer = window.setTimeout(() => setShown((s) => s + 1), MIN_STEP_MS)
    return () => window.clearTimeout(timer)
  }, [shown, target])
  return { index: shown, stage: STAGES[shown]!.key as string, catchingUp: shown < target }
}

/** Seconds each stage took, from the server's stage timeline (queued = submission → first stage). */
export function stageDurations(run: RunStatus): Record<string, number> {
  const events = [{ stage: 'queued', at: run.created_at }, ...(run.stage_log ?? [])]
  const out: Record<string, number> = {}
  for (let i = 0; i < events.length - 1; i++) {
    const seconds = (new Date(events[i + 1]!.at).getTime() - new Date(events[i]!.at).getTime()) / 1000
    out[events[i]!.stage] = (out[events[i]!.stage] ?? 0) + Math.max(0, seconds)
  }
  return out
}

const formatSeconds = (s: number) => (s < 10 ? s.toFixed(1) : Math.round(s).toString()) + ' s'

/** Compact record of how long each stage really took (shown with the results). */
export function StageSummary({ run }: { run: RunStatus }) {
  const durations = stageDurations(run)
  const parts = STAGES.filter((s) => s.key !== 'done' && durations[s.key] !== undefined)
  if (!parts.length) return null
  return (
    <p className="text-xs text-muted">
      <span className="sr-only">Stage timings: </span>
      {parts.map((s, i) => (
        <span key={s.key}>{i > 0 && ' · '}{s.label} {formatSeconds(durations[s.key]!)}</span>
      ))}
    </p>
  )
}

function useElapsed(iso: string) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [])
  return Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000))
}

/** Hide the animation for the first 250 ms so instant transitions don't flash. */
function useDelayed(ms: number) {
  const [shown, setShown] = useState(false)
  useEffect(() => {
    const timer = window.setTimeout(() => setShown(true), ms)
    return () => window.clearTimeout(timer)
  }, [ms])
  return shown
}

function StageTrack({ stage, durations }: { stage: string; durations: Record<string, number> }) {
  const current = STAGES.findIndex((s) => s.key === stage)
  return (
    <ol className="flex flex-wrap items-center gap-x-2 gap-y-2 text-sm" aria-label="Search progress">
      {STAGES.map((s, index) => {
        const done = index < current || stage === 'done'
        const active = index === current && stage !== 'done'
        return (
          <li key={s.key} className="flex items-center gap-2" aria-current={active ? 'step' : undefined}>
            <span aria-hidden="true" className={`flex h-6 w-6 items-center justify-center rounded-full text-xs font-semibold ${
              done ? 'bg-brand text-white' : active ? 'border-2 border-brand text-brand-dark' : 'border border-line text-muted'}`}>
              {done ? '✓' : index + 1}
            </span>
            <span className={active ? 'font-semibold text-ink' : done ? 'text-ink' : 'text-muted'}>
              {s.label}<span className="sr-only">{done ? ' (done)' : active ? ' (in progress)' : ' (pending)'}</span>
              {done && durations[s.key] !== undefined && <span className="ml-1 text-xs text-muted">{formatSeconds(durations[s.key]!)}</span>}
            </span>
            {index < STAGES.length - 1 && <span className="mx-1 hidden h-px w-5 bg-line sm:inline-block" aria-hidden="true" />}
          </li>
        )
      })}
    </ol>
  )
}

/** One lane per retrieval method, driven by the server's per-method status. */
export function MethodLanes({ run }: { run: RunStatus }) {
  const searching = ['searching', 'ranking', 'done'].includes(run.stage)
  return (
    <ul className="grid gap-2 sm:grid-cols-3" aria-label="Retrieval methods">
      {METHOD_ORDER.map((method) => {
        const status = run.methods?.[method]
        let badge
        if (status?.status === 'matched') badge = <Badge tone="brand" icon={<span aria-hidden="true">✓</span>}>{status.count} found</Badge>
        else if (status?.status === 'no_match') badge = <Badge tone="neutral" icon={<span aria-hidden="true">–</span>}>No match</Badge>
        else if (status?.status === 'unavailable') badge = <Badge tone="warn" icon={<span aria-hidden="true">!</span>}>Unavailable</Badge>
        else if (searching) badge = <Badge tone="info"><span className="inline-flex gap-0.5" aria-hidden="true"><span className="cm-dot h-1.5 w-1.5 rounded-full bg-info" /><span className="cm-dot h-1.5 w-1.5 rounded-full bg-info" /><span className="cm-dot h-1.5 w-1.5 rounded-full bg-info" /></span>Searching</Badge>
        else badge = <Badge tone="neutral">Waiting</Badge>
        return (
          <li key={method} className="flex min-h-11 items-center justify-between rounded-lg border border-line bg-white px-3 text-sm">
            <span className="font-medium">{METHOD_LABEL[method]}</span>
            {badge}
          </li>
        )
      })}
    </ul>
  )
}

interface ProgressProps {
  run: RunStatus
  stage: string            // stage currently displayed (see useDisplayedStage)
  onCancel: () => void
  cancelling: boolean
}

export function RunProgress({ run, stage, onCancel, cancelling }: ProgressProps) {
  const elapsed = useElapsed(run.created_at)
  const shown = useDelayed(250)
  const finished = stage === 'done'
  return (
    <section aria-busy="true" aria-label="Search in progress" className="space-y-4">
      <div className="space-y-4 rounded-xl border border-line bg-white p-5 shadow-sm">
        <StageTrack stage={stage} durations={stageDurations(run)} />
        <MethodLanes run={{ ...run, stage: stage as RunStatus['stage'] }} />
        <p className="text-sm text-muted">{STAGE_DETAIL[stage]}</p>
        <div className="flex min-h-11 flex-wrap items-center gap-3">
          {shown && <LoadingDots label={`${stageLabel(stage)}…`} />}
          {elapsed >= 10 && <span className="text-sm text-muted">{elapsed}s elapsed</span>}
          {!finished && (
            <Button variant="secondary" size="sm" className="ml-auto" onClick={onCancel} loading={cancelling} loadingLabel="Cancelling…">
              Cancel search
            </Button>
          )}
        </div>
        {elapsed >= 10 && (
          <p className="text-sm text-muted">
            Query generation can take up to a minute. You can leave this page — the search keeps running and this link
            will show the results.
          </p>
        )}
      </div>
      <div className="space-y-3"><ResultSkeleton /><ResultSkeleton /><ResultSkeleton /></div>
    </section>
  )
}
