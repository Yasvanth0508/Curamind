/** Three-dot teal pulse (900 ms cycle); static marks under reduced motion (see index.css). */
export function LoadingDots({ label }: { label: string }) {
  return (
    <span className="inline-flex items-center gap-3 text-sm text-muted">
      <span className="inline-flex gap-1" aria-hidden="true">
        <span className="cm-dot h-2 w-2 rounded-full bg-brand" />
        <span className="cm-dot h-2 w-2 rounded-full bg-brand" />
        <span className="cm-dot h-2 w-2 rounded-full bg-brand" />
      </span>
      {label}
    </span>
  )
}

/** Reserves the space of one result card while loading. */
export function ResultSkeleton() {
  return (
    <div className="animate-pulse rounded-xl border border-line bg-white p-5 motion-reduce:animate-none" aria-hidden="true">
      <div className="flex gap-4">
        <div className="h-8 w-8 rounded-full bg-line" />
        <div className="flex-1">
          <div className="h-4 w-2/3 rounded bg-line" />
          <div className="mt-2 h-3 w-1/3 rounded bg-line" />
          <div className="mt-4 h-3 w-full rounded bg-line" />
          <div className="mt-2 h-3 w-5/6 rounded bg-line" />
        </div>
      </div>
    </div>
  )
}
