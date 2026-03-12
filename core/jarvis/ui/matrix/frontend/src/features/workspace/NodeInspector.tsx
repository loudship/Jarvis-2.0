import { useMemo, type RefObject } from 'react'

import { selectNodeInspectorContext, useCanvasStore, useExecutionStore, useTransportStore } from '../../store/matrixStore'
import { coerceObject } from '../../store/normalizers'
import type {
  BridgeCommand,
  CancelExecutionCommand,
  JsonObject,
  JsonValue,
  ManualTriggerCommand,
  PauseExecutionCommand,
} from '../../types/bridge'
import { HudWindow } from '../overlay/HudWindow'
import { JsonCodeBlock } from './JsonCodeBlock'

const LORE_PROMPT_TEMPLATE =
  'Traverse the "Synthetic Sunrise" manuscript nodes and flag any lore contradictions in the UMB journal. Focus app: {exe_name}. Window: {window_title}.'

function createCommandId(): string {
  return globalThis.crypto?.randomUUID?.() ?? `matrix-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`
}

function formatPrompt(template: string, payload: JsonObject): string {
  return template.replaceAll(/\{([^}]+)\}/g, (_match, key: string) => String(payload[key] ?? ''))
}

function asLines(value: JsonValue): string[] {
  if (Array.isArray(value)) {
    return value.map((item) => JSON.stringify(item))
  }
  if (value && typeof value === 'object') {
    return Object.entries(value).map(([key, item]) => `${key}: ${JSON.stringify(item)}`)
  }
  if (value === null || value === undefined || value === '') {
    return []
  }
  return [String(value)]
}

type BridgeCommandDraft =
  | Omit<PauseExecutionCommand, 'command_id'>
  | Omit<ManualTriggerCommand, 'command_id'>
  | Omit<CancelExecutionCommand, 'command_id'>

function enqueueTransportCommand(enqueue: (payload: BridgeCommand) => void, payload: BridgeCommandDraft) {
  enqueue({ ...payload, command_id: createCommandId() } as BridgeCommand)
}

type NodeInspectorProps = {
  workspaceRef: RefObject<HTMLDivElement | null>
}

export function NodeInspector({ workspaceRef }: NodeInspectorProps) {
  const selectedNode = useCanvasStore((state) => state.selectedNode)
  const projections = useCanvasStore((state) => state.projections)
  const enqueueCommand = useTransportStore((state) => state.enqueueCommand)
  const selector = useMemo(
    () =>
      selectedNode
        ? selectNodeInspectorContext(selectedNode.executionId, selectedNode.nodeId)
        : () => null,
    [selectedNode],
  )

  const projection = selectedNode ? projections[selectedNode.executionId] : undefined
  const projectionNode = projection?.nodes.find((node) => node.id === selectedNode?.nodeId)
  const state = useExecutionStore(selector)
  const selectedExecutionId = selectedNode?.executionId ?? ''
  const selectedNodeId = selectedNode?.nodeId ?? ''

  const promptText = useMemo(() => {
    if (!state || state.ruleId !== 'lore_consistency_check') {
      return ''
    }
    const exactPrompt = String(state.uiContext.debug_prompt ?? '').trim()
    if (exactPrompt) {
      return exactPrompt
    }
    return formatPrompt(LORE_PROMPT_TEMPLATE, coerceObject(state.triggerPayload))
  }, [state])

  const manifestLines = asLines(state?.outputManifest ?? {})
  const resultLines = (state?.nodeResults ?? []).flatMap((result) => [
    `${result.output_port_id} -> ${result.file_path || result.summary || result.payload_type}`,
    ...asLines(result.metadata).slice(0, 1),
  ])
  const artifactLines = manifestLines.concat(resultLines)
  const hasSelection = Boolean(selectedNode && projection && state)
  const windowTitle = projection?.title ?? 'No node selected'
  const windowSubtitle = hasSelection
    ? `${projectionNode?.title ?? selectedNode?.nodeId} | ${String(state?.nodeRuntime.status || projection?.status || 'idle')}`
    : 'Select any node on the canvas to inspect its live payloads, results, and controls.'

  return (
    <HudWindow
      panelId="inspector"
      workspaceRef={workspaceRef}
      eyebrow="Node Inspector"
      title={windowTitle}
      subtitle={windowSubtitle}
      bodyClassName="p-4"
    >
      {hasSelection && projection && state ? (
        <div className="flex min-h-full flex-col gap-4">
          <section className="rounded-[1.15rem] border border-cyan-300/10 bg-black/45 p-3">
            <div className="font-mono text-[0.6rem] uppercase tracking-[0.28em] text-cyan-300/66">Execution</div>
            <div className="mt-2 space-y-1 text-sm text-cyan-100/78">
              <div>{selectedNode?.executionId}</div>
              <div>{projectionNode?.templateId ?? String(state.nodeRuntime.template_id || '')}</div>
              <div>{String(state.ruleId || 'manual_pipeline')}</div>
            </div>
          </section>

          <section className="rounded-[1.15rem] border border-cyan-300/10 bg-black/45 p-3">
            <div className="font-mono text-[0.6rem] uppercase tracking-[0.28em] text-cyan-300/66">Deep State</div>
            <div className="hud-scrollbar mt-3 max-h-52 space-y-3 overflow-auto pr-1 text-sm leading-6 text-cyan-100/76">
              {promptText ? (
                <div>
                  <div className="font-mono text-[0.62rem] uppercase tracking-[0.22em] text-violet-200/70">Synthetic Sunrise Prompt</div>
                  <pre className="mt-2 overflow-hidden break-words whitespace-pre-wrap rounded-2xl border border-violet-300/14 bg-slate-950/70 px-3 py-2 font-mono text-[0.72rem] text-violet-50/84">
                    {promptText}
                  </pre>
                  <div className="mt-2 font-mono text-[0.58rem] uppercase tracking-[0.18em] text-violet-200/62">
                    {String(state.uiContext.debug_prompt_path ?? `C:/Jarvis/data/pipeline_cache/${selectedExecutionId}/${selectedNodeId}_trigger/draft_1.txt`)}
                  </div>
                </div>
              ) : null}
              <div>
                <div className="font-mono text-[0.62rem] uppercase tracking-[0.22em] text-cyan-300/66">Deep State</div>
                <JsonCodeBlock value={state.uiContext} className="mt-2" />
              </div>
              <div>
                <div className="font-mono text-[0.62rem] uppercase tracking-[0.22em] text-cyan-300/66">Trigger Payload</div>
                <JsonCodeBlock value={state.triggerPayload} className="mt-2" />
              </div>
            </div>
          </section>

          <section className="flex min-h-0 flex-1 flex-col rounded-[1.15rem] border border-cyan-300/10 bg-black/45 p-3">
            <div className="font-mono text-[0.6rem] uppercase tracking-[0.28em] text-cyan-300/66">Artifacts / Results</div>
            <div className="hud-scrollbar mt-3 max-h-full flex-1 space-y-2 overflow-auto pr-1 text-[0.75rem] leading-5 text-cyan-100/74">
              {artifactLines.length ? (
                artifactLines.map((line, index) => (
                  <div key={`${line}:${index}`} className="overflow-hidden break-words rounded-2xl border border-cyan-300/8 bg-slate-950/66 px-3 py-2">
                    {line}
                  </div>
                ))
              ) : (
                <div className="flex min-h-28 items-center justify-center rounded-2xl border border-cyan-300/8 bg-slate-950/66 px-3 py-2 text-center font-mono text-[0.72rem] italic text-cyan-200/48">
                  // No artifacts generated
                </div>
              )}
              {state.error ? <div className="rounded-2xl border border-rose-300/16 bg-rose-400/8 px-3 py-2 text-rose-100/82">{state.error}</div> : null}
            </div>
          </section>

          <div className="grid grid-cols-3 gap-2">
            <button
              type="button"
              onClick={() =>
                enqueueTransportCommand(enqueueCommand, {
                  action: 'PAUSE_EXECUTION',
                  execution_id: selectedExecutionId,
                  node_id: selectedNodeId,
                  reason: 'user_paused',
                  source: 'matrix_frontend',
                })
              }
              className="rounded-2xl border border-cyan-300/16 bg-cyan-400/8 px-3 py-2 font-mono text-[0.65rem] uppercase tracking-[0.22em] text-cyan-50 transition hover:border-cyan-300/30"
            >
              Pause
            </button>
            <button
              type="button"
              onClick={() =>
                enqueueTransportCommand(enqueueCommand, {
                  action: 'CANCEL_EXECUTION',
                  execution_id: selectedExecutionId,
                  node_id: selectedNodeId,
                  reason: 'user_cancelled',
                  source: 'matrix_frontend',
                })
              }
              className="rounded-2xl border border-rose-300/18 bg-rose-400/8 px-3 py-2 font-mono text-[0.65rem] uppercase tracking-[0.22em] text-rose-50 transition hover:border-rose-300/30"
            >
              Cancel
            </button>
            <button
              type="button"
              disabled={!state.ruleId}
              onClick={() =>
                state.ruleId
                  ? enqueueTransportCommand(enqueueCommand, {
                      action: 'MANUAL_TRIGGER',
                      rule_id: state.ruleId,
                      trigger_payload: state.triggerPayload,
                      source: 'matrix_frontend',
                    })
                  : undefined
              }
              className="rounded-2xl border border-violet-300/18 bg-violet-400/8 px-3 py-2 font-mono text-[0.65rem] uppercase tracking-[0.22em] text-violet-50 transition enabled:hover:border-violet-300/30 disabled:cursor-not-allowed disabled:opacity-45"
            >
              Trigger
            </button>
          </div>
        </div>
      ) : null}
      {!hasSelection ? (
        <div className="flex min-h-full items-center justify-center">
          <div className="max-w-sm rounded-[1.2rem] border border-cyan-300/12 bg-black/40 px-4 py-5 text-center text-sm leading-6 text-cyan-100/72">
            Select a node on the canvas to inspect trigger payloads, manifests, and live execution controls.
          </div>
        </div>
      ) : null}
    </HudWindow>
  )
}
