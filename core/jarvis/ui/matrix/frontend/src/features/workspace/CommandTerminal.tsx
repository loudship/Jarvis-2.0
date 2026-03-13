import { useEffect, useRef, useState } from 'react'

import { HudPanelToggleStrip } from '../overlay/HudPanelToggleStrip'
import { useCommandTerminalState } from './useCommandTerminalState'

export function CommandTerminal() {
  const savedTimeoutRef = useRef<number | null>(null)
  const [showSavedState, setShowSavedState] = useState(false)
  const {
    dispatchState,
    isSaveDisabled,
    isTidyDisabled,
    options,
    projectionOptions,
    resolvedSelectedTargetId,
    resolvedSelectedProjectionId,
    selectedOption,
    selectedProjection,
    selectedProjectionLabel,
    saveLayout,
    setProjectionId,
    setTargetId,
    statusText,
    statusTone,
    tidyLayout,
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
    <section className="w-full rounded-[2rem] border border-cyan-500/20 bg-black/40 shadow-[0_24px_70px_rgba(0,0,0,0.42)] backdrop-blur-md lg:rounded-full">
      <div className="flex flex-col gap-3 px-4 py-4 lg:flex-row lg:flex-wrap lg:items-center lg:gap-4 lg:px-5 lg:py-3">
        <div className="min-w-[12rem] lg:flex-1">
          <div className="font-mono text-[0.62rem] uppercase tracking-[0.34em] text-cyan-300/68">Ghost Command Station</div>
          <div className="mt-1 text-sm text-cyan-50/82">
            {dispatchState === 'deploying' ? 'Deploy pipeline' : 'Execution ready'}
          </div>
        </div>

        <label className="min-w-[14rem] flex-1 rounded-[1.3rem] border border-cyan-300/12 bg-slate-950/62 px-4 py-3 lg:max-w-[18rem]">
          <span className="font-mono text-[0.58rem] uppercase tracking-[0.24em] text-cyan-300/66">View</span>
          <select
            value={resolvedSelectedProjectionId}
            onChange={(event) => setProjectionId(event.target.value)}
            className="mt-2 w-full rounded-full border border-cyan-300/10 bg-black/32 px-3 py-2 text-sm text-cyan-50 outline-none transition hover:border-cyan-300/24"
          >
            {!projectionOptions.length ? <option value="">Awaiting execution views</option> : null}
            {projectionOptions.map((projection) => (
              <option key={projection.projectionId} value={projection.projectionId}>
                {projection.title} | {projection.status}
              </option>
            ))}
          </select>
          <div className="mt-2 truncate text-[0.72rem] leading-5 text-cyan-100/58">
            {selectedProjection ? selectedProjectionLabel : 'Latest live execution view will appear here.'}
          </div>
        </label>

        <label className="min-w-[15rem] flex-[1.2] rounded-[1.3rem] border border-cyan-300/12 bg-slate-950/62 px-4 py-3 lg:min-w-[18rem]">
          <span className="font-mono text-[0.58rem] uppercase tracking-[0.24em] text-cyan-300/66">Pipeline Target</span>
          <select
            value={resolvedSelectedTargetId}
            onChange={(event) => setTargetId(event.target.value)}
            className="mt-2 w-full rounded-full border border-cyan-300/10 bg-black/32 px-3 py-2 text-sm text-cyan-50 outline-none transition hover:border-cyan-300/24"
          >
            {!options.length ? <option value="">No executable target available</option> : null}
            {options.map((option) => (
              <option key={option.id} value={option.id}>
                {option.label}
              </option>
            ))}
          </select>
          <div className="mt-2 text-[0.72rem] leading-5 text-cyan-100/58">
            {selectedOption?.description ?? 'Select a blueprint or rule target to arm the command station.'}
          </div>
        </label>

        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={isTidyDisabled}
            onClick={tidyLayout}
            className="rounded-full border border-cyan-300/14 bg-black/28 px-5 py-3 font-mono text-[0.72rem] uppercase tracking-[0.28em] text-cyan-100/74 transition enabled:hover:border-cyan-300/28 enabled:hover:bg-cyan-400/8 disabled:cursor-not-allowed disabled:opacity-45"
          >
            [ TIDY ]
          </button>

          <button
            type="button"
            disabled={isSaveDisabled}
            onClick={() => {
              saveLayout()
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
              'rounded-full border px-5 py-3 font-mono text-[0.72rem] uppercase tracking-[0.28em] transition disabled:cursor-not-allowed disabled:opacity-45',
              showSavedState
                ? 'border-emerald-300/30 bg-emerald-400/12 text-emerald-50'
                : 'border-cyan-300/14 bg-black/28 text-cyan-100/74 enabled:hover:border-cyan-300/28 enabled:hover:bg-cyan-400/8',
            ].join(' ')}
          >
            {showSavedState ? 'Saved' : '[ Save Layout ]'}
          </button>
        </div>

        <button
          type="button"
          disabled={isExecuteDisabled}
          onClick={execute}
          className="rounded-full border border-cyan-200/22 bg-[radial-gradient(circle_at_top,rgba(103,232,249,0.24),rgba(34,211,238,0.12)_42%,rgba(3,7,18,0.96)_100%)] px-6 py-3 font-mono text-[0.82rem] uppercase tracking-[0.34em] text-cyan-50 transition enabled:hover:border-cyan-100/44 enabled:hover:shadow-[0_0_38px_rgba(34,211,238,0.2)] disabled:cursor-not-allowed disabled:opacity-45"
        >
          {dispatchState === 'deploying' ? 'Deploying...' : '[ Execute ]'}
        </button>

        <div className="min-w-[14rem] flex-1 rounded-[1.3rem] border border-cyan-300/10 bg-black/24 px-4 py-3 text-[0.72rem] leading-5 text-cyan-100/68">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-[0.58rem] uppercase tracking-[0.22em] text-cyan-300/62">Status</span>
            <span
              className={[
                'rounded-full border px-2.5 py-1 font-mono text-[0.52rem] uppercase tracking-[0.18em]',
                statusTone === 'error'
                  ? 'border-rose-300/20 bg-rose-400/10 text-rose-100/84'
                  : statusTone === 'warning'
                    ? 'border-amber-300/20 bg-amber-300/10 text-amber-50/82'
                    : 'border-cyan-300/14 bg-cyan-400/8 text-cyan-100/76',
              ].join(' ')}
            >
              {statusTone}
            </span>
          </div>
          <div className="mt-2">{statusText}</div>
        </div>

        <div className="rounded-[1.3rem] border border-cyan-300/10 bg-black/24 px-4 py-3 lg:ml-auto">
          <div className="mb-2 font-mono text-[0.58rem] uppercase tracking-[0.22em] text-cyan-300/62">HUD</div>
          <HudPanelToggleStrip />
        </div>
      </div>
    </section>
  )
}
