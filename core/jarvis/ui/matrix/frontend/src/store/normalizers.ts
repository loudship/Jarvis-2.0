import type {
  JsonObject,
  JsonValue,
  PipelineBlueprint,
  PipelineExecution,
  PipelineNodeRun,
  PipelineResult,
} from '../types/bridge'

export function parseJsonValue(value: JsonValue | string | undefined | null): JsonValue {
  if (value === undefined || value === null || value === '') {
    return {}
  }
  if (typeof value !== 'string') {
    return value
  }
  try {
    return JSON.parse(value) as JsonValue
  } catch {
    return value
  }
}

export function coerceObject(value: JsonValue | undefined): JsonObject {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as JsonObject) : {}
}

export function coerceBlueprint(
  value: PipelineExecution['blueprint'] | string | undefined,
  fallback: PipelineExecution['blueprint'] | undefined = {},
): PipelineBlueprint | JsonObject {
  const parsed = parseJsonValue((value as JsonValue | string | undefined) ?? (fallback as JsonValue | undefined))
  return coerceObject(parsed)
}

export function normalizeExecution(item: PipelineExecution): PipelineExecution {
  return {
    ...item,
    blueprint: coerceBlueprint(item.blueprint),
  }
}

export function normalizeNodeRun(item: PipelineNodeRun): PipelineNodeRun {
  const rawItem = item as PipelineNodeRun & {
    output?: JsonValue | string
    runtime?: JsonValue | string
  }

  return {
    ...item,
    output_manifest: parseJsonValue(item.output_manifest as JsonValue | string | undefined),
    output: rawItem.output === undefined ? undefined : parseJsonValue(rawItem.output),
    runtime: rawItem.runtime === undefined ? undefined : parseJsonValue(rawItem.runtime),
  }
}

export function normalizePipelineResult(item: PipelineResult): PipelineResult {
  return {
    ...item,
    metadata: parseJsonValue(item.metadata as JsonValue | string | undefined),
  }
}

export function extractLatestPayload<
  TEvent extends Pick<{ event_type: string; payload: JsonValue }, 'event_type' | 'payload'>,
>(events: TEvent[], eventTypes: string[]): JsonValue {
  for (let index = events.length - 1; index >= 0; index -= 1) {
    const candidate = events[index]
    if (eventTypes.includes(candidate.event_type)) {
      return candidate.payload
    }
  }
  return {}
}
