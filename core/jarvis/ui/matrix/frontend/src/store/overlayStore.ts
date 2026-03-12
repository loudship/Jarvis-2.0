import { create } from 'zustand'

import type { BridgeBootstrapPayload, BridgeTelemetryPayload, JournalEvent, JsonObject, SystemEvent } from '../types/bridge'
import { coerceObject, extractLatestPayload } from './normalizers'

export type OverlayPanel = 'hardware' | 'signals'

export type HardwareEnvelope = {
  cpuCores: number[]
  cpuActive: boolean[]
  cpuCcd0Avg: number
  cpuCcd1Avg: number
  systemRamUsedMb: number
  systemRamTotalMb: number
  gpuVramUsedMb: number
  gpuVramTotalMb: number
  gpuSafeBudgetMb: number
  gpuLocalBudgetMb: number
  gpuSharedUsedMb: number
  gpuSharedBudgetMb: number
  jarvisVramMb: number
  nonJarvisVramMb: number
  watchdogThresholdMb: number
  timestamp: number
}

type OverlayState = {
  systemEvents: SystemEvent[]
  journalEvents: JournalEvent[]
  hardware: HardwareEnvelope
  emotionalState: JsonObject
  dockExpanded: boolean
  activePanel: OverlayPanel
  setDockExpanded: (expanded: boolean) => void
  setActivePanel: (panel: OverlayPanel) => void
  toggleDockPanel: (panel: OverlayPanel) => void
  ingestBootstrap: (payload: BridgeBootstrapPayload) => void
  ingestJournalEvents: (events: JournalEvent[]) => void
  ingestTelemetry: (payload: BridgeTelemetryPayload) => void
}

const MAX_JOURNAL_EVENTS = 180
const MAX_SYSTEM_EVENTS = 120
export const DEFAULT_TOTAL_RAM_MB = 65536
export const DEFAULT_TOTAL_VRAM_MB = 12288
export const DEFAULT_SAFE_VRAM_MB = 11488
export const DEFAULT_WATCHDOG_MB = 2048
const SYSTEM_RAM_HIGH_WATERMARK_RATIO = 0.85

const DEFAULT_HARDWARE: HardwareEnvelope = {
  cpuCores: Array.from({ length: 16 }, () => 0),
  cpuActive: Array.from({ length: 16 }, () => false),
  cpuCcd0Avg: 0,
  cpuCcd1Avg: 0,
  systemRamUsedMb: 0,
  systemRamTotalMb: DEFAULT_TOTAL_RAM_MB,
  gpuVramUsedMb: 0,
  gpuVramTotalMb: DEFAULT_TOTAL_VRAM_MB,
  gpuSafeBudgetMb: DEFAULT_SAFE_VRAM_MB,
  gpuLocalBudgetMb: DEFAULT_TOTAL_VRAM_MB,
  gpuSharedUsedMb: 0,
  gpuSharedBudgetMb: 0,
  jarvisVramMb: 0,
  nonJarvisVramMb: 0,
  watchdogThresholdMb: DEFAULT_WATCHDOG_MB,
  timestamp: 0,
}

function toNumber(value: unknown, fallback: number = 0): number {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : fallback
}

function appendSystemEvent(events: SystemEvent[], event: SystemEvent): SystemEvent[] {
  return [...events, event].slice(-MAX_SYSTEM_EVENTS)
}

function appendJournalEvent(events: JournalEvent[], event: JournalEvent): JournalEvent[] {
  return [...events, event].slice(-MAX_JOURNAL_EVENTS)
}

function applyTelemetry(base: HardwareEnvelope, payload: BridgeTelemetryPayload | JsonObject): HardwareEnvelope {
  const next =
    payload && typeof payload === 'object' && !Array.isArray(payload) ? (payload as Record<string, unknown>) : {}
  const cpuCores = Array.isArray(next.cpu_cores) ? next.cpu_cores.map((value) => toNumber(value)) : base.cpuCores
  const cpuActive = Array.isArray(next.cpu_active) ? next.cpu_active.map((value) => Boolean(value)) : base.cpuActive
  return {
    cpuCores,
    cpuActive,
    cpuCcd0Avg: toNumber(next.cpu_ccd0_avg, base.cpuCcd0Avg),
    cpuCcd1Avg: toNumber(next.cpu_ccd1_avg, base.cpuCcd1Avg),
    systemRamUsedMb: Math.max(0, toNumber(next.system_ram_used_mb, base.systemRamUsedMb)),
    systemRamTotalMb: Math.max(1, toNumber(next.system_ram_total_mb, base.systemRamTotalMb)),
    gpuVramUsedMb: Math.max(0, toNumber(next.gpu_vram_used_mb, base.gpuVramUsedMb)),
    gpuVramTotalMb: Math.max(1, toNumber(next.gpu_vram_total_mb, base.gpuVramTotalMb)),
    gpuSafeBudgetMb: Math.max(1, toNumber(next.gpu_safe_budget_mb, base.gpuSafeBudgetMb)),
    gpuLocalBudgetMb: Math.max(1, toNumber(next.gpu_local_budget_mb, base.gpuLocalBudgetMb)),
    gpuSharedUsedMb: Math.max(0, toNumber(next.gpu_shared_used_mb, base.gpuSharedUsedMb)),
    gpuSharedBudgetMb: Math.max(0, toNumber(next.gpu_shared_budget_mb, base.gpuSharedBudgetMb)),
    jarvisVramMb: Math.max(0, toNumber(next.jarvis_vram_mb, base.jarvisVramMb)),
    nonJarvisVramMb: Math.max(0, toNumber(next.non_jarvis_vram_mb, base.nonJarvisVramMb)),
    watchdogThresholdMb: Math.max(1, toNumber(next.watchdog_threshold_mb, base.watchdogThresholdMb)),
    timestamp: Math.max(toNumber(next.timestamp, 0), base.timestamp),
  }
}

function applyVramEvent(base: HardwareEnvelope, payload: JsonObject): HardwareEnvelope {
  const thresholds = coerceObject(payload.thresholds_mb)
  return {
    ...base,
    gpuVramUsedMb: Math.max(0, toNumber(payload.local_usage_mb ?? payload.usage_mb, base.gpuVramUsedMb)),
    gpuLocalBudgetMb: Math.max(1, toNumber(payload.local_budget_mb ?? payload.budget_mb, base.gpuLocalBudgetMb)),
    gpuSharedUsedMb: Math.max(0, toNumber(payload.shared_usage_mb, base.gpuSharedUsedMb)),
    gpuSharedBudgetMb: Math.max(0, toNumber(payload.shared_budget_mb, base.gpuSharedBudgetMb)),
    gpuSafeBudgetMb: Math.max(1, toNumber(thresholds.oom_danger, base.gpuSafeBudgetMb)),
    timestamp: Math.max(toNumber(payload.sampled_at ?? payload.timestamp, 0), base.timestamp),
  }
}

function applyWatchdogEvent(base: HardwareEnvelope, payload: JsonObject): HardwareEnvelope {
  const sample = coerceObject(payload.sample)
  return {
    ...applyVramEvent(base, sample),
    nonJarvisVramMb: Math.max(0, toNumber(payload.non_jarvis_vram_mb, base.nonJarvisVramMb)),
    watchdogThresholdMb: Math.max(1, toNumber(payload.threshold_mb, base.watchdogThresholdMb)),
    timestamp: Math.max(toNumber(payload.timestamp, 0), base.timestamp),
  }
}

function summarizeHardware(payload: BridgeBootstrapPayload): HardwareEnvelope {
  const eventFeed = [...payload.system_events, ...payload.journal_events]
  let hardware = payload.hardware_snapshot ? applyTelemetry(DEFAULT_HARDWARE, payload.hardware_snapshot) : DEFAULT_HARDWARE
  hardware = applyVramEvent(hardware, coerceObject(extractLatestPayload(eventFeed, ['glm.wddm.sampled', 'VRAM_ARBITER_ALERT'])))
  hardware = applyWatchdogEvent(hardware, coerceObject(extractLatestPayload(eventFeed, ['orchestration.wddm.reflex'])))
  return hardware
}

export const useOverlayStore = create<OverlayState>((set) => ({
  systemEvents: [],
  journalEvents: [],
  hardware: DEFAULT_HARDWARE,
  emotionalState: {},
  dockExpanded: false,
  activePanel: 'hardware',
  setDockExpanded: (dockExpanded) => set({ dockExpanded }),
  setActivePanel: (activePanel) => set({ activePanel }),
  toggleDockPanel: (panel) =>
    set((state) => ({
      activePanel: panel,
      dockExpanded: state.activePanel === panel ? !state.dockExpanded : true,
    })),
  ingestBootstrap: (payload) =>
    set((state) => {
      const eventFeed = [...payload.system_events, ...payload.journal_events]
      const latestEmotion = coerceObject(extractLatestPayload(eventFeed, ['AGENT_STATE_CHANGE']))
      return {
        systemEvents: payload.system_events,
        journalEvents: payload.journal_events,
        hardware: summarizeHardware(payload),
        emotionalState: Object.keys(latestEmotion).length ? latestEmotion : state.emotionalState,
      }
    }),
  ingestJournalEvents: (events) =>
    set((state) => {
      if (!events.length) {
        return state
      }
      let systemEvents = state.systemEvents
      let journalEvents = state.journalEvents
      let hardware = state.hardware
      let emotionalState = state.emotionalState

      for (const event of events) {
        journalEvents = appendJournalEvent(journalEvents, event)
        systemEvents = appendSystemEvent(systemEvents, {
          id: Number(event.sequence_id),
          event_type: event.event_type,
          payload: event.payload,
          text_payload: '',
          timestamp: Number(event.created_at ?? Date.now()),
        })

        if (event.event_type === 'glm.wddm.sampled' || event.event_type === 'VRAM_ARBITER_ALERT' || event.event_type === 'glm.emergency_evict') {
          hardware = applyVramEvent(hardware, coerceObject(event.payload))
        }
        if (event.event_type === 'orchestration.wddm.reflex') {
          hardware = applyWatchdogEvent(hardware, coerceObject(event.payload))
        }
        if (event.event_type === 'AGENT_STATE_CHANGE') {
          emotionalState = coerceObject(event.payload)
        }
      }

      return { systemEvents, journalEvents, hardware, emotionalState }
    }),
  ingestTelemetry: (payload) =>
    set((state) => ({
      hardware: applyTelemetry(state.hardware, payload),
    })),
}))

export function selectIsWatchdogEmergency(state: OverlayState): boolean {
  return state.hardware.nonJarvisVramMb >= state.hardware.watchdogThresholdMb
}

export function selectIsSafeBudgetBreached(state: OverlayState): boolean {
  return state.hardware.gpuVramUsedMb >= state.hardware.gpuSafeBudgetMb
}

export function selectIsSystemRamHigh(state: OverlayState): boolean {
  return state.hardware.systemRamUsedMb >= state.hardware.systemRamTotalMb * SYSTEM_RAM_HIGH_WATERMARK_RATIO
}

export function selectVramUsageRatio(state: OverlayState): number {
  return Math.min(1, Math.max(0, state.hardware.gpuVramUsedMb / Math.max(1, state.hardware.gpuVramTotalMb)))
}

export function selectRamUsageRatio(state: OverlayState): number {
  return Math.min(1, Math.max(0, state.hardware.systemRamUsedMb / Math.max(1, state.hardware.systemRamTotalMb)))
}
