from __future__ import annotations

import unittest
from unittest import mock

from core.jarvis.orchestrator.command_orchestrator import CommandOrchestrator


class CommandOrchestratorTests(unittest.TestCase):
    def test_pipeline_cancel_dispatches_to_pipeline_orchestrator(self) -> None:
        orchestrator = CommandOrchestrator()
        with mock.patch("core.jarvis.orchestrator.command_orchestrator.pipeline_orchestrator.cancel_active_execution", return_value=True) as cancel_active_execution:
            success, message = orchestrator._dispatch(
                "/pipeline_cancel",
                {"execution_id": "exec-77", "reason": "user_cancelled"},
            )

        self.assertTrue(success)
        self.assertIn("exec-77", message)
        cancel_active_execution.assert_called_once_with(execution_id="exec-77", reason="user_cancelled")

    def test_pipeline_cancel_without_target_uses_active_execution(self) -> None:
        orchestrator = CommandOrchestrator()
        with mock.patch("core.jarvis.orchestrator.command_orchestrator.pipeline_orchestrator.cancel_active_execution", return_value=True) as cancel_active_execution:
            success, message = orchestrator._dispatch("/pipeline_cancel", {})

        self.assertTrue(success)
        self.assertIn("active execution", message)
        cancel_active_execution.assert_called_once_with(execution_id=None, reason="cancelled")

    def test_pipeline_pause_cancels_and_pauses_rule(self) -> None:
        orchestrator = CommandOrchestrator()
        engine = mock.Mock()
        with mock.patch("core.jarvis.orchestrator.command_orchestrator.get_shared_anticipatory_engine", return_value=engine), mock.patch(
            "core.jarvis.orchestrator.command_orchestrator.pipeline_orchestrator.cancel_active_execution",
            return_value=False,
        ) as cancel_active_execution, mock.patch.object(
            orchestrator,
            "_resolve_rule_context",
            return_value={"rule_id": "lore_consistency_check", "trigger_payload": {"exe_name": "obsidian.exe"}},
        ):
            engine.cancel_execution.return_value = True
            engine.pause_rule.return_value = True

            success, message = orchestrator._dispatch(
                "/pipeline_pause",
                {"execution_id": "exec-lore-1", "reason": "user_paused"},
            )

        self.assertTrue(success)
        self.assertIn("lore_consistency_check", message)
        cancel_active_execution.assert_called_once_with(execution_id="exec-lore-1", reason="user_paused")
        engine.cancel_execution.assert_called_once_with("exec-lore-1", reason="user_paused")
        engine.pause_rule.assert_called_once_with("lore_consistency_check")

    def test_pipeline_cancel_supports_rule_targets(self) -> None:
        orchestrator = CommandOrchestrator()
        engine = mock.Mock()
        with mock.patch("core.jarvis.orchestrator.command_orchestrator.get_shared_anticipatory_engine", return_value=engine), mock.patch(
            "core.jarvis.orchestrator.command_orchestrator.pipeline_orchestrator.cancel_active_execution",
        ) as cancel_active_execution:
            engine.cancel_rule.return_value = True
            success, message = orchestrator._dispatch(
                "/pipeline_cancel",
                {"rule_id": "flux_lora_prewarming", "reason": "user_cancelled"},
            )

        self.assertTrue(success)
        self.assertIn("flux_lora_prewarming", message)
        cancel_active_execution.assert_not_called()
        engine.cancel_rule.assert_called_once_with("flux_lora_prewarming", reason="user_cancelled")

    def test_pipeline_pause_supports_rule_targets(self) -> None:
        orchestrator = CommandOrchestrator()
        engine = mock.Mock()
        with mock.patch("core.jarvis.orchestrator.command_orchestrator.get_shared_anticipatory_engine", return_value=engine), mock.patch(
            "core.jarvis.orchestrator.command_orchestrator.pipeline_orchestrator.cancel_active_execution",
        ) as cancel_active_execution:
            engine.cancel_rule.return_value = True
            engine.pause_rule.return_value = True
            success, message = orchestrator._dispatch(
                "/pipeline_pause",
                {"rule_id": "wddm_reflex_guard", "reason": "user_paused"},
            )

        self.assertTrue(success)
        self.assertIn("wddm_reflex_guard", message)
        cancel_active_execution.assert_not_called()
        engine.cancel_rule.assert_called_once_with("wddm_reflex_guard", reason="user_paused")
        engine.pause_rule.assert_called_once_with("wddm_reflex_guard")

    def test_rule_trigger_dispatches_to_shared_anticipatory_engine(self) -> None:
        orchestrator = CommandOrchestrator()
        engine = mock.Mock()
        with mock.patch("core.jarvis.orchestrator.command_orchestrator.get_shared_anticipatory_engine", return_value=engine):
            engine.trigger_rule.return_value = True
            success, message = orchestrator._dispatch(
                "/rule_trigger",
                {"rule_id": "lore_consistency_check", "trigger_payload": {"exe_name": "obsidian.exe"}},
            )

        self.assertTrue(success)
        self.assertIn("lore_consistency_check", message)
        engine.trigger_rule.assert_called_once_with(
            "lore_consistency_check",
            trigger_payload={"exe_name": "obsidian.exe"},
        )


if __name__ == "__main__":
    unittest.main()
