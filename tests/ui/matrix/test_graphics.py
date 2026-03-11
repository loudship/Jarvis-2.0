from __future__ import annotations

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint, QPointF, Qt
from PyQt6.QtWidgets import QApplication

from core.jarvis.ui.matrix.graphics import JarvisCanvasScene, JarvisEdgeItem, JarvisNodeItem
from core.jarvis.ui.matrix.node_catalog import NodeTemplate
from core.jarvis.ui.matrix.pipeline_blueprint import PortSpec, PortType


class _FakeContextEvent:
    def __init__(self, scene_pos: QPointF):
        self._scene_pos = scene_pos
        self._screen_pos = QPoint(int(scene_pos.x()), int(scene_pos.y()))
        self.accepted = False

    def scenePos(self) -> QPointF:
        return self._scene_pos

    def screenPos(self) -> QPoint:
        return self._screen_pos

    def accept(self) -> None:
        self.accepted = True


class _FakeMouseReleaseEvent:
    def __init__(self, scene_pos: QPointF):
        self._scene_pos = scene_pos
        self._button = Qt.MouseButton.LeftButton
        self.accepted = False

    def scenePos(self) -> QPointF:
        return self._scene_pos

    def button(self):
        return self._button

    def accept(self) -> None:
        self.accepted = True


class GraphicsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _template(self) -> NodeTemplate:
        return NodeTemplate(
            template_id="test_node",
            title="Test Node",
            accent="#ff5500",
            default_size=(240.0, 160.0),
            inputs=(PortSpec("input", "Input", "input", PortType.TEXT),),
            outputs=(PortSpec("output", "Output", "output", PortType.TEXT),),
            config={},
            runtime={},
            description="Synthetic test node.",
            config_schema=(),
        )

    def test_graphics_use_template_accent_and_context_menu_spawns_registry_node(self) -> None:
        template = self._template()

        with mock.patch("core.jarvis.ui.matrix.graphics.get_node_template", return_value=template), mock.patch(
            "core.jarvis.ui.matrix.graphics.iter_node_templates", return_value=(template,)
        ):
            scene = JarvisCanvasScene()
            source_node = scene.add_node("test_node", QPointF(0.0, 0.0))
            target_node = scene.add_node("test_node", QPointF(240.0, 120.0))

            source_anchor = next(port for port in source_node.iter_ports() if port.spec.direction == "output")
            target_anchor = next(port for port in target_node.iter_ports() if port.spec.direction == "input")
            edge = JarvisEdgeItem(source_anchor, target_anchor)
            path = edge.path()

            self.assertEqual("#ff5500", source_node.accent.name())
            self.assertEqual(4, path.elementCount())
            self.assertEqual(target_anchor.connection_pos(), path.currentPosition())

            context_scene = JarvisCanvasScene()
            with mock.patch.object(
                JarvisCanvasScene,
                "_open_context_menu",
                autospec=True,
                side_effect=lambda self, menu, screen_pos: menu.actions()[0].menu().actions()[0],
            ):
                event = _FakeContextEvent(QPointF(120.0, 180.0))
                context_scene.contextMenuEvent(event)

            self.assertTrue(event.accepted)
            spawned = context_scene.iter_node_items()
            self.assertEqual(1, len(spawned))
            self.assertEqual("test_node", spawned[0].template_id)
            self.assertEqual(QPointF(120.0, 180.0), spawned[0].pos())

    def test_output_anchor_release_snaps_to_input_anchor_under_cursor(self) -> None:
        template = self._template()

        with mock.patch("core.jarvis.ui.matrix.graphics.get_node_template", return_value=template):
            scene = JarvisCanvasScene()
            source_node = scene.add_node("test_node", QPointF(0.0, 0.0))
            target_node = scene.add_node("test_node", QPointF(240.0, 120.0))
            source_anchor = next(port for port in source_node.iter_ports() if port.spec.direction == "output")
            target_anchor = next(port for port in target_node.iter_ports() if port.spec.direction == "input")

            scene.begin_connection(source_anchor)
            release_event = _FakeMouseReleaseEvent(target_anchor.connection_pos())
            with mock.patch.object(scene, "items", return_value=[target_anchor, source_anchor]):
                source_anchor.mouseReleaseEvent(release_event)

            self.assertTrue(release_event.accepted)
            self.assertEqual(1, len(scene.iter_edge_items()))
            self.assertIs(scene.iter_edge_items()[0].target_anchor, target_anchor)

    def test_background_release_cancels_preview_without_creating_edge(self) -> None:
        template = self._template()

        with mock.patch("core.jarvis.ui.matrix.graphics.get_node_template", return_value=template):
            scene = JarvisCanvasScene()
            source_node = scene.add_node("test_node", QPointF(0.0, 0.0))
            source_anchor = next(port for port in source_node.iter_ports() if port.spec.direction == "output")
            scene.begin_connection(source_anchor)
            release_event = _FakeMouseReleaseEvent(QPointF(900.0, 900.0))

            with mock.patch("PyQt6.QtWidgets.QGraphicsScene.mouseReleaseEvent", new=lambda self, event: None):
                scene.mouseReleaseEvent(release_event)

            self.assertEqual([], scene.iter_edge_items())
            self.assertIsNone(scene._preview_edge)
            self.assertIsNone(scene._preview_source_anchor)

    def test_running_nodes_register_and_clear_pulse_state(self) -> None:
        template = self._template()

        with mock.patch("core.jarvis.ui.matrix.graphics.get_node_template", return_value=template):
            scene = JarvisCanvasScene()
            node = scene.add_node("test_node", QPointF(0.0, 0.0))
            node.set_runtime_status("running", "Generating")

            self.assertIn(node, list(JarvisNodeItem._pulse_nodes))
            self.assertTrue(JarvisNodeItem._pulse_timer is not None and JarvisNodeItem._pulse_timer.isActive())

            node.set_runtime_status("succeeded", "Done")

            self.assertNotIn(node, list(JarvisNodeItem._pulse_nodes))


if __name__ == "__main__":
    unittest.main()
