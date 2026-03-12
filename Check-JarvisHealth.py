from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import psutil
except Exception:  # pragma: no cover
    psutil = None  # type: ignore[assignment]


ROOT = Path(__file__).resolve().parent
FRONTEND_DIR = ROOT / "core" / "jarvis" / "ui" / "matrix" / "frontend"
FRONTEND_DIST_INDEX = FRONTEND_DIR / "dist" / "index.html"
FRONTEND_NODE_MODULES = FRONTEND_DIR / "node_modules"
BRIDGE_MODULE_PATH = ROOT / "core" / "jarvis" / "ui" / "matrix" / "umb_websocket_bridge.py"
PREFERRED_BRIDGE_PORT = 8001
EXPECTED_GPU_VRAM_MB = 12288
EXPECTED_SAFE_VRAM_MB = 11488
EXPECTED_SYSTEM_RAM_MB = 65536
WATCHDOG_THRESHOLD_MB = 2048

PASS_COLOR = "\033[92m"
FAIL_COLOR = "\033[91m"
INFO_COLOR = "\033[96m"
RESET_COLOR = "\033[0m"


@dataclass(frozen=True)
class CheckResult:
    category: str
    passed: bool
    detail: str


def colorize(label: str, passed: bool) -> str:
    return f"{PASS_COLOR if passed else FAIL_COLOR}{label}{RESET_COLOR}"


def print_heading() -> None:
    print(f"{INFO_COLOR}Jarvis V2 UI Health Check{RESET_COLOR}")
    print(f"{INFO_COLOR}Root: {ROOT}{RESET_COLOR}")
    print("")


def print_result(result: CheckResult) -> None:
    label = "[PASS]" if result.passed else "[FAIL]"
    print(f"{colorize(label, result.passed)} {result.category}: {result.detail}")


def powershell_json(command: str) -> dict[str, Any] | None:
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if completed.returncode != 0:
        return None
    text = completed.stdout.strip()
    if not text:
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def run_gpu_check() -> CheckResult:
    def pass_result(name: str, total_mb: int, source: str) -> CheckResult:
        return CheckResult(
            "GPU Visibility",
            True,
            f"{name} | {total_mb} MiB detected via {source} | 12 GB envelope visible",
        )

    def fail_result(detail: str) -> CheckResult:
        return CheckResult("GPU Visibility", False, detail)

    try:
        import pynvml  # type: ignore

        pynvml.nvmlInit()
        try:
            for index in range(int(pynvml.nvmlDeviceGetCount())):
                handle = pynvml.nvmlDeviceGetHandleByIndex(index)
                name = pynvml.nvmlDeviceGetName(handle)
                if isinstance(name, bytes):
                    name = name.decode("utf-8", errors="replace")
                total_mb = int(pynvml.nvmlDeviceGetMemoryInfo(handle).total // (1024 * 1024))
                if "5070" in str(name):
                    if 11776 <= total_mb <= 12544:
                        return pass_result(str(name), total_mb, "pynvml")
                    return fail_result(f"{name} detected, but VRAM reported {total_mb} MiB instead of the expected 12 GB ceiling.")
        finally:
            pynvml.nvmlShutdown()
    except Exception:
        pass

    try:
        completed = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if completed.returncode == 0:
            for raw_line in completed.stdout.splitlines():
                parts = [part.strip() for part in raw_line.split(",")]
                if len(parts) < 2:
                    continue
                name = parts[0]
                total_mb = int(float(parts[1]))
                if "5070" in name:
                    if 11776 <= total_mb <= 12544:
                        return pass_result(name, total_mb, "nvidia-smi")
                    return fail_result(f"{name} detected, but VRAM reported {total_mb} MiB instead of the expected 12 GB ceiling.")
    except Exception as exc:
        return fail_result(f"GPU probe failed: {exc}")

    return fail_result("Could not confirm an RTX 5070 with a 12 GB envelope via pynvml or nvidia-smi.")


def run_cpu_check() -> CheckResult:
    cpu_info = powershell_json(
        "Get-CimInstance Win32_Processor | Select-Object -First 1 Name,NumberOfCores,NumberOfLogicalProcessors | ConvertTo-Json -Compress"
    )
    if not cpu_info:
        return CheckResult("CPU Visibility", False, "Unable to query Win32_Processor via PowerShell.")

    name = str(cpu_info.get("Name") or "").strip()
    cores = int(cpu_info.get("NumberOfCores") or 0)
    logical = int(cpu_info.get("NumberOfLogicalProcessors") or 0)
    if "9950X" not in name.upper():
        return CheckResult("CPU Visibility", False, f"Detected '{name or 'unknown CPU'}', not an AMD Ryzen 9 9950X.")

    if psutil is None:
        return CheckResult("CPU Visibility", False, f"{name} detected, but psutil is unavailable for live core/thread telemetry.")

    try:
        per_cpu = list(psutil.cpu_percent(interval=0.1, percpu=True))
    except Exception as exc:
        return CheckResult("CPU Visibility", False, f"{name} detected, but core telemetry sampling failed: {exc}")

    if len(per_cpu) < 16:
        return CheckResult("CPU Visibility", False, f"{name} detected, but only {len(per_cpu)} telemetry lanes were visible.")

    return CheckResult(
        "CPU Visibility",
        True,
        f"{name} | {cores} cores / {logical} threads | {len(per_cpu)} telemetry lanes sampled",
    )


def run_environment_check() -> CheckResult:
    problems: list[str] = []
    if not FRONTEND_DIST_INDEX.exists():
        problems.append(f"missing {FRONTEND_DIST_INDEX}")
    if not FRONTEND_NODE_MODULES.exists():
        problems.append(f"missing {FRONTEND_NODE_MODULES}")
    if problems:
        return CheckResult("Environment Check", False, "; ".join(problems))
    return CheckResult(
        "Environment Check",
        True,
        f"found {FRONTEND_DIST_INDEX.name} and frontend node_modules under {FRONTEND_DIR}",
    )


def choose_bridge_port(preferred: int = PREFERRED_BRIDGE_PORT) -> tuple[int, str]:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", preferred))
            return preferred, f"using preferred port {preferred}"
        except OSError:
            probe.bind(("127.0.0.1", 0))
            port = int(probe.getsockname()[1])
            return port, f"preferred port {preferred} was busy; using fallback port {port}"


def load_bridge_module() -> tuple[Any | None, str | None]:
    if not BRIDGE_MODULE_PATH.exists():
        return None, f"missing {BRIDGE_MODULE_PATH}"

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

    spec = importlib.util.spec_from_file_location("jarvis_health_bridge", BRIDGE_MODULE_PATH)
    if spec is None or spec.loader is None:
        return None, f"could not load import spec for {BRIDGE_MODULE_PATH}"

    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        sys.modules.pop(spec.name, None)
        return None, f"bridge import failed: {exc}"
    return module, None


async def bridge_probe() -> tuple[CheckResult, CheckResult]:
    bridge_module, error = load_bridge_module()
    if bridge_module is None:
        fail = CheckResult("Bridge Connectivity", False, error or "bridge module unavailable")
        mock_fail = CheckResult("Mock Payload Test", False, "bridge connectivity failed before the mock event could be sent")
        return fail, mock_fail

    try:
        from websockets.asyncio.client import connect
        from core.jarvis.umb.umb_daemon import UMB_Daemon
    except Exception as exc:
        fail = CheckResult("Bridge Connectivity", False, f"required local bridge dependencies are unavailable: {exc}")
        mock_fail = CheckResult("Mock Payload Test", False, "bridge dependencies were unavailable")
        return fail, mock_fail

    port, port_note = choose_bridge_port()
    temp_dir = tempfile.TemporaryDirectory(prefix="jarvis-health-")
    daemon = UMB_Daemon(str(Path(temp_dir.name) / "health.db"))
    bridge = None
    bridge_result = CheckResult("Bridge Connectivity", False, "bridge did not start")
    mock_result = CheckResult("Mock Payload Test", False, "mock event was not exercised")

    try:
        config = bridge_module.BridgeConfig(host="127.0.0.1", port=port, telemetry_interval_s=0.25)
        bridge = bridge_module.MatrixUmbWebSocketBridge(umb_instance=daemon, config=config)
        bridge.start()

        async with connect(bridge.bridge_url()) as websocket:
            hello = json.loads(await asyncio.wait_for(websocket.recv(), timeout=3.0))
            bootstrap = json.loads(await asyncio.wait_for(websocket.recv(), timeout=3.0))
            if hello.get("type") != "bridge.hello" or bootstrap.get("type") != "bridge.bootstrap":
                bridge_result = CheckResult(
                    "Bridge Connectivity",
                    False,
                    f"unexpected handshake sequence on ws://127.0.0.1:{port}",
                )
            else:
                bridge_result = CheckResult(
                    "Bridge Connectivity",
                    True,
                    f"loopback WebSocket handshake succeeded on ws://127.0.0.1:{port} ({port_note})",
                )

            execution_event_payload = {
                "execution_id": "synthetic-sunrise-health",
                "graph_id": "synthetic_sunrise",
                "ui_session_id": "healthcheck",
                "heartbeat_key": "health::synthetic-sunrise",
                "status": "queued",
                "current_node_id": "lore_consistency",
                "source": "healthcheck",
                "blueprint_json": json.dumps(
                    {
                        "execution_id": "synthetic-sunrise-health",
                        "graph_id": "synthetic_sunrise",
                        "ui_session_id": "healthcheck",
                        "heartbeat_key": "health::synthetic-sunrise",
                        "topological_order": ["lore_consistency"],
                        "nodes": [
                            {
                                "id": "lore_consistency",
                                "template_id": "critic.synthetic_sunrise",
                                "title": "Synthetic Sunrise Lore Check",
                                "ports": [],
                            }
                        ],
                        "edges": [],
                        "ui_context": {
                            "rule_id": "lore_consistency_check",
                            "title": "Synthetic Sunrise",
                        },
                    }
                ),
                "updated_at": time.time(),
            }

            daemon.append_journal_event(
                stream="pipeline",
                event_type="pipeline.execution.updated",
                aggregate_id="synthetic-sunrise-health",
                payload=execution_event_payload,
            )

            received_payload: dict[str, Any] | None = None
            deadline = time.time() + 4.0
            execution_event_types = {
                "pipeline.execution.updated",
                "pipeline.node.updated",
                "pipeline.result.appended",
                "system.boot.sequence",
                "orchestration.rule.triggered",
                "orchestration.rule.completed",
                "orchestration.rule.failed",
                "orchestration.rule.skipped",
            }

            while time.time() < deadline:
                candidate = json.loads(await asyncio.wait_for(websocket.recv(), timeout=3.0))
                if candidate.get("type") != "journal.event":
                    continue
                payload = candidate.get("payload") or {}
                if (
                    payload.get("event_type") == "pipeline.execution.updated"
                    and (payload.get("payload") or {}).get("execution_id") == "synthetic-sunrise-health"
                ):
                    received_payload = candidate
                    break

            if received_payload is None:
                mock_result = CheckResult(
                    "Mock Payload Test",
                    False,
                    "Synthetic Sunrise pipeline.execution.updated was not observed on the live bridge",
                )
            else:
                event_type = str((received_payload.get("payload") or {}).get("event_type") or "")
                mock_result = CheckResult(
                    "Mock Payload Test",
                    event_type in execution_event_types,
                    "Synthetic Sunrise execution-class event crossed the bridge and matches the executionStore ingestion contract",
                )
    except Exception as exc:
        if not bridge_result.passed:
            bridge_result = CheckResult("Bridge Connectivity", False, f"bridge loopback probe failed: {exc}")
        mock_result = CheckResult("Mock Payload Test", False, f"mock event probe failed: {exc}")
    finally:
        if bridge is not None:
            try:
                bridge.stop()
            except Exception:
                pass
        try:
            daemon.shutdown()
        except Exception:
            pass
        temp_dir.cleanup()

    return bridge_result, mock_result


def run_bridge_checks() -> tuple[CheckResult, CheckResult]:
    return asyncio.run(bridge_probe())


def main() -> int:
    print_heading()

    results = [
        run_gpu_check(),
        run_cpu_check(),
        run_environment_check(),
    ]
    bridge_result, mock_result = run_bridge_checks()
    results.extend([bridge_result, mock_result])

    for result in results:
        print_result(result)

    passed = sum(1 for result in results if result.passed)
    total = len(results)
    overall_ok = passed == total
    print("")
    print(f"{colorize('[PASS]' if overall_ok else '[FAIL]', overall_ok)} Overall: {passed}/{total} checks passed")
    print(f"{INFO_COLOR}Expected envelope: RTX 5070 {EXPECTED_GPU_VRAM_MB} MiB VRAM | safe budget {EXPECTED_SAFE_VRAM_MB} MiB | system RAM {EXPECTED_SYSTEM_RAM_MB} MiB | watchdog {WATCHDOG_THRESHOLD_MB} MiB{RESET_COLOR}")
    return 0 if overall_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
