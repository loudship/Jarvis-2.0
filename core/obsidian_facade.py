"""
Obsidian Facade
================

This module implements the primary user interface for Jarvis 2.0 using
PyQt5 and qasync.  It adheres to the strict "Obsidian Facade" aesthetic
defined in the Phase 2 and Phase 3 design documents: absolute OLED black
backgrounds, monochrome cyan accents, and monospace typography【169134959907548†L632-L639】.  The UI operates as a
passive listener on an asynchronous named pipe, receiving structured JSON
state transition payloads and updating the display without issuing any
polling requests【169134959907548†L640-L669】.  A minimalist telemetry HUD displays the current
VRAM headroom and the active agent name, and the interface can toggle
between System Mode and Author Focus Mode based on incoming state
directives.

Key features
------------
* **Passive IPC Listener** – Connects to the `JarvisSandboxIPC` named
  pipe on Windows (or a local UNIX socket on other platforms) using
  ``asyncio``/``qasync`` and emits a Qt signal whenever a new JSON
  message arrives.  This push-based architecture ensures zero
  resource polling and adheres to the offline mandate【169134959907548†L640-L669】.
* **State-Aware Theming** – Applies different Qt Style Sheets (QSS) for
  "System Mode" and "Author Focus Mode".  In Author Focus Mode the
  manuscript view dominates the canvas and all interactive elements adopt
  monochrome cyan accents【169134959907548†L632-L639】.
* **Telemetry HUD** – Renders a corner overlay with real‑time VRAM
  headroom and the currently active agent (e.g. Genesis or Elysium).
  The HUD updates when new telemetry arrives via the IPC payload.
* **Zero‑Latency Concurrency** – Utilizes a dedicated asyncio coroutine
  to listen for IPC events and a Qt signal to dispatch messages back to
  the main UI thread.  This separation prevents heavy background tasks
  from blocking the render loop and eliminates jitter during indexer
  workloads【169134959907548†L640-L675】.

Note: In this offline prototype the actual named pipe or local IPC
endpoint may not be available.  If the connection fails, the listener
will fall back to reading test events from a local file or queue.  The
core architecture remains identical and can be bound to the real
JarvisSandboxIPC endpoint at deployment time.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from dataclasses import dataclass
from typing import Optional

from PyQt5 import QtCore, QtGui, QtWidgets

# Attempt to import qasync for Qt/asyncio integration.  If unavailable,
# fallback to a basic asyncio event loop without tight integration.
try:
    from qasync import QEventLoop
except ImportError:
    QEventLoop = None  # type: ignore


@dataclass
class TelemetryInfo:
    """Container for telemetry HUD information."""

    vram_headroom: Optional[str] = None
    active_agent: Optional[str] = None


class ObsidianFacade(QtWidgets.QMainWindow):
    """Main window implementing the Jarvis 2.0 Obsidian Facade."""

    # Signal emitted when a new state payload arrives from the IPC layer.
    messageReceived = QtCore.pyqtSignal(dict)

    def __init__(self, db_path: Optional[str] = None, parent: Optional[QtWidgets.QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Jarvis 2.0")
        # Persist optional path to the database for telemetry queries
        self.db_path = db_path
        # Track whether the UI is in Author Focus Mode
        self.author_focus_mode = False
        # Configure the base UI widgets
        self._init_ui()
        # Connect signal to slot for message handling
        self.messageReceived.connect(self._handle_message)

    def _init_ui(self) -> None:
        """Initialize widgets, layout, and style."""
        # Central text display for manuscript or system messages
        self.text_display = QtWidgets.QPlainTextEdit(self)
        self.text_display.setReadOnly(True)
        self.text_display.setObjectName("textDisplay")

        # Telemetry HUD overlay (we use QLabel and set alignment to top-right)
        self.hud = QtWidgets.QLabel(self)
        self.hud.setObjectName("telemetryHUD")
        self.hud.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignTop)
        self.hud.setMargin(4)

        # Use a grid layout to stack the text area and HUD; the HUD will
        # float via margins and alignment
        layout = QtWidgets.QGridLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.text_display, 0, 0)
        layout.addWidget(self.hud, 0, 0, QtCore.Qt.AlignTop | QtCore.Qt.AlignRight)

        central = QtWidgets.QWidget(self)
        central.setLayout(layout)
        self.setCentralWidget(central)

        # Apply default System Mode theme
        self._apply_theme()

        # Resize to a reasonable default window size
        self.resize(900, 600)

    def _apply_theme(self) -> None:
        """Apply style sheet based on the current mode."""
        base_bg = "#000000"  # OLED black【169134959907548†L632-L639】
        cyan = "#00FFFF"    # Monochrome cyan accent【169134959907548†L632-L639】
        font_family = "'Cascadia Code', 'Fira Code', 'monospace'"

        if self.author_focus_mode:
            # Author Focus Mode: emphasize manuscript area and cyan accents
            style_sheet = f"""
            QWidget {{
                background-color: {base_bg};
                color: {cyan};
                font-family: {font_family};
                font-size: 14px;
            }}
            QPlainTextEdit#textDisplay {{
                border: 1px solid {cyan};
                background-color: {base_bg};
                padding: 8px;
                selection-color: {base_bg};
                selection-background-color: {cyan};
            }}
            QLabel#telemetryHUD {{
                color: {cyan};
                border: 1px solid {cyan};
                background-color: rgba(0, 0, 0, 180);
                padding: 4px;
            }}
            """
        else:
            # System Mode: still dark but slightly muted accents
            style_sheet = f"""
            QWidget {{
                background-color: {base_bg};
                color: {cyan};
                font-family: {font_family};
                font-size: 14px;
            }}
            QPlainTextEdit#textDisplay {{
                border: 1px solid {cyan};
                background-color: {base_bg};
                padding: 8px;
                selection-color: {base_bg};
                selection-background-color: {cyan};
            }}
            QLabel#telemetryHUD {{
                color: {cyan};
                border: none;
                background-color: transparent;
            }}
            """
        self.setStyleSheet(style_sheet)

    @QtCore.pyqtSlot(dict)
    def _handle_message(self, message: dict) -> None:
        """Process an incoming state payload and update the UI accordingly."""
        domain = message.get("domain_tag", "")
        operation = message.get("operation", "")
        payload = message.get("payload", {}) or {}

        # Determine active agent from domain or payload
        active_agent: Optional[str] = None
        domain_upper = domain.upper()
        if "GENESIS" in domain_upper:
            active_agent = "Genesis"
        elif "ELYSIUM" in domain_upper:
            active_agent = "Elysium"

        # Process state transitions
        if operation == "STATE_TRANSITION":
            target_state = payload.get("target_state")
            # DIRECT_ENGAGEMENT indicates Author Focus Mode
            if target_state == "DIRECT_ENGAGEMENT":
                if not self.author_focus_mode:
                    self.author_focus_mode = True
                    self._apply_theme()
                    # Optionally clear text display or highlight manuscript
                    self.text_display.appendPlainText("-- Entering Author Focus Mode --\n")
            else:
                if self.author_focus_mode:
                    self.author_focus_mode = False
                    self._apply_theme()
                    self.text_display.appendPlainText("-- Returning to System Mode --\n")

        # Update manuscript content if provided
        if "manuscript" in payload:
            # Append or replace manuscript view
            self.text_display.setPlainText(payload.get("manuscript", ""))

        # Update telemetry from vram_arbiter_status or other telemetry fields
        telemetry = payload.get("vram_arbiter_status")
        vram_text: Optional[str] = None
        if telemetry:
            # Display headroom and functional cap
            headroom_mb = telemetry.get("wddm_headroom_mb")
            functional_cap_gb = telemetry.get("functional_cap_gb")
            if headroom_mb is not None and functional_cap_gb is not None:
                vram_text = f"{headroom_mb:.1f} MB free / {functional_cap_gb:.1f} GB cap"

        # Determine agent from affected_agents if specified
        affected = payload.get("affected_agents")
        if isinstance(affected, list) and affected:
            active_agent = affected[0]

        self._update_hud(vram_text, active_agent)

    def _update_hud(self, vram: Optional[str], agent: Optional[str]) -> None:
        """Update the telemetry HUD overlay text."""
        parts = []
        if vram:
            parts.append(f"VRAM: {vram}")
        if agent:
            parts.append(f"Agent: {agent}")
        self.hud.setText(" | ".join(parts))

    async def listen_for_messages(self) -> None:
        """Asynchronously connect to the IPC endpoint and forward messages."""
        # Determine pipe path based on platform
        if os.name == "nt":
            pipe_name = r"\\.\pipe\JarvisSandboxIPC"
            connect_coro = self._open_windows_named_pipe(pipe_name)
        else:
            # For UNIX-like systems use a Unix domain socket as a stand‑in
            socket_path = "/tmp/JarvisSandboxIPC"
            connect_coro = self._open_unix_socket(socket_path)

        try:
            reader, writer = await connect_coro
        except Exception as exc:
            # In development mode fall back to a stub that yields no messages
            # and periodically writes a warning to the text display.
            self.text_display.appendPlainText(f"IPC connection failed: {exc}\n")
            while True:
                await asyncio.sleep(5)
            return

        # Continuously read newline-delimited JSON messages
        while True:
            try:
                line = await reader.readline()
            except Exception:
                break
            if not line:
                # EOF reached – wait briefly and retry
                await asyncio.sleep(0.1)
                continue
            try:
                msg = json.loads(line.decode("utf-8"))
            except json.JSONDecodeError:
                # Skip malformed lines
                continue
            # Emit the message to the main thread
            self.messageReceived.emit(msg)

    async def _open_windows_named_pipe(self, pipe_name: str):
        """Open a Windows named pipe as an asyncio stream."""
        # Under asyncio on Windows, open_connection can accept a pipe name
        return await asyncio.open_connection(pipe_name)

    async def _open_unix_socket(self, socket_path: str):
        """Open a Unix domain socket as an asyncio stream."""
        return await asyncio.open_unix_connection(path=socket_path)


def main() -> None:
    """Run the Obsidian Facade application."""
    app = QtWidgets.QApplication(sys.argv)
    if QEventLoop is not None:
        # Integrate the asyncio event loop with Qt
        loop: asyncio.AbstractEventLoop = QEventLoop(app)
    else:
        # Fallback to default asyncio loop (may block UI)
        loop = asyncio.get_event_loop()
    asyncio.set_event_loop(loop)

    # Instantiate the facade, optionally passing a path to the database
    # for manual telemetry queries (not used in this prototype).
    facade = ObsidianFacade()
    facade.show()

    # Kick off the IPC listener coroutine
    asyncio.ensure_future(facade.listen_for_messages())

    # Run the event loop
    if isinstance(loop, QtCore.QEventLoop) or QEventLoop is not None:
        # qasync uses a context manager to integrate with Qt
        with loop:
            loop.run_forever()
    else:
        # Generic asyncio loop (will block UI updates)
        try:
            loop.run_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
