import { create } from 'zustand'

import type { BridgeBootstrapPayload, JournalEvent, JsonObject, JsonValue, SystemEvent } from '../types/bridge'
import { coerceObject, extractLatestPayload } from './normalizers'

type HardwareSnapshot = {
  cpu: JsonValue
  vram: JsonValue
}

type OverlayState = {
  systemEvents: SystemEvent[]
  journalEvents: JournalEvent[]
  hardware: HardwareSnapshot
  emotionalState: JsonObject
  ingestBootstrap: (payload: BridgeBootstrapPayload) => void
  ingestJournalEvents: (events: JournalEvent[]) => void
}

const MAX_JOURNAL_EVENTS = 180
const MAX_SYSTEM_EVENTS = 120

function appendSystemEvent(events: SystemEvent[], event: SystemEvent): SystemEvent[] {
  return [...events, event].slice(-MAX_SYSTEM_EVENTS)
}

function appendJournalEvent(events: JournalEvent[], event: JournalEvent): JournalEvent[] {
  return [...events, event].slice(-MAX_JOURNAL_EVENTS)
}

export const useOverlayStore = create<OverlayState>((set) => ({
  systemEvents: [],
  journalEvents: [],
  hardware: {
    cpu: {},
    vram: {},
  },
  emotionalState: {},
  ingestBootstrap: (payload) =>
    set((state) => {
      const eventFeed = [...payload.system_events, ...payload.journal_events]
      const hardware = {
        cpu: extractLatestPayload(eventFeed, ['telemetry.cpu.sampled', 'os.qos.applied']),
        vram: extractLatestPayload(eventFeed, ['VRAM_ARBITER_ALERT', 'glm.wddm.sampled']),
      }
      const latestEmotion = coerceObject(extractLatestPayload(eventFeed, ['AGENT_STATE_CHANGE']))

      return {
        systemEvents: payload.system_events,
        journalEvents: payload.journal_events,
        hardware,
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

        if (event.event_type === 'VRAM_ARBITER_ALERT' || event.event_type === 'glm.wddm.sampled') {
          hardware = { ...hardware, vram: event.payload }
        }
        if (event.event_type === 'telemetry.cpu.sampled' || event.event_type === 'os.qos.applied') {
          hardware = { ...hardware, cpu: event.payload }
        }
        if (event.event_type === 'AGENT_STATE_CHANGE') {
          emotionalState = coerceObject(event.payload)
        }
      }

      return {
        systemEvents,
        journalEvents,
        hardware,
        emotionalState,
      }
    }),
}))
