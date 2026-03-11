import { useEffect, useRef } from 'react'

import type { BridgeBootstrapPayload, BridgeMessage, JournalEvent } from '../types/bridge'
import { useMatrixStore } from '../store/matrixStore'

const DEFAULT_BRIDGE_URL = import.meta.env.VITE_UMB_WS_URL ?? 'ws://127.0.0.1:8765'

export function useUmbStream(url: string = DEFAULT_BRIDGE_URL): void {
  const setConnectionState = useMatrixStore((state) => state.setConnectionState)
  const ingestBootstrap = useMatrixStore((state) => state.ingestBootstrap)
  const ingestJournalEvent = useMatrixStore((state) => state.ingestJournalEvent)
  const reconnectTimer = useRef<number | null>(null)

  useEffect(() => {
    let disposed = false
    let attempt = 0
    let socket: WebSocket | null = null

    const connect = () => {
      if (disposed) {
        return
      }

      setConnectionState('connecting')
      socket = new WebSocket(url)

      socket.addEventListener('open', () => {
        attempt = 0
        setConnectionState('online')
      })

      socket.addEventListener('message', (messageEvent) => {
        try {
          const parsed = JSON.parse(String(messageEvent.data)) as BridgeMessage<BridgeBootstrapPayload | JournalEvent>
          if (parsed.type === 'bridge.bootstrap') {
            ingestBootstrap(parsed.payload as BridgeBootstrapPayload)
            return
          }
          if (parsed.type === 'journal.event') {
            ingestJournalEvent(parsed.payload as JournalEvent)
          }
        } catch (_error) {
          setConnectionState('offline')
        }
      })

      socket.addEventListener('close', () => {
        if (disposed) {
          return
        }
        setConnectionState('offline')
        const delay = Math.min(4000, 250 * 2 ** attempt)
        attempt += 1
        reconnectTimer.current = window.setTimeout(connect, delay)
      })

      socket.addEventListener('error', () => {
        socket?.close()
      })
    }

    connect()

    return () => {
      disposed = true
      if (reconnectTimer.current !== null) {
        window.clearTimeout(reconnectTimer.current)
      }
      socket?.close()
    }
  }, [ingestBootstrap, ingestJournalEvent, setConnectionState, url])
}
