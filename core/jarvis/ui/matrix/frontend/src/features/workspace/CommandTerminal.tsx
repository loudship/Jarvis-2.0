import { useEffect, useMemo, useRef } from 'react'

import { buildBlueprintSubmissionCommand, buildRuleTriggerCommand } from './dispatchExecution'
import { selectActiveProjection, useCanvasStore, useExecutionStore, useTransportStore } from '../../store/matrixStore'
import type { BridgeRuleTarget } from '../../types/bridge'

const EMPTY_NODE_OVERRIDES: Record<string, { x: number; y: number }> = {}
const EMPTY_SIZE_OVERRIDES: Record<string, { width: number; height: number }> = {}
const EMPTY_EDGE_OVERRIDES: Record<
  string,
  {
    id: string
    source: string
    target: string
    sourceHandle?: string
    targetHandle?: string
  }
> = {}

type CommandTargetOption =
  | {
      id: 'canvas-blueprint'
      kind: 'canvas_blueprint'
      label: string
      description: string
    }
  | {
      id: `rule:${string}`
      kind: 'rule'
      label: string
      description: string
      ruleTarget: BridgeRuleTarget
    }

function describeProjection(projectionLabel: string, status: string): string {
  return `${projectionLabel} | ${status || 'idle'}`
}

export function CommandTerminal() {
  const prompt = useTransportStore((state) => state.commandTerminal.prompt)
  const selectedTargetId = useTransportStore((state) => state.commandTerminal.selectedTargetId)
  const dispatchState = useTransportStore((state) => state.commandTerminal.dispatchState)
  const lastError = useTransportStore((state) => state.commandTerminal.lastError)
  const pendingExecution = useTransportStore((state) => state.commandTerminal.pendingExecution)
  const uiSessionId = useTransportStore((state) => state.uiSessionId)
  const heartbeatKey = useTransportStore((state) => state.heartbeatKey)
  const availableRuleTargets = useTransportStore((state) => state.availableRuleTargets)
  const enqueueCommand = useTransportStore((state) => state.enqueueCommand)
  const setCommandPrompt = useTransportStore((state) => state.setCommandPrompt)
  const setCommandTargetId = useTransportStore((state) => state.setCommandTargetId)
  const beginTerminalDispatch = useTransportStore((state) => state.beginTerminalDispatch)
  const clearTerminalError = useTransportStore((state) => state.clearTerminalError)

  const activeProjection = useCanvasStore(selectActiveProjection)
  const selectedProjectionId = useCanvasStore((state) => state.selectedProjectionId)
  const nodePositionOverrides = useCanvasStore(
    (state) => state.nodePositionOverrides[selectedProjectionId] ?? EMPTY_NODE_OVERRIDES,
  )
  const nodeSizeOverrides = useCanvasStore(
    (state) => state.nodeSizeOverrides[selectedProjectionId] ?? EMPTY_SIZE_OVERRIDES,
  )
  const manualEdgeOverrides = useCanvasStore(
    (state) => state.manualEdgeOverrides[selectedProjectionId] ?? EMPTY_EDGE_OVERRIDES,
  )
  const selectProjection = useCanvasStore((state) => state.selectProjection)
  const clearSelectedNode = useCanvasStore((state) => state.clearSelectedNode)
  const execution = useExecutionStore((state) =>
    activeProjection?.executionId ? state.pipelineExecutions[activeProjection.executionId] : undefined,
  )

  const textareaRef = useRef<HTMLTextAreaElement | null>(null)

  const options = useMemo<CommandTargetOption[]>(() => {
    const nextOptions: CommandTargetOption[] = []
    if (activeProjection?.family === 'pipeline' && execution) {
      nextOptions.push({
        id: 'canvas-blueprint',
        kind: 'canvas_blueprint',
        label: 'Selected Canvas Blueprint',
        description: describeProjection(activeProjection.title, activeProjection.status),
      })
    } else if (pendingExecution && selectedProjectionId === pendingExecution.projectionId) {
      nextOptions.push({
        id: 'canvas-blueprint',
        kind: 'canvas_blueprint',
        label: 'Selected Canvas Blueprint',
        description: 'Awaiting execution projection bootstrap...',
      })
    }

    nextOptions.push(
      ...availableRuleTargets.map((ruleTarget) => ({
        id: `rule:${ruleTarget.rule_id}` as const,
        kind: 'rule' as const,
        label: ruleTarget.title,
        description: ruleTarget.description,
        ruleTarget,
      })),
    )

    return nextOptions
  }, [activeProjection, availableRuleTargets, execution, pendingExecution, selectedProjectionId])

  useEffect(() => {
    const textarea = textareaRef.current
    if (!textarea) {
      return
    }
    textarea.style.height = '0px'
    textarea.style.height = `${Math.min(220, textarea.scrollHeight)}px`
  }, [prompt])

  const resolvedSelectedTargetId = useMemo(() => {
    if (!options.length) {
      return ''
    }

    if (options.some((option) => option.id === selectedTargetId)) {
      return selectedTargetId
    }

    if (
      selectedTargetId === 'canvas-blueprint' &&
      pendingExecution &&
      selectedProjectionId === pendingExecution.projectionId
    ) {
      return selectedTargetId
    }

    return options[0]?.id ?? ''
  }, [options, pendingExecution, selectedProjectionId, selectedTargetId])

  const selectedOption = options.find((option) => option.id === resolvedSelectedTargetId) ?? options[0]
  const blueprintValidation = useMemo(
    () =>
      selectedOption?.kind === 'canvas_blueprint'
        ? buildBlueprintSubmissionCommand({
            prompt,
            projection: activeProjection,
            execution,
            uiSessionId,
            heartbeatKey,
            positionOverrides: nodePositionOverrides,
            sizeOverrides: nodeSizeOverrides,
            manualEdgeOverrides,
          })
        : null,
    [
      activeProjection,
      execution,
      heartbeatKey,
      manualEdgeOverrides,
      nodePositionOverrides,
      nodeSizeOverrides,
      prompt,
      selectedOption?.kind,
      uiSessionId,
    ],
  )

  const disabledReason =
    dispatchState === 'deploying'
      ? 'Execution command is already deploying.'
      : !selectedOption
        ? 'Select a pipeline target to activate the command center.'
        : selectedOption.kind === 'canvas_blueprint' && !activeProjection && pendingExecution
          ? 'Awaiting execution projection bootstrap.'
        : selectedOption.kind === 'canvas_blueprint'
          ? blueprintValidation && !blueprintValidation.ok
            ? blueprintValidation.error
            : ''
          : ''

  const statusText = lastError || disabledReason || (selectedOption ? selectedOption.description : 'Awaiting target selection.')

  return (
    <section className="rounded-[1.75rem] border border-cyan-300/12 bg-[linear-gradient(180deg,rgba(2,6,23,0.94),rgba(2,12,18,0.9))] shadow-[0_24px_70px_rgba(0,0,0,0.36)] backdrop-blur-2xl">
      <div className="flex flex-col gap-4 px-5 py-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="font-mono text-[0.66rem] uppercase tracking-[0.38em] text-cyan-300/70">Command Terminal</div>
            <div className="mt-1 text-sm text-cyan-50/84">Convert the matrix from passive telemetry into an active execution surface.</div>
          </div>
          <div className="rounded-full border border-cyan-300/12 bg-black/35 px-3 py-2 font-mono text-[0.64rem] uppercase tracking-[0.24em] text-cyan-300/68">
            {dispatchState === 'deploying' ? 'Deploy Pipeline' : 'Execution Ready'}
          </div>
        </div>

        <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_18rem_11rem]">
          <label className="flex min-h-[7.25rem] flex-col rounded-[1.35rem] border border-cyan-300/12 bg-black/38 px-4 py-3">
            <span className="font-mono text-[0.62rem] uppercase tracking-[0.28em] text-cyan-300/68">Primary Prompt</span>
            <textarea
              ref={textareaRef}
              value={prompt}
              onChange={(event) => {
                setCommandPrompt(event.target.value)
                clearTerminalError()
              }}
              placeholder="Type the instruction that should drive the next execution..."
              rows={1}
              className="mt-3 min-h-[4.5rem] resize-none overflow-y-auto border-0 bg-transparent text-sm leading-6 text-cyan-50/88 outline-none placeholder:text-cyan-300/38"
            />
          </label>

          <label className="flex flex-col rounded-[1.35rem] border border-cyan-300/12 bg-black/38 px-4 py-3">
            <span className="font-mono text-[0.62rem] uppercase tracking-[0.28em] text-cyan-300/68">Pipeline Target</span>
            <select
              value={resolvedSelectedTargetId}
              onChange={(event) => {
                setCommandTargetId(event.target.value)
                clearTerminalError()
              }}
              className="mt-3 rounded-2xl border border-cyan-300/12 bg-slate-950/78 px-3 py-3 text-sm text-cyan-50 outline-none transition hover:border-cyan-300/28"
            >
              {!options.length ? <option value="">No executable target available</option> : null}
              {options.map((option) => (
                <option key={option.id} value={option.id}>
                  {option.label}
                </option>
              ))}
            </select>
            <div className="mt-3 text-[0.72rem] leading-5 text-cyan-100/62">{selectedOption?.description ?? 'Select a blueprint or rule target to arm the terminal.'}</div>
          </label>

          <button
            type="button"
            disabled={dispatchState === 'deploying' || Boolean(disabledReason)}
            onClick={() => {
              if (!selectedOption) {
                return
              }

              if (selectedOption.kind === 'rule') {
                const ruleResult = buildRuleTriggerCommand(prompt, selectedOption.ruleTarget)
                if (!ruleResult.ok) {
                  return
                }
                beginTerminalDispatch(ruleResult.command.command_id, 'rule', null)
                enqueueCommand(ruleResult.command, ruleResult.meta)
                return
              }

              const blueprintResult = buildBlueprintSubmissionCommand({
                prompt,
                projection: activeProjection,
                execution,
                uiSessionId,
                heartbeatKey,
                positionOverrides: nodePositionOverrides,
                sizeOverrides: nodeSizeOverrides,
                manualEdgeOverrides,
              })
              if (!blueprintResult.ok) {
                return
              }

              beginTerminalDispatch(blueprintResult.command.command_id, 'canvas_blueprint', {
                executionId: blueprintResult.command.execution_id,
                projectionId: blueprintResult.focusProjectionId,
                entryNodeIds: blueprintResult.meta.entryNodeIds ?? [],
              })
              enqueueCommand(blueprintResult.command, blueprintResult.meta)
              clearSelectedNode()
              selectProjection(blueprintResult.focusProjectionId)
            }}
            className="flex min-h-[7.25rem] items-center justify-center rounded-[1.35rem] border border-cyan-200/22 bg-[radial-gradient(circle_at_top,rgba(103,232,249,0.24),rgba(34,211,238,0.12)_42%,rgba(3,7,18,0.96)_100%)] px-4 py-3 font-mono text-[0.92rem] uppercase tracking-[0.34em] text-cyan-50 transition enabled:hover:border-cyan-100/44 enabled:hover:shadow-[0_0_38px_rgba(34,211,238,0.2)] disabled:cursor-not-allowed disabled:opacity-45"
          >
            {dispatchState === 'deploying' ? 'Deploying...' : '[ Execute ]'}
          </button>
        </div>

        <div
          className={[
            'rounded-2xl border px-4 py-3 text-[0.72rem] leading-5',
            lastError
              ? 'border-rose-300/18 bg-rose-400/10 text-rose-100/86'
              : disabledReason
                ? 'border-amber-300/18 bg-amber-300/10 text-amber-50/82'
                : 'border-cyan-300/10 bg-black/30 text-cyan-100/68',
          ].join(' ')}
        >
          {statusText}
        </div>
      </div>
    </section>
  )
}
