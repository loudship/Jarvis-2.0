from __future__ import annotations

import queue
import unittest

from core.jarvis.orchestration.contracts import WorkerEventKind
from core.jarvis.orchestration.worker_pool import WorkerUmbTransport


class WorkerUmbTransportTests(unittest.TestCase):
    def test_transport_emits_journal_envelopes(self) -> None:
        event_queue: queue.Queue = queue.Queue()
        transport = WorkerUmbTransport("worker-1", event_queue)

        sequence_id = transport.append_journal_event(
            stream="orchestration",
            event_type="orchestration.node.completed",
            aggregate_id="node-1",
            payload={"execution_id": "exec-1"},
        )
        envelope = event_queue.get_nowait()

        self.assertEqual(0, sequence_id)
        self.assertEqual(WorkerEventKind.JOURNAL, envelope.kind)
        self.assertEqual("worker-1", envelope.worker_id)
        self.assertEqual("orchestration.node.completed", envelope.payload["event_type"])
        self.assertEqual({"execution_id": "exec-1"}, envelope.payload["payload"])

    def test_transport_emits_pipeline_result_envelopes(self) -> None:
        event_queue: queue.Queue = queue.Queue()
        transport = WorkerUmbTransport("worker-2", event_queue)

        transport.append_pipeline_result(
            "exec-2",
            "ui-2",
            "node-2",
            "response",
            "text",
            "",
            summary="chunk",
            metadata={"event": "stream_chunk"},
            timestamp=42.0,
        )
        envelope = event_queue.get_nowait()

        self.assertEqual(WorkerEventKind.PIPELINE_RESULT, envelope.kind)
        self.assertEqual("worker-2", envelope.worker_id)
        self.assertEqual("exec-2", envelope.payload["execution_id"])
        self.assertEqual("chunk", envelope.payload["summary"])
        self.assertEqual({"event": "stream_chunk"}, envelope.payload["metadata"])


if __name__ == "__main__":
    unittest.main()
