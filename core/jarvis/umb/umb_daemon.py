import json
import logging
import queue
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

logger = logging.getLogger("UMB_Daemon")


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

        self._reader_conn = self._create_reader_connection()
        self._bootstrap_schema()

        self._writer_thread = threading.Thread(
            target=self._committer_loop,
            daemon=True,
            name="UMB_Writer_Thread",
        )
        self._writer_thread.start()
        logger.info("UMB: Async Committer online. WAL Mode active.")

    def _create_reader_connection(self):
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA cache_size=-64000;")
        conn.row_factory = sqlite3.Row
        return conn

    def _create_writer_connection(self):
        conn = sqlite3.connect(self.db_path, check_same_thread=True)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA cache_size=-64000;")
        conn.row_factory = sqlite3.Row
        return conn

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
            """CREATE TABLE IF NOT EXISTS genesis_lore (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                entity_name TEXT,
                content TEXT,
                embedding BLOB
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
            "CREATE INDEX IF NOT EXISTS idx_events_type ON system_events(event_type);",
            "CREATE INDEX IF NOT EXISTS idx_events_time ON system_events(timestamp);",
            "CREATE INDEX IF NOT EXISTS idx_pipeline_exec_status ON pipeline_executions(status, updated_at);",
            "CREATE INDEX IF NOT EXISTS idx_pipeline_exec_session ON pipeline_executions(ui_session_id, updated_at);",
            "CREATE INDEX IF NOT EXISTS idx_pipeline_node_runs_exec ON pipeline_node_runs(execution_id, ordinal);",
            "CREATE INDEX IF NOT EXISTS idx_pipeline_results_exec ON pipeline_results(execution_id, id);",
            "CREATE INDEX IF NOT EXISTS idx_pipeline_results_session ON pipeline_results(ui_session_id, id);",
            "CREATE INDEX IF NOT EXISTS idx_ui_heartbeats_updated ON ui_heartbeats(updated_at);",
        ]
        with self._reader_conn:
            for query in queries:
                self._reader_conn.execute(query)

    def _committer_loop(self):
        writer_conn = self._create_writer_connection()
        while self._active or not self._write_queue.empty():
            try:
                query, params = self._write_queue.get(timeout=1.0)
                try:
                    with writer_conn:
                        writer_conn.execute(query, params)
                except Exception as exc:
                    logger.error("UMB Write Fault: %s", exc)
                finally:
                    self._write_queue.task_done()
            except queue.Empty:
                continue

        writer_conn.close()

    def commit_async(self, query: str, params: Tuple[Any, ...] = ()):  # Non-blocking
        self._write_queue.put((query, params))

    def log_event(self, event_type: str, data: Any):
        payload = json.dumps(data, ensure_ascii=False) if not isinstance(data, str) else data
        self.commit_async(
            "INSERT INTO system_events (event_type, payload) VALUES (?, ?)",
            (event_type, payload),
        )

    def execute_read(self, query: str, params: Tuple[Any, ...] = ()) -> List[sqlite3.Row]:
        with self._read_lock:
            cursor = self._reader_conn.cursor()
            cursor.execute(query, params)
            return cursor.fetchall()

    def upsert_ui_heartbeat(
        self,
        heartbeat_key: str,
        ui_session_id: str,
        execution_id: str | None = None,
        payload: Any | None = None,
        updated_at: float | None = None,
    ) -> None:
        timestamp = float(updated_at if updated_at is not None else time.time())
        payload_text = None
        if payload is not None:
            payload_text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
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

    def create_pipeline_execution(
        self,
        execution_id: str,
        graph_id: str,
        ui_session_id: str,
        heartbeat_key: str,
        status: str,
        blueprint: Dict[str, Any],
        source: str = "matrix_window",
        submitted_at: float | None = None,
    ) -> None:
        now = float(time.time())
        submit_ts = float(submitted_at if submitted_at is not None else now)
        self.commit_async(
            """
            INSERT INTO pipeline_executions (
                execution_id,
                graph_id,
                ui_session_id,
                heartbeat_key,
                status,
                current_node_id,
                source,
                blueprint_json,
                error,
                created_at,
                submitted_at,
                started_at,
                finished_at,
                updated_at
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
            (
                execution_id,
                graph_id,
                ui_session_id,
                heartbeat_key,
                status,
                source,
                json.dumps(blueprint, ensure_ascii=False),
                now,
                submit_ts,
                now,
            ),
        )

    def update_pipeline_execution(
        self,
        execution_id: str,
        *,
        status: str | None = None,
        current_node_id: str | None = None,
        error: str | None = None,
        started_at: float | None = None,
        finished_at: float | None = None,
    ) -> None:
        assignments = ["updated_at = ?"]
        params: list[Any] = [time.time()]
        if status is not None:
            assignments.append("status = ?")
            params.append(status)
        if current_node_id is not None:
            assignments.append("current_node_id = ?")
            params.append(current_node_id)
        if error is not None:
            assignments.append("error = ?")
            params.append(error)
        if started_at is not None:
            assignments.append("started_at = ?")
            params.append(float(started_at))
        if finished_at is not None:
            assignments.append("finished_at = ?")
            params.append(float(finished_at))
        params.append(execution_id)
        self.commit_async(
            f"UPDATE pipeline_executions SET {', '.join(assignments)} WHERE execution_id = ?",
            tuple(params),
        )

    def upsert_pipeline_node_run(
        self,
        execution_id: str,
        node_id: str,
        template_id: str,
        ordinal: int,
        status: str,
        *,
        summary: str | None = None,
        error: str | None = None,
        output_manifest: Any | None = None,
        started_at: float | None = None,
        finished_at: float | None = None,
    ) -> None:
        now = float(time.time())
        manifest_text = None
        if output_manifest is not None:
            manifest_text = output_manifest if isinstance(output_manifest, str) else json.dumps(output_manifest, ensure_ascii=False)
        self.commit_async(
            """
            INSERT INTO pipeline_node_runs (
                execution_id,
                node_id,
                template_id,
                ordinal,
                status,
                summary,
                error,
                output_manifest_json,
                started_at,
                finished_at,
                updated_at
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
            (
                execution_id,
                node_id,
                template_id,
                int(ordinal),
                status,
                summary,
                error,
                manifest_text,
                started_at,
                finished_at,
                now,
            ),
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
        metadata_text = None
        if metadata is not None:
            metadata_text = metadata if isinstance(metadata, str) else json.dumps(metadata, ensure_ascii=False)
        self.commit_async(
            """
            INSERT INTO pipeline_results (
                execution_id,
                ui_session_id,
                node_id,
                output_port_id,
                payload_type,
                file_path,
                summary,
                metadata_json,
                timestamp
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                execution_id,
                ui_session_id,
                node_id,
                output_port_id,
                payload_type,
                file_path,
                summary,
                metadata_text,
                float(timestamp if timestamp is not None else time.time()),
            ),
        )

    def shutdown(self):
        self._active = False
        self._write_queue.join()
        if self._writer_thread.is_alive():
            self._writer_thread.join(timeout=5.0)
        try:
            self._reader_conn.close()
        except Exception:
            pass


UniversalMemoryBus = UMB_Daemon
umb = UMB_Daemon()


__all__ = ["UMB_Daemon", "UniversalMemoryBus", "umb"]
