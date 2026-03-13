import { create } from 'zustand'

import type {
  BridgeCommand,
  BridgeCommandAck,
  BridgeRuleTarget,
  ConnectionState,
} from '../types/bridge'

type TerminalExecutionMeta = {
  executionId: string
  projectionId: string
  entryNodeIds: string[]
}

export type QueuedBridgeCommandMeta = {
  issuedBy?: 'command_terminal' | 'workspace_controls'
  projectionId?: string
  entryNodeIds?: string[]
}

export type QueuedBridgeCommand = {
  commandId: string
  payload: BridgeCommand
  meta?: QueuedBridgeCommandMeta
  status: 'queued' | 'sent' | 'ack' | 'failed'
  message: string
  createdAt: number
  updatedAt: number
}

type CommandTerminalState = {
  prompt: string
  selectedTargetId: string
  dispatchState: 'idle' | 'deploying'
  lastError: string
  pendingCommandId: string
  pendingTargetKind: 'canvas_blueprint' | 'rule' | ''
  pendingExecution: TerminalExecutionMeta | null
}

type TransportState = {
  connectionState: ConnectionState
  bootstrapReady: boolean
  bufferedEventCount: number
  lastSequenceId: number
  availableRuleTargets: BridgeRuleTarget[]
  uiSessionId: string
  heartbeatKey: string
  activeHeartbeatExecutionId: string
  commandTerminal: CommandTerminalState
  commands: QueuedBridgeCommand[]
  setConnectionState: (state: ConnectionState) => void
  noteBootstrap: (ruleTargets?: BridgeRuleTarget[]) => void
  noteBufferedEvents: (count: number) => void
  noteFlush: (processedCount: number, lastSequenceId: number) => void
  enqueueCommand: (payload: BridgeCommand, meta?: QueuedBridgeCommandMeta) => void
  markCommandSent: (commandId: string) => void
  acknowledgeCommand: (ack: BridgeCommandAck) => void
  failCommand: (commandId: string, message: string) => void
  requeueInflightCommands: () => void
  setCommandPrompt: (prompt: string) => void
  setCommandTargetId: (targetId: string) => void
  beginTerminalDispatch: (
    commandId: string,
    targetKind: 'canvas_blueprint' | 'rule',
    pendingExecution?: TerminalExecutionMeta | null,
  ) => void
  completeTerminalDispatch: (commandId: string, accepted: boolean, message: string) => void
  clearTerminalError: () => void
  setActiveHeartbeatExecution: (executionId: string) => void
  clearActiveHeartbeatExecution: (executionId?: string) => void
  reset: () => void
}

const MAX_COMMAND_HISTORY = 24

function createId(prefix: string): string {
  return globalThis.crypto?.randomUUID?.() ?? `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`
}

export const useTransportStore = create<TransportState>((set) => ({
  connectionState: 'connecting',
  bootstrapReady: false,
  bufferedEventCount: 0,
  lastSequenceId: 0,
  availableRuleTargets: [],
  uiSessionId: `matrix_frontend:${createId('session')}`,
  heartbeatKey: `matrix_frontend:${createId('heartbeat')}`,
  activeHeartbeatExecutionId: '',
  commandTerminal: {
    prompt: '',
    selectedTargetId: '',
    dispatchState: 'idle',
    lastError: '',
    pendingCommandId: '',
    pendingTargetKind: '',
    pendingExecution: null,
  },
  commands: [],
  setConnectionState: (connectionState) =>
    set((state) => (state.connectionState === connectionState ? state : { connectionState })),
  noteBootstrap: (ruleTargets = []) =>
    set((state) => {
      const stableTargets = Array.isArray(ruleTargets) ? ruleTargets : []
      if (
        state.bootstrapReady &&
        state.availableRuleTargets.length === stableTargets.length &&
        state.availableRuleTargets.every((target, index) => target.rule_id === stableTargets[index]?.rule_id)
      ) {
        return state
      }
      return {
        bootstrapReady: true,
        availableRuleTargets: stableTargets,
      }
    }),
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
  enqueueCommand: (payload, meta) =>
    set((state) => ({
      commands: [
        ...state.commands,
        {
          commandId: payload.command_id,
          payload,
          meta,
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
  setCommandPrompt: (prompt) =>
    set((state) => {
      if (state.commandTerminal.prompt === prompt) {
        return state
      }
      return {
        commandTerminal: {
          ...state.commandTerminal,
          prompt,
        },
      }
    }),
  setCommandTargetId: (selectedTargetId) =>
    set((state) => {
      if (state.commandTerminal.selectedTargetId === selectedTargetId && !state.commandTerminal.lastError) {
        return state
      }
      return {
        commandTerminal: {
          ...state.commandTerminal,
          selectedTargetId,
          lastError: '',
        },
      }
    }),
  beginTerminalDispatch: (pendingCommandId, pendingTargetKind, pendingExecution = null) =>
    set((state) => ({
      commandTerminal: {
        ...state.commandTerminal,
        dispatchState: 'deploying',
        lastError: '',
        pendingCommandId,
        pendingTargetKind,
        pendingExecution,
      },
    })),
  completeTerminalDispatch: (commandId, accepted, message) =>
    set((state) => {
      if (state.commandTerminal.pendingCommandId !== commandId) {
        return state
      }
      return {
        commandTerminal: {
          ...state.commandTerminal,
          dispatchState: 'idle',
          lastError: accepted ? '' : message,
          pendingCommandId: '',
          pendingTargetKind: '',
          pendingExecution: accepted ? state.commandTerminal.pendingExecution : null,
        },
      }
    }),
  clearTerminalError: () =>
    set((state) => {
      if (!state.commandTerminal.lastError) {
        return state
      }
      return {
        commandTerminal: {
          ...state.commandTerminal,
          lastError: '',
        },
      }
    }),
  setActiveHeartbeatExecution: (executionId) =>
    set((state) =>
      state.activeHeartbeatExecutionId === executionId
        ? state
        : {
            activeHeartbeatExecutionId: executionId,
          },
    ),
  clearActiveHeartbeatExecution: (executionId) =>
    set((state) => {
      if (executionId && state.activeHeartbeatExecutionId && state.activeHeartbeatExecutionId !== executionId) {
        return state
      }
      if (!state.activeHeartbeatExecutionId) {
        return state
      }
      return {
        activeHeartbeatExecutionId: '',
        commandTerminal: state.commandTerminal.pendingExecution
          ? {
              ...state.commandTerminal,
              pendingExecution:
                executionId && state.commandTerminal.pendingExecution.executionId !== executionId
                  ? state.commandTerminal.pendingExecution
                  : null,
            }
          : state.commandTerminal,
      }
    }),
  reset: () =>
    set((state) => ({
      connectionState: 'offline',
      bootstrapReady: false,
      bufferedEventCount: 0,
      lastSequenceId: 0,
      activeHeartbeatExecutionId: '',
      commands: state.commands.filter((command) => command.status === 'ack'),
    })),
}))

export function selectQueuedCommands(state: TransportState): QueuedBridgeCommand[] {
  return state.commands.filter((command) => command.status === 'queued')
}
