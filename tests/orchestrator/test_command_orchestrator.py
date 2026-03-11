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


if __name__ == "__main__":
    unittest.main()
