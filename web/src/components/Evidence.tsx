import { useQuery } from '@tanstack/react-query'
import { Bookmark as BookmarkIcon, ExternalLink, X } from 'lucide-react'
import { forwardRef } from 'react'
import { api, type EvidenceItem, type MethodStatus } from '../api/client'
import { useBookmarks, useToggleBookmark } from '../api/hooks'
import { useToast } from './ui/Toast'
import { documentKind, excerpt, FACTOR_LABEL, formatScore, METHOD_LABEL, METHOD_ORDER } from '../lib/evidence'
import { Badge, Notice } from './ui/Badge'
import { Button } from './ui/Button'
import { Disclosure } from './ui/Disclosure'
import { Spinner } from './ui/Spinner'

export { METHOD_LABEL }

export function MethodChips({ methods }: { methods: Record<string, MethodStatus> }) {
  return (
    <>
      {METHOD_ORDER.filter((m) => methods[m]).map((method) => {
        const status = methods[method]!
        const tone = status.status === 'matched' ? 'brand' : status.status === 'unavailable' ? 'warn' : 'neutral'
        const text = status.status === 'matched' ? `${status.count}` : status.status === 'unavailable' ? 'unavailable' : 'no match'
        return <Badge key={method} tone={tone}>{METHOD_LABEL[method]} {status.status === 'matched' ? text : `· ${text}`}</Badge>
      })}
    </>
  )
}

interface CardProps {
  item: EvidenceItem
  selected: boolean
  onSelect: () => void
}

function Meter({ value, label }: { value: number; label: string }) {
  const pct = Math.max(0, Math.min(1, value)) * 100
  return (
    <span className="inline-flex items-center gap-2" title={label}>
      <span aria-hidden="true" className="h-1.5 w-14 overflow-hidden rounded-full bg-subtle">
        <span className="block h-full rounded-full bg-teal-600" style={{ width: `${pct}%` }} />
      </span>
      <span className="tabular-nums">{value.toFixed(2)}</span>
    </span>
  )
}

/** Ranked result card. The whole card is one button that opens the evidence reader. */
export const ResultCard = forwardRef<HTMLButtonElement, CardProps>(function ResultCard({ item, selected, onSelect }, ref) {
  const kind = documentKind(item)
  const short = excerpt(item.content ?? '')
  const section = item.section?.split(' > ').slice(-1)[0]
  return (
    <li>
      <button ref={ref} id={`card-${item.chunk_id}`} onClick={onSelect} aria-current={selected ? 'true' : undefined}
        className={`w-full rounded-2xl border bg-white p-5 text-left shadow-card transition-colors hover:border-teal-700 ${
          selected ? 'border-teal-700 ring-4 ring-teal-100' : 'border-border'}`}>
        <div className="flex items-start gap-4">
          <span className="w-7 shrink-0 pt-0.5 font-serif text-[20px] font-semibold leading-none text-teal-700">
            <span className="sr-only">Rank </span>{String(item.final_rank).padStart(2, '0')}
          </span>
          <div className="min-w-0 flex-1">
            <h3 className="text-[15.5px] font-semibold leading-snug text-navy-950">{item.title ?? item.document_id}</h3>
            <p className="mt-1 truncate text-xs text-muted">
              {[item.publication_year, kind.label, section].filter(Boolean).join(' · ')}
            </p>
            <p className="mt-3 line-clamp-4 text-sm leading-relaxed text-slate-700">
              {short.text}{short.truncated && <span className="text-muted"> …</span>}
            </p>
            <div className="mt-3.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
              <span>{item.retrieval_methods.map((m) => METHOD_LABEL[m] ?? m).join(' · ')}</span>
              <span className="ml-auto"><Meter value={item.final_score} label="Relevance" /></span>
            </div>
          </div>
        </div>
      </button>
    </li>
  )
})

interface ReaderProps {
  runId: string
  snapshot: string
  item: EvidenceItem
  onClose?: () => void
}

function BookmarkButton({ snapshot, chunkId }: { snapshot: string; chunkId: string }) {
  const bookmarks = useBookmarks()
  const toggle = useToggleBookmark()
  const toast = useToast()
  const on = !!bookmarks.data?.items.some((b) => b.snapshot_hash === snapshot && b.chunk_id === chunkId)
  return (
    <Button variant="secondary" size="md" aria-pressed={on} loading={toggle.isPending} disabled={bookmarks.isPending}
      onClick={() => toggle.mutate({ snapshot, chunkId, on: !on }, {
        onSuccess: () => toast(on ? 'Bookmark removed.' : 'Bookmarked.', 'brand'),
        onError: (e) => toast(e.message, 'danger'),
      })}
      icon={<BookmarkIcon size={16} aria-hidden="true" className={on ? 'fill-teal-700 text-teal-700' : ''} />}>
      {on ? 'Bookmarked' : 'Bookmark'}
    </Button>
  )
}

/** Full passage first, then source, then the "Why ranked" explanation. */
export function EvidenceReader({ runId, snapshot, item, onClose }: ReaderProps) {
  const detail = useQuery({
    queryKey: ['runs', runId, 'item', item.chunk_id],
    queryFn: () => api.getResultItem(runId, item.chunk_id),
    staleTime: Infinity,
  })
  const kind = documentKind(item)
  const doiUrl = item.doi ? `https://doi.org/${item.doi}` : null
  return (
    <article aria-labelledby="reader-title" className="space-y-5 rounded-2xl border border-border bg-white p-6 shadow-card">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <p className="text-xs font-semibold uppercase tracking-[0.1em] text-teal-700">Rank {String(item.final_rank).padStart(2, '0')}</p>
          <h2 id="reader-title" tabIndex={-1} className="mt-1.5 font-serif text-[22px] font-semibold leading-snug text-navy-950 focus:outline-none">
            {item.title ?? item.document_id}
          </h2>
          <p className="mt-1.5 text-xs text-muted">{[item.publication_year, kind.label, item.source].filter(Boolean).join(' · ')}</p>
        </div>
        {onClose && (
          <button type="button" onClick={onClose} aria-label="Close reader"
            className="hidden h-9 w-9 shrink-0 place-items-center rounded-lg text-muted hover:bg-subtle hover:text-navy-950 lg:grid">
            <X size={18} aria-hidden="true" />
          </button>
        )}
      </div>

      {kind.consensus && <Notice tone="info">Expert consensus — not a formal guideline.</Notice>}

      {item.section && <p className="text-xs text-muted">{item.section}</p>}
      <blockquote className="whitespace-pre-line border-l-2 border-teal-200 pl-5 font-serif text-[16px] leading-[1.75] text-navy-950">
        {item.content}
      </blockquote>

      <div className="flex flex-wrap items-center gap-2">
        <BookmarkButton snapshot={snapshot} chunkId={item.chunk_id} />
        {item.source_url && (
          <a href={item.source_url} target="_blank" rel="noreferrer noopener"
            className="inline-flex min-h-11 items-center gap-2 rounded-[10px] bg-teal-700 px-4 text-sm font-semibold text-white hover:bg-teal-800">
            Open source <ExternalLink size={15} aria-hidden="true" /><span className="sr-only"> (opens in a new tab)</span>
          </a>
        )}
        {doiUrl && (
          <a href={doiUrl} target="_blank" rel="noreferrer noopener" className="ml-1 text-xs text-muted underline-offset-2 hover:text-navy-950 hover:underline">
            DOI {item.doi}<span className="sr-only"> (opens in a new tab)</span>
          </a>
        )}
      </div>

      <div className="overflow-hidden rounded-xl border border-border">
        <Disclosure title="Why was this ranked here?" summary={`Relevance ${item.final_score.toFixed(2)}`}>
          {detail.isPending ? (
            <p className="flex items-center gap-2 text-sm text-muted"><Spinner /> Loading ranking details…</p>
          ) : detail.isError ? (
            <p className="text-sm text-danger">Ranking details could not be loaded. <button className="underline" onClick={() => detail.refetch()}>Retry</button></p>
          ) : (
            <div className="space-y-4 text-sm">
              <table className="w-full text-left">
                <caption className="sr-only">Ranking factors and their weights</caption>
                <thead className="text-xs text-muted">
                  <tr><th className="py-1 font-medium">Factor</th><th className="py-1 font-medium">Score (0–1)</th><th className="py-1 font-medium">Weight used</th></tr>
                </thead>
                <tbody>
                  {Object.entries(FACTOR_LABEL).map(([key, label]) => {
                    const value = detail.data.ranking_factors?.[key]
                    const weight = detail.data.effective_weights?.[key]
                    return (
                      <tr key={key} className="border-t border-border">
                        <td className="py-2 pr-2">{label}</td>
                        <td className={`py-2 pr-2 ${value == null ? 'text-muted' : ''}`}>
                          {value == null ? formatScore(value) : <Meter value={value} label={label} />}
                        </td>
                        <td className="py-2">{weight == null ? '—' : weight.toFixed(2)}</td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
              {detail.data.retrieval_scores && (
                <p className="text-muted">
                  Retrieval scores:{' '}
                  {Object.entries(detail.data.retrieval_scores).map(([m, v]) => `${METHOD_LABEL[m] ?? m} ${v.toFixed(2)}`).join(' · ')}
                </p>
              )}
              {detail.data.missing_criteria.length > 0 && (
                <p className="text-muted">Not available: {detail.data.missing_criteria.join(', ')} (weights redistributed).</p>
              )}
            </div>
          )}
        </Disclosure>
      </div>
      <p className="text-xs text-muted">Relevance measures match to your search, not clinical correctness.</p>
    </article>
  )
}
