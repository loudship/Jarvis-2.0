type RadialAction = 'purge' | 'clone' | 'bypass' | 'rename'

type RadialActionMenuProps = {
  anchor: { x: number; y: number }
  bypassed: boolean
  onAction: (action: RadialAction) => void
}

const ACTIONS: Array<{
  id: RadialAction
  label: string
  className: string
  style: { left?: string; right?: string; top?: string; bottom?: string; transform?: string }
}> = [
  {
    id: 'purge',
    label: 'PURGE',
    className: 'border-rose-300/26 bg-rose-400/12 text-rose-50 hover:border-rose-200/38 hover:bg-rose-400/18',
    style: { top: '0.1rem', left: '50%', transform: 'translate(-50%, -50%)' },
  },
  {
    id: 'clone',
    label: 'CLONE',
    className: 'border-cyan-300/24 bg-cyan-400/12 text-cyan-50 hover:border-cyan-200/38 hover:bg-cyan-400/18',
    style: { right: '0.1rem', top: '50%', transform: 'translate(50%, -50%)' },
  },
  {
    id: 'bypass',
    label: 'BYPASS',
    className: 'border-amber-300/24 bg-amber-300/12 text-amber-50 hover:border-amber-200/36 hover:bg-amber-300/18',
    style: { bottom: '0.1rem', left: '50%', transform: 'translate(-50%, 50%)' },
  },
  {
    id: 'rename',
    label: 'RENAME',
    className: 'border-violet-300/24 bg-violet-400/12 text-violet-50 hover:border-violet-200/36 hover:bg-violet-400/18',
    style: { left: '0.1rem', top: '50%', transform: 'translate(-50%, -50%)' },
  },
]

export function RadialActionMenu({ anchor, bypassed, onAction }: RadialActionMenuProps) {
  return (
    <div
      className="absolute z-40 h-44 w-44 -translate-x-1/2 -translate-y-1/2"
      style={{ left: anchor.x, top: anchor.y }}
    >
      <svg viewBox="0 0 176 176" className="absolute inset-0 h-full w-full">
        <defs>
          <radialGradient id="radial-bloom" cx="50%" cy="50%" r="60%">
            <stop offset="0%" stopColor="rgba(34,211,238,0.24)" />
            <stop offset="55%" stopColor="rgba(34,211,238,0.08)" />
            <stop offset="100%" stopColor="rgba(15,23,42,0)" />
          </radialGradient>
        </defs>
        <circle cx="88" cy="88" r="70" fill="url(#radial-bloom)" />
        <circle cx="88" cy="88" r="46" fill="rgba(2,6,23,0.84)" stroke="rgba(34,211,238,0.26)" strokeWidth="1.5" />
        <circle cx="88" cy="88" r="20" fill={bypassed ? 'rgba(251,191,36,0.16)' : 'rgba(34,211,238,0.16)'} stroke="rgba(226,232,240,0.18)" strokeWidth="1.5" />
        <path d="M88 14v32M88 130v32M14 88h32M130 88h32" stroke="rgba(34,211,238,0.18)" strokeWidth="1.5" />
      </svg>

      <div className="absolute inset-0">
        {ACTIONS.map((action) => (
          <button
            key={action.id}
            type="button"
            onClick={() => onAction(action.id)}
            className={[
              'absolute rounded-full border px-3 py-2 font-mono text-[0.62rem] uppercase tracking-[0.24em] shadow-[0_10px_30px_rgba(0,0,0,0.36)] transition',
              action.className,
            ].join(' ')}
            style={action.style}
          >
            {action.label}
          </button>
        ))}
      </div>
    </div>
  )
}
