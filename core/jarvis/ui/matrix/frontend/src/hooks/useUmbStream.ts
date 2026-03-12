import { useEffect, useRef } from 'react'

import type {
  BridgeBootstrapPayload,
  BridgeCommandAck,
  BridgeMessage,
  BridgeTelemetryPayload,
  JournalEvent,
} from '../types/bridge'
import { useCanvasStore, useExecutionStore, useOverlayStore, useTransportStore } from '../store/matrixStore'

const DEFAULT_BRIDGE_URL = import.meta.env.VITE_UMB_WS_URL ?? 'ws://127.0.0.1:8765'
const FRAME_CHUNK_SIZE = 48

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
  const frameRef = useRef<number | null>(null)
  const socketRef = useRef<WebSocket | null>(null)
  const queuedEventsRef = useRef<JournalEvent[]>([])
  const pendingBootstrapRef = useRef<BridgeBootstrapPayload | null>(null)
  const pendingTelemetryRef = useRef<BridgeTelemetryPayload | null>(null)
  const drainingCommandsRef = useRef(false)

  useEffect(() => {
    let disposed = false
    let attempt = 0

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
        const message = error instanceof Error ? error.message : 'WebSocket command dispatch failed.'
        for (const command of useTransportStore.getState().commands.filter((item) => item.status === 'sent')) {
          useTransportStore.getState().failCommand(command.commandId, message)
        }
      } finally {
        drainingCommandsRef.current = false
      }
    }

    const connect = () => {
      if (disposed) {
        return
      }

      useTransportStore.getState().setConnectionState('connecting')
      const socket = new WebSocket(url)
      socketRef.current = socket

      socket.addEventListener('open', () => {
        attempt = 0
        useTransportStore.getState().setConnectionState('online')
        drainCommandQueue()
      })

      socket.addEventListener('message', (messageEvent) => {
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
            useTransportStore.getState().acknowledgeCommand(parsed.payload as BridgeCommandAck)
          }
        } catch (_error) {
          useTransportStore.getState().setConnectionState('offline')
        }
      })

      socket.addEventListener('close', () => {
        if (disposed) {
          return
        }
        socketRef.current = null
        useTransportStore.getState().setConnectionState('offline')
        useTransportStore.getState().requeueInflightCommands()
        const delay = Math.min(4000, 250 * 2 ** attempt)
        attempt += 1
        reconnectTimer.current = window.setTimeout(connect, delay)
      })

      socket.addEventListener('error', () => {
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
      socketRef.current?.close()
    }
  }, [url])
}
