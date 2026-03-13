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
  PipelineResult,
} from '../../types/bridge'
import { HudWindow } from '../overlay/HudWindow'
import { JsonCodeBlock } from './JsonCodeBlock'

const LORE_PROMPT_TEMPLATE =
  'Traverse the "Synthetic Sunrise" manuscript nodes and flag any lore contradictions in the UMB journal. Focus app: {exe_name}. Window: {window_title}.'

type InspectorArtifact = {
  id: string
  kind: 'text' | 'image' | 'manifest'
  title: string
  chips: string[]
  text?: string
  imageUri?: string
  caption?: string
  debugValue?: JsonValue
}

function createCommandId(): string {
  return globalThis.crypto?.randomUUID?.() ?? `matrix-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`
}

function formatPrompt(template: string, payload: JsonObject): string {
  return template.replaceAll(/\{([^}]+)\}/g, (_match, key: string) => String(payload[key] ?? ''))
}

function normalizeFileUri(pathOrUri: string): string {
  const raw = String(pathOrUri ?? '').trim()
  if (!raw) {
    return ''
  }
  const normalized = raw.replace(/\\/g, '/')
  if (/^(https?:|data:|blob:)/i.test(normalized)) {
    return normalized
  }
  if (/^file:\/\//i.test(normalized)) {
    return encodeURI(normalized)
  }
  if (/^[a-zA-Z]:\//.test(normalized)) {
    return encodeURI(`file:///${normalized}`)
  }
  if (normalized.startsWith('/')) {
    return encodeURI(`file://${normalized}`)
  }
  return encodeURI(normalized)
}

function extractReadableText(value: JsonValue | undefined): string {
  if (value === undefined || value === null) {
    return ''
  }
  if (typeof value === 'string') {
    return value
  }
  if (typeof value === 'number' || typeof value === 'boolean') {
    return String(value)
  }
  if (Array.isArray(value)) {
    return value
      .map((item) => extractReadableText(item))
      .filter(Boolean)
      .join('\n')
  }

  const object = coerceObject(value)
  const prioritizedKeys = [
    'text',
    'content',
    'response',
    'assistant_response',
    'message',
    'summary',
    'content_excerpt',
    'caption',
  ]

  for (const key of prioritizedKeys) {
    const candidate = extractReadableText(object[key])
    if (candidate.trim()) {
      return candidate
    }
  }

  const prioritizedCollections = ['parts', 'messages', 'chunks']
  for (const key of prioritizedCollections) {
    const collection = object[key]
    if (Array.isArray(collection)) {
      const candidate = extractReadableText(collection)
      if (candidate.trim()) {
        return candidate
      }
    }
  }

  const keys = Object.keys(object)
  if (keys.length === 1) {
    const candidate = extractReadableText(object[keys[0]])
    if (candidate.trim()) {
      return candidate
    }
  }

  return JSON.stringify(value, null, 2) ?? ''
}

function extractArtifactImageUri(value: JsonValue | undefined): string {
  const object = coerceObject(value)
  return normalizeFileUri(String(object.generated_image_uri ?? object.generated_image_path ?? object.file_path ?? ''))
}

function extractPortRuntimeOutput(runtimeOutput: JsonValue | undefined, outputPortId: string): JsonValue | undefined {
  const object = coerceObject(runtimeOutput)
  if (object[outputPortId] !== undefined) {
    return object[outputPortId]
  }

  const outputs = coerceObject(object.outputs)
  if (outputs[outputPortId] !== undefined) {
    return outputs[outputPortId]
  }

  const artifacts = Array.isArray(object.artifacts) ? object.artifacts : []
  for (const item of artifacts) {
    const artifact = coerceObject(item)
    if (String(artifact.output_port_id ?? artifact.port ?? '') === outputPortId) {
      return artifact.value ?? item
    }
  }

  return undefined
}

function buildInspectorArtifacts(
  runtimeOutput: JsonValue | undefined,
  outputManifest: JsonValue,
  nodeResults: PipelineResult[],
): InspectorArtifact[] {
  const artifacts: InspectorArtifact[] = []
  const coveredPorts = new Set<string>()
  const streamPorts = new Set<string>()
  const streamGroups = new Map<
    string,
    Array<{
      sequence: number
      text: string
      payloadType: string
      summary: string
      metadata: JsonValue
    }>
  >()

  for (const result of nodeResults) {
    const metadata = coerceObject(result.metadata)
    if (String(metadata.event ?? '').trim().toLowerCase() !== 'stream_chunk') {
      continue
    }

    const text = extractReadableText(metadata.text ?? metadata.delta ?? metadata.chunk ?? result.summary)
    if (!text.trim()) {
      continue
    }

    const outputPortId = String(result.output_port_id || 'output')
    const group = streamGroups.get(outputPortId) ?? []
    group.push({
      sequence: Number(metadata.sequence ?? result.timestamp ?? result.id ?? group.length),
      text,
      payloadType: String(result.payload_type || 'text'),
      summary: String(result.summary || ''),
      metadata: result.metadata,
    })
    streamGroups.set(outputPortId, group)
  }

  for (const [outputPortId, chunks] of streamGroups.entries()) {
    const orderedChunks = [...chunks].sort((left, right) => left.sequence - right.sequence)
    const text = orderedChunks.map((chunk) => chunk.text).join('')
    if (!text.trim()) {
      continue
    }

    const payloadType = orderedChunks[0]?.payloadType || 'text'
    artifacts.push({
      id: `stream:${outputPortId}`,
      kind: 'text',
      title: `Live Response / ${outputPortId}`,
      chips: ['stream', `port:${outputPortId}`, `type:${payloadType}`, `chunks:${orderedChunks.length}`],
      text,
      debugValue: orderedChunks.map((chunk) => chunk.metadata),
    })
    coveredPorts.add(outputPortId)
    streamPorts.add(outputPortId)
  }

  for (const result of nodeResults) {
    const metadata = coerceObject(result.metadata)
    const event = String(metadata.event ?? '').trim().toLowerCase()
    if (event === 'stream_chunk') {
      continue
    }

    const outputPortId = String(result.output_port_id || 'output')
    const payloadType = String(result.payload_type || 'unknown')
    const renderAs = String(metadata.render_as ?? '').trim().toLowerCase()
    const runtimePortOutput = extractPortRuntimeOutput(runtimeOutput, outputPortId)
    const imageUri = normalizeFileUri(
      String(metadata.generated_image_uri ?? metadata.generated_image_path ?? (payloadType.includes('image') ? result.file_path : '') ?? ''),
    )

    if (imageUri && (event === 'final_artifact' || renderAs === 'image' || payloadType.includes('image'))) {
      artifacts.push({
        id: `image:${outputPortId}:${result.id}`,
        kind: 'image',
        title: `Image Artifact / ${outputPortId}`,
        chips: ['final', `port:${outputPortId}`, `type:${payloadType}`],
        imageUri,
        caption:
          String(metadata.generated_image_path ?? result.file_path ?? '').trim() ||
          String(metadata.caption ?? result.summary ?? '').trim(),
        debugValue: metadata,
      })
      coveredPorts.add(outputPortId)
      continue
    }

    if (coveredPorts.has(outputPortId) && streamPorts.has(outputPortId)) {
      continue
    }

    const text = extractReadableText(
      runtimePortOutput ??
        metadata.text ??
        metadata.content ??
        metadata.response ??
        metadata.output ??
        (result.summary ? result.summary : undefined),
    )

    if (text.trim() && (event === 'final_artifact' || renderAs === 'text' || payloadType.includes('text') || payloadType === 'json')) {
      artifacts.push({
        id: `final:${outputPortId}:${result.id}`,
        kind: 'text',
        title: `Final Artifact / ${outputPortId}`,
        chips: ['final', `port:${outputPortId}`, `type:${payloadType}`],
        text,
        debugValue: metadata,
      })
      coveredPorts.add(outputPortId)
    }
  }

  const runtimeObject = coerceObject(runtimeOutput)
  const runtimeOutputs = coerceObject(runtimeObject.outputs)
  const runtimeEntries = Object.keys(runtimeOutputs).length ? runtimeOutputs : runtimeObject

  for (const [outputPortId, value] of Object.entries(runtimeEntries)) {
    if (coveredPorts.has(outputPortId)) {
      continue
    }

    const imageUri = extractArtifactImageUri(value)
    if (imageUri) {
      artifacts.push({
        id: `runtime-image:${outputPortId}`,
        kind: 'image',
        title: `Runtime Preview / ${outputPortId}`,
        chips: ['runtime', `port:${outputPortId}`],
        imageUri,
        caption: String(coerceObject(value).generated_image_path ?? coerceObject(value).file_path ?? '').trim(),
        debugValue: value,
      })
      coveredPorts.add(outputPortId)
      continue
    }

    const text = extractReadableText(value)
    if (text.trim()) {
      artifacts.push({
        id: `runtime:${outputPortId}`,
        kind: 'text',
        title: `Runtime Output / ${outputPortId}`,
        chips: ['runtime', `port:${outputPortId}`],
        text,
        debugValue: value,
      })
      coveredPorts.add(outputPortId)
    }
  }

  if (artifacts.length === 0) {
    const text = extractReadableText(runtimeOutput)
    if (text.trim()) {
      artifacts.push({
        id: 'runtime:fallback',
        kind: 'text',
        title: 'Runtime Output',
        chips: ['runtime', 'fallback'],
        text,
        debugValue: runtimeOutput,
      })
    }
  }

  if (Array.isArray(outputManifest)) {
    outputManifest.forEach((entry, index) => {
      const manifestEntry = coerceObject(entry)
      const outputPortId = String(manifestEntry.output_port_id ?? `manifest_${index + 1}`)
      if (coveredPorts.has(outputPortId)) {
        return
      }
      artifacts.push({
        id: `manifest:${outputPortId}:${index}`,
        kind: 'manifest',
        title: `Manifest / ${outputPortId}`,
        chips: ['manifest', `port:${outputPortId}`, `type:${String(manifestEntry.payload_type ?? 'unknown')}`],
        debugValue: entry,
      })
    })
  } else {
    const manifestObject = coerceObject(outputManifest)
    if (Object.keys(manifestObject).length && artifacts.length === 0) {
      artifacts.push({
        id: 'manifest:fallback',
        kind: 'manifest',
        title: 'Output Manifest',
        chips: ['manifest', 'fallback'],
        debugValue: outputManifest,
      })
    }
  }

  return artifacts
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

  const inspectorArtifacts = useMemo(
    () => (state ? buildInspectorArtifacts(state.runtimeOutput, state.outputManifest, state.nodeResults) : []),
    [state],
  )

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
            <div className="hud-scrollbar mt-3 max-h-full flex-1 space-y-3 overflow-auto pr-1 text-[0.75rem] leading-5 text-cyan-100/74">
              {inspectorArtifacts.length ? (
                inspectorArtifacts.map((artifact) => (
                  <article key={artifact.id} className="rounded-[1.05rem] border border-cyan-300/10 bg-slate-950/70 p-3">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="font-mono text-[0.66rem] uppercase tracking-[0.22em] text-cyan-100/78">{artifact.title}</div>
                      <div className="flex flex-wrap gap-1">
                        {artifact.chips.map((chip) => (
                          <span
                            key={`${artifact.id}:${chip}`}
                            className="rounded-full border border-cyan-300/10 bg-cyan-400/6 px-2 py-0.5 font-mono text-[0.58rem] uppercase tracking-[0.16em] text-cyan-200/66"
                          >
                            {chip}
                          </span>
                        ))}
                      </div>
                    </div>

                    {artifact.kind === 'text' ? (
                      <pre className="mt-3 overflow-hidden break-words whitespace-pre-wrap rounded-2xl border border-cyan-300/8 bg-black/45 px-3 py-2 font-mono text-[0.72rem] leading-6 text-cyan-50/84">
                        {artifact.text}
                      </pre>
                    ) : null}

                    {artifact.kind === 'image' ? (
                      <div className="mt-3 space-y-3">
                        {artifact.imageUri ? (
                          <img
                            src={artifact.imageUri}
                            alt={artifact.title}
                            loading="lazy"
                            className="max-h-72 w-full rounded-2xl border border-cyan-300/10 bg-black/45 object-contain"
                          />
                        ) : null}
                        {artifact.caption ? (
                          <div className="overflow-hidden break-all font-mono text-[0.62rem] leading-5 text-cyan-200/58">{artifact.caption}</div>
                        ) : null}
                      </div>
                    ) : null}

                    {artifact.kind === 'manifest' ? <JsonCodeBlock value={artifact.debugValue} className="mt-3" /> : null}
                  </article>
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
