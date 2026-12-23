import { useReady } from '../api/hooks'
import { LoadingDots } from '../components/Loading'

export function StatusPage() {
  const ready = useReady()
  return (
    <section className="space-y-4">
      <h1 className="text-2xl font-semibold">System status</h1>
      {ready.isPending && <LoadingDots label="Checking snapshot, stores and models (first check loads the engine)…" />}
      {ready.isError && <p role="alert" className="text-sm text-danger">Cannot reach the API.</p>}
      {ready.data && (
        <>
          <p className={`text-sm font-semibold ${ready.data.ready ? 'text-brand' : 'text-warn'}`}>
            {ready.data.ready ? 'All components ready' : 'One or more components are not ready'}
          </p>
          <ul className="divide-y divide-line rounded-xl border border-line bg-white">
            {Object.entries(ready.data.components).map(([name, status]) => (
              <li key={name} className="flex items-center gap-3 px-4 py-3 text-sm">
                <span className={`h-2.5 w-2.5 rounded-full ${status.ok ? 'bg-brand' : 'bg-danger'}`} aria-hidden="true" />
                <span className="font-medium capitalize">{name}</span>
                <span className="ml-auto text-muted">{status.ok ? 'OK' : 'Problem'}</span>
              </li>
            ))}
          </ul>
          <button onClick={() => ready.refetch()} className="text-sm font-medium text-brand hover:underline">Check again</button>
        </>
      )}
    </section>
  )
}
