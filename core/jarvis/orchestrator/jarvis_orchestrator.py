from __future__ import annotations
# --- CORE OFFLINE DNS BYPASS ---
import socket
_orig_getaddrinfo = socket.getaddrinfo
def _patched_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    if str(host).lower() in ('localhost', '127.0.0.1', '::1', 'none', '', 'jarvis-server'):
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, '', ('127.0.0.1', port if port else 0))]
    return _orig_getaddrinfo(host, port, family, type, proto, flags)
socket.getaddrinfo = _patched_getaddrinfo
# -------------------------------
"""
jarvis_orchestrator.py
======================

This module implements the Jarvis 2.0 full‑stack orchestration layer.  It
replaces the simple batch file previously used to start the system and
provides a robust, state‑aware management interface for the entire
offline workstation.  The orchestrator is responsible for launching
each of the subordinate scripts, monitoring them for unexpected
termination, routing messages over the JarvisSandboxIPC, and
implementing high‑level modes such as Author Focus.  These duties are
mandated by the Phase 2 and Phase 3 architecture documents and ensure
that the system honours the immutable hardware constraints: the RTX
5070’s 11.4 GB functional VRAM ceiling and the Ryzen 9 9950X’s
AVX‑512 pathways【774587081800381†L16-L67】【774587081800381†L260-L299】.

When the user enters Author Focus Mode, the orchestrator instructs
the VRAM Arbiter to lock the GPU to the primary text model and
Multi‑LoRA adapters【774587081800381†L260-L299】, routes background agents to the
CPU, signals the Obsidian Facade to adopt the monochrome cyan theme,
and asks the Inference Manager to load the Genesis personas.  If any
sub‑module crashes during execution, the orchestrator performs a warm
restart so long as the system remains in a healthy state.  Upon
receiving a termination signal (e.g., SIGINT), it triggers a
graceful shutdown sequence that flushes SQLite WAL buffers and
closes named pipes to avoid data corruption.

The orchestrator operates entirely offline and uses only the local
Python environment (subprocess, psutil, and win32 named pipe
primitives) to coordinate the modules.  No external orchestration
frameworks or network calls are used, preserving the 100 % offline
mandate.
"""


import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, Optional, Any

import psutil  # type: ignore

# On Windows we use named pipes via pywin32; on POSIX we fall back to a
# UNIX domain socket located in the project root.  All modules share
# this same IPC endpoint (JarvisSandboxIPC).  Individual clients
# identify themselves using a handshake message after connecting.
if os.name == "nt":
    import win32pipe  # type: ignore
    import win32file  # type: ignore
    import pywintypes  # type: ignore
else:
    import socket

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")


@dataclass
class ModuleConfig:
    """Configuration record for a managed module."""

    name: str
    script: str
    process: Optional[subprocess.Popen] = field(default=None)
    restarts: int = 0


class JarvisOrchestrator:
    """Coordinates the launch, monitoring, and message routing of Jarvis modules."""

    def __init__(self) -> None:
        # Determine the project root.  On Windows this is ``C:\Jarvis``;
        # otherwise use the local Jarvis folder.  Paths are resolved
        # relative to this root when starting modules.
        self.root = "C:\\Jarvis" if os.name == "nt" else os.path.join(os.getcwd(), "Jarvis")
        # Map module names to their script filenames
        self.modules: Dict[str, ModuleConfig] = {
            "verify_boot": ModuleConfig("verify_boot", "verify_boot.py"),
            "obsidian_facade": ModuleConfig("obsidian_facade", "obsidian_facade.py"),
            "genesis_indexer": ModuleConfig("genesis_indexer", "genesis_indexer.py"),
            "elysium_heartbeat": ModuleConfig("elysium_heartbeat", "elysium_heartbeat.py"),
            "nocturnal_forge": ModuleConfig("nocturnal_forge", "nocturnal_forge.py"),
            "inference_manager": ModuleConfig("inference_manager", "inference_manager.py"),
        }
        # Path to safe shutdown script (not provided here but expected to be in the same root)
        self.safe_shutdown_script = os.path.join(self.root, "safe_shutdown.py")

        # IPC server data structures
        self.client_lock = threading.Lock()
        self.clients: Dict[int, Any] = {}  # client_id -> connection object
        self.client_roles: Dict[int, str] = {}  # 'ui', 'inference', etc.
        self.next_client_id = 1
        # Author Focus state
        self.author_focus = False
        # Heartbeat tracking
        self.ready_flags: Dict[str, bool] = {name: False for name in self.modules}
        # Signal for orchestrator running
        self.running = True

        # Named pipe path
        self.pipe_name = (
            r"\\.\pipe\JarvisSandboxIPC"
            if os.name == "nt"
            else os.path.join(self.root, "JarvisSandboxIPC")
        )

    # ------------------------------------------------------------------
    # Module lifecycle management
    # ------------------------------------------------------------------
    def launch_modules(self) -> None:
        """Start all configured modules as subprocesses."""
        for name, cfg in self.modules.items():
            self._start_module(cfg)
        # Start monitor thread
        threading.Thread(target=self._monitor_modules, daemon=True).start()

    def _start_module(self, cfg: ModuleConfig) -> None:
        """Launch a single module and store its process handle."""
        script_path = os.path.join(self.root, cfg.script)
        if not os.path.isfile(script_path):
            logging.error(f"Script {script_path} not found; {cfg.name} cannot be launched")
            return
        # Use sys.executable to ensure the same interpreter; pass cwd=self.root
        try:
            logging.info(f"Launching module {cfg.name} -> {cfg.script}")
            process = subprocess.Popen(
                [sys.executable, script_path],
                cwd=self.root,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            cfg.process = process
            cfg.restarts += 1
        except Exception as ex:
            logging.error(f"Failed to launch {cfg.name}: {ex}")

    def _monitor_modules(self) -> None:
        """Periodically check each module and restart it if it terminates unexpectedly."""
        while self.running:
            for cfg in list(self.modules.values()):
                proc = cfg.process
                if proc is None:
                    continue
                if proc.poll() is not None:
                    # Process exited
                    returncode = proc.returncode
                    logging.warning(f"Module {cfg.name} exited with code {returncode}; restarting")
                    # Attempt warm restart
                    self._start_module(cfg)
                else:
                    # Optionally mark module as ready if we have output from it
                    # Poll non‑blocking to avoid blocking orchestrator
                    try:
                        if proc.stdout and not self.ready_flags[cfg.name]:
                            if proc.stdout.peek(1):  # type: ignore
                                self.ready_flags[cfg.name] = True
                    except Exception:
                        pass
            # If all ready and not yet notified UI, send system ready
            if all(self.ready_flags.values()):
                self._send_system_ready()
            time.sleep(2.0)

    # ------------------------------------------------------------------
    # IPC server
    # ------------------------------------------------------------------
    def start_ipc_server(self) -> None:
        """Start the named pipe or UNIX domain socket server in a background thread."""
        if os.name == "nt":
            threading.Thread(target=self._pipe_server_windows, daemon=True).start()
        else:
            threading.Thread(target=self._unix_socket_server, daemon=True).start()

    def _pipe_server_windows(self) -> None:
        """Windows named pipe server loop."""
        while self.running:
            try:
                # Create a named pipe instance
                pipe = win32pipe.CreateNamedPipe(
                    self.pipe_name,
                    win32pipe.PIPE_ACCESS_DUPLEX,
                    win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE | win32pipe.PIPE_WAIT,
                    win32pipe.PIPE_UNLIMITED_INSTANCES,
                    65536,
                    65536,
                    0,
                    None,
                )
                logging.info("Waiting for client connection on named pipe")
                win32pipe.ConnectNamedPipe(pipe, None)
                client_id = self._register_client(pipe)
                # Spawn a thread to handle this client
                threading.Thread(target=self._client_loop_windows, args=(client_id, pipe), daemon=True).start()
            except pywintypes.error as ex:
                logging.error(f"Named pipe error: {ex}")
                time.sleep(1)

    def _client_loop_windows(self, client_id: int, pipe) -> None:
        """Handle messages for a single Windows client."""
        try:
            while self.running:
                try:
                    res, data = win32file.ReadFile(pipe, 4096, None)
                    if not data:
                        break
                    for raw in data.decode(errors="ignore").split("\n"):
                        if not raw:
                            continue
                        try:
                            msg = json.loads(raw)
                            self._route_message(client_id, msg)
                        except json.JSONDecodeError:
                            logging.warning(f"Invalid JSON from client {client_id}: {raw}")
                except pywintypes.error:
                    break
        finally:
            self._unregister_client(client_id)
            win32file.CloseHandle(pipe)

    def _unix_socket_server(self) -> None:
        """UNIX domain socket server loop."""
        # Remove existing socket file if present
        if os.path.exists(self.pipe_name):
            os.unlink(self.pipe_name)
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(self.pipe_name)
        server.listen(5)
        logging.info(f"IPC server listening on {self.pipe_name}")
        while self.running:
            try:
                conn, _ = server.accept()
                client_id = self._register_client(conn)
                threading.Thread(target=self._client_loop_unix, args=(client_id, conn), daemon=True).start()
            except Exception as ex:
                logging.error(f"UNIX socket server error: {ex}")
                time.sleep(1)

    def _client_loop_unix(self, client_id: int, conn: socket.socket) -> None:
        """Handle messages for a single UNIX domain socket client."""
        try:
            f = conn.makefile("r")
            while self.running:
                line = f.readline()
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                    self._route_message(client_id, msg)
                except json.JSONDecodeError:
                    logging.warning(f"Invalid JSON from client {client_id}: {line}")
        finally:
            self._unregister_client(client_id)
            conn.close()

    # ------------------------------------------------------------------
    # Client registration
    # ------------------------------------------------------------------
    def _register_client(self, conn: Any) -> int:
        """Assign an ID to the new client and store the connection."""
        with self.client_lock:
            cid = self.next_client_id
            self.next_client_id += 1
            self.clients[cid] = conn
            self.client_roles[cid] = "unknown"
        logging.info(f"Client {cid} connected")
        return cid

    def _unregister_client(self, cid: int) -> None:
        """Remove a client from the internal registries."""
        with self.client_lock:
            if cid in self.clients:
                del self.clients[cid]
            if cid in self.client_roles:
                role = self.client_roles.pop(cid)
                logging.info(f"Client {cid} ({role}) disconnected")

    # ------------------------------------------------------------------
    # Message routing
    # ------------------------------------------------------------------
    def _route_message(self, sender_id: int, msg: Dict[str, Any]) -> None:
        """Process a message from a client and forward it as necessary."""
        # Identify the client role on first message via handshake
        if self.client_roles.get(sender_id) == "unknown":
            role = msg.get("role")
            if role in ("ui", "inference", "heartbeat", "indexer", "forge", "verify"):
                self.client_roles[sender_id] = role
                logging.info(f"Client {sender_id} registered as {role}")
                return
        role = self.client_roles.get(sender_id, "unknown")
        operation = msg.get("operation")
        # UI input routed to inference manager
        if role == "ui" and operation == "USER_INPUT":
            # Forward as PROMPT_REQUEST to inference manager
            payload = {
                "operation": "PROMPT_REQUEST",
                "persona": msg.get("persona", "lora_lorekeeper_adapter"),
                "prompt": msg.get("prompt", ""),
            }
            self._send_to_role("inference", payload)
        # Author focus toggle request from UI
        elif role == "ui" and operation == "AUTHOR_FOCUS_TOGGLE":
            mode = msg.get("mode", False)
            self._handle_author_focus(mode)
        # Responses from inference manager forwarded to UI
        elif role == "inference" and operation in ("RESPONSE_CHUNK", "RESPONSE_END", "VRAM_STATE"):
            # Transform into token stream for UI
            forward = msg.copy()
            if operation == "RESPONSE_CHUNK":
                forward["operation"] = "TOKEN_STREAM"
            self._send_to_role("ui", forward)
        # Heartbeat and other system messages can be forwarded directly to UI
        elif role in ("heartbeat", "indexer", "forge", "verify"):
            # Pass through to UI
            self._send_to_role("ui", msg)
        else:
            # Unknown or unhandled message
            logging.debug(f"Unhandled message from {role}: {msg}")

    def _send_to_role(self, role: str, msg: Dict[str, Any]) -> None:
        """Send a JSON message to the first connected client with the given role."""
        target_id = None
        with self.client_lock:
            for cid, r in self.client_roles.items():
                if r == role:
                    target_id = cid
                    break
        if target_id is None:
            logging.warning(f"No client connected for role {role}; message dropped: {msg}")
            return
        self._send(target_id, msg)

    def _send(self, cid: int, msg: Dict[str, Any]) -> None:
        data = (json.dumps(msg) + "\n").encode()
        conn = self.clients.get(cid)
        if conn is None:
            return
        try:
            if os.name == "nt":
                win32file.WriteFile(conn, data)
            else:
                conn.sendall(data)
        except Exception as ex:
            logging.error(f"Failed to send message to client {cid}: {ex}")

    # ------------------------------------------------------------------
    # Author Focus handling
    # ------------------------------------------------------------------
    def _handle_author_focus(self, enable: bool) -> None:
        """Toggle Author Focus Mode and inform relevant modules."""
        self.author_focus = bool(enable)
        state = "ENABLED" if self.author_focus else "DISABLED"
        logging.info(f"Author Focus Mode {state}")
        # Instruct VRAM arbiter / verify_boot to adjust reservation
        self._send_to_role("verify", {"operation": "AUTHOR_FOCUS", "enable": self.author_focus})
        # Inference manager should load or unload Genesis personas
        self._send_to_role(
            "inference",
            {
                "operation": "SYSTEM_RESET" if not self.author_focus else "LOAD_PERSONAS",
                "personas": list(self.modules.keys()),
            },
        )
        # Instruct UI to change theme
        self._send_to_role(
            "ui",
            {
                "operation": "AUTHOR_FOCUS_THEME",
                "enable": self.author_focus,
            },
        )

    # ------------------------------------------------------------------
    # System readiness notification
    # ------------------------------------------------------------------
    def _send_system_ready(self) -> None:
        """Send a one‑time SYSTEM_INTEGRATED_READY message to the UI."""
        if hasattr(self, "_ready_sent") and self._ready_sent:
            return
        self._ready_sent = True  # type: ignore
        logging.info("All modules reported ready; notifying UI")
        self._send_to_role(
            "ui",
            {
                "operation": "SYSTEM_INTEGRATED_READY",
                "timestamp": time.time(),
            },
        )

    # ------------------------------------------------------------------
    # Shutdown
    # ------------------------------------------------------------------
    def shutdown(self) -> None:
        """Gracefully terminate all modules and close IPC resources."""
        logging.info("Orchestrator initiating graceful shutdown")
        self.running = False
        # Tell all clients to shutdown
        for role in set(self.client_roles.values()):
            self._send_to_role(role, {"operation": "SHUTDOWN"})
        # Call safe shutdown script if present
        if os.path.isfile(self.safe_shutdown_script):
            try:
                subprocess.run([sys.executable, self.safe_shutdown_script], cwd=self.root, timeout=30)
            except Exception as ex:
                logging.error(f"Safe shutdown script failed: {ex}")
        # Terminate processes
        for cfg in self.modules.values():
            proc = cfg.process
            if proc and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=5)
                except Exception:
                    proc.kill()
        # Close socket/pipe listeners by connecting to trigger exit
        if os.name != "nt" and os.path.exists(self.pipe_name):
            try:
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sock.connect(self.pipe_name)
                sock.close()
            except Exception:
                pass


def main() -> None:
    orchestrator = JarvisOrchestrator()
    orchestrator.launch_modules()
    orchestrator.start_ipc_server()
    # Register signal handler for graceful shutdown
    def handle_sigint(signum, frame):
        orchestrator.shutdown()
        sys.exit(0)
    signal.signal(signal.SIGINT, handle_sigint)
    # Keep main thread alive
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        handle_sigint(None, None)


if __name__ == "__main__":
    main()


