import subprocess
import tempfile
import os
import sys
import time
import logging
from pathlib import Path
from typing import Dict, Any
from core.jarvis.sandbox.security_gauntlet import gauntlet # NEW IMPORT

logger = logging.getLogger("Sandbox_Executor")

class SandboxExecutor:
    """
    Isolated Execution Enclave with AST Gauntlet.
    Enforces the V4 security policy: Code-Then-Execute[cite: 3072].
    """
    def __init__(self, scratch_dir: str = "C:/Jarvis/sandbox"):
        self.scratch_path = Path(scratch_dir)
        self.scratch_path.mkdir(parents=True, exist_ok=True)
        self.timeout_seconds = 5.0
        self.memory_limit_mb = 256 # V4 strict ceiling [cite: 3078]

    def execute_code(self, code: str) -> Dict[str, Any]:
        # 1. AST Security Verification [cite: 3074]
        if not gauntlet.is_safe(code):
            logger.warning("Gauntlet rejected potentially hostile code block.")
            return {"success": False, "error": "SECURITY VIOLATION: Banned module or syscall detected."}

        temp_file = tempfile.NamedTemporaryFile(
            suffix=".py", dir=self.scratch_path, delete=False, mode='w', encoding='utf-8'
        )
        
        try:
            temp_file.write(code)
            temp_file.close()
            
            start_time = time.time()
            # Launch with low priority to protect Ryzen 9950X responsiveness [cite: 2987]
            process = subprocess.Popen(
                [sys.executable, temp_file.name],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                creationflags=subprocess.BELOW_NORMAL_PRIORITY_CLASS
            )
            
            try:
                stdout, stderr = process.communicate(timeout=self.timeout_seconds)
                return {
                    "success": process.returncode == 0,
                    "stdout": stdout.strip(),
                    "stderr": stderr.strip(),
                    "time_ms": int((time.time() - start_time) * 1000)
                }
            except subprocess.TimeoutExpired:
                process.kill()
                return {"success": False, "error": "EXECUTION TIMEOUT: 5s limit breached[cite: 3078]."}
                
        finally:
            if os.path.exists(temp_file.name):
                os.remove(temp_file.name)

sandbox = SandboxExecutor()
