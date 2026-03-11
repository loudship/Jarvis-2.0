from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

from websockets.asyncio.server import serve

from core.jarvis.umb.umb_daemon import UMB_Daemon, umb

logger = logging.getLogger("Matrix_UmbWebSocketBridge")


@dataclass(frozen=True)
class BridgeConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    system_event_limit: int = 120
    pipeline_result_limit: int = 120
    journal_history_limit: int = 180

    @property
    def ws_url(self) -> str:
        return f"ws://{self.host}:{self.port}"


class MatrixUmbWebSocketBridge:
    """
    Local-only bridge that pushes UMB journal events to browser clients.
    The frontend receives a bootstrap snapshot once, then live append-only deltas.
    """

    def __init__(self, umb_instance: UMB_Daemon | Any = umb, config: BridgeConfig | None = None) -> None:
        self.umb = umb_instance
        self.config = config or BridgeConfig()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._server = None
        self._subscriber = None
        self._client_queues: set[asyncio.Queue[str]] = set()
        self._recent_events: deque[dict[str, Any]] = deque(maxlen=int(self.config.journal_history_limit))
        self._state_lock = threading.RLock()
        self._ready = threading.Event()
        self._stopped = threading.Event()

    def start(self) -> None:
        with self._state_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._ready.clear()
            self._stopped.clear()
            self._thread = threading.Thread(target=self._run_event_loop, daemon=True, name="Matrix_UmbWebSocketBridge")
            self._thread.start()
        self._ready.wait(timeout=5.0)

    def stop(self) -> None:
        with self._state_lock:
            loop = self._loop
            thread = self._thread
        if loop is not None:
            loop.call_soon_threadsafe(self._request_shutdown)
        if thread is not None and thread.is_alive():
            thread.join(timeout=5.0)
        self._stopped.set()

    def bridge_url(self) -> str:
        return self.config.ws_url

    def _run_event_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._serve())
        finally:
            pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()
            self._stopped.set()

    async def _serve(self) -> None:
        self._prime_recent_events()
        self._subscriber = self.umb.subscribe_journal(self._handle_journal_event)
        async with serve(self._handle_client, self.config.host, self.config.port):
            logger.info("Matrix UMB websocket bridge online at %s", self.config.ws_url)
            self._ready.set()
            await self._wait_for_stop()
        if self._subscriber is not None:
            try:
                self.umb.unsubscribe_journal(self._subscriber)
            except Exception:
                logger.debug("Matrix bridge unsubscribe fault.", exc_info=True)

    async def _wait_for_stop(self) -> None:
        while not self._stopped.is_set():
            await asyncio.sleep(0.1)

    def _request_shutdown(self) -> None:
        self._stopped.set()
        for client_queue in list(self._client_queues):
            try:
                client_queue.put_nowait("")
            except Exception:
                continue

    def _handle_journal_event(self, event: dict[str, Any]) -> None:
        normalized = dict(event)
        with self._state_lock:
            self._recent_events.append(normalized)
            loop = self._loop
        if loop is None or not loop.is_running():
            return
        loop.call_soon_threadsafe(self._queue_broadcast, normalized)

    def _queue_broadcast(self, event: dict[str, Any]) -> None:
        message = json.dumps({"type": "journal.event", "payload": event}, ensure_ascii=False)
        for client_queue in list(self._client_queues):
            try:
                client_queue.put_nowait(message)
            except Exception:
                continue

    async def _handle_client(self, websocket) -> None:
        client_queue: asyncio.Queue[str] = asyncio.Queue(maxsize=256)
        self._client_queues.add(client_queue)
        try:
            await websocket.send(json.dumps({"type": "bridge.hello", "payload": {"ws_url": self.config.ws_url}}, ensure_ascii=False))
            await websocket.send(json.dumps({"type": "bridge.bootstrap", "payload": self._bootstrap_payload()}, ensure_ascii=False))
            while not self._stopped.is_set():
                message = await client_queue.get()
                if not message:
                    break
                await websocket.send(message)
        finally:
            self._client_queues.discard(client_queue)

    def _bootstrap_payload(self) -> dict[str, Any]:
        return {
            "pipeline_executions": self._snapshot_pipeline_executions(),
            "pipeline_node_runs": self._snapshot_pipeline_node_runs(),
            "pipeline_results": self._snapshot_pipeline_results(),
            "system_events": self._snapshot_system_events(),
            "journal_events": list(self._recent_events),
            "generated_at": time.time(),
        }

    def _prime_recent_events(self) -> None:
        if not hasattr(self.umb, "read_journal"):
            return
        try:
            events = list(self.umb.read_journal())
        except Exception:
            logger.debug("Matrix bridge failed to warm journal history.", exc_info=True)
            return
        with self._state_lock:
            self._recent_events.clear()
            for event in events[-int(self.config.journal_history_limit) :]:
                self._recent_events.append(dict(event))

    def _snapshot_pipeline_executions(self) -> list[dict[str, Any]]:
        rows = self.umb.execute_read(
            """
            SELECT execution_id, graph_id, ui_session_id, heartbeat_key, status, current_node_id, source, blueprint_json,
                   error, created_at, submitted_at, started_at, finished_at, updated_at
            FROM pipeline_executions
            ORDER BY updated_at DESC
            LIMIT 24
            """
        )
        return [
            {
                "execution_id": str(row["execution_id"] or ""),
                "graph_id": str(row["graph_id"] or ""),
                "ui_session_id": str(row["ui_session_id"] or ""),
                "heartbeat_key": str(row["heartbeat_key"] or ""),
                "status": str(row["status"] or "unknown"),
                "current_node_id": str(row["current_node_id"] or ""),
                "source": str(row["source"] or ""),
                "blueprint": self._decode_json(row["blueprint_json"]),
                "error": str(row["error"] or ""),
                "created_at": row["created_at"],
                "submitted_at": row["submitted_at"],
                "started_at": row["started_at"],
                "finished_at": row["finished_at"],
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]

    def _snapshot_pipeline_node_runs(self) -> list[dict[str, Any]]:
        rows = self.umb.execute_read(
            """
            SELECT execution_id, node_id, template_id, ordinal, status, summary, error, output_manifest_json,
                   started_at, finished_at, updated_at
            FROM pipeline_node_runs
            ORDER BY updated_at DESC
            LIMIT 120
            """
        )
        return [
            {
                "execution_id": str(row["execution_id"] or ""),
                "node_id": str(row["node_id"] or ""),
                "template_id": str(row["template_id"] or ""),
                "ordinal": int(row["ordinal"] or 0),
                "status": str(row["status"] or "unknown"),
                "summary": str(row["summary"] or ""),
                "error": str(row["error"] or ""),
                "output_manifest": self._decode_json(row["output_manifest_json"]),
                "started_at": row["started_at"],
                "finished_at": row["finished_at"],
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]

    def _snapshot_pipeline_results(self) -> list[dict[str, Any]]:
        rows = self.umb.execute_read(
            """
            SELECT id, execution_id, ui_session_id, node_id, output_port_id, payload_type, file_path, summary, metadata_json, timestamp
            FROM pipeline_results
            ORDER BY id DESC
            LIMIT ?
            """,
            (int(self.config.pipeline_result_limit),),
        )
        ordered = list(reversed(rows))
        return [
            {
                "id": int(row["id"] or 0),
                "execution_id": str(row["execution_id"] or ""),
                "ui_session_id": str(row["ui_session_id"] or ""),
                "node_id": str(row["node_id"] or ""),
                "output_port_id": str(row["output_port_id"] or "output"),
                "payload_type": str(row["payload_type"] or "text"),
                "file_path": str(row["file_path"] or ""),
                "summary": str(row["summary"] or ""),
                "metadata": self._decode_json(row["metadata_json"]),
                "timestamp": row["timestamp"],
            }
            for row in ordered
        ]

    def _snapshot_system_events(self) -> list[dict[str, Any]]:
        rows = self.umb.execute_read(
            """
            SELECT id, event_type, payload, text_payload, timestamp
            FROM system_events
            ORDER BY id DESC
            LIMIT ?
            """,
            (int(self.config.system_event_limit),),
        )
        ordered = list(reversed(rows))
        return [
            {
                "id": int(row["id"] or 0),
                "event_type": str(row["event_type"] or ""),
                "payload": self._decode_json(row["payload"]),
                "text_payload": str(row["text_payload"] or ""),
                "timestamp": row["timestamp"],
            }
            for row in ordered
        ]

    @staticmethod
    def _decode_json(raw_value: Any) -> Any:
        if raw_value in (None, ""):
            return {}
        if isinstance(raw_value, (dict, list)):
            return raw_value
        try:
            return json.loads(str(raw_value))
        except Exception:
            return {"raw": str(raw_value)}


matrix_umb_bridge = MatrixUmbWebSocketBridge()

def main() -> int:
    matrix_umb_bridge.start()
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        matrix_umb_bridge.stop()
    return 0


__all__ = ["BridgeConfig", "MatrixUmbWebSocketBridge", "main", "matrix_umb_bridge"]


if __name__ == "__main__":
    raise SystemExit(main())
