import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from 'react'
import type { Tone } from './Badge'

interface ToastItem {
  id: number
  tone: Tone
  message: string
}

const ToastContext = createContext<(message: string, tone?: Tone) => void>(() => {})

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([])
  const next = useRef(1)
  const dismiss = useCallback((id: number) => setItems((all) => all.filter((t) => t.id !== id)), [])
  const show = useCallback((message: string, tone: Tone = 'neutral') => {
    const id = next.current++
    setItems((all) => [...all.slice(-2), { id, tone, message }])
    window.setTimeout(() => dismiss(id), 6000)
  }, [dismiss])
  const value = useMemo(() => show, [show])
  const tones: Record<Tone, string> = {
    neutral: 'border-line', brand: 'border-brand', warn: 'border-warn', danger: 'border-danger', info: 'border-info',
  }
  return (
    <ToastContext.Provider value={value}>
      {children}
      <div aria-live="polite" className="pointer-events-none fixed inset-x-0 bottom-4 z-50 flex flex-col items-center gap-2 px-4">
        {items.map((toast) => (
          <div key={toast.id} role="status"
            className={`cm-fade-in pointer-events-auto flex max-w-md items-start gap-3 rounded-lg border-l-4 bg-white px-4 py-3 text-sm text-ink shadow-lg ${tones[toast.tone]}`}>
            <span className="flex-1">{toast.message}</span>
            <button onClick={() => dismiss(toast.id)} className="-m-1 min-h-8 min-w-8 rounded text-muted hover:text-ink" aria-label="Dismiss notification">✕</button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  )
}

export const useToast = () => useContext(ToastContext)
