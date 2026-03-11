from __future__ import annotations

import queue
import unittest
from types import SimpleNamespace
from unittest import mock

import core.jarvis.orchestrator.dag_runner as dag_runner_module
from core.jarvis.orchestrator.dag_runner import DagRunner, NodeProcessFailure


class FakeLease:
    def acquire(self, execution_id, node_id, model_key, timeout=30.0):
        return True

    def hard_purge(self, model_key, reason=""):
        return None

    def release(self, execution_id, node_id):
        return None


class FakePrefetcher:
    def __init__(self):
        self.requests = []

    def request_prefetch(self, *args, **kwargs):
        self.requests.append((args, kwargs))


class FakeResultQueue:
    def __init__(self, payload=None, *, raise_empty: bool = False):
        self.payload = payload
        self.raise_empty = raise_empty
        self.closed = False
        self.joined = False

    def get(self, timeout=1.0):
        if self.raise_empty:
            raise queue.Empty()
        return self.payload

    def close(self):
        self.closed = True

    def join_thread(self):
        self.joined = True


class FakeProcess:
    def __init__(self, *, exitcode: int = 0, alive: bool = False):
        self.exitcode = exitcode
        self._alive = alive
        self.started = False
        self.join_calls = []
        self.kwargs = {}

    def start(self):
        self.started = True

    def is_alive(self):
        return self._alive

    def join(self, timeout=None):
        self.join_calls.append(timeout)
        self._alive = False

    def terminate(self):
        self._alive = False

    def kill(self):
        self._alive = False


class FakeContext:
    def __init__(self, process: FakeProcess, result_queue: FakeResultQueue):
        self._process = process
        self._queue = result_queue

    def Queue(self, maxsize=1):
        return self._queue

    def Process(self, target, name, kwargs):
        self._process.kwargs = dict(kwargs)
        return self._process


class FakeWorkerPool:
    def __init__(self, payload=None, *, process_exitcode: int | None = 0):
        self.payload = payload
        self.process_exitcode = process_exitcode
        self.started = False
        self.cancelled: list[tuple[str, str]] = []

    def start(self) -> None:
        self.started = True

    def execute_node(self, **kwargs):
        self.kwargs = dict(kwargs)
        return self.payload

    def cancel(self, request_id: str, reason: str = "cancelled") -> bool:
        self.cancelled.append((request_id, reason))
        return True

    def describe_request(self, request_id: str) -> dict:
        return {
            "worker_id": "warm-worker-0",
            "pid": 31337,
            "state": "idle",
            "process": None,
            "process_exitcode": self.process_exitcode,
        }


class DagRunnerTests(unittest.TestCase):
    def _blueprint(self) -> dict:
        return {
            "execution_id": "exec-001",
            "ui_session_id": "ui-001",
            "nodes": [
                {
                    "id": "user_input_001",
                    "template_id": "user_input",
                    "title": "User Input",
                    "config": {"prompt": "hello"},
                }
            ],
            "edges": [],
            "topological_order": ["user_input_001"],
        }

    def test_run_logs_worker_failure_detail_and_traceback(self) -> None:
        fake_umb = mock.Mock()
        runner = DagRunner(FakeLease(), FakePrefetcher())
        blueprint = self._blueprint()
        definition = SimpleNamespace(device_preference="cpu", timeout_sec=30, model_key="", prefetch_key="", prefetch_paths=())

        with mock.patch.object(dag_runner_module, "umb", fake_umb), mock.patch.object(
            dag_runner_module,
            "get_node_definition",
            return_value=definition,
        ), mock.patch.object(
            DagRunner,
            "_spawn_node_process",
            return_value={
                "success": False,
                "error": "boom",
                "traceback": "Traceback (most recent call last):\nValueError: boom",
                "process_exitcode": 17,
            },
        ):
            result = runner.run(blueprint)

        self.assertFalse(result["ok"])
        final_upsert = fake_umb.upsert_pipeline_node_run.call_args_list[-1]
        self.assertEqual("boom", final_upsert.kwargs["summary"])
        self.assertIn("process_exitcode=17", final_upsert.kwargs["error"])
        self.assertIn("Traceback (most recent call last)", final_upsert.kwargs["error"])

        failure_events = [call.args for call in fake_umb.log_event.call_args_list if call.args and call.args[0] == "PIPELINE_NODE_FAILURE_DETAIL"]
        self.assertEqual(1, len(failure_events))
        payload = failure_events[0][1]
        self.assertEqual("worker_failed", payload["failure_kind"])
        self.assertEqual(17, payload["process_exitcode"])
        self.assertIn("ValueError: boom", payload["traceback"])

    def test_spawn_node_process_surfaces_missing_payload_exitcode(self) -> None:
        worker_pool = FakeWorkerPool(payload=None, process_exitcode=13)
        runner = DagRunner(FakeLease(), FakePrefetcher(), worker_pool=worker_pool)
        definition = SimpleNamespace(device_preference="cpu", timeout_sec=30, model_key="", prefetch_key="prefetch", prefetch_paths=())

        with mock.patch.object(
            dag_runner_module,
            "get_node_definition",
            return_value=definition,
        ):
            with self.assertRaises(NodeProcessFailure) as failure:
                runner._spawn_node_process(
                    execution_id="exec-001",
                    ui_session_id="ui-001",
                    node_payload={"id": "user_input_001", "template_id": "user_input"},
                    resolved_inputs=[],
                    timeout_sec=30,
                    next_node=None,
                )

        self.assertEqual("no_result_payload", failure.exception.failure_kind)
        self.assertEqual(13, failure.exception.process_exitcode)
        self.assertIn("exited without a result payload", failure.exception.summary)
        self.assertTrue(worker_pool.started)


if __name__ == "__main__":
    unittest.main()
