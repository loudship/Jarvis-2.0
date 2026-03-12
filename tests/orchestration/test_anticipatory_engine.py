from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.jarvis.orchestration.anticipatory_engine import AnticipatoryEngine


class AnticipatoryEngineTests(unittest.TestCase):
    def test_pause_rule_blocks_idle_schedule(self) -> None:
        worker_pool = mock.Mock()
        engine = AnticipatoryEngine(worker_pool=worker_pool, cache_root=tempfile.mkdtemp(prefix="jarvis-anticipatory-"))
        engine._emit_skip = mock.Mock()
        engine.start()
        try:
            self.assertTrue(engine.pause_rule("flux_lora_prewarming"))
            matched = engine.handle_idle_state(400)
        finally:
            engine.stop()

        self.assertFalse(matched)
        engine._emit_skip.assert_called()
        self.assertEqual("manually_paused", engine._emit_skip.call_args.args[2])

    def test_trigger_rule_clears_paused_flag_and_executes(self) -> None:
        worker_pool = mock.Mock()
        engine = AnticipatoryEngine(worker_pool=worker_pool, cache_root=tempfile.mkdtemp(prefix="jarvis-anticipatory-"))
        engine._execute_job = mock.Mock()
        engine.start()
        try:
            engine.pause_rule("flux_lora_prewarming")
            triggered = engine.trigger_rule("flux_lora_prewarming", {"source": "matrix_frontend"})
            engine._queue.join()
        finally:
            engine.stop()

        self.assertTrue(triggered)
        self.assertFalse(bool(engine._rule_state["flux_lora_prewarming"]["paused"]))
        engine._execute_job.assert_called()

    def test_build_resolved_inputs_writes_lore_prompt_text(self) -> None:
        cache_root = tempfile.mkdtemp(prefix="jarvis-anticipatory-")
        engine = AnticipatoryEngine(worker_pool=mock.Mock(), cache_root=cache_root)
        rule = next(rule for rule in engine._rules if str(rule.get("rule_id") or "") == "lore_consistency_check")
        action = next(action for action in rule["actions"] if str(action.get("action_id") or "") == "lore_consistency_scan")

        resolved = engine._build_resolved_inputs(
            action,
            "exec-lore-1",
            "lore_consistency_scan",
            {"exe_name": "obsidian.exe", "window_title": "Synthetic Sunrise Draft"},
        )

        self.assertEqual(1, len(resolved))
        prompt_path = Path(str(resolved[0]["file_path"]))
        self.assertTrue(prompt_path.exists())
        self.assertEqual(
            'Traverse the "Synthetic Sunrise" manuscript nodes and flag any lore contradictions in the UMB journal. Focus app: obsidian.exe. Window: Synthetic Sunrise Draft.',
            prompt_path.read_text(encoding="utf-8"),
        )


if __name__ == "__main__":
    unittest.main()
