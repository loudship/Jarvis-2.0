import { useMemo } from 'react'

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

export function NodeInspector() {
  const selectedNode = useCanvasStore((state) => state.selectedNode)
  const clearSelectedNode = useCanvasStore((state) => state.clearSelectedNode)
  const enqueueCommand = useTransportStore((state) => state.enqueueCommand)
  const selector = useMemo(
    () =>
      selectedNode
        ? selectNodeInspectorContext(selectedNode.executionId, selectedNode.nodeId)
        : () => null,
    [selectedNode],
  )

  const projectionSelector = useMemo(
    () =>
      selectedNode
        ? (state: ReturnType<typeof useCanvasStore.getState>) => state.projections[selectedNode.executionId]
        : (_state: ReturnType<typeof useCanvasStore.getState>) => undefined,
    [selectedNode],
  )
  const projection = useCanvasStore(projectionSelector)
  const projectionNode = projection?.nodes.find((node) => node.id === selectedNode?.nodeId)
  const state = useExecutionStore(selector)
  const selectedExecutionId = selectedNode?.executionId ?? ''
  const selectedNodeId = selectedNode?.nodeId ?? ''
  const syntheticRuleId =
    projection?.family === 'anticipatory_rule' && selectedExecutionId.startsWith('rule:')
      ? selectedExecutionId.slice('rule:'.length)
      : ''
  const effectiveRuleId = String(state?.ruleId || syntheticRuleId).trim()
  const scopedExecutionId = syntheticRuleId ? '' : selectedExecutionId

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
  const open = Boolean(selectedNode && projection && state)

  return (
    <aside
      className={[
        'pointer-events-auto absolute bottom-28 right-4 top-20 z-30 w-[23rem] rounded-[1.55rem] border border-cyan-300/12 bg-[linear-gradient(180deg,rgba(3,7,18,0.96),rgba(2,10,16,0.94))] p-4 transform-gpu backdrop-blur-2xl transition-transform transition-opacity duration-200 ease-out will-change-transform',
        open ? 'translate-x-0 opacity-100' : 'translate-x-[120%] opacity-0',
      ].join(' ')}
    >
      {open && projection && state ? (
        <div className="flex h-full flex-col gap-4">
          <div className="flex items-start justify-between gap-3">
            <div>
              <div className="font-mono text-[0.62rem] uppercase tracking-[0.32em] text-cyan-300/68">Node Inspector</div>
              <div className="mt-2 text-sm font-semibold text-cyan-50">{projection.title}</div>
              <div className="mt-1 text-[0.72rem] uppercase tracking-[0.16em] text-cyan-100/62">
                {projectionNode?.title ?? selectedNode?.nodeId} | {String(state.nodeRuntime.status || projection.status)}
              </div>
            </div>
            <button
              type="button"
              onClick={clearSelectedNode}
              className="rounded-full border border-cyan-300/12 bg-black/35 px-3 py-1.5 font-mono text-[0.62rem] uppercase tracking-[0.22em] text-cyan-200/72 transition-colors duration-200 ease-out hover:border-cyan-300/28 hover:bg-cyan-400/8"
            >
              Close
            </button>
          </div>

          <section className="rounded-[1.15rem] border border-cyan-300/10 bg-black/45 p-3">
            <div className="font-mono text-[0.6rem] uppercase tracking-[0.28em] text-cyan-300/66">Execution</div>
            <div className="mt-2 space-y-1 text-sm text-cyan-100/78">
              <div>{selectedNode?.executionId}</div>
              <div>{projectionNode?.templateId ?? String(state.nodeRuntime.template_id || '')}</div>
              <div>{effectiveRuleId || 'manual_pipeline'}</div>
            </div>
          </section>

          <section className="min-h-0 rounded-[1.15rem] border border-cyan-300/10 bg-black/45 p-3">
            <div className="font-mono text-[0.6rem] uppercase tracking-[0.28em] text-cyan-300/66">Deep State</div>
            <div className="mt-3 max-h-52 space-y-3 overflow-auto pr-1 text-sm leading-6 text-cyan-100/76">
              {promptText ? (
                <div>
                  <div className="font-mono text-[0.62rem] uppercase tracking-[0.22em] text-violet-200/70">Synthetic Sunrise Prompt</div>
                  <pre className="mt-2 whitespace-pre-wrap rounded-2xl border border-violet-300/14 bg-slate-950/70 px-3 py-2 font-mono text-[0.72rem] text-violet-50/84">
                    {promptText}
                  </pre>
                  <div className="mt-2 font-mono text-[0.58rem] uppercase tracking-[0.18em] text-violet-200/62">
                    {String(state.uiContext.debug_prompt_path ?? `C:/Jarvis/data/pipeline_cache/${selectedExecutionId}/${selectedNodeId}_trigger/draft_1.txt`)}
                  </div>
                </div>
              ) : null}
              <div>
                <div className="font-mono text-[0.62rem] uppercase tracking-[0.22em] text-cyan-300/66">Trigger Payload</div>
                <pre className="mt-2 whitespace-pre-wrap rounded-2xl border border-cyan-300/10 bg-slate-950/70 px-3 py-2 font-mono text-[0.72rem] text-cyan-100/76">
                  {JSON.stringify(state.triggerPayload, null, 2)}
                </pre>
              </div>
            </div>
          </section>

          <section className="min-h-0 flex-1 rounded-[1.15rem] border border-cyan-300/10 bg-black/45 p-3">
            <div className="font-mono text-[0.6rem] uppercase tracking-[0.28em] text-cyan-300/66">Artifacts / Results</div>
            <div className="mt-3 max-h-full space-y-2 overflow-auto pr-1 text-[0.75rem] leading-5 text-cyan-100/74">
              {manifestLines.concat(resultLines).length ? (
                manifestLines.concat(resultLines).map((line, index) => (
                  <div key={`${line}:${index}`} className="rounded-2xl border border-cyan-300/8 bg-slate-950/66 px-3 py-2">
                    {line}
                  </div>
                ))
              ) : (
                <div className="rounded-2xl border border-cyan-300/8 bg-slate-950/66 px-3 py-2">No output manifest or result payloads have been recorded for this node yet.</div>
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
                  execution_id: scopedExecutionId || undefined,
                  rule_id: effectiveRuleId || undefined,
                  node_id: scopedExecutionId ? selectedNodeId : undefined,
                  reason: 'user_paused',
                  source: 'matrix_frontend',
                })
              }
              className="rounded-2xl border border-cyan-300/16 bg-cyan-400/8 px-3 py-2 font-mono text-[0.65rem] uppercase tracking-[0.22em] text-cyan-50 transition-colors duration-200 ease-out hover:border-cyan-300/30"
            >
              Pause
            </button>
            <button
              type="button"
              onClick={() =>
                enqueueTransportCommand(enqueueCommand, {
                  action: 'CANCEL_EXECUTION',
                  execution_id: scopedExecutionId || undefined,
                  rule_id: effectiveRuleId || undefined,
                  node_id: scopedExecutionId ? selectedNodeId : undefined,
                  reason: 'user_cancelled',
                  source: 'matrix_frontend',
                })
              }
              className="rounded-2xl border border-rose-300/18 bg-rose-400/8 px-3 py-2 font-mono text-[0.65rem] uppercase tracking-[0.22em] text-rose-50 transition-colors duration-200 ease-out hover:border-rose-300/30"
            >
              Cancel
            </button>
            <button
              type="button"
              disabled={!effectiveRuleId}
              onClick={() =>
                effectiveRuleId
                  ? enqueueTransportCommand(enqueueCommand, {
                      action: 'MANUAL_TRIGGER',
                      rule_id: effectiveRuleId,
                      trigger_payload: state.triggerPayload,
                      source: 'matrix_frontend',
                    })
                  : undefined
              }
              className="rounded-2xl border border-violet-300/18 bg-violet-400/8 px-3 py-2 font-mono text-[0.65rem] uppercase tracking-[0.22em] text-violet-50 transition-colors duration-200 ease-out enabled:hover:border-violet-300/30 disabled:cursor-not-allowed disabled:opacity-45"
            >
              Trigger
            </button>
          </div>
        </div>
      ) : null}
    </aside>
  )
}
