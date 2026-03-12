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
  setConnectionState: (connectionState) =>
    set((state) => (state.connectionState === connectionState ? state : { connectionState })),
  noteBootstrap: () =>
    set((state) => (state.bootstrapReady ? state : { bootstrapReady: true })),
  noteBufferedEvents: (count) =>
    set((state) => {
      const delta = Math.max(0, Number(count) || 0)
      if (!delta) {
        return state
      }
      return {
        bufferedEventCount: Math.max(0, state.bufferedEventCount + delta),
      }
    }),
  noteFlush: (processedCount, lastSequenceId) =>
    set((state) => {
      const nextBufferedEventCount = Math.max(0, state.bufferedEventCount - Math.max(0, Number(processedCount) || 0))
      const nextLastSequenceId = Math.max(Number(lastSequenceId) || 0, state.lastSequenceId)
      if (nextBufferedEventCount === state.bufferedEventCount && nextLastSequenceId === state.lastSequenceId) {
        return state
      }
      return {
        bufferedEventCount: nextBufferedEventCount,
        lastSequenceId: nextLastSequenceId,
      }
    }),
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
    set((state) => {
      let updated = false
      const commands = state.commands.map((command) => {
        if (command.commandId !== commandId || command.status !== 'queued') {
          return command
        }
        updated = true
        return { ...command, status: 'sent' as const, updatedAt: Date.now() }
      })
      return updated ? { commands } : state
    }),
  acknowledgeCommand: (ack) =>
    set((state) => {
      const nextStatus = (ack.accepted ? 'ack' : 'failed') as 'ack' | 'failed'
      const nextUpdatedAt = Number(ack.timestamp || Date.now())
      let updated = false
      const commands = state.commands.map((command) => {
        if (command.commandId !== ack.command_id) {
          return command
        }
        if (
          command.status === nextStatus &&
          command.message === ack.message &&
          command.updatedAt === nextUpdatedAt
        ) {
          return command
        }
        updated = true
        return {
          ...command,
          status: nextStatus,
          message: ack.message,
          updatedAt: nextUpdatedAt,
        }
      })
      return updated ? { commands } : state
    }),
  failCommand: (commandId, message) =>
    set((state) => {
      let updated = false
      const commands = state.commands.map((command) => {
        if (command.commandId !== commandId) {
          return command
        }
        if (command.status === 'failed' && command.message === message) {
          return command
        }
        updated = true
        return { ...command, status: 'failed' as const, message, updatedAt: Date.now() }
      })
      return updated ? { commands } : state
    }),
  requeueInflightCommands: () =>
    set((state) => {
      let updated = false
      const commands = state.commands.map((command) => {
        if (command.status !== 'sent') {
          return command
        }
        updated = true
        return { ...command, status: 'queued' as const, message: '', updatedAt: Date.now() }
      })
      return updated ? { commands } : state
    }),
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
