import { ChevronRight } from 'lucide-react'
import { useId, useState, type ReactNode } from 'react'

interface DisclosureProps {
  title: ReactNode
  summary?: ReactNode
  defaultOpen?: boolean
  children: ReactNode
}

/** Accessible expand/collapse section (button + region, aria-expanded). */
export function Disclosure({ title, summary, defaultOpen = false, children }: DisclosureProps) {
  const [open, setOpen] = useState(defaultOpen)
  const id = useId()
  return (
    <div className="border-b border-border last:border-b-0">
      <h3>
        <button type="button" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}
          className="flex min-h-12 w-full items-center gap-2.5 px-4 py-2 text-left text-sm font-semibold text-navy-950 hover:bg-subtle">
          <ChevronRight size={16} aria-hidden="true" className={`shrink-0 text-muted transition-transform motion-reduce:transition-none ${open ? 'rotate-90' : ''}`} />
          <span className="flex-1">{title}</span>
          {summary && <span className="text-xs font-normal text-muted">{summary}</span>}
        </button>
      </h3>
      <div id={id} role="region" hidden={!open} className="px-4 pb-4 pt-1">{children}</div>
    </div>
  )
}
