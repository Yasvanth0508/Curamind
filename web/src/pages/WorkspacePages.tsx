import { Link } from 'react-router-dom'
import { useLogout, useMe } from '../api/hooks'
import { Card } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'

export function SettingsPage() {
  const me = useMe()
  const logout = useLogout()
  return (
    <div className="max-w-[720px] space-y-6">
      <h1 className="font-serif text-[28px] font-semibold tracking-[-0.01em] text-navy-950">Settings</h1>
      <Card className="p-5">
        <h2 className="font-semibold">Account</h2>
        <dl className="mt-3 grid gap-2 text-sm sm:grid-cols-[10rem_1fr]">
          <dt className="text-muted">Email</dt><dd>{me.data?.email ?? '—'}</dd>
          <dt className="text-muted">Sign-in method</dt><dd className="capitalize">{me.data?.provider ?? '—'}</dd>
        </dl>
        <Button variant="secondary" className="mt-4" onClick={() => logout.mutate()} loading={logout.isPending} loadingLabel="Signing out…">
          Sign out
        </Button>
      </Card>
      <Card className="p-5 text-sm">
        <h2 className="font-semibold">Data and retention</h2>
        <ul className="mt-3 list-disc space-y-1 pl-5 text-slate-700">
          <li>Private to your account.</li>
          <li>Searches: 24 hours · saved: 30 days · bookmarks: until removed.</li>
          <li>Synthetic cases only.</li>
        </ul>
      </Card>
      <Card className="p-5 text-sm">
        <h2 className="font-semibold">System</h2>
        <div className="mt-3 flex flex-wrap gap-3">
          <Link to="/app/status" className="font-medium text-teal-700 hover:underline">System status</Link>
          <Link to="/app/design" className="font-medium text-teal-700 hover:underline">Design system preview</Link>
        </div>
      </Card>
    </div>
  )
}
