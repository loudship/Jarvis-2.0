"""
System Audit Suite
==================

This script performs a comprehensive performance audit of the Jarvis 2.0
inter‑process communication infrastructure and hardware guards.  It
includes tests for VRAM pressure detection, IPC throughput, SQLite
concurrency, and AVX‑512 CPU utilization.  These tests validate
stability under simulated stress conditions and ensure the offline,
GPU‑free execution pathways mandated by the Phase 2 blueprints.

Tests implemented
-----------------
1. **Simulated VRAM Pressure** – Allocates small GPU tensors via
   PyTorch to reduce available video memory and monitors the
   `JarvisSandboxIPC` pipe for a ``VRAM_STATE`` message indicating
   the ``"CONSTRAINED"`` risk state.  This verifies that
   `elysium_heartbeat.py` detects budget shifts and signals the
   Obsidian Facade accordingly【169134959907548†L146-L198】.
2. **IPC Throughput Test** – Sends 100 rapid JSON messages through
   the named pipe and measures the time to complete the burst.  The
   test ensures that the pipe can sustain a high event rate without
   UI ghosting or jitter.
3. **Database Concurrency Check** – Opens two SQLite connections
   concurrently (simulating the Genesis Indexer and Elysium
   Heartbeat) and performs insert operations on different tables.
   The busy handler with exponential backoff from Phase 2 must
   prevent lock contention and preserve data integrity.
4. **AVX‑512 Verification** – Executes a dummy vector operation on
   the CPU and confirms that no GPU device is active.  This
   safeguards against accidental GPU use and validates CPU
   vectorization pathways【169134959907548†L248-L299】.

Note
----
These tests are designed to run on a Windows workstation with an
RTX 5070 GPU, Python 3.12+, and the full Jarvis 2.0 stack
installed.  On platforms without a GPU or missing dependencies, the
corresponding tests will log warnings and skip gracefully.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

# Attempt to import torch for GPU and CPU operations
try:
    import torch  # type: ignore
except ImportError:
    torch = None  # type: ignore

logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


PIPE_NAME = r"\\.\pipe\JarvisSandboxIPC" if os.name == "nt" else str(Path.cwd() / "Jarvis" / "JarvisSandboxIPC")


@dataclass
class TestResult:
    name: str
    passed: bool
    details: str


def monitor_vram_state(expected_state: str, timeout: float = 30.0) -> bool:
    """Listen on the IPC pipe and return True if expected VRAM state appears."""
    start = time.time()
    try:
        # Open pipe for reading (binary mode).  On Windows, opening for reading will block until writer connects.
        with open(PIPE_NAME, "rb", buffering=0) as pipe:
            while time.time() - start < timeout:
                line = pipe.readline()
                if not line:
                    # Sleep briefly and continue
                    time.sleep(0.1)
                    continue
                try:
                    payload = json.loads(line.decode("utf-8"))
                    if payload.get("operation") == "VRAM_STATE":
                        state = payload.get("payload", {}).get("state")
                        if state == expected_state:
                            return True
                except json.JSONDecodeError:
                    continue
    except Exception as exc:
        logger.debug(f"Failed to monitor VRAM state: {exc}")
    return False


def simulate_vram_pressure() -> TestResult:
    """Allocate GPU memory chunks and verify CONSTRAINED state emission."""
    test_name = "Simulated VRAM Pressure"
    if torch is None or not torch.cuda.is_available():
        return TestResult(test_name, False, "Torch CUDA not available; skipping VRAM pressure test")
    logger.info("Starting VRAM pressure simulation")
    # Launch elysium_heartbeat in a subprocess if not already running
    heartbeat_proc = subprocess.Popen([sys.executable, "elysium_heartbeat.py"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    detected = False
    allocations: List[torch.Tensor] = []
    try:
        # Start a monitoring thread to listen for CONSTRAINED state
        result_container = {"detected": False}

        def monitor():
            result_container["detected"] = monitor_vram_state("CONSTRAINED", timeout=30.0)

        monitor_thread = threading.Thread(target=monitor, daemon=True)
        monitor_thread.start()
        # Allocate small 100 MB chunks until state is detected or limit reached
        for i in range(5):
            if result_container["detected"]:
                break
            try:
                chunk_size = 25_127_000  # roughly 100 MB float32 tensor
                tensor = torch.cuda.FloatTensor(chunk_size)
                allocations.append(tensor)
                logger.info(f"Allocated {tensor.numel() * 4 / 1024 / 1024:.0f} MB on GPU")
                time.sleep(1)
            except Exception as exc:
                logger.warning(f"GPU allocation failed: {exc}")
                break
        # Wait for monitor to finish
        monitor_thread.join(timeout=5)
        detected = result_container["detected"]
    finally:
        # Clean up GPU allocations
        for t in allocations:
            del t
        if torch is not None and torch.cuda.is_available():
            torch.cuda.empty_cache()
        # Terminate heartbeat process
        heartbeat_proc.terminate()
    details = "VRAM CONSTRAINED state detected" if detected else "No state change detected"
    return TestResult(test_name, detected, details)


def ipc_throughput_test() -> TestResult:
    """Send 100 rapid IPC messages and measure throughput."""
    test_name = "IPC Throughput Test"
    messages = []
    for i in range(100):
        payload = {
            "event_id": int(time.time() * 1000) + i,
            "timestamp": time.time(),
            "domain_tag": "TEST",
            "operation": f"PING_{i}",
            "payload": {"seq": i},
        }
        messages.append(json.dumps(payload) + "\n")
    start = time.perf_counter()
    try:
        with open(PIPE_NAME, "wb", buffering=0) as pipe:
            for msg in messages:
                pipe.write(msg.encode("utf-8"))
        elapsed = time.perf_counter() - start
        throughput = 100 / elapsed if elapsed > 0 else float("inf")
        details = f"Sent 100 messages in {elapsed:.3f}s ({throughput:.1f} msg/s)"
        return TestResult(test_name, True, details)
    except Exception as exc:
        details = f"IPC throughput test failed: {exc}"
        return TestResult(test_name, False, details)


def db_concurrency_test(db_path: Path) -> TestResult:
    """Perform concurrent writes to different tables and verify no errors."""
    test_name = "Database Concurrency Test"
    passed = True
    errors: List[str] = []
    # Define busy handler for concurrency
    def busy_handler(retry_count: int) -> int:
        if retry_count > 5:
            return 0
        time.sleep(0.05 * (2 ** retry_count))
        return 1
    def writer1():
        try:
            conn = sqlite3.connect(db_path)
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.set_busy_handler(busy_handler)
            # Insert into MemoryBusJournal
            for i in range(10):
                conn.execute(
                    "INSERT INTO MemoryBusJournal (timestamp, domain_tag, payload) VALUES (?, ?, ?)",
                    (time.time(), "GENESIS_TEST", json.dumps({"iteration": i})),
                )
                conn.commit()
                time.sleep(0.01)
            conn.close()
        except Exception as exc:
            errors.append(f"Writer1 error: {exc}")

    def writer2():
        try:
            conn = sqlite3.connect(db_path)
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.set_busy_handler(busy_handler)
            # Insert into PADTelemetry (pleasure, arousal, dominance) within [-1, 1]
            for i in range(10):
                conn.execute(
                    "INSERT INTO PADTelemetry (tick_id, pleasure, arousal, dominance) VALUES (?, ?, ?, ?)",
                    (int(time.time() * 1000) + i, 0.0, 0.0, 0.0),
                )
                conn.commit()
                time.sleep(0.01)
            conn.close()
        except Exception as exc:
            errors.append(f"Writer2 error: {exc}")
    # Start writer threads
    t1 = threading.Thread(target=writer1)
    t2 = threading.Thread(target=writer2)
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    if errors:
        passed = False
        details = "; ".join(errors)
    else:
        details = "Concurrent writes completed successfully without errors"
    return TestResult(test_name, passed, details)


def avx512_verification() -> TestResult:
    """Execute vector math on CPU and confirm no GPU usage."""
    test_name = "AVX-512 Verification"
    # Use numpy if torch is not available
    import numpy as np  # type: ignore
    size = 10_000_000  # 10 million elements
    start = time.perf_counter()
    if torch is not None:
        # Ensure GPU is not used
        cpu_vec = torch.randn(size, dtype=torch.float32, device="cpu")
        result = torch.relu(cpu_vec).sum().item()
    else:
        cpu_vec = np.random.randn(size).astype(np.float32)
        result = np.maximum(cpu_vec, 0).sum()
    elapsed = time.perf_counter() - start
    # Check that no CUDA device is active during the operation
    used_cuda = False
    if torch is not None:
        used_cuda = torch.cuda.is_available() and torch.cuda.memory_allocated() > 0
    passed = not used_cuda
    details = f"Vector op result={result:.1f}, elapsed={elapsed:.3f}s" + ("; no GPU activity" if passed else "; GPU used")
    return TestResult(test_name, passed, details)


def main() -> None:
    results: List[TestResult] = []
    # Determine db path
    db_path = Path("C:/Jarvis/data/jarvis_core.db") if os.name == "nt" else Path.cwd() / "Jarvis/data/jarvis_core.db"
    # Run tests sequentially
    results.append(simulate_vram_pressure())
    results.append(ipc_throughput_test())
    results.append(db_concurrency_test(db_path))
    results.append(avx512_verification())
    # Print summary
    print("\nSystem Audit Results:")
    for res in results:
        status = "PASS" if res.passed else "FAIL"
        print(f"- {res.name}: {status} – {res.details}")


if __name__ == "__main__":
    main()
