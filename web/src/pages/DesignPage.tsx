import { useState } from 'react'
import { LoadingDots, ResultSkeleton } from '../components/Loading'
import { Badge, Card, Notice } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'
import { Dialog } from '../components/ui/Dialog'
import { Disclosure } from '../components/ui/Disclosure'
import { Checkbox, Select, TextArea, TextInput } from '../components/ui/Fields'
import { useToast } from '../components/ui/Toast'

const TOKENS: Record<string, string> = {
  porcelain: '#F7F7F4', white: '#FFFFFF', subtle: '#F1F3F5', 'navy-950': '#0B1B2B', 'slate-700': '#334155',
  muted: '#5A6B7D', 'teal-700': '#0B625E', 'teal-800': '#0A4F4C', 'teal-50': '#EEF8F7', 'teal-300': '#5FD3C7',
  'gold-300': '#D9BE85', warn: '#A15C07', 'warn-soft': '#FFF7EB', danger: '#B42318', 'danger-soft': '#FEF3F2',
  info: '#2B59C3', 'info-soft': '#EFF4FF', success: '#15803D', 'success-soft': '#EFFAF3',
}
const PAIRS: [string, string][] = [
  ['navy-950', 'porcelain'], ['navy-950', 'white'], ['slate-700', 'white'], ['muted', 'white'], ['muted', 'porcelain'],
  ['muted', 'subtle'], ['white', 'teal-700'], ['white', 'teal-800'], ['teal-700', 'white'], ['teal-700', 'porcelain'],
  ['teal-800', 'teal-50'], ['white', 'navy-950'], ['teal-300', 'navy-950'], ['gold-300', 'navy-950'],
  ['warn', 'warn-soft'], ['danger', 'danger-soft'], ['info', 'info-soft'], ['success', 'success-soft'],
]

function luminance(hex: string) {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!
}
export function contrast(a: string, b: string) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi! + 0.05) / (lo! + 0.05)
}

/** Component preview with a live WCAG contrast check of every text/background token pair. */
export function DesignPage() {
  const [dialog, setDialog] = useState(false)
  const toast = useToast()
  const checks = PAIRS.map(([fg, bg]) => ({ fg, bg, ratio: contrast(TOKENS[fg]!, TOKENS[bg]!) }))
  const allPass = checks.every((c) => c.ratio >= 4.5)
  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-semibold">Design system</h1>
        <p className="mt-1 text-sm text-muted">Tokens, components and states used across CuraMind. Every control is reachable with Tab and operable with Enter/Space.</p>
      </div>

      <section aria-labelledby="contrast" className="space-y-3">
        <h2 id="contrast" className="text-lg font-semibold">Contrast (WCAG 2.2 AA, text ≥ 4.5:1)</h2>
        <Badge tone={allPass ? 'brand' : 'danger'}>{allPass ? '✓ All pairs pass' : '✕ Some pairs fail'}</Badge>
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
          {checks.map(({ fg, bg, ratio }) => (
            <div key={fg + bg} className="flex items-center justify-between rounded-lg border border-line p-3 text-sm"
              style={{ background: TOKENS[bg], color: TOKENS[fg] }}>
              <span>{fg} on {bg}</span>
              <strong>{ratio.toFixed(2)}:1 {ratio >= 4.5 ? 'AA ✓' : 'fail'}</strong>
            </div>
          ))}
        </div>
      </section>

      <section className="space-y-3">
        <h2 className="text-lg font-semibold">Buttons</h2>
        <div className="flex flex-wrap gap-3">
          <Button>Primary</Button>
          <Button variant="secondary">Secondary</Button>
          <Button variant="ghost">Ghost</Button>
          <Button variant="danger">Delete</Button>
          <Button loading loadingLabel="Saving…">Save</Button>
          <Button disabled>Disabled</Button>
        </div>
      </section>

      <section className="space-y-3">
        <h2 className="text-lg font-semibold">Badges and notices</h2>
        <div className="flex flex-wrap gap-2">
          <Badge>Neutral</Badge><Badge tone="brand">✓ Matched</Badge><Badge tone="warn">! Unavailable</Badge>
          <Badge tone="danger">✕ Failed</Badge><Badge tone="info">Expert consensus</Badge>
        </div>
        <div className="grid gap-3 md:grid-cols-2">
          <Notice tone="info" title="Information">Graph found no matching relationships.</Notice>
          <Notice tone="warn" title="Warning">One retrieval method was unavailable.</Notice>
          <Notice tone="danger" title="Error">The search failed. No results were published.</Notice>
          <Notice tone="brand" title="Success">Password updated.</Notice>
        </div>
      </section>

      <section className="space-y-3">
        <h2 className="text-lg font-semibold">Form controls</h2>
        <Card className="grid gap-4 p-5 sm:grid-cols-2">
          <TextInput label="Age" placeholder="Unknown" suffix="years" hint="0–120" />
          <TextInput label="Weight" defaultValue="900" suffix="kg" error="Enter 2–400 kg" />
          <Select label="Smoking"><option>Unknown</option><option>Never smoked</option></Select>
          <TextArea label="Symptoms" rows={2} placeholder="Unknown" />
          <Checkbox label="This is a synthetic case" />
        </Card>
      </section>

      <section className="space-y-3">
        <h2 className="text-lg font-semibold">Disclosure, dialog and toast</h2>
        <Card className="overflow-hidden">
          <Disclosure title="Demographics" summary="Unknown" defaultOpen><p className="text-sm">Group content.</p></Disclosure>
          <Disclosure title="Symptoms" summary={<Badge tone="brand">1 added</Badge>}><p className="text-sm">Group content.</p></Disclosure>
        </Card>
        <div className="flex flex-wrap gap-3">
          <Button variant="secondary" onClick={() => setDialog(true)}>Open dialog</Button>
          <Button variant="secondary" onClick={() => toast('Search saved for 30 days.', 'brand')}>Show toast</Button>
        </div>
        <Dialog open={dialog} onClose={() => setDialog(false)} title="Delete this search?"
          description="The search and its results are removed permanently. Evidence publications are not affected."
          actions={<><Button variant="secondary" onClick={() => setDialog(false)}>Keep</Button><Button variant="danger" onClick={() => setDialog(false)}>Delete</Button></>} />
      </section>

      <section className="space-y-3">
        <h2 className="text-lg font-semibold">Loading</h2>
        <LoadingDots label="Searching evidence…" />
        <ResultSkeleton />
      </section>
    </div>
  )
}
