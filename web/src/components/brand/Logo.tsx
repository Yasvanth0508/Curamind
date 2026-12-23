import { Link } from 'react-router-dom'

interface LogoProps {
  to?: string
  tone?: 'light' | 'dark' // light = on porcelain/white, dark = on navy
  className?: string
}

export function LogoMark({ size = 34, tone = 'light' }: { size?: number; tone?: 'light' | 'dark' }) {
  // On navy surfaces the tile gets a lighter fill and hairline so it does not vanish into the background.
  const tile = tone === 'dark' ? 'bg-navy-800 ring-1 ring-white/15' : 'bg-navy-950'
  return (
    <span aria-hidden="true" className={`grid shrink-0 place-items-center rounded-[10px] ${tile}`} style={{ width: size, height: size }}>
      <svg width={size * 0.58} height={size * 0.58} viewBox="0 0 24 24" fill="none">
        <path d="M17.5 6.5A7 7 0 1 0 17.5 17.5" stroke="#5FD3C7" strokeWidth="2.6" strokeLinecap="round" />
        <circle cx="17.6" cy="12" r="2.2" fill="#D9BE85" />
      </svg>
    </span>
  )
}

/** CuraMind wordmark: navy mark + "Cura" + teal "Mind". */
export function Logo({ to = '/', tone = 'light', className = '' }: LogoProps) {
  return (
    <Link to={to} className={`inline-flex items-center gap-2.5 rounded-lg ${className}`} aria-label="CuraMind home">
      <LogoMark tone={tone} />
      <span className={`text-[19px] font-bold tracking-tight ${tone === 'dark' ? 'text-white' : 'text-navy-950'}`}>
        Cura<span className={tone === 'dark' ? 'text-teal-300' : 'text-teal-700'}>Mind</span>
      </span>
    </Link>
  )
}
