import { create } from 'zustand'

import type { BridgeCommand, BridgeCommandAck, ConnectionState } from '../types/bridge'

export type QueuedBridgeCommand = {
  commandId: string
  payload: BridgeCommand
  status: 'queued' | 'sent' | 'ack' | 'failed'
  message: string
  createdAt: number
  updatedAt: number
}

type TransportState = {
  connectionState: ConnectionState
  bootstrapReady: boolean
  bufferedEventCount: number
  lastSequenceId: number
  commands: QueuedBridgeCommand[]
  setConnectionState: (state: ConnectionState) => void
  noteBootstrap: () => void
  noteBufferedEvents: (count: number) => void
  noteFlush: (processedCount: number, lastSequenceId: number) => void
  enqueueCommand: (payload: BridgeCommand) => void
  markCommandSent: (commandId: string) => void
  acknowledgeCommand: (ack: BridgeCommandAck) => void
  failCommand: (commandId: string, message: string) => void
  requeueInflightCommands: () => void
  reset: () => void
}

const MAX_COMMAND_HISTORY = 24

export const useTransportStore = create<TransportState>((set) => ({
  connectionState: 'connecting',
  bootstrapReady: false,
  bufferedEventCount: 0,
  lastSequenceId: 0,
  commands: [],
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
  enqueueCommand: (payload) =>
    set((state) => ({
      commands: [
        ...state.commands,
        {
          commandId: payload.command_id,
          payload,
          status: 'queued' as const,
          message: '',
          createdAt: Date.now(),
          updatedAt: Date.now(),
        },
      ].slice(-MAX_COMMAND_HISTORY),
    })),
  markCommandSent: (commandId) =>
    set((state) => ({
      commands: state.commands.map((command) =>
        command.commandId === commandId && command.status === 'queued'
          ? { ...command, status: 'sent' as const, updatedAt: Date.now() }
          : command,
      ),
    })),
  acknowledgeCommand: (ack) =>
    set((state) => ({
      commands: state.commands.map((command) =>
        command.commandId === ack.command_id
          ? {
              ...command,
              status: (ack.accepted ? 'ack' : 'failed') as 'ack' | 'failed',
              message: ack.message,
              updatedAt: Number(ack.timestamp || Date.now()),
            }
          : command,
      ),
    })),
  failCommand: (commandId, message) =>
    set((state) => ({
      commands: state.commands.map((command) =>
        command.commandId === commandId
          ? { ...command, status: 'failed' as const, message, updatedAt: Date.now() }
          : command,
      ),
    })),
  requeueInflightCommands: () =>
    set((state) => ({
      commands: state.commands.map((command) =>
        command.status === 'sent'
          ? { ...command, status: 'queued' as const, message: '', updatedAt: Date.now() }
          : command,
      ),
    })),
  reset: () =>
    set((state) => ({
      connectionState: 'offline',
      bootstrapReady: false,
      bufferedEventCount: 0,
      lastSequenceId: 0,
      commands: state.commands.filter((command) => command.status === 'ack'),
    })),
}))

export function selectQueuedCommands(state: TransportState): QueuedBridgeCommand[] {
  return state.commands.filter((command) => command.status === 'queued')
}
