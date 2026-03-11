from __future__ import annotations

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from core.jarvis.plugins.base import PluginConfigField
from core.jarvis.ui.matrix.canvas import NodeInspectorPanel
from core.jarvis.ui.matrix.graphics import JarvisNodeItem
from core.jarvis.ui.matrix.node_catalog import NodeTemplate
from core.jarvis.ui.matrix.pipeline_blueprint import PortSpec, PortType


class CanvasInspectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _template(self) -> NodeTemplate:
        return NodeTemplate(
            template_id="inspector_test",
            title="Inspector Test",
            accent="#2ec4b6",
            default_size=(240.0, 160.0),
            inputs=(PortSpec("input", "Input", "input", PortType.TEXT),),
            outputs=(PortSpec("output", "Output", "output", PortType.TEXT),),
            config={"temperature": 0.7},
            runtime={},
            description="Synthetic inspector test node.",
            config_schema=(
                PluginConfigField(
                    field_id="temperature",
                    label="Temperature",
                    field_type="float",
                    default=0.7,
                    minimum=0.0,
                    maximum=2.0,
                    step=0.1,
                ),
            ),
        )

    def test_empty_label_survives_repeated_node_and_background_selection(self) -> None:
        panel = NodeInspectorPanel()
        panel.show()
        node = JarvisNodeItem(self._template(), "node-1", 1)

        panel.set_node(None)
        self.app.processEvents()
        panel.set_node(node)
        self.app.processEvents()
        panel.set_node(None)
        self.app.processEvents()
        panel.set_node(node)
        self.app.processEvents()
        panel.set_node(None)
        self.app.processEvents()

        self.assertEqual("No node selected.", panel.empty_label.text())
        self.assertFalse(panel.empty_label.isHidden())
        self.assertEqual("Select a node to inspect its settings.", panel.subtitle.text())

        panel.close()
        node.deleteLater()


if __name__ == "__main__":
    unittest.main()

