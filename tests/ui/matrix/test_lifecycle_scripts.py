from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(os.name == "nt", "Windows-only lifecycle script test.")
class LifecycleScriptTests(unittest.TestCase):
    def test_stop_script_handles_synthetic_state_without_runtime_errors(self) -> None:
        repo_root = Path(__file__).resolve().parents[3]
        source_script = repo_root / "Stop-Jarvis.ps1"
        source_text = source_script.read_text(encoding="utf-8")

        with tempfile.TemporaryDirectory(prefix="jarvis-stop-script-") as temp_dir:
            jarvis_root = Path(temp_dir) / "JarvisRoot"
            state_path = jarvis_root / "run" / "matrix-runtime.json"
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state_path.write_text(
                json.dumps(
                    {
                        "runtime_pid": 999999,
                        "http_url": "http://127.0.0.1:65535",
                        "worker_pool": {
                            "workers": [
                                {"pid": 888888},
                                {"pid": 777777},
                            ]
                        },
                    }
                ),
                encoding="utf-8",
            )

            rewritten = source_text.replace('$JarvisRoot = "C:\\Jarvis"', f'$JarvisRoot = "{jarvis_root}"', 1)
            test_script = Path(temp_dir) / "Stop-Jarvis.test.ps1"
            test_script.write_text(rewritten, encoding="utf-8")

            completed = subprocess.run(
                [
                    "powershell",
                    "-NoLogo",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(test_script),
                ],
                capture_output=True,
                text=True,
                timeout=30.0,
            )

            self.assertEqual(
                0,
                completed.returncode,
                msg=f"Stop-Jarvis.ps1 failed under synthetic state.\nSTDOUT:\n{completed.stdout}\nSTDERR:\n{completed.stderr}",
            )
            self.assertFalse(state_path.exists(), "Stop-Jarvis.ps1 should remove the runtime state file.")


if __name__ == "__main__":
    unittest.main()
