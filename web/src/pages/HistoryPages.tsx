import { Download, Star, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api, type Bookmark, type RunSummary } from '../api/client'
import { useBookmarks, useDeleteRun, useRunList, useSaveRun, useToggleBookmark } from '../api/hooks'
import { ResultSkeleton } from '../components/Loading'
import { Badge, Card, Notice } from '../components/ui/Badge'
import { Button, LinkButton } from '../components/ui/Button'
import { Dialog } from '../components/ui/Dialog'
import { useToast } from '../components/ui/Toast'
import { documentKind, excerpt } from '../lib/evidence'
import { expiresIn, formatDateTime, STATE_LABEL } from '../lib/format'

const EXPORTABLE = new Set(['completed', 'partial', 'empty'])

export function ExportLinks({ runId }: { runId: string }) {
  const cls = 'inline-flex min-h-9 items-center gap-1.5 rounded-[10px] border border-border-strong bg-white px-3 text-sm font-semibold text-navy-950 hover:bg-subtle'
  return (
    <span className="inline-flex gap-2">
      <a className={cls} href={api.exportUrl(runId, 'csv')} download><Download size={15} aria-hidden="true" />CSV<span className="sr-only"> export</span></a>
      <a className={cls} href={api.exportUrl(runId, 'json')} download><Download size={15} aria-hidden="true" />JSON<span className="sr-only"> export</span></a>
    </span>
  )
}

const iconButton = 'grid h-9 w-9 place-items-center rounded-lg text-muted hover:bg-subtle hover:text-navy-950 disabled:opacity-50'

function RunRow({ run, onDelete }: { run: RunSummary; onDelete: (run: RunSummary) => void }) {
  const save = useSaveRun()
  const toast = useToast()
  const state = STATE_LABEL[run.state] ?? { label: run.state, tone: 'neutral' as const }
  const toggle = () => save.mutate({ id: run.run_id, saved: !run.saved }, {
    onSuccess: (r) => toast(r.saved ? 'Saved for 30 days.' : 'Removed from saved.', 'brand'),
    onError: (e) => toast(e.message, 'danger'),
  })
  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-2 px-5 py-4">
      <div className="min-w-0 flex-1">
        <Link to={`/app/runs/${run.run_id}`} className="line-clamp-2 font-semibold leading-snug text-navy-950 hover:text-teal-700 hover:underline">
          {run.question ?? 'Search'}
        </Link>
        <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted">
          <Badge tone={state.tone}>{state.label}</Badge>
          {run.total_results != null && <span>{run.total_results} passages</span>}
          <span>· {formatDateTime(run.created_at)}</span>
          <span>· expires {expiresIn(run.expires_at)}</span>
        </div>
      </div>
      <div className="flex items-center gap-1">
        <button onClick={toggle} disabled={save.isPending} aria-pressed={run.saved} aria-label={run.saved ? 'Saved' : 'Save'} title={run.saved ? 'Saved' : 'Save'} className={iconButton}>
          <Star size={17} aria-hidden="true" className={run.saved ? 'fill-gold-500 text-gold-500' : ''} />
        </button>
        {EXPORTABLE.has(run.state) && <ExportLinks runId={run.run_id} />}
        {!['queued', 'running'].includes(run.state) && (
          <button onClick={() => onDelete(run)} aria-label="Delete" title="Delete" className={`${iconButton} hover:text-danger`}>
            <Trash2 size={17} aria-hidden="true" />
          </button>
        )}
      </div>
    </li>
  )
}

function PageHeading({ title, subtitle }: { title: string; subtitle: string }) {
  return (
    <div>
      <h1 className="font-serif text-[28px] font-semibold tracking-[-0.01em] text-navy-950">{title}</h1>
      <p className="mt-1 text-sm text-muted">{subtitle}</p>
    </div>
  )
}

export function SavedPage() {
  const [tab, setTab] = useState<'saved' | 'recent'>('saved')
  const list = useRunList(tab === 'saved' ? true : undefined)
  const remove = useDeleteRun()
  const toast = useToast()
  const [pending, setPending] = useState<RunSummary | null>(null)
  const runs = list.data?.pages.flatMap((p) => p.items) ?? []

  return (
    <div className="max-w-[960px] space-y-6">
      <PageHeading title="Saved searches" subtitle="Saved for 30 days · others for 24 hours" />
      <div role="tablist" aria-label="Search lists" className="inline-flex rounded-[10px] border border-border bg-white p-1">
        {(['saved', 'recent'] as const).map((key) => (
          <button key={key} role="tab" aria-selected={tab === key} onClick={() => setTab(key)}
            className={`min-h-9 rounded-lg px-4 text-sm font-medium ${tab === key ? 'bg-navy-950 text-white' : 'text-slate-700 hover:bg-subtle'}`}>
            {key === 'saved' ? 'Saved' : 'All recent'}
          </button>
        ))}
      </div>
      <div role="tabpanel">
        {list.isPending ? (
          <div className="space-y-3" aria-busy="true"><ResultSkeleton /><ResultSkeleton /></div>
        ) : list.isError ? (
          <Notice tone="danger" title="Your searches could not be loaded." action={<Button variant="secondary" onClick={() => list.refetch()}>Try again</Button>}>
            {list.error.message}
          </Notice>
        ) : runs.length === 0 ? (
          <Notice tone="neutral" title={tab === 'saved' ? 'No saved searches yet' : 'No recent searches'}
            action={<LinkButton to="/app/search">Start a search</LinkButton>}>
            {tab === 'saved' ? 'Save a search to keep it here.' : 'Searches from the last 24 hours appear here.'}
          </Notice>
        ) : (
          <>
            <ul className="divide-y divide-border overflow-hidden rounded-2xl border border-border bg-white shadow-card">
              {runs.map((run) => <RunRow key={run.run_id} run={run} onDelete={setPending} />)}
            </ul>
            {list.hasNextPage && (
              <Button variant="secondary" className="mt-4" loading={list.isFetchingNextPage} onClick={() => list.fetchNextPage()}>Load more</Button>
            )}
          </>
        )}
      </div>
      <Dialog open={!!pending} onClose={() => setPending(null)} title="Delete this search?"
        description={<>“{pending?.question}” and its results will be removed.</>}
        actions={<>
          <Button variant="secondary" onClick={() => setPending(null)}>Keep</Button>
          <Button variant="danger" loading={remove.isPending} onClick={() => pending && remove.mutate(pending.run_id, {
            onSuccess: () => { setPending(null); toast('Search deleted.', 'neutral') },
            onError: (e) => toast(e.message, 'danger'),
          })}>Delete</Button>
        </>} />
    </div>
  )
}

function BookmarkRow({ bookmark, onRemove }: { bookmark: Bookmark; onRemove: (b: Bookmark) => void }) {
  const evidence = bookmark.evidence
  const [open, setOpen] = useState(false)
  if (!evidence) {
    return (
      <li><Card className="p-4 text-sm">
        <p className="font-medium">{bookmark.chunk_id}</p>
        <p className="mt-1 text-muted">From an earlier corpus version; no longer available.</p>
        <Button variant="ghost" size="sm" className="mt-2" onClick={() => onRemove(bookmark)}>Remove</Button>
      </Card></li>
    )
  }
  const kind = documentKind(evidence)
  const short = excerpt(evidence.content ?? '')
  return (
    <li>
      <Card className="p-4 sm:p-5">
        <h2 className="font-semibold leading-snug text-navy-950">{evidence.title ?? evidence.document_id}</h2>
        <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted">
          <Badge tone={kind.consensus ? 'info' : 'neutral'}>{kind.label}</Badge>
          {evidence.publication_year && <span>{evidence.publication_year}</span>}
          {evidence.section && <span>{evidence.section}</span>}
          <span>· bookmarked {formatDateTime(bookmark.created_at)}</span>
        </div>
        <p className="mt-3 whitespace-pre-line text-sm leading-relaxed text-slate-700">{open ? evidence.content : short.text}{!open && short.truncated && ' …'}</p>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          {short.truncated && <Button variant="ghost" size="sm" onClick={() => setOpen(!open)} aria-expanded={open}>{open ? 'Show less' : 'Show full passage'}</Button>}
          {evidence.source_url && <a href={evidence.source_url} target="_blank" rel="noreferrer noopener" className="inline-flex min-h-9 items-center px-2 text-sm font-semibold text-brand hover:underline">Source ↗<span className="sr-only"> (opens in a new tab)</span></a>}
          {evidence.doi && <a href={`https://doi.org/${evidence.doi}`} target="_blank" rel="noreferrer noopener" className="inline-flex min-h-9 items-center px-2 text-sm text-ink hover:underline">DOI {evidence.doi}</a>}
          <Button variant="ghost" size="sm" className="ml-auto text-danger hover:bg-danger-soft" onClick={() => onRemove(bookmark)}>Remove</Button>
        </div>
      </Card>
    </li>
  )
}

export function BookmarksPage() {
  const bookmarks = useBookmarks()
  const toggle = useToggleBookmark()
  const toast = useToast()
  const [pending, setPending] = useState<Bookmark | null>(null)
  const items = bookmarks.data?.items ?? []
  return (
    <div className="max-w-[960px] space-y-6">
      <PageHeading title="Bookmarks" subtitle="Passages you bookmarked" />
      {bookmarks.isPending ? (
        <div className="space-y-3" aria-busy="true"><ResultSkeleton /><ResultSkeleton /></div>
      ) : bookmarks.isError ? (
        <Notice tone="danger" title="Bookmarks could not be loaded." action={<Button variant="secondary" onClick={() => bookmarks.refetch()}>Try again</Button>}>
          {bookmarks.error.message}
        </Notice>
      ) : items.length === 0 ? (
        <Notice tone="neutral" title="No bookmarks yet" action={<LinkButton to="/app/search">Start a search</LinkButton>}>
          Bookmark a passage from any search result.
        </Notice>
      ) : (
        <ul className="space-y-3">{items.map((b) => <BookmarkRow key={b.snapshot_hash + b.chunk_id} bookmark={b} onRemove={setPending} />)}</ul>
      )}
      <Dialog open={!!pending} onClose={() => setPending(null)} title="Remove this bookmark?"
        description="Only your bookmark is removed."
        actions={<>
          <Button variant="secondary" onClick={() => setPending(null)}>Keep</Button>
          <Button variant="danger" loading={toggle.isPending} onClick={() => pending && toggle.mutate(
            { snapshot: pending.snapshot_hash, chunkId: pending.chunk_id, on: false },
            { onSuccess: () => { setPending(null); toast('Bookmark removed.', 'neutral') }, onError: (e) => toast(e.message, 'danger') },
          )}>Remove</Button>
        </>} />
    </div>
  )
}
