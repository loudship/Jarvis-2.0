import { useEffect, useRef } from 'react'

import type {
  BridgeBootstrapPayload,
  BridgeCommandAck,
  BridgeHeartbeatPayload,
  BridgeMessage,
  BridgeTelemetryPayload,
  JournalEvent,
} from '../types/bridge'
import { useCanvasStore, useExecutionStore, useOverlayStore, useTransportStore } from '../store/matrixStore'

const DEFAULT_BRIDGE_URL = import.meta.env.VITE_UMB_WS_URL ?? 'ws://127.0.0.1:8765'
const FRAME_CHUNK_SIZE = 48

function countQueuedCommands(): number {
  return useTransportStore
    .getState()
    .commands.reduce((count, command) => count + (command.status === 'queued' ? 1 : 0), 0)
}

function isExecutionEvent(event: JournalEvent): boolean {
  return (
    event.event_type === 'pipeline.execution.updated' ||
    event.event_type === 'pipeline.node.updated' ||
    event.event_type === 'pipeline.result.appended' ||
    event.event_type === 'system.boot.sequence' ||
    event.event_type === 'orchestration.rule.triggered' ||
    event.event_type === 'orchestration.rule.completed' ||
    event.event_type === 'orchestration.rule.failed' ||
    event.event_type === 'orchestration.rule.skipped'
  )
}

export function useUmbStream(url: string = DEFAULT_BRIDGE_URL): void {
  const reconnectTimer = useRef<number | null>(null)
  const heartbeatTimerRef = useRef<number | null>(null)
  const frameRef = useRef<number | null>(null)
  const socketRef = useRef<WebSocket | null>(null)
  const sessionRef = useRef(0)
  const queuedEventsRef = useRef<JournalEvent[]>([])
  const pendingBootstrapRef = useRef<BridgeBootstrapPayload | null>(null)
  const pendingTelemetryRef = useRef<BridgeTelemetryPayload | null>(null)
  const drainingCommandsRef = useRef(false)

  useEffect(() => {
    let disposed = false
    let attempt = 0
    let queuedCommandCount = countQueuedCommands()
    const sessionId = sessionRef.current + 1
    sessionRef.current = sessionId

    const clearHeartbeatLoop = () => {
      if (heartbeatTimerRef.current !== null) {
        window.clearInterval(heartbeatTimerRef.current)
        heartbeatTimerRef.current = null
      }
    }

    const sendHeartbeat = () => {
      const socket = socketRef.current
      const transportState = useTransportStore.getState()
      if (
        disposed ||
        !socket ||
        socket.readyState !== WebSocket.OPEN ||
        !transportState.activeHeartbeatExecutionId
      ) {
        return
      }

      const payload: BridgeHeartbeatPayload = {
        ui_session_id: transportState.uiSessionId,
        heartbeat_key: transportState.heartbeatKey,
        execution_id: transportState.activeHeartbeatExecutionId,
        surface: 'matrix_frontend',
        timestamp: Math.floor(Date.now() / 1000),
      }
      socket.send(JSON.stringify({ type: 'bridge.heartbeat', payload }))
    }

    const syncHeartbeatLoop = () => {
      const socket = socketRef.current
      const shouldRun =
        !disposed &&
        !!socket &&
        socket.readyState === WebSocket.OPEN &&
        !!useTransportStore.getState().activeHeartbeatExecutionId

      if (!shouldRun) {
        clearHeartbeatLoop()
        return
      }

      if (heartbeatTimerRef.current === null) {
        sendHeartbeat()
        heartbeatTimerRef.current = window.setInterval(() => {
          sendHeartbeat()
        }, 1000)
      }
    }

    const scheduleFlush = () => {
      if (frameRef.current !== null) {
        return
      }
      frameRef.current = window.requestAnimationFrame(() => {
        frameRef.current = null
        flushFrame()
      })
    }

    const flushFrame = () => {
      if (disposed) {
        return
      }

      const pendingBootstrap = pendingBootstrapRef.current
      if (pendingBootstrap) {
        pendingBootstrapRef.current = null
        useExecutionStore.getState().ingestBootstrap(pendingBootstrap)
        useOverlayStore.getState().ingestBootstrap(pendingBootstrap)
        useCanvasStore.getState().syncFromExecutionState(useExecutionStore.getState())
        useTransportStore.getState().noteBootstrap(pendingBootstrap.available_rule_targets ?? [])
      }

      const pendingTelemetry = pendingTelemetryRef.current
      if (pendingTelemetry) {
        pendingTelemetryRef.current = null
        useOverlayStore.getState().ingestTelemetry(pendingTelemetry)
      }

      const queuedEvents = queuedEventsRef.current
      if (!queuedEvents.length) {
        return
      }

      const chunk = queuedEvents.splice(0, FRAME_CHUNK_SIZE)
      const executionEvents = chunk.filter(isExecutionEvent)

      if (executionEvents.length) {
        useExecutionStore.getState().ingestJournalEvents(executionEvents)
      }
      useOverlayStore.getState().ingestJournalEvents(chunk)
      useCanvasStore.getState().syncFromExecutionState(useExecutionStore.getState())
      const activeExecutionId = useTransportStore.getState().activeHeartbeatExecutionId
      if (activeExecutionId) {
        const execution = useExecutionStore.getState().pipelineExecutions[activeExecutionId]
        const projection = useCanvasStore.getState().projections[activeExecutionId]
        const status = String(execution?.status ?? '').toLowerCase()
        if (projection?.activeNodeIds.length || status === 'running' || status === 'starting') {
          useCanvasStore.getState().clearOptimisticExecution(activeExecutionId)
        }
        if (['succeeded', 'completed', 'failed', 'cancelled', 'degraded'].includes(status)) {
          useCanvasStore.getState().clearOptimisticExecution(activeExecutionId)
          useTransportStore.getState().clearActiveHeartbeatExecution(activeExecutionId)
          syncHeartbeatLoop()
        }
      }
      useTransportStore.getState().noteFlush(chunk.length, Number(chunk.at(-1)?.sequence_id ?? 0))

      if (queuedEvents.length) {
        scheduleFlush()
      }
    }

    const drainCommandQueue = () => {
      const socket = socketRef.current
      if (disposed || !socket || socket.readyState !== WebSocket.OPEN || drainingCommandsRef.current) {
        return
      }
      drainingCommandsRef.current = true
      try {
        const commands = useTransportStore.getState().commands.filter((command) => command.status === 'queued')
        for (const command of commands) {
          socket.send(JSON.stringify({ type: 'bridge.command', payload: command.payload }))
          useTransportStore.getState().markCommandSent(command.commandId)
        }
      } catch (error) {
        const message = error instanceof Error ? error.message : 'WebSocket command dispatch failed.'
        for (const command of useTransportStore.getState().commands.filter((item) => item.status === 'sent')) {
          useTransportStore.getState().failCommand(command.commandId, message)
        }
      } finally {
        drainingCommandsRef.current = false
      }
    }

    const connect = () => {
      if (disposed || sessionRef.current !== sessionId) {
        return
      }

      if (socketRef.current && socketRef.current.readyState <= WebSocket.OPEN) {
        return
      }

      if (reconnectTimer.current !== null) {
        window.clearTimeout(reconnectTimer.current)
        reconnectTimer.current = null
      }

      useTransportStore.getState().setConnectionState('connecting')
      const socket = new WebSocket(url)
      socketRef.current = socket

      socket.addEventListener('open', () => {
        if (disposed || sessionRef.current !== sessionId || socketRef.current !== socket) {
          return
        }
        attempt = 0
        useTransportStore.getState().setConnectionState('online')
        drainCommandQueue()
        syncHeartbeatLoop()
      })

      socket.addEventListener('message', (messageEvent) => {
        if (disposed || sessionRef.current !== sessionId || socketRef.current !== socket) {
          return
        }
        try {
          const parsed = JSON.parse(String(messageEvent.data)) as BridgeMessage<
            BridgeBootstrapPayload | BridgeTelemetryPayload | BridgeCommandAck | JournalEvent
          >
          if (parsed.type === 'bridge.bootstrap') {
            pendingBootstrapRef.current = parsed.payload as BridgeBootstrapPayload
            scheduleFlush()
            return
          }
          if (parsed.type === 'journal.event') {
            queuedEventsRef.current.push(parsed.payload as JournalEvent)
            useTransportStore.getState().noteBufferedEvents(1)
            scheduleFlush()
            return
          }
          if (parsed.type === 'bridge.telemetry') {
            pendingTelemetryRef.current = parsed.payload as BridgeTelemetryPayload
            scheduleFlush()
            return
          }
          if (parsed.type === 'bridge.command.ack') {
            const ack = parsed.payload as BridgeCommandAck
            const matchingCommand = useTransportStore
              .getState()
              .commands.find((command) => command.commandId === ack.command_id)
            useTransportStore.getState().acknowledgeCommand(ack)
            useTransportStore.getState().completeTerminalDispatch(ack.command_id, ack.accepted, ack.message)

            if (matchingCommand?.payload.action === 'SUBMIT_BLUEPRINT') {
              const executionId = matchingCommand.payload.execution_id
              if (ack.accepted) {
                useCanvasStore.getState().startOptimisticExecution(
                  executionId,
                  matchingCommand.meta?.entryNodeIds ?? [],
                )
                useTransportStore.getState().setActiveHeartbeatExecution(executionId)
                syncHeartbeatLoop()
              } else {
                useCanvasStore.getState().clearOptimisticExecution(executionId)
                useTransportStore.getState().clearActiveHeartbeatExecution(executionId)
                syncHeartbeatLoop()
              }
            }
          }
        } catch (_error) {
          useTransportStore.getState().setConnectionState('offline')
        }
      })

      socket.addEventListener('close', () => {
        if (socketRef.current === socket) {
          socketRef.current = null
        }
        clearHeartbeatLoop()
        if (disposed || sessionRef.current !== sessionId) {
          return
        }
        useTransportStore.getState().setConnectionState('offline')
        useTransportStore.getState().requeueInflightCommands()
        const delay = Math.min(4000, 250 * 2 ** attempt)
        attempt += 1
        reconnectTimer.current = window.setTimeout(() => {
          reconnectTimer.current = null
          connect()
        }, delay)
      })

      socket.addEventListener('error', () => {
        if (disposed || sessionRef.current !== sessionId || socketRef.current !== socket) {
          return
        }
        if (socket.readyState === WebSocket.CONNECTING || socket.readyState === WebSocket.OPEN) {
          socket.close()
        }
      })
    }

    const unsubscribe = useTransportStore.subscribe((state) => {
      const nextQueuedCommandCount = state.commands.reduce(
        (count, command) => count + (command.status === 'queued' ? 1 : 0),
        0,
      )
      const shouldDrain = nextQueuedCommandCount > queuedCommandCount && nextQueuedCommandCount > 0
      queuedCommandCount = nextQueuedCommandCount
      if (shouldDrain) {
        drainCommandQueue()
      }
      syncHeartbeatLoop()
    })

    connect()

    return () => {
      disposed = true
      if (sessionRef.current === sessionId) {
        sessionRef.current += 1
      }
      unsubscribe()
      if (reconnectTimer.current !== null) {
        window.clearTimeout(reconnectTimer.current)
        reconnectTimer.current = null
      }
      clearHeartbeatLoop()
      if (frameRef.current !== null) {
        window.cancelAnimationFrame(frameRef.current)
        frameRef.current = null
      }
      const socket = socketRef.current
      socketRef.current = null
      if (socket && (socket.readyState === WebSocket.CONNECTING || socket.readyState === WebSocket.OPEN)) {
        socket.close()
      }
    }
  }, [url])
}
