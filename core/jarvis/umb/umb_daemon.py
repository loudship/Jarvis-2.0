from __future__ import annotations

import json
import logging
import os
import queue
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

from core.jarvis.os_bridge.affinity_manager import affinity
from core.jarvis.umb import events
from core.jarvis.umb.journal import MemoryBusJournal
from core.jarvis.umb.replay import replay_events

logger = logging.getLogger("UMB_Daemon")


def _derive_stream_name(event_type: str) -> str:
    value = str(event_type or "").strip().lower()
    if "." in value:
        return value.split(".", 1)[0]
    if "_" in value:
        return value.split("_", 1)[0]
    return "system"


class _WorkerChildUmbProxy:
    def __init__(self) -> None:
        self._transport: Any | None = None

    def attach_transport(self, transport: Any) -> None:
        self._transport = transport

    def detach_transport(self) -> None:
        self._transport = None

    def append_journal_event(
        self,
        stream: str,
        event_type: str,
        aggregate_id: str,
        payload: Dict[str, Any],
        *,
        causation_id: str | None = None,
        correlation_id: str | None = None,
    ) -> int:
        transport = self._transport
        if transport is None:
            return 0
        return int(
            transport.append_journal_event(
                stream=stream,
                event_type=event_type,
                aggregate_id=aggregate_id,
                payload=payload,
                causation_id=causation_id,
                correlation_id=correlation_id,
            )
            or 0
        )

    def append_pipeline_result(
        self,
        execution_id: str,
        ui_session_id: str,
        node_id: str,
        output_port_id: str,
        payload_type: str,
        file_path: str,
        *,
        summary: str = "",
        metadata: Any | None = None,
        timestamp: float | None = None,
    ) -> None:
        transport = self._transport
        if transport is None:
            return
        transport.append_pipeline_result(
            execution_id,
            ui_session_id,
            node_id,
            output_port_id,
            payload_type,
            file_path,
            summary=summary,
            metadata=metadata,
            timestamp=timestamp,
        )

    def log_event(self, event_type: str, data: Any) -> int:
        payload = data if isinstance(data, dict) else {"message": data}
        aggregate_id = str(payload.get("module_id") or payload.get("execution_id") or event_type)
        transport = self._transport
        if transport is not None and hasattr(transport, "log_event"):
            return int(transport.log_event(event_type, data) or 0)
        return self.append_journal_event(
            stream=_derive_stream_name(event_type),
            event_type=str(event_type),
            aggregate_id=aggregate_id,
            payload=payload,
        )

    def emit_telemetry(self, event_type: str, data: Any) -> int:
        return self.log_event(event_type, data)


class UMB_Daemon:
    """
    The Universal Memory Bus (UMB).
    Enforces a Single-Writer/Multi-Reader pattern via WAL mode.
    Offloads all I/O to a dedicated Ryzen efficiency lane thread.
    """

    def __init__(self, db_path: str = "C:/Jarvis/data/jarvis_core.db"):
        self.db_path = db_path
        self._db_file = Path(db_path)
        self._db_file.parent.mkdir(parents=True, exist_ok=True)

        self._write_queue: "queue.Queue[Tuple[str, Tuple[Any, ...]]]" = queue.Queue()
        self.write_queue = self._write_queue
        self._active = True
        self._read_lock = threading.Lock()
        self._write_lock = threading.Lock()

        self._reader_conn = self._create_reader_connection()
        self._bootstrap_schema()
        self.journal = MemoryBusJournal(db_path=self.db_path)

        self._writer_thread = threading.Thread(target=self._committer_loop, daemon=True, name="UMB_Writer_Thread")
        self._writer_thread.start()

        self.digestor = None
        self.embedding_router = None
        self.vector_engine = None
        self.lore_watcher = None
        self._lore_services_started = False
        self._lore_boot_generation = 0
        self._lore_services_lock = threading.Lock()

        self.jarvis_ear = None
        self._sensory_services_started = False
        self._sensory_boot_generation = 0
        self._sensory_services_lock = threading.Lock()
        logger.info("UMB: Async Committer online. WAL Mode active.")

    def _configure_connection(self, conn: sqlite3.Connection) -> sqlite3.Connection:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA cache_size=-64000;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.row_factory = sqlite3.Row
        return conn

    def _create_reader_connection(self):
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        return self._configure_connection(conn)

    def _create_writer_connection(self):
        conn = sqlite3.connect(self.db_path, check_same_thread=True)
        return self._configure_connection(conn)

    def _bootstrap_schema(self):
        queries = [
            """CREATE TABLE IF NOT EXISTS system_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                payload TEXT,
                timestamp REAL DEFAULT (strftime('%s','now'))
            )""",
            """CREATE TABLE IF NOT EXISTS cognitive_state (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp REAL,
                module TEXT,
                payload JSON
            )""",
            """CREATE TABLE IF NOT EXISTS lore_files (
                path TEXT PRIMARY KEY,
                source_hash TEXT,
                modified_at REAL,
                file_size INTEGER DEFAULT 0,
                created_at REAL,
                updated_at REAL
            )""",
            """CREATE TABLE IF NOT EXISTS genesis_lore (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                entity_name TEXT,
                content TEXT,
                embedding BLOB,
                source_path TEXT REFERENCES lore_files(path) ON DELETE CASCADE,
                source_hash TEXT,
                source_mtime REAL,
                chunk_index INTEGER DEFAULT 0,
                token_count INTEGER DEFAULT 0,
                faiss_id INTEGER,
                content_sha256 TEXT,
                created_at REAL,
                updated_at REAL
            )""",
            """CREATE TABLE IF NOT EXISTS pipeline_executions (
                execution_id TEXT PRIMARY KEY,
                graph_id TEXT,
                ui_session_id TEXT,
                heartbeat_key TEXT,
                status TEXT NOT NULL,
                current_node_id TEXT,
                source TEXT,
                blueprint_json TEXT,
                error TEXT,
                created_at REAL,
                submitted_at REAL,
                started_at REAL,
                finished_at REAL,
                updated_at REAL
            )""",
            """CREATE TABLE IF NOT EXISTS pipeline_node_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                execution_id TEXT NOT NULL,
                node_id TEXT NOT NULL,
                template_id TEXT,
                ordinal INTEGER,
                status TEXT NOT NULL,
                summary TEXT,
                error TEXT,
                output_manifest_json TEXT,
                started_at REAL,
                finished_at REAL,
                updated_at REAL,
                UNIQUE(execution_id, node_id)
            )""",
            """CREATE TABLE IF NOT EXISTS pipeline_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                execution_id TEXT NOT NULL,
                ui_session_id TEXT,
                node_id TEXT NOT NULL,
                output_port_id TEXT,
                payload_type TEXT,
                file_path TEXT,
                summary TEXT,
                metadata_json TEXT,
                timestamp REAL
            )""",
            """CREATE TABLE IF NOT EXISTS ui_heartbeats (
                heartbeat_key TEXT PRIMARY KEY,
                ui_session_id TEXT,
                execution_id TEXT,
                payload TEXT,
                updated_at REAL
            )""",
        ]
        with self._reader_conn:
            for query in queries:
                self._reader_conn.execute(query)
            self._ensure_system_events_schema(self._reader_conn)
            self._ensure_lore_schema(self._reader_conn)
            self._ensure_lore_files_schema(self._reader_conn)
            self._ensure_pipeline_executions_schema(self._reader_conn)
            self._ensure_ui_heartbeats_schema(self._reader_conn)
            for query in self._index_queries():
                self._reader_conn.execute(query)

    def _ensure_columns(self, conn: sqlite3.Connection, table_name: str, columns: Dict[str, str]) -> None:
        existing_columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table_name})")}
        for column_name, column_def in columns.items():
            if column_name not in existing_columns:
                conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_def}")

    def _ensure_system_events_schema(self, conn: sqlite3.Connection) -> None:
        self._ensure_columns(
            conn,
            "system_events",
            {
                "claimed_by": "TEXT",
                "text_payload": "TEXT",
            },
        )

    def _ensure_lore_schema(self, conn: sqlite3.Connection) -> None:
        self._ensure_columns(
            conn,
            "genesis_lore",
            {
                "source_path": "TEXT",
                "source_hash": "TEXT",
                "source_mtime": "REAL",
                "chunk_index": "INTEGER DEFAULT 0",
                "token_count": "INTEGER DEFAULT 0",
                "faiss_id": "INTEGER",
                "content_sha256": "TEXT",
                "created_at": "REAL",
                "updated_at": "REAL",
            },
        )

    def _ensure_lore_files_schema(self, conn: sqlite3.Connection) -> None:
        self._ensure_columns(
            conn,
            "lore_files",
            {
                "source_hash": "TEXT",
                "modified_at": "REAL",
                "file_size": "INTEGER DEFAULT 0",
                "created_at": "REAL",
                "updated_at": "REAL",
            },
        )

    def _ensure_pipeline_executions_schema(self, conn: sqlite3.Connection) -> None:
        self._ensure_columns(
            conn,
            "pipeline_executions",
            {
                "graph_id": "TEXT",
                "ui_session_id": "TEXT",
                "heartbeat_key": "TEXT",
                "status": "TEXT NOT NULL DEFAULT 'queued'",
                "current_node_id": "TEXT",
                "source": "TEXT",
                "blueprint_json": "TEXT",
                "error": "TEXT",
                "created_at": "REAL",
                "submitted_at": "REAL",
                "started_at": "REAL",
                "finished_at": "REAL",
                "updated_at": "REAL",
            },
        )

    def _ensure_ui_heartbeats_schema(self, conn: sqlite3.Connection) -> None:
        self._ensure_columns(
            conn,
            "ui_heartbeats",
            {
                "ui_session_id": "TEXT",
                "execution_id": "TEXT",
                "payload": "TEXT",
                "updated_at": "REAL",
            },
        )

    @staticmethod
    def _index_queries() -> list[str]:
        return [
            "CREATE INDEX IF NOT EXISTS idx_events_type ON system_events(event_type);",
            "CREATE INDEX IF NOT EXISTS idx_events_time ON system_events(timestamp);",
            "CREATE INDEX IF NOT EXISTS idx_pipeline_exec_status ON pipeline_executions(status, updated_at);",
            "CREATE INDEX IF NOT EXISTS idx_pipeline_exec_session ON pipeline_executions(ui_session_id, updated_at);",
            "CREATE INDEX IF NOT EXISTS idx_pipeline_node_runs_exec ON pipeline_node_runs(execution_id, ordinal);",
            "CREATE INDEX IF NOT EXISTS idx_pipeline_results_exec ON pipeline_results(execution_id, id);",
            "CREATE INDEX IF NOT EXISTS idx_pipeline_results_session ON pipeline_results(ui_session_id, id);",
            "CREATE INDEX IF NOT EXISTS idx_ui_heartbeats_updated ON ui_heartbeats(updated_at);",
            "CREATE INDEX IF NOT EXISTS idx_lore_files_hash ON lore_files(source_hash);",
            "CREATE INDEX IF NOT EXISTS idx_genesis_lore_source_path ON genesis_lore(source_path, chunk_index);",
            "CREATE INDEX IF NOT EXISTS idx_genesis_lore_faiss_id ON genesis_lore(faiss_id);",
            "CREATE INDEX IF NOT EXISTS idx_genesis_lore_content_hash ON genesis_lore(content_sha256);",
        ]

    def _committer_loop(self):
        affinity.pin_current_thread_to_ccd1_background()
        writer_conn = self._create_writer_connection()
        while self._active or not self._write_queue.empty():
            try:
                query, params = self._write_queue.get(timeout=1.0)
                try:
                    with self._write_lock:
                        with writer_conn:
                            writer_conn.execute(query, params)
                except Exception as exc:
                    logger.error("UMB Write Fault: %s", exc)
                finally:
                    self._write_queue.task_done()
            except queue.Empty:
                continue
        writer_conn.close()

    def commit_async(self, query: str, params: Tuple[Any, ...] = ()):
        self._write_queue.put((query, params))

    def flush_async_writes(self) -> None:
        self._write_queue.join()

    def log_event(self, event_type: str, data: Any):
        payload_dict = data if isinstance(data, dict) else {"message": data}
        self.append_journal_event(
            stream=_derive_stream_name(event_type),
            event_type=event_type,
            aggregate_id=str(payload_dict.get("module_id") or payload_dict.get("execution_id") or event_type),
            payload=payload_dict,
        )
        if self._is_journal_only_event(event_type):
            return

        payload = json.dumps(data, ensure_ascii=False) if not isinstance(data, str) else data
        text_payload = None
        if str(event_type or "") == "voice_transcription":
            if isinstance(data, str):
                text_payload = str(data).strip() or None
            elif isinstance(data, dict):
                text_payload = str(data.get("text") or "").strip() or None
        self.commit_async(
            "INSERT INTO system_events (event_type, payload, text_payload) VALUES (?, ?, ?)",
            (event_type, payload, text_payload),
        )

    def emit_telemetry(self, event_type: str, data: Any) -> None:
        self.log_event(event_type, data)

    @staticmethod
    def _derive_stream_name(event_type: str) -> str:
        return _derive_stream_name(event_type)

    @staticmethod
    def _is_journal_only_event(event_type: str) -> bool:
        value = str(event_type or "").strip().lower()
        return value.startswith("os.") or value.startswith("glm.")

    def append_journal_event(
        self,
        stream: str,
        event_type: str,
        aggregate_id: str,
        payload: Dict[str, Any],
        *,
        causation_id: str | None = None,
        correlation_id: str | None = None,
    ) -> int:
        return self.journal.append(
            stream=stream,
            event_type=event_type,
            aggregate_id=aggregate_id,
            payload=payload,
            causation_id=causation_id,
            correlation_id=correlation_id,
        )

    def read_journal(self, sequence_id: int = 0, stream: str | None = None) -> list[dict[str, Any]]:
        return replay_events(self.journal.read_since(sequence_id=sequence_id, stream=stream))

    def subscribe_journal(self, callback) -> Any:
        return self.journal.subscribe(callback)

    def unsubscribe_journal(self, callback) -> None:
        self.journal.unsubscribe(callback)

    def execute_read(self, query: str, params: Tuple[Any, ...] = ()) -> List[sqlite3.Row]:
        with self._read_lock:
            cursor = self._reader_conn.cursor()
            cursor.execute(query, params)
            return cursor.fetchall()

    def execute_write(self, query: str, params: Tuple[Any, ...] = ()) -> List[sqlite3.Row]:
        with self._write_lock:
            conn = self._create_reader_connection()
            try:
                with conn:
                    cursor = conn.cursor()
                    cursor.execute(query, params)
                    if cursor.description is None:
                        return []
                    return cursor.fetchall()
            finally:
                conn.close()

    def upsert_ui_heartbeat(self, heartbeat_key: str, ui_session_id: str, execution_id: str | None = None, payload: Any | None = None, updated_at: float | None = None) -> None:
        timestamp = float(updated_at if updated_at is not None else time.time())
        payload_text = payload if isinstance(payload, str) else (json.dumps(payload, ensure_ascii=False) if payload is not None else None)
        self.commit_async(
            """
            INSERT INTO ui_heartbeats (heartbeat_key, ui_session_id, execution_id, payload, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(heartbeat_key) DO UPDATE SET
                ui_session_id = excluded.ui_session_id,
                execution_id = excluded.execution_id,
                payload = excluded.payload,
                updated_at = excluded.updated_at
            """,
            (heartbeat_key, ui_session_id, execution_id, payload_text, timestamp),
        )

    def get_ui_heartbeat(self, heartbeat_key: str) -> sqlite3.Row | None:
        rows = self.execute_read(
            """
            SELECT heartbeat_key, ui_session_id, execution_id, payload, updated_at
            FROM ui_heartbeats
            WHERE heartbeat_key = ?
            LIMIT 1
            """,
            (heartbeat_key,),
        )
        return rows[0] if rows else None

    def create_pipeline_execution(self, execution_id: str, graph_id: str, ui_session_id: str, heartbeat_key: str, status: str, blueprint: Dict[str, Any], source: str = "matrix_window", submitted_at: float | None = None) -> None:
        now = float(time.time())
        submit_ts = float(submitted_at if submitted_at is not None else now)
        blueprint_text = json.dumps(blueprint, ensure_ascii=False)
        self.commit_async(
            """
            INSERT INTO pipeline_executions (
                execution_id, graph_id, ui_session_id, heartbeat_key, status, current_node_id, source, blueprint_json, error,
                created_at, submitted_at, started_at, finished_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, NULL, ?, ?, NULL, ?, ?, NULL, NULL, ?)
            ON CONFLICT(execution_id) DO UPDATE SET
                graph_id = excluded.graph_id,
                ui_session_id = excluded.ui_session_id,
                heartbeat_key = excluded.heartbeat_key,
                status = excluded.status,
                source = excluded.source,
                blueprint_json = excluded.blueprint_json,
                submitted_at = excluded.submitted_at,
                updated_at = excluded.updated_at
            """,
            (execution_id, graph_id, ui_session_id, heartbeat_key, status, source, blueprint_text, now, submit_ts, now),
        )
        self.append_journal_event(
            stream="pipeline",
            event_type=events.PIPELINE_EXECUTION_UPDATED,
            aggregate_id=str(execution_id),
            payload={
                "execution_id": str(execution_id),
                "graph_id": str(graph_id),
                "ui_session_id": str(ui_session_id),
                "heartbeat_key": str(heartbeat_key),
                "status": str(status),
                "current_node_id": "",
                "source": str(source),
                "blueprint_json": blueprint_text,
                "submitted_at": submit_ts,
                "updated_at": now,
            },
        )

    def update_pipeline_execution(self, execution_id: str, *, status: str | None = None, current_node_id: str | None = None, error: str | None = None, started_at: float | None = None, finished_at: float | None = None) -> None:
        assignments = ["updated_at = ?"]
        params: list[Any] = [time.time()]
        payload: dict[str, Any] = {
            "execution_id": str(execution_id),
            "updated_at": float(params[0]),
        }
        if status is not None:
            assignments.append("status = ?")
            params.append(status)
            payload["status"] = str(status)
        if current_node_id is not None:
            assignments.append("current_node_id = ?")
            params.append(current_node_id)
            payload["current_node_id"] = str(current_node_id)
        if error is not None:
            assignments.append("error = ?")
            params.append(error)
            payload["error"] = str(error)
        if started_at is not None:
            assignments.append("started_at = ?")
            params.append(float(started_at))
            payload["started_at"] = float(started_at)
        if finished_at is not None:
            assignments.append("finished_at = ?")
            params.append(float(finished_at))
            payload["finished_at"] = float(finished_at)
        params.append(execution_id)
        self.commit_async(f"UPDATE pipeline_executions SET {', '.join(assignments)} WHERE execution_id = ?", tuple(params))
        self.append_journal_event(
            stream="pipeline",
            event_type=events.PIPELINE_EXECUTION_UPDATED,
            aggregate_id=str(execution_id),
            payload=payload,
        )

    def update_pipeline_blueprint(
        self,
        execution_id: str,
        *,
        graph_id: str,
        blueprint: Dict[str, Any],
        ui_session_id: str | None = None,
        heartbeat_key: str | None = None,
        source: str | None = None,
    ) -> None:
        now = float(time.time())
        blueprint_text = json.dumps(blueprint, ensure_ascii=False)
        rows = self.execute_read(
            """
            SELECT ui_session_id, heartbeat_key, source, status, current_node_id, error, created_at, submitted_at, started_at, finished_at
            FROM pipeline_executions
            WHERE execution_id = ?
            LIMIT 1
            """,
            (execution_id,),
        )
        existing = rows[0] if rows else {}
        resolved_session_id = str(ui_session_id or existing.get("ui_session_id") or "")
        resolved_heartbeat_key = str(heartbeat_key or existing.get("heartbeat_key") or "")
        resolved_source = str(source or existing.get("source") or "matrix_frontend")
        self.commit_async(
            """
            UPDATE pipeline_executions
            SET graph_id = ?, ui_session_id = ?, heartbeat_key = ?, source = ?, blueprint_json = ?, updated_at = ?
            WHERE execution_id = ?
            """,
            (graph_id, resolved_session_id, resolved_heartbeat_key, resolved_source, blueprint_text, now, execution_id),
        )
        self.append_journal_event(
            stream="pipeline",
            event_type=events.PIPELINE_EXECUTION_UPDATED,
            aggregate_id=str(execution_id),
            payload={
                "execution_id": str(execution_id),
                "graph_id": str(graph_id),
                "ui_session_id": resolved_session_id,
                "heartbeat_key": resolved_heartbeat_key,
                "status": str(existing.get("status") or "queued"),
                "current_node_id": str(existing.get("current_node_id") or ""),
                "source": resolved_source,
                "error": str(existing.get("error") or ""),
                "blueprint_json": blueprint_text,
                "created_at": existing.get("created_at"),
                "submitted_at": existing.get("submitted_at"),
                "started_at": existing.get("started_at"),
                "finished_at": existing.get("finished_at"),
                "updated_at": now,
            },
        )

    def upsert_pipeline_node_run(self, execution_id: str, node_id: str, template_id: str, ordinal: int, status: str, *, summary: str | None = None, error: str | None = None, output_manifest: Any | None = None, started_at: float | None = None, finished_at: float | None = None) -> None:
        now = float(time.time())
        manifest_text = output_manifest if isinstance(output_manifest, str) else (json.dumps(output_manifest, ensure_ascii=False) if output_manifest is not None else None)
        self.commit_async(
            """
            INSERT INTO pipeline_node_runs (
                execution_id, node_id, template_id, ordinal, status, summary, error, output_manifest_json, started_at, finished_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(execution_id, node_id) DO UPDATE SET
                template_id = excluded.template_id,
                ordinal = excluded.ordinal,
                status = excluded.status,
                summary = excluded.summary,
                error = excluded.error,
                output_manifest_json = excluded.output_manifest_json,
                started_at = COALESCE(excluded.started_at, pipeline_node_runs.started_at),
                finished_at = excluded.finished_at,
                updated_at = excluded.updated_at
            """,
            (execution_id, node_id, template_id, int(ordinal), status, summary, error, manifest_text, started_at, finished_at, now),
        )
        self.append_journal_event(
            stream="pipeline",
            event_type=events.PIPELINE_NODE_UPDATED,
            aggregate_id=f"{execution_id}:{node_id}",
            payload={
                "execution_id": str(execution_id),
                "node_id": str(node_id),
                "template_id": str(template_id),
                "ordinal": int(ordinal),
                "status": str(status),
                "summary": str(summary or ""),
                "error": str(error or ""),
                "output_manifest_json": manifest_text or "",
                "started_at": started_at,
                "finished_at": finished_at,
                "updated_at": now,
            },
        )

    def append_pipeline_result(self, execution_id: str, ui_session_id: str, node_id: str, output_port_id: str, payload_type: str, file_path: str, *, summary: str = "", metadata: Any | None = None, timestamp: float | None = None) -> None:
        metadata_text = metadata if isinstance(metadata, str) else (json.dumps(metadata, ensure_ascii=False) if metadata is not None else None)
        event_timestamp = float(timestamp if timestamp is not None else time.time())
        self.commit_async(
            """
            INSERT INTO pipeline_results (
                execution_id, ui_session_id, node_id, output_port_id, payload_type, file_path, summary, metadata_json, timestamp
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (execution_id, ui_session_id, node_id, output_port_id, payload_type, file_path, summary, metadata_text, event_timestamp),
        )
        self.append_journal_event(
            stream="pipeline",
            event_type=events.PIPELINE_RESULT_APPENDED,
            aggregate_id=str(execution_id),
            payload={
                "execution_id": str(execution_id),
                "ui_session_id": str(ui_session_id),
                "node_id": str(node_id),
                "output_port_id": str(output_port_id),
                "payload_type": str(payload_type),
                "file_path": str(file_path),
                "summary": str(summary),
                "metadata_json": metadata_text or "",
                "timestamp": event_timestamp,
            },
        )

    def ensure_lore_services_started(self, *, workspace_root: str = "C:/Jarvis/workspace", model_path: str | None = None) -> None:
        with self._lore_services_lock:
            if self._lore_services_started:
                return
            try:
                from core.jarvis.umb.digestor import Digestor
                from core.jarvis.umb.embedding_router import EmbeddingRouter
                from core.jarvis.umb.lore_watcher import LoreWatcher
                from core.jarvis.umb.vector_engine import vector_engine

                self.digestor = Digestor()
                self.vector_engine = vector_engine
                self.embedding_router = EmbeddingRouter(model_path=model_path, vector_engine=vector_engine, digestor=self.digestor)
                self.vector_engine.bind_embedding_router(self.embedding_router)
                self.lore_watcher = LoreWatcher(workspace_root=workspace_root, text_callback=self.embedding_router)
                self.lore_watcher.start()
                self._lore_services_started = True
                self._lore_boot_generation += 1
                logger.info("UMB lore services online for %s", workspace_root)
            except Exception as exc:
                logger.warning("UMB lore services degraded: %s", exc)
                if self.lore_watcher is not None:
                    try:
                        self.lore_watcher.stop()
                    except Exception:
                        pass
                if self.embedding_router is not None:
                    try:
                        self.embedding_router.shutdown()
                    except Exception:
                        pass
                self.digestor = None
                self.embedding_router = None
                self.vector_engine = None
                self.lore_watcher = None
                self._lore_services_started = False

    def start_lore_services(self, *, workspace_root: str = "C:/Jarvis/workspace", model_path: str | None = None) -> None:
        self.ensure_lore_services_started(workspace_root=workspace_root, model_path=model_path)

    def shutdown_lore_services(self) -> None:
        with self._lore_services_lock:
            if self.lore_watcher is not None:
                try:
                    self.lore_watcher.stop()
                except Exception:
                    pass
            if self.embedding_router is not None:
                try:
                    self.embedding_router.shutdown()
                except Exception:
                    pass
            if self.vector_engine is not None:
                try:
                    self.vector_engine.shutdown()
                except Exception:
                    pass
            self.digestor = None
            self.embedding_router = None
            self.vector_engine = None
            self.lore_watcher = None
            self._lore_services_started = False

    def ensure_sensory_services_started(self, *, sample_rate: int = 16000, input_device_index: int | None = None) -> None:
        with self._sensory_services_lock:
            if self._sensory_services_started and self.jarvis_ear is not None and self.jarvis_ear.is_alive():
                return
            try:
                from core.jarvis.sensory.audio_listener import JarvisEar

                self.jarvis_ear = JarvisEar(sample_rate=sample_rate, input_device_index=input_device_index)
                self.jarvis_ear.start()
                self._sensory_services_started = True
                self._sensory_boot_generation += 1
                logger.info("UMB sensory services online at %s Hz", sample_rate)
            except Exception as exc:
                logger.warning("UMB sensory services degraded: %s", exc)
                if self.jarvis_ear is not None:
                    try:
                        self.jarvis_ear.stop()
                    except Exception:
                        pass
                self.jarvis_ear = None
                self._sensory_services_started = False

    def start_sensory_services(self, *, sample_rate: int = 16000, input_device_index: int | None = None) -> None:
        self.ensure_sensory_services_started(sample_rate=sample_rate, input_device_index=input_device_index)

    def shutdown_sensory_services(self) -> None:
        with self._sensory_services_lock:
            if self.jarvis_ear is not None:
                try:
                    self.jarvis_ear.stop()
                except Exception:
                    pass
                try:
                    self.jarvis_ear.join(timeout=2.0)
                except Exception:
                    pass
            self.jarvis_ear = None
            self._sensory_services_started = False

    def shutdown(self):
        self.shutdown_sensory_services()
        self.shutdown_lore_services()
        self._active = False
        self.flush_async_writes()
        if self._writer_thread.is_alive():
            self._writer_thread.join(timeout=5.0)
        try:
            self._reader_conn.close()
        except Exception:
            pass
        try:
            self.journal.close()
        except Exception:
            pass


UniversalMemoryBus = UMB_Daemon
umb = _WorkerChildUmbProxy() if os.environ.get("JARVIS_WORKER_POOL_CHILD") == "1" else UMB_Daemon()


def attach_worker_transport(transport: Any) -> None:
    if isinstance(umb, _WorkerChildUmbProxy):
        umb.attach_transport(transport)


def detach_worker_transport() -> None:
    if isinstance(umb, _WorkerChildUmbProxy):
        umb.detach_transport()


def ensure_lore_services_started(*, workspace_root: str = "C:/Jarvis/workspace", model_path: str | None = None) -> None:
    umb.ensure_lore_services_started(workspace_root=workspace_root, model_path=model_path)


def ensure_sensory_services_started(*, sample_rate: int = 16000, input_device_index: int | None = None) -> None:
    umb.ensure_sensory_services_started(sample_rate=sample_rate, input_device_index=input_device_index)


__all__ = [
    "UMB_Daemon",
    "UniversalMemoryBus",
    "attach_worker_transport",
    "detach_worker_transport",
    "ensure_lore_services_started",
    "ensure_sensory_services_started",
    "umb",
]



