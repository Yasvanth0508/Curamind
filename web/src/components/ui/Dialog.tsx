import { useEffect, useId, useRef, type ReactNode } from 'react'

interface DialogProps {
  open: boolean
  onClose: () => void
  title: string
  description?: ReactNode
  children?: ReactNode
  actions?: ReactNode
}

/** Modal built on the native <dialog>: focus trap, Escape to close, focus returns to the opener. */
export function Dialog({ open, onClose, title, description, children, actions }: DialogProps) {
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  const descriptionId = useId()
  useEffect(() => {
    const dialog = ref.current
    if (!dialog) return
    if (open && !dialog.open) dialog.showModal()
    if (!open && dialog.open) dialog.close()
  }, [open])
  return (
    <dialog
      ref={ref} onClose={onClose} aria-labelledby={titleId} aria-describedby={description ? descriptionId : undefined}
      onClick={(e) => { if (e.target === ref.current) onClose() }}
      className="m-auto w-[min(32rem,calc(100vw-2rem))] rounded-xl border border-line bg-white p-0 text-ink shadow-xl"
    >
      <div className="p-6">
        <h2 id={titleId} className="text-lg font-semibold">{title}</h2>
        {description && <div id={descriptionId} className="mt-2 text-sm text-muted">{description}</div>}
        {children && <div className="mt-4">{children}</div>}
        {actions && <div className="mt-6 flex flex-wrap justify-end gap-2">{actions}</div>}
      </div>
    </dialog>
  )
}

interface DrawerProps {
  open: boolean
  onClose: () => void
  label: string
  children: ReactNode
}

/** Left slide-in navigation drawer for narrow screens (same native-dialog behaviour). */
export function Drawer({ open, onClose, label, children }: DrawerProps) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = ref.current
    if (!dialog) return
    if (open && !dialog.open) dialog.showModal()
    if (!open && dialog.open) dialog.close()
  }, [open])
  return (
    <dialog ref={ref} onClose={onClose} aria-label={label}
      onClick={(e) => { if (e.target === ref.current) onClose() }}
      className="cm-drawer m-0 h-full max-h-none w-72 max-w-[85vw] border-r border-line bg-white p-0 text-ink">
      {children}
    </dialog>
  )
}
