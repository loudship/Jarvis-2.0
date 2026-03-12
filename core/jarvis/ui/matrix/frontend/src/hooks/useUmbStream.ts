import { useEffect, useRef } from 'react'

import type {
  BridgeBootstrapPayload,
  BridgeInboundMessage,
  BridgeCommandAck,
  BridgeTelemetryPayload,
  JournalEvent,
} from '../types/bridge'
import { useCanvasStore, useExecutionStore, useOverlayStore, useTransportStore } from '../store/matrixStore'

const DEFAULT_BRIDGE_URL = import.meta.env.VITE_UMB_WS_URL ?? 'ws://127.0.0.1:8765'
const FRAME_CHUNK_SIZE = 48
const RECONNECT_BASE_DELAY_MS = 300
const RECONNECT_MAX_DELAY_MS = 8000
const RECONNECT_JITTER_RATIO = 0.18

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

function parseBridgeMessage(raw: string): BridgeInboundMessage | null {
  const parsed = JSON.parse(raw) as { type?: unknown; payload?: unknown }
  if (typeof parsed.type !== 'string' || !('payload' in parsed)) {
    return null
  }

  switch (parsed.type) {
    case 'bridge.bootstrap':
    case 'bridge.command.ack':
    case 'bridge.telemetry':
    case 'journal.event':
      return parsed as BridgeInboundMessage
    default:
      return null
  }
}

function getReconnectDelayMs(attempt: number): number {
  const backoff = Math.min(RECONNECT_MAX_DELAY_MS, RECONNECT_BASE_DELAY_MS * 2 ** Math.max(0, attempt))
  const jitter = Math.round(backoff * RECONNECT_JITTER_RATIO * Math.random())
  return Math.min(RECONNECT_MAX_DELAY_MS, backoff + jitter)
}

export function useUmbStream(url: string = DEFAULT_BRIDGE_URL): void {
  const reconnectTimer = useRef<number | null>(null)
  const frameRef = useRef<number | null>(null)
  const socketRef = useRef<WebSocket | null>(null)
  const queuedEventsRef = useRef<JournalEvent[]>([])
  const pendingBootstrapRef = useRef<BridgeBootstrapPayload | null>(null)
  const pendingTelemetryRef = useRef<BridgeTelemetryPayload | null>(null)
  const drainingCommandsRef = useRef(false)

  useEffect(() => {
    let disposed = false
    let reconnectAttempt = 0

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
        useTransportStore.getState().noteBootstrap()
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
        void error
        socket.close()
      } finally {
        drainingCommandsRef.current = false
      }
    }

    const scheduleReconnect = () => {
      if (disposed || reconnectTimer.current !== null) {
        return
      }

      const delay = getReconnectDelayMs(reconnectAttempt)
      reconnectAttempt += 1
      useTransportStore.getState().scheduleReconnect(reconnectAttempt, delay)
      reconnectTimer.current = window.setTimeout(() => {
        reconnectTimer.current = null
        connect()
      }, delay)
    }

    const connect = () => {
      if (disposed) {
        return
      }

      useTransportStore.getState().beginConnecting(reconnectAttempt > 0 ? 'reconnect' : 'initial')
      const socket = new WebSocket(url)
      socketRef.current = socket

      socket.addEventListener('open', () => {
        if (socketRef.current !== socket) {
          return
        }
        reconnectAttempt = 0
        useTransportStore.getState().markOnline()
        drainCommandQueue()
      })

      socket.addEventListener('message', (messageEvent) => {
        if (socketRef.current !== socket) {
          return
        }
        try {
          const parsed = parseBridgeMessage(String(messageEvent.data))
          if (!parsed) {
            return
          }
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
            useTransportStore.getState().acknowledgeCommand(parsed.payload as BridgeCommandAck)
          }
        } catch (_error) {
          return
        }
      })

      socket.addEventListener('close', () => {
        if (socketRef.current !== socket) {
          return
        }
        if (disposed) {
          socketRef.current = null
          useTransportStore.getState().markOffline()
          return
        }
        socketRef.current = null
        useTransportStore.getState().requeueInflightCommands()
        scheduleReconnect()
      })

      socket.addEventListener('error', () => {
        if (socketRef.current !== socket) {
          return
        }
        socket.close()
      })
    }

    const unsubscribe = useTransportStore.subscribe(() => {
      drainCommandQueue()
    })

    connect()

    return () => {
      disposed = true
      unsubscribe()
      if (reconnectTimer.current !== null) {
        window.clearTimeout(reconnectTimer.current)
      }
      if (frameRef.current !== null) {
        window.cancelAnimationFrame(frameRef.current)
      }
      useTransportStore.getState().markOffline()
      socketRef.current?.close()
    }
  }, [url])
}
