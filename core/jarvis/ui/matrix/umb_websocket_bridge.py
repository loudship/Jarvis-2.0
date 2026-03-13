from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import psutil
except Exception:  # pragma: no cover
    psutil = None  # type: ignore[assignment]

from websockets.asyncio.server import serve

from core.jarvis.orchestrator.command_orchestrator import command_orchestrator
from core.jarvis.umb.umb_daemon import UMB_Daemon, umb
from core.jarvis.ui.matrix.node_catalog import iter_node_templates

logger = logging.getLogger("Matrix_UmbWebSocketBridge")
RULES_MANIFEST_PATH = Path(__file__).resolve().parents[2] / "orchestration" / "anticipatory_rules.json"


@dataclass(frozen=True)
class BridgeConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    system_event_limit: int = 120
    pipeline_result_limit: int = 120
    journal_history_limit: int = 180
    telemetry_interval_s: float = 0.5
    system_ram_total_mb: int = 65536
    gpu_vram_total_mb: int = 12288
    gpu_safe_budget_mb: int = 11488
    watchdog_threshold_mb: int = 2048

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
        self._telemetry_task: asyncio.Task[None] | None = None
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
        self._telemetry_task = asyncio.create_task(self._telemetry_loop(), name="Matrix_UmbTelemetry")
        async with serve(self._handle_client, self.config.host, self.config.port):
            logger.info("Matrix UMB websocket bridge online at %s", self.config.ws_url)
            self._ready.set()
            await self._wait_for_stop()
        if self._telemetry_task is not None:
            self._telemetry_task.cancel()
            await asyncio.gather(self._telemetry_task, return_exceptions=True)
            self._telemetry_task = None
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
        self._queue_broadcast_message({"type": "journal.event", "payload": event})

    def _queue_broadcast_message(self, payload: dict[str, Any]) -> None:
        message = json.dumps(payload, ensure_ascii=False)
        for client_queue in list(self._client_queues):
            try:
                client_queue.put_nowait(message)
            except Exception:
                continue

    async def _telemetry_loop(self) -> None:
        last_payload: str | None = None
        while not self._stopped.is_set():
            payload = self._snapshot_hardware()
            encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True)
            if encoded != last_payload:
                last_payload = encoded
                self._queue_broadcast_message({"type": "bridge.telemetry", "payload": payload})
            await asyncio.sleep(max(0.25, float(self.config.telemetry_interval_s)))

    async def _handle_client(self, websocket) -> None:
        client_queue: asyncio.Queue[str] = asyncio.Queue(maxsize=256)
        self._client_queues.add(client_queue)
        try:
            await websocket.send(json.dumps({"type": "bridge.hello", "payload": {"ws_url": self.config.ws_url}}, ensure_ascii=False))
            await websocket.send(json.dumps({"type": "bridge.bootstrap", "payload": self._bootstrap_payload()}, ensure_ascii=False))
            sender = asyncio.create_task(self._handle_client_send_loop(websocket, client_queue), name="Matrix_UmbBridge_Send")
            receiver = asyncio.create_task(self._handle_client_receive_loop(websocket, client_queue), name="Matrix_UmbBridge_Receive")
            done, pending = await asyncio.wait({sender, receiver}, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                try:
                    task.result()
                except Exception:
                    logger.debug("Matrix bridge client loop closed.", exc_info=True)
        finally:
            self._client_queues.discard(client_queue)

    async def _handle_client_send_loop(self, websocket, client_queue: asyncio.Queue[str]) -> None:
        while not self._stopped.is_set():
            message = await client_queue.get()
            if not message:
                break
            await websocket.send(message)

    async def _handle_client_receive_loop(self, websocket, client_queue: asyncio.Queue[str]) -> None:
        async for raw_message in websocket:
            await self._handle_client_message(client_queue, raw_message)

    async def _handle_client_message(self, client_queue: asyncio.Queue[str], raw_message: Any) -> None:
        try:
            envelope = json.loads(str(raw_message))
        except Exception:
            await self._queue_client_message(
                client_queue,
                {
                    "type": "bridge.command.ack",
                    "payload": {
                        "command_id": "",
                        "action": "",
                        "accepted": False,
                        "message": "Invalid JSON command envelope.",
                        "timestamp": time.time(),
                    },
                },
            )
            return

        if not isinstance(envelope, dict):
            return

        envelope_type = str(envelope.get("type") or "")
        if envelope_type == "bridge.heartbeat":
            payload = envelope.get("payload")
            if isinstance(payload, dict):
                heartbeat_key = str(payload.get("heartbeat_key") or "").strip()
                ui_session_id = str(payload.get("ui_session_id") or "").strip()
                if heartbeat_key and ui_session_id:
                    umb.upsert_ui_heartbeat(
                        heartbeat_key,
                        ui_session_id,
                        execution_id=str(payload.get("execution_id") or "").strip() or None,
                        payload=dict(payload),
                        updated_at=float(payload.get("timestamp") or time.time()),
                    )
            return

        if envelope_type != "bridge.command":
            return

        payload = envelope.get("payload")
        if not isinstance(payload, dict):
            await self._queue_client_message(
                client_queue,
                {
                    "type": "bridge.command.ack",
                    "payload": {
                        "command_id": "",
                        "action": "",
                        "accepted": False,
                        "message": "bridge.command payload must be a JSON object.",
                        "timestamp": time.time(),
                    },
                },
            )
            return

        command_id = str(payload.get("command_id") or "").strip()
        action = str(payload.get("action") or "").strip().upper()
        accepted, message = await asyncio.to_thread(self._dispatch_frontend_command, action, dict(payload))
        await self._queue_client_message(
            client_queue,
            {
                "type": "bridge.command.ack",
                "payload": {
                    "command_id": command_id,
                    "action": action,
                    "accepted": bool(accepted),
                    "message": str(message),
                    "timestamp": time.time(),
                },
            },
        )

    async def _queue_client_message(self, client_queue: asyncio.Queue[str], payload: dict[str, Any]) -> None:
        message = json.dumps(payload, ensure_ascii=False)
        try:
            client_queue.put_nowait(message)
        except asyncio.QueueFull:
            await client_queue.put(message)

    @staticmethod
    def _ensure_command_plane_started() -> None:
        if not getattr(command_orchestrator, "_active", False):
            command_orchestrator.start()

    def _dispatch_frontend_command(self, action: str, payload: dict[str, Any]) -> tuple[bool, str]:
        self._ensure_command_plane_started()
        normalized = str(action or "").strip().upper()
        command_map = {
            "PAUSE_EXECUTION": "/pipeline_pause",
            "MANUAL_TRIGGER": "/rule_trigger",
            "CANCEL_EXECUTION": "/pipeline_cancel",
            "SUBMIT_BLUEPRINT": "/pipeline_blueprint",
            "UPDATE_BLUEPRINT": "/update_blueprint",
        }
        command = command_map.get(normalized)
        if not command:
            return False, f"Unsupported bridge command action '{action}'."
        args = dict(payload)
        args.pop("command_id", None)
        args.pop("action", None)
        try:
            return command_orchestrator._dispatch(command, args)
        except Exception as exc:
            logger.exception("Bridge command dispatch fault for %s: %s", normalized, exc)
            return False, str(exc)

    def _bootstrap_payload(self) -> dict[str, Any]:
        return {
            "pipeline_executions": self._snapshot_pipeline_executions(),
            "pipeline_node_runs": self._snapshot_pipeline_node_runs(),
            "pipeline_results": self._snapshot_pipeline_results(),
            "system_events": self._snapshot_system_events(),
            "journal_events": list(self._recent_events),
            "hardware_snapshot": self._snapshot_hardware(),
            "available_rule_targets": self._snapshot_rule_targets(),
            "node_templates": self._snapshot_node_templates(),
            "generated_at": time.time(),
        }

    @staticmethod
    def _humanize_rule_title(rule_id: str) -> str:
        text = str(rule_id or "").replace("_", " ").replace("-", " ").strip()
        return " ".join(part.capitalize() for part in text.split()) or "Untitled Rule"

    def _snapshot_rule_targets(self) -> list[dict[str, Any]]:
        try:
            manifest = json.loads(RULES_MANIFEST_PATH.read_text(encoding="utf-8"))
        except Exception:
            logger.debug("Matrix bridge failed to load anticipatory rule manifest.", exc_info=True)
            return []

        rules = manifest.get("rules")
        if not isinstance(rules, list):
            return []

        targets: list[dict[str, Any]] = []
        for item in rules:
            if not isinstance(item, dict):
                continue
            rule_id = str(item.get("rule_id") or "").strip()
            if not rule_id:
                continue
            targets.append(
                {
                    "rule_id": rule_id,
                    "title": self._humanize_rule_title(rule_id),
                    "description": str(item.get("description") or "").strip(),
                }
            )
        return targets

    def _snapshot_node_templates(self) -> list[dict[str, Any]]:
        templates: list[dict[str, Any]] = []
        try:
            catalog = iter_node_templates()
        except Exception:
            logger.debug("Matrix bridge failed to load node template catalog.", exc_info=True)
            return templates

        for template in catalog:
            templates.append(
                {
                    "template_id": str(template.template_id),
                    "title": str(template.title),
                    "description": str(template.description or ""),
                    "tags": [str(tag) for tag in (template.tags or ())],
                    "accent": str(template.accent or "#9AA5B1"),
                    "default_size": {
                        "width": float(template.default_size[0]),
                        "height": float(template.default_size[1]),
                    },
                    "inputs": [port.to_dict() for port in template.inputs],
                    "outputs": [port.to_dict() for port in template.outputs],
                    "config_schema": [field.to_dict() for field in template.config_schema],
                    "config_defaults": dict(template.config or {}),
                    "runtime": dict(template.runtime or {}),
                    "recursive_compatible": bool(template.recursive_compatible),
                }
            )
        return templates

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

    def _latest_recent_payload(self, *event_types: str) -> dict[str, Any]:
        targets = {str(event_type or "").strip() for event_type in event_types if str(event_type or "").strip()}
        if not targets:
            return {}
        with self._state_lock:
            recent_events = list(self._recent_events)
        for event in reversed(recent_events):
            if str(event.get("event_type") or "") not in targets:
                continue
            payload = event.get("payload")
            if isinstance(payload, dict):
                return dict(payload)
        return {}

    @staticmethod
    def _sample_cpu_activity() -> dict[str, Any]:
        if psutil is None:
            return {
                "cpu_cores": [0.0] * 16,
                "cpu_active": [False] * 16,
                "cpu_ccd0_avg": 0.0,
                "cpu_ccd1_avg": 0.0,
            }

        logical = list(psutil.cpu_percent(interval=None, percpu=True))
        if not logical:
            cores = [0.0] * 16
        elif len(logical) >= 32:
            cores = [float(logical[index] + logical[index + 16]) / 2.0 for index in range(16)]
        elif len(logical) >= 16:
            cores = [float(value) for value in logical[:16]]
        else:
            cores = [float(value) for value in logical]
            cores.extend([0.0] * (16 - len(cores)))

        cores = [round(value, 2) for value in cores[:16]]
        ccd0 = cores[:8]
        ccd1 = cores[8:16]
        return {
            "cpu_cores": cores,
            "cpu_active": [value >= 12.0 for value in cores],
            "cpu_ccd0_avg": round(sum(ccd0) / max(1, len(ccd0)), 2),
            "cpu_ccd1_avg": round(sum(ccd1) / max(1, len(ccd1)), 2),
        }

    def _snapshot_hardware(self) -> dict[str, Any]:
        cpu_payload = self._sample_cpu_activity()
        memory_total_mb = int(self.config.system_ram_total_mb)
        memory_used_mb = 0
        if psutil is not None:
            try:
                virtual_memory = psutil.virtual_memory()
                memory_total_mb = int(getattr(virtual_memory, "total", 0) // (1024 * 1024) or memory_total_mb)
                memory_used_mb = int(getattr(virtual_memory, "used", 0) // (1024 * 1024))
            except Exception:
                memory_used_mb = 0

        vram_payload = self._latest_recent_payload("glm.wddm.sampled", "VRAM_ARBITER_ALERT", "glm.emergency_evict")
        local_usage_mb = int(vram_payload.get("local_usage_mb", vram_payload.get("usage_mb", 0)) or 0)
        local_budget_mb = int(vram_payload.get("local_budget_mb", vram_payload.get("budget_mb", 0)) or 0)
        shared_usage_mb = int(vram_payload.get("shared_usage_mb", 0) or 0)
        shared_budget_mb = int(vram_payload.get("shared_budget_mb", 0) or 0)

        try:
            from core.jarvis.glm.lease_manager import glm

            jarvis_vram_mb = int(getattr(glm, "jarvis_gpu_usage_mb", lambda: 0)() or 0)
            safe_budget_mb = int(getattr(getattr(glm, "envelope", object()), "SAFE_BUDGET_MB", self.config.gpu_safe_budget_mb) or self.config.gpu_safe_budget_mb)
            total_vram_mb = int(getattr(getattr(glm, "envelope", object()), "TOTAL_VRAM_MB", self.config.gpu_vram_total_mb) or self.config.gpu_vram_total_mb)
        except Exception:
            jarvis_vram_mb = 0
            safe_budget_mb = int(self.config.gpu_safe_budget_mb)
            total_vram_mb = int(self.config.gpu_vram_total_mb)

        non_jarvis_vram_mb = max(0, int(local_usage_mb) - int(jarvis_vram_mb))
        return {
            **cpu_payload,
            "system_ram_used_mb": int(memory_used_mb),
            "system_ram_total_mb": int(memory_total_mb or self.config.system_ram_total_mb),
            "gpu_vram_used_mb": int(local_usage_mb),
            "gpu_vram_total_mb": int(total_vram_mb),
            "gpu_safe_budget_mb": int(safe_budget_mb),
            "gpu_local_budget_mb": int(local_budget_mb or total_vram_mb),
            "gpu_shared_used_mb": int(shared_usage_mb),
            "gpu_shared_budget_mb": int(shared_budget_mb),
            "jarvis_vram_mb": int(jarvis_vram_mb),
            "non_jarvis_vram_mb": int(non_jarvis_vram_mb),
            "watchdog_threshold_mb": int(self.config.watchdog_threshold_mb),
            "timestamp": time.time(),
        }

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
