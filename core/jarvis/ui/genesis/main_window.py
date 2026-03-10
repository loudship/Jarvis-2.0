import json
import logging
import sys
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import (
    QColor,
    QCloseEvent,
    QFileSystemModel,
    QFont,
    QKeySequence,
    QPalette,
    QPixmap,
    QShortcut,
    QTextCursor,
)
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QTextEdit,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from core.jarvis.audio.elysium_audio import ElysiumAudioManager
from core.jarvis.chronos.elysium_heartbeat import heartbeat
from core.jarvis.orchestrator.plugin_manager import plugins
from core.jarvis.ui.genesis.affect_visualizer import AffectiveVisualizer
from core.jarvis.ui.genesis.semantic_search_worker import SemanticSearchWorker
from core.jarvis.ui.genesis.spatial_canvas import SpatialCanvasView
from core.jarvis.ui.genesis.vision_worker import DiffusionStreamWorker
from core.jarvis.ui.genesis.workers import LLMStreamWorker
from core.jarvis.umb.umb_daemon import umb
from plugins.core.obsidian_facade import vault

logger = logging.getLogger("Genesis_UI")


class GenesisChamberUI(QMainWindow):
    WORKSPACE_ROOT = Path("C:/Jarvis/workspace/genesis")
    CANVAS_FILENAME = "genesis_spatial_map.canvas"

    def __init__(self):
        super().__init__()
        self.setWindowTitle("JARVIS 2.0 | GENESIS WRITER'S CHAMBER")
        self.resize(1600, 900)

        self.active_worker = None
        self.vision_worker = None
        self.semantic_worker = None
        self.active_document = "chapter_01.md"
        self.WORKSPACE_ROOT.mkdir(parents=True, exist_ok=True)

        self.audio_manager = ElysiumAudioManager(parent=self)
        self.audio_manager.speech_recognized.connect(self._on_speech_recognized)
        self.audio_manager.audio_playback_started.connect(self._on_audio_playback_started)
        self.audio_manager.audio_playback_finished.connect(self._on_audio_playback_finished)
        self.audio_manager.status_update.connect(self._append_token)

        self._apply_theme()
        self._setup_layout()

        self.view_toggle_shortcut = QShortcut(QKeySequence("Ctrl+Tab"), self)
        self.view_toggle_shortcut.activated.connect(self._toggle_workspace_view)

        self.telemetry_timer = QTimer()
        self.telemetry_timer.timeout.connect(self._poll_umb_telemetry)
        self.telemetry_timer.start(2000)

        self.typing_debounce = QTimer()
        self.typing_debounce.setSingleShot(True)
        self.typing_debounce.timeout.connect(self._transmit_typing_stimulus)

        self.autosave_timer = QTimer()
        self.autosave_timer.setSingleShot(True)
        self.autosave_timer.timeout.connect(self._commit_manuscript_to_disk)

        vault.external_mutation_detected.connect(self._sync_external_mutation)

        self._load_manuscript()
        self._select_active_document_in_tree()
        self._refresh_view_toggle_label()

    def _apply_theme(self):
        palette = QPalette()
        palette.setColor(QPalette.ColorRole.Window, QColor(10, 10, 12))
        palette.setColor(QPalette.ColorRole.Base, QColor(18, 18, 22))
        palette.setColor(QPalette.ColorRole.Text, QColor(220, 220, 220))
        palette.setColor(QPalette.ColorRole.Highlight, QColor(0, 180, 216))
        QApplication.setPalette(palette)
        self.setStyleSheet(
            """
            QWidget { background-color: #0A0A0C; color: #DCDCDC; border: none; }
            QLineEdit {
                background-color: #121216;
                border: 1px solid #2D2D35;
                padding: 6px;
                color: #00B4D8;
            }
            QTextEdit {
                background-color: #121216;
                border: 1px solid #2D2D35;
                color: #DCDCDC;
            }
            QTreeView {
                background-color: #121216;
                border: 1px solid #2D2D35;
                color: #DCDCDC;
                selection-background-color: #00B4D8;
                selection-color: #0A0A0C;
                outline: none;
            }
            QHeaderView::section {
                background-color: #0A0A0C;
                color: #00B4D8;
                border: none;
                padding: 2px;
            }
            QListWidget {
                background-color: #121216;
                border: 1px solid #2D2D35;
                color: #DCDCDC;
            }
            QListWidget::item:selected {
                background: #00B4D8;
                color: #0A0A0C;
            }
            QPushButton {
                background-color: #121216;
                border: 1px solid #2D2D35;
                color: #00B4D8;
                padding: 6px 10px;
            }
            QPushButton:hover {
                border: 1px solid #00B4D8;
            }
            QPushButton:pressed {
                background-color: #0E0E12;
            }
            QGraphicsView {
                background-color: #0A0A0C;
                border: 1px solid #2D2D35;
            }
            """
        )

    def _setup_layout(self):
        central = QWidget()
        self.setCentralWidget(central)
        layout = QHBoxLayout(central)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left panel: [Semantic Search] [Tree or Results] [Vision]
        self.codex_container = QWidget()
        codex_layout = QVBoxLayout(self.codex_container)
        codex_layout.setContentsMargins(0, 0, 0, 0)

        self.semantic_search_input = QLineEdit()
        self.semantic_search_input.setPlaceholderText("Semantic lore search... (Press Enter)")
        self.semantic_search_input.returnPressed.connect(self._start_semantic_search)
        self.semantic_search_input.textChanged.connect(self._on_semantic_text_changed)

        self.fs_model = QFileSystemModel(self)
        self.fs_model.setRootPath(str(self.WORKSPACE_ROOT))

        self.file_tree = QTreeView()
        self.file_tree.setModel(self.fs_model)
        self.file_tree.setRootIndex(self.fs_model.index(str(self.WORKSPACE_ROOT)))
        self.file_tree.setAnimated(False)
        self.file_tree.setIndentation(14)
        self.file_tree.setSortingEnabled(False)
        self.file_tree.header().hide()
        self.file_tree.setColumnHidden(1, True)
        self.file_tree.setColumnHidden(2, True)
        self.file_tree.setColumnHidden(3, True)
        self.file_tree.clicked.connect(self._on_file_clicked)

        self.search_results = QListWidget()
        self.search_results.itemDoubleClicked.connect(self._on_search_result_clicked)

        self.browser_stack = QStackedWidget()
        self.browser_stack.addWidget(self.file_tree)      # index 0
        self.browser_stack.addWidget(self.search_results) # index 1
        self.browser_stack.setCurrentIndex(0)

        self.image_display = QLabel("[NO VISUAL ASSET LOADED]")
        self.image_display.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_display.setMinimumHeight(220)
        self.image_display.setStyleSheet("background-color: #0A0A0C; border: 1px dashed #2D2D35;")

        codex_layout.addWidget(self.semantic_search_input)
        codex_layout.addWidget(self.browser_stack, 1)
        codex_layout.addWidget(self.image_display, 1)

        # Center panel: manuscript editor <-> spatial canvas stack
        self.editor = QTextEdit()
        self.editor.setFont(QFont("Georgia", 13))
        self.editor.setPlaceholderText("Begin the Synthetic Sunrise...")
        self.editor.textChanged.connect(self._on_user_typing)

        self.canvas_view = SpatialCanvasView()
        self.canvas_view.node_selected.connect(self._on_canvas_node_selected)

        self.canvas_detail = QTextEdit()
        self.canvas_detail.setReadOnly(True)
        self.canvas_detail.setMaximumHeight(180)
        self.canvas_detail.setPlaceholderText("Select a spatial node to inspect detail...")

        self.canvas_page = QWidget()
        canvas_layout = QVBoxLayout(self.canvas_page)
        canvas_layout.setContentsMargins(0, 0, 0, 0)
        canvas_layout.setSpacing(8)
        canvas_layout.addWidget(self.canvas_view, 1)
        canvas_layout.addWidget(self.canvas_detail, 0)

        self.workspace_stack = QStackedWidget()
        self.workspace_stack.addWidget(self.editor)      # index 0
        self.workspace_stack.addWidget(self.canvas_page) # index 1

        self.view_toggle_btn = QPushButton()
        self.view_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.view_toggle_btn.clicked.connect(self._toggle_workspace_view)

        self.center_container = QWidget()
        center_layout = QVBoxLayout(self.center_container)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(8)
        center_layout.addWidget(self.view_toggle_btn, 0)
        center_layout.addWidget(self.workspace_stack, 1)

        self.chat_container = QWidget()
        chat_layout = QVBoxLayout(self.chat_container)
        chat_layout.setContentsMargins(0, 0, 0, 0)

        self.chat_view = QTextEdit("> SYSTEM ONLINE\n> VRAM SHIELD ACTIVE\n")
        self.chat_view.setReadOnly(True)

        self.elysium_link_btn = QPushButton(f"{chr(0x1F399)} ELYSIUM LINK")
        self.elysium_link_btn.setCheckable(True)
        self.elysium_link_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.elysium_link_btn.toggled.connect(self._toggle_elysium_link)

        self.chat_input = QLineEdit()
        self.chat_input.setPlaceholderText("Command the Swarm...")
        self.chat_input.returnPressed.connect(self._submit_chat)

        chat_layout.addWidget(self.chat_view)
        chat_layout.addWidget(self.elysium_link_btn)
        chat_layout.addWidget(self.chat_input)

        self.splitter.addWidget(self._wrap(self.codex_container, "CODEX"))
        self.splitter.addWidget(self._wrap(self.center_container, "MANUSCRIPT"))
        self.splitter.addWidget(self._wrap(self.chat_container, "SWARM COMMS"))
        self.splitter.setSizes([340, 860, 420])

        layout.addWidget(self.splitter)

        self.status = QStatusBar()
        self.setStatusBar(self.status)

        self.vision_eye = QLabel(f"{chr(0x1F440)}")
        self.vision_eye.setVisible(False)
        self.vision_eye.setStyleSheet("color: #00B4D8; font-size: 16px; padding-right: 6px;")

        self.vision_eye_flash_timer = QTimer(self)
        self.vision_eye_flash_timer.setInterval(260)
        self.vision_eye_flash_timer.timeout.connect(self._flash_vision_eye)
        self._vision_eye_flash_on = False

        self.affect_viz = AffectiveVisualizer(size=60)
        self.status.addPermanentWidget(self.vision_eye)
        self.status.addPermanentWidget(self.affect_viz)
        self.status.showMessage("VRAM: 0MB / 11488MB | CPU: STABLE")

    def _wrap(self, widget: QWidget, label: str) -> QWidget:
        container = QWidget()
        l = QVBoxLayout(container)
        lbl = QLabel(label)
        lbl.setStyleSheet(
            "color: #00B4D8; font-size: 10px; font-weight: bold; letter-spacing: 2px;"
        )
        l.addWidget(lbl)
        l.addWidget(widget)
        return container

    def _canvas_path(self) -> Path:
        return self.WORKSPACE_ROOT / self.CANVAS_FILENAME

    def _refresh_view_toggle_label(self):
        if self.workspace_stack.currentWidget() is self.editor:
            self.view_toggle_btn.setText("OPEN CANVAS  [Ctrl+Tab]")
        else:
            self.view_toggle_btn.setText("OPEN MANUSCRIPT  [Ctrl+Tab]")

    def _load_spatial_canvas(self) -> bool:
        loaded = self.canvas_view.load_canvas(self._canvas_path())
        if loaded:
            self.canvas_detail.setPlainText("Spatial canvas loaded. Select a node card to inspect lore detail.")
            self.status.showMessage(f"CANVAS ONLINE: {self.CANVAS_FILENAME}", 2500)
            return True

        self.canvas_detail.setPlainText(
            "[CANVAS OFFLINE]\n"
            f"Missing file: {self._canvas_path()}\n"
            "Run /build_canvas to synthesize the spatial map."
        )
        self.status.showMessage("Canvas file missing. Run /build_canvas.", 3000)
        return False

    def _toggle_workspace_view(self):
        if self.workspace_stack.currentWidget() is self.editor:
            self.autosave_timer.stop()
            self._commit_manuscript_to_disk()
            self._load_spatial_canvas()
            self.workspace_stack.setCurrentWidget(self.canvas_page)
        else:
            self.workspace_stack.setCurrentWidget(self.editor)

        self._refresh_view_toggle_label()

    def _on_canvas_node_selected(self, node_payload: str):
        text = node_payload.strip()
        if not text:
            return

        self.canvas_detail.setPlainText(text)
        head = text.splitlines()[0].replace("###", "").strip() if text else "NODE"
        if not head:
            head = "NODE"
        self.status.showMessage(f"CANVAS NODE SELECTED: {head[:64]}", 2500)

    def _load_manuscript(self):
        content = vault.read_document(self.active_document)
        self.editor.blockSignals(True)
        self.editor.setText(content)
        self.editor.blockSignals(False)

    def _select_active_document_in_tree(self):
        target_path = self.WORKSPACE_ROOT / self.active_document
        index = self.fs_model.index(str(target_path))
        if index.isValid():
            self.file_tree.setCurrentIndex(index)
            self.file_tree.scrollTo(index)

    def _commit_manuscript_to_disk(self):
        content = self.editor.toPlainText()
        vault.commit_document(self.active_document, content)
        self.status.showMessage(f"SAVED: {self.active_document} | VRAM SECURE", 2500)

    def _on_file_clicked(self, index):
        if not index.isValid():
            return

        file_path = Path(self.fs_model.filePath(index))
        if file_path.is_dir():
            return

        if file_path.suffix.lower() != ".md":
            return

        try:
            self.autosave_timer.stop()
            self._commit_manuscript_to_disk()

            relative_name = file_path.relative_to(self.WORKSPACE_ROOT).as_posix()
            if relative_name != self.active_document:
                self.active_document = relative_name
                self._load_manuscript()
                self.status.showMessage(f"LOADED: {self.active_document}", 2500)
        except Exception as exc:
            logger.error("File switch fault: %s", exc)
            self.status.showMessage(f"FILE SWITCH FAILED: {exc}", 4000)

    def _on_semantic_text_changed(self, text: str):
        if text.strip():
            return
        self.search_results.clear()
        self.browser_stack.setCurrentIndex(0)

    def _start_semantic_search(self):
        query = self.semantic_search_input.text().strip()
        if not query:
            self.search_results.clear()
            self.browser_stack.setCurrentIndex(0)
            return

        if self.semantic_worker and self.semantic_worker.isRunning():
            self.status.showMessage("Semantic search already running...", 1500)
            return

        self.semantic_search_input.setDisabled(True)
        self.status.showMessage("Running semantic search on Ryzen CPU...", 2000)

        self.semantic_worker = SemanticSearchWorker(query=query, top_k=5)
        self.semantic_worker.results_ready.connect(self._on_semantic_results_ready)
        self.semantic_worker.error_occurred.connect(self._on_semantic_search_error)
        self.semantic_worker.finished.connect(self._on_semantic_search_finished)
        self.semantic_worker.start()

    def _on_semantic_results_ready(self, results):
        self.search_results.clear()

        if not results:
            item = QListWidgetItem("[NO SEMANTIC MATCHES FOUND]")
            self.search_results.addItem(item)
        else:
            for line in results:
                item = QListWidgetItem(line)
                item.setToolTip(line)
                self.search_results.addItem(item)

        self.browser_stack.setCurrentIndex(1)
        self.status.showMessage(f"Semantic matches: {len(results)}", 2500)

    def _on_semantic_search_error(self, error_msg: str):
        logger.error("Semantic search worker fault: %s", error_msg)
        self.search_results.clear()
        self.search_results.addItem(QListWidgetItem(f"[SEARCH FAULT] {error_msg}"))
        self.browser_stack.setCurrentIndex(1)

    def _on_semantic_search_finished(self):
        self.semantic_search_input.setDisabled(False)
        self.semantic_search_input.setFocus()

    def _on_search_result_clicked(self, item: QListWidgetItem):
        text = item.text().strip()
        if text:
            self.chat_view.append(f"\n[SEMANTIC HIT]: {text}\n")

    def _on_user_typing(self):
        self.typing_debounce.start(500)
        self.autosave_timer.start(2000)

    def _sync_external_mutation(self, filename: str, content: str):
        if filename == self.active_document:
            cursor = self.editor.textCursor()
            pos = cursor.position()

            self.editor.blockSignals(True)
            self.editor.setText(content)
            self.editor.blockSignals(False)

            if pos <= len(content):
                cursor.setPosition(pos)
                self.editor.setTextCursor(cursor)

            self.status.showMessage(f"SYNCED EXTERNAL EDIT: {filename}", 2500)

    def _transmit_typing_stimulus(self):
        heartbeat.inject_stimulus(
            valence_shift=0.01,
            arousal_shift=0.05,
            source="manuscript_editor",
        )

    def _poll_umb_telemetry(self):
        try:
            results = umb.execute_read(
                "SELECT payload FROM cognitive_state ORDER BY id DESC LIMIT 1"
            )
            if results:
                state_str = results[0][0]
                state_data = json.loads(state_str)

                v = state_data.get("valence", 0.5)
                a = state_data.get("arousal", 0.5)
                focus = state_data.get("focus_target", "idle")

                self.affect_viz.update_state(valence=v, arousal=a)
                self.status.showMessage(
                    f"FOCUS: {focus.upper()} | VRAM: SECURE (11.4GB SHIELD ACTIVE)"
                )
        except Exception as exc:
            logger.debug("UI Telemetry Sync Failed: %s", exc)

    def _submit_chat(self):
        user_text = self.chat_input.text().strip()
        if not user_text:
            return

        self.chat_input.clear()
        self.chat_view.append(f"\n[USER]: {user_text}")

        if user_text.startswith("/"):
            command_parts = user_text.split(" ", 1)
            cmd = command_parts[0]

            if cmd == "/imagine":
                if len(command_parts) < 2:
                    self.chat_view.append("[SYSTEM]: /imagine requires a prompt.\n")
                    return

                self.chat_input.setDisabled(True)
                self.vision_worker = DiffusionStreamWorker(prompt=command_parts[1])
                self.vision_worker.status_update.connect(self._append_token)
                self.vision_worker.error_occurred.connect(self._append_token)
                self.vision_worker.image_ready.connect(self._render_visual_asset)
                self.vision_worker.generation_complete.connect(self._on_generation_done)
                self.vision_worker.start()
                return

            if cmd == "/reload":
                count = plugins.load_all_plugins()
                self.chat_view.append(
                    f"[SYSTEM]: Plugin Matrix reloaded. {count} modules active.\n"
                )
                return

            result = plugins.execute_command(cmd)
            self.chat_view.append(f"[PLUGIN EXECUTION]: {result}\n")

            if cmd == "/build_canvas" and "Successfully" in result:
                self._load_spatial_canvas()

            return

        self.chat_view.append("[JARVIS]: ")
        self.chat_input.setDisabled(True)

        self.active_worker = LLMStreamWorker(prompt=user_text)
        self.active_worker.token_received.connect(self._append_token)
        self.active_worker.sentence_generated.connect(self._queue_tts_sentence)
        self.active_worker.error_occurred.connect(self._append_token)
        self.active_worker.generation_complete.connect(self._on_generation_done)
        self.active_worker.start()

    def _toggle_elysium_link(self, enabled: bool):
        if enabled:
            self.audio_manager.start_link()
            self.elysium_link_btn.setText(f"{chr(0x1F399)} ELYSIUM LINK [LIVE]")
            self.chat_view.append("\n[SYSTEM]: ELYSIUM LINK ONLINE. MMCSS audio lanes armed.\n")
            self.status.showMessage("ELYSIUM LINK ACTIVE | AUDIO CPU LANE | VRAM 0MB", 3000)
            return

        self.audio_manager.stop_link()
        self.elysium_link_btn.setText(f"{chr(0x1F399)} ELYSIUM LINK")
        self.chat_view.append("\n[SYSTEM]: ELYSIUM LINK OFFLINE.\n")
        self.status.showMessage("ELYSIUM LINK OFFLINE", 2500)

    def _on_speech_recognized(self, transcript: str):
        spoken_text = transcript.strip()
        if not spoken_text or not self.elysium_link_btn.isChecked():
            return

        if not self.chat_input.isEnabled():
            self.chat_view.append(f"\n[SYSTEM]: STT captured while Swarm busy -> {spoken_text}\n")
            return

        self.chat_input.setText(spoken_text)
        self._submit_chat()

    def _queue_tts_sentence(self, sentence: str):
        if not self.elysium_link_btn.isChecked():
            return

        text = sentence.strip()
        if text:
            self.audio_manager.queue_tts(text)

    def _on_audio_playback_started(self, _: str):
        self.status.showMessage("ELYSIUM VOICE OUTPUT ACTIVE | STT DUCKED", 1500)

    def _on_audio_playback_finished(self, _: str):
        self.status.showMessage("ELYSIUM VOICE OUTPUT IDLE | STT RESUMED", 1500)

    def _append_token(self, token: str):
        text = token or ""

        if "[VISION_CAPTURE_START]" in text:
            self._set_vision_eye_active(True)
            text = text.replace("[VISION_CAPTURE_START]", "")

        if "[VISION_CAPTURE_DONE]" in text:
            self._set_vision_eye_active(False)
            text = text.replace("[VISION_CAPTURE_DONE]", "")

        if not text:
            return

        cursor = self.chat_view.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text)
        self.chat_view.setTextCursor(cursor)
        self.chat_view.ensureCursorVisible()

    def _set_vision_eye_active(self, active: bool):
        if active:
            self.vision_eye.setVisible(True)
            self.vision_eye.setStyleSheet("color: #00B4D8; font-size: 16px; padding-right: 6px;")
            self._vision_eye_flash_on = True
            if not self.vision_eye_flash_timer.isActive():
                self.vision_eye_flash_timer.start()
            return

        if self.vision_eye_flash_timer.isActive():
            self.vision_eye_flash_timer.stop()
        self.vision_eye.setVisible(False)
        self._vision_eye_flash_on = False

    def _flash_vision_eye(self):
        self._vision_eye_flash_on = not self._vision_eye_flash_on
        color = "#00B4D8" if self._vision_eye_flash_on else "#7A7A88"
        self.vision_eye.setStyleSheet(f"color: {color}; font-size: 16px; padding-right: 6px;")

    def _render_visual_asset(self, filepath: str):
        self.chat_view.append(f"\n[SYSTEM]: Visual Asset Saved to {filepath}\n")

        pixmap = QPixmap(filepath)
        if not pixmap.isNull():
            scaled = pixmap.scaled(
                self.image_display.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.image_display.setPixmap(scaled)
            self.image_display.setText("")
        else:
            self.image_display.setText(f"[ASSET GENERATED]\n{Path(filepath).name}")

        self.image_display.setStyleSheet(
            "background-color: #121216; border: 1px solid #00B4D8; color: #00B4D8;"
        )

    def _on_generation_done(self):
        self.chat_input.setDisabled(False)
        self.chat_input.setFocus()
        self.chat_view.append("\n")

    def closeEvent(self, event: QCloseEvent):
        try:
            self.audio_manager.shutdown()
            self._set_vision_eye_active(False)
        except Exception as exc:
            logger.debug("Audio shutdown fault: %s", exc)
        super().closeEvent(event)


def boot_ui():
    app = QApplication(sys.argv)
    window = GenesisChamberUI()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    boot_ui()






