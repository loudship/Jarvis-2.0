import { useEffect, useRef, useState } from 'react'

import { HudPanelToggleStrip } from '../overlay/HudPanelToggleStrip'
import { useCommandTerminalState } from './useCommandTerminalState'

export function CommandTerminal() {
  const savedTimeoutRef = useRef<number | null>(null)
  const [showSavedState, setShowSavedState] = useState(false)
  const {
    dispatchState,
    options,
    resolvedSelectedTargetId,
    selectedOption,
    setTargetId,
    statusText,
    statusTone,
    isExecuteDisabled,
    execute,
  } = useCommandTerminalState()

  useEffect(
    () => () => {
      if (savedTimeoutRef.current) {
        window.clearTimeout(savedTimeoutRef.current)
      }
    },
    [],
  )

  return (
    <section className="rounded-[1.75rem] border border-cyan-300/12 bg-[linear-gradient(180deg,rgba(2,6,23,0.94),rgba(2,12,18,0.9))] shadow-[0_24px_70px_rgba(0,0,0,0.36)] backdrop-blur-2xl">
      <div className="flex flex-col gap-3 px-5 py-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="font-mono text-[0.66rem] uppercase tracking-[0.38em] text-cyan-300/70">Command Terminal</div>
            <div className="mt-1 text-sm text-cyan-50/84">The prompt now lives in a floating pad. This dock keeps targeting, execution, save, and HUD control states in one place.</div>
          </div>
          <div className="rounded-full border border-cyan-300/12 bg-black/35 px-3 py-2 font-mono text-[0.64rem] uppercase tracking-[0.24em] text-cyan-300/68">
            {dispatchState === 'deploying' ? 'Deploy Pipeline' : 'Execution Ready'}
          </div>
        </div>

        <div className="flex flex-wrap items-stretch gap-3">
          <label className="min-w-[18rem] flex-1 rounded-[1.35rem] border border-cyan-300/12 bg-black/38 px-4 py-3">
            <span className="font-mono text-[0.62rem] uppercase tracking-[0.28em] text-cyan-300/68">Pipeline Target</span>
            <select
              value={resolvedSelectedTargetId}
              onChange={(event) => setTargetId(event.target.value)}
              className="mt-3 w-full rounded-2xl border border-cyan-300/12 bg-slate-950/78 px-3 py-3 text-sm text-cyan-50 outline-none transition hover:border-cyan-300/28"
            >
              {!options.length ? <option value="">No executable target available</option> : null}
              {options.map((option) => (
                <option key={option.id} value={option.id}>
                  {option.label}
                </option>
              ))}
            </select>
            <div className="mt-3 text-[0.72rem] leading-5 text-cyan-100/62">
              {selectedOption?.description ?? 'Select a blueprint or rule target to arm the terminal.'}
            </div>
          </label>

          <button
            type="button"
            disabled={isExecuteDisabled}
            onClick={execute}
            className="min-h-[7.2rem] min-w-[12rem] rounded-[1.35rem] border border-cyan-200/22 bg-[radial-gradient(circle_at_top,rgba(103,232,249,0.24),rgba(34,211,238,0.12)_42%,rgba(3,7,18,0.96)_100%)] px-5 py-3 font-mono text-[0.92rem] uppercase tracking-[0.34em] text-cyan-50 transition enabled:hover:border-cyan-100/44 enabled:hover:shadow-[0_0_38px_rgba(34,211,238,0.2)] disabled:cursor-not-allowed disabled:opacity-45"
          >
            {dispatchState === 'deploying' ? 'Deploying...' : '[ Execute ]'}
          </button>

          <button
            type="button"
            onClick={() => {
              setShowSavedState(true)
              if (savedTimeoutRef.current) {
                window.clearTimeout(savedTimeoutRef.current)
              }
              savedTimeoutRef.current = window.setTimeout(() => {
                setShowSavedState(false)
                savedTimeoutRef.current = null
              }, 1400)
            }}
            className={[
              'min-h-[7.2rem] min-w-[10.5rem] rounded-[1.35rem] border px-4 py-3 font-mono text-[0.72rem] uppercase tracking-[0.28em] transition',
              showSavedState
                ? 'border-emerald-300/30 bg-emerald-400/12 text-emerald-50'
                : 'border-cyan-300/14 bg-black/35 text-cyan-100/74 hover:border-cyan-300/28 hover:bg-cyan-400/8',
            ].join(' ')}
          >
            {showSavedState ? 'Saved' : 'Save Layout'}
          </button>

          <div
            className={[
              'min-w-[16rem] flex-1 rounded-[1.35rem] border px-4 py-3 text-[0.72rem] leading-6',
              statusTone === 'error'
                ? 'border-rose-300/18 bg-rose-400/10 text-rose-100/86'
                : statusTone === 'warning'
                  ? 'border-amber-300/18 bg-amber-300/10 text-amber-50/82'
                  : 'border-cyan-300/10 bg-black/30 text-cyan-100/68',
            ].join(' ')}
          >
            <div className="font-mono text-[0.58rem] uppercase tracking-[0.22em] text-cyan-300/62">Terminal Status</div>
            <div className="mt-2">{statusText}</div>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 rounded-[1.15rem] border border-cyan-300/10 bg-black/24 px-4 py-3">
          <div className="font-mono text-[0.62rem] uppercase tracking-[0.28em] text-cyan-300/64">HUD Control Bar</div>
          <HudPanelToggleStrip />
        </div>
      </div>
    </section>
  )
}
