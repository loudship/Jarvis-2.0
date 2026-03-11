import { create } from 'zustand'

import type { ConnectionState } from '../types/bridge'

type TransportState = {
  connectionState: ConnectionState
  bootstrapReady: boolean
  bufferedEventCount: number
  lastSequenceId: number
  setConnectionState: (state: ConnectionState) => void
  noteBootstrap: () => void
  noteBufferedEvents: (count: number) => void
  noteFlush: (processedCount: number, lastSequenceId: number) => void
  reset: () => void
}

export const useTransportStore = create<TransportState>((set) => ({
  connectionState: 'connecting',
  bootstrapReady: false,
  bufferedEventCount: 0,
  lastSequenceId: 0,
  setConnectionState: (connectionState) => set({ connectionState }),
  noteBootstrap: () => set({ bootstrapReady: true }),
  noteBufferedEvents: (count) =>
    set((state) => ({
      bufferedEventCount: Math.max(0, state.bufferedEventCount + Math.max(0, Number(count) || 0)),
    })),
  noteFlush: (processedCount, lastSequenceId) =>
    set((state) => ({
      bufferedEventCount: Math.max(0, state.bufferedEventCount - Math.max(0, Number(processedCount) || 0)),
      lastSequenceId: Math.max(Number(lastSequenceId) || 0, state.lastSequenceId),
    })),
  reset: () =>
    set({
      connectionState: 'offline',
      bootstrapReady: false,
      bufferedEventCount: 0,
      lastSequenceId: 0,
    }),
}))
