import json
import os
import statistics
import sys
import time
import traceback
from typing import Any, Dict, List

try:
    import psutil
except Exception:
    psutil = None

from core.jarvis.arbiter.vram_daemon import arbiter
from core.jarvis.glm.inference_router import router
from core.jarvis.interface.genesis_frame import QApplication, GenesisWindow
from core.jarvis.umb.umb_daemon import umb
from core.jarvis.umb.vector_engine import vector_engine


RUN_STAMP = str(int(time.time()))
PRIMARY_FACTS = [
    f"The Winter Concord of 631 A.E. was signed in Port Helion beneath the Glass Meridian during validation run {RUN_STAMP}.",
    "Port Helion stands on the western rim of the Thornwake Basin and serves as the treaty harbor of the Brass Coast.",
    "The Obsidian Stair descends from the Gate of Rime to the Archive Wells cut under the basalt shelf.",
    "The Lantern Tithe is levied on the ninth frost of every year and is paid in silver oil sealed by civic wardens.",
    "House Serevan keeps the Meridian Crown in the Vault of Sable Hours and may present it only during a lawful regency.",
    "No vessel may cross the Black Glass Sound after moonfall without a Helion beacon charter stamped by the harbor synod.",
    "The Ash Choir records every coronation in the Hall of Blue Iron on tablets fired with salt and cedar ash.",
    "The river called Vaelor bends north through Thornwake Basin before turning east into the reed marshes of Cindervale.",
]
SECONDARY_FACTS = [
    "The Helion watchtowers ring a bronze bell at civil dusk so ferry traffic clears the treaty channel before the tide turns.",
    "Each beacon charter bears the same three marks: the harbor knot, the basin seal, and the current regent's tide cipher.",
    "Meridian law forbids the melting of crown silver, the breaking of archive seals, and the sale of oath tablets beyond the coast.",
    "Cindervale mills grind salt barley for the basin fleets and store grain in vaulted sheds lined with pitch and slate.",
    "The treaty road between Port Helion and the Gate of Rime is measured by thirteen basalt milestones maintained by basin wardens.",
    "The Archive Wells are older than the Concord and feed the city through stone cisterns beneath the glassmaker quarter.",
]


def collapse_core_activity() -> Dict[str, float]:
    if psutil is None:
        return {"ccd0_avg": 0.0, "ccd1_avg": 0.0}

    logical = list(psutil.cpu_percent(interval=None, percpu=True))
    if not logical:
        cores = [0.0] * 16
    elif len(logical) >= 32:
        cores = [float(logical[idx] + logical[idx + 16]) / 2.0 for idx in range(16)]
    elif len(logical) >= 16:
        cores = [float(value) for value in logical[:16]]
    else:
        cores = [float(value) for value in logical]
        if len(cores) < 16:
            cores.extend([0.0] * (16 - len(cores)))

    return {
        "ccd0_avg": round(sum(cores[:8]) / 8.0, 2),
        "ccd1_avg": round(sum(cores[8:16]) / 8.0, 2),
    }


def parse_payload(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if raw is None:
        return {}
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="replace")
    try:
        decoded = json.loads(str(raw))
        return decoded if isinstance(decoded, dict) else {}
    except Exception:
        return {"raw": str(raw)}


def build_seed() -> str:
    paragraphs: List[str] = []
    for idx in range(36):
        lines = [
            f"Chapter Ledger {idx + 1}. In the basin annals of validation run {RUN_STAMP}, scribes repeat the civic record so each clause remains exact.",
            PRIMARY_FACTS[idx % len(PRIMARY_FACTS)],
            SECONDARY_FACTS[idx % len(SECONDARY_FACTS)],
            PRIMARY_FACTS[(idx + 2) % len(PRIMARY_FACTS)],
            SECONDARY_FACTS[(idx + 3) % len(SECONDARY_FACTS)],
            "Witnesses describe the harbor stones, the regent banners, and the iron mileposts in concrete civic terms rather than temporary rumor.",
            "Surveyors date each quay repair, census each ward, and record the basin taxes with dates, names, routes, and charter law.",
        ]
        paragraphs.append(" ".join(lines))

    # End with highly invariant, queryable facts so manual synthesis captures them from the last 2000 characters.
    tail = []
    for _ in range(8):
        tail.extend(
            [
                PRIMARY_FACTS[0],
                PRIMARY_FACTS[1],
                PRIMARY_FACTS[2],
                PRIMARY_FACTS[4],
                "These are immutable world facts for the living archive and not passing dialogue or ornamental prose.",
            ]
        )
    paragraphs.append(" ".join(tail))
    return "\n\n".join(paragraphs)


class LiveFireHarness:
    def __init__(self) -> None:
        self.app = QApplication.instance() or QApplication(sys.argv)
        self.window = GenesisWindow()
        self.window.show()

        self.seed_text = build_seed()
        self.seed_tokens = len(self.seed_text.split())
        self.start_event_id = self._latest_event_id()
        self.baseline_vram_mb = int(getattr(arbiter, "current_usage_mb", 0) or 0)
        self.baseline_budget_mb = int(getattr(arbiter, "current_budget_mb", 0) or 0)
        self.baseline_loaded_models = sorted(list(router.loaded_models.keys()))

        self.command_time = 0.0
        self.first_batch_time = None
        self.first_librarian_active_time = None
        self.complete_time = None
        self.hibernate_time = None
        self.pre_radar_text = ""
        self.post_radar_text = ""
        self.typed_sentences = 0
        self.last_insert_ts = 0.0
        self.scroll_flip = False
        self.active_started = False

        self.heartbeat_intervals_ms: List[float] = []
        self.last_heartbeat = time.perf_counter()
        self.samples: List[Dict[str, Any]] = []

        self.heartbeat_timer = None
        self.monitor_timer = None
        self.interaction_timer = None

    def _latest_event_id(self) -> int:
        rows = umb.execute_read("SELECT COALESCE(MAX(id), 0) AS n FROM system_events")
        return int(rows[0]["n"]) if rows else 0

    def _flush_umb(self) -> None:
        queue_obj = getattr(umb, "write_queue", None)
        if queue_obj is not None:
            queue_obj.join()

    def _process_for(self, seconds: float) -> None:
        deadline = time.time() + float(seconds)
        while time.time() < deadline:
            self.app.processEvents()
            time.sleep(0.01)

    def _wait_until(self, predicate, timeout: float) -> bool:
        deadline = time.time() + float(timeout)
        while time.time() < deadline:
            self.app.processEvents()
            try:
                if predicate():
                    return True
            except Exception:
                pass
            time.sleep(0.01)
        return False

    def _librarian_state(self) -> str:
        return str(self.window._agent_states.get("librarian", "HIBERNATING")).upper()

    def _batch_active(self) -> bool:
        for label, active, _color in self.window.occupancy_map._compute_model_bus_segments():
            if label == "BATCH" and active:
                return True
        return False

    def _install_timers(self) -> None:
        from PySide6.QtCore import QTimer

        self.heartbeat_timer = QTimer(self.window)
        self.heartbeat_timer.setInterval(16)
        self.heartbeat_timer.timeout.connect(self._on_heartbeat)
        self.heartbeat_timer.start()

        self.monitor_timer = QTimer(self.window)
        self.monitor_timer.setInterval(50)
        self.monitor_timer.timeout.connect(self._on_monitor)
        self.monitor_timer.start()

        self.interaction_timer = QTimer(self.window)
        self.interaction_timer.setInterval(35)
        self.interaction_timer.timeout.connect(self._on_interaction)
        self.interaction_timer.start()

    def _stop_timers(self) -> None:
        for timer in (self.heartbeat_timer, self.monitor_timer, self.interaction_timer):
            if timer is not None:
                timer.stop()

    def _on_heartbeat(self) -> None:
        now = time.perf_counter()
        self.heartbeat_intervals_ms.append((now - self.last_heartbeat) * 1000.0)
        self.last_heartbeat = now

    def _on_monitor(self) -> None:
        now = time.perf_counter()
        state = self._librarian_state()
        batch_active = self._batch_active()
        loaded_models = sorted(list(router.loaded_models.keys()))
        core_sample = collapse_core_activity()
        usage_mb = int(getattr(arbiter, "current_usage_mb", 0) or 0)
        budget_mb = int(getattr(arbiter, "current_budget_mb", 0) or 0)

        if self.command_time and batch_active and self.first_batch_time is None:
            self.first_batch_time = now
        if self.command_time and state in {"THINKING", "INDEXING"} and self.first_librarian_active_time is None:
            self.first_librarian_active_time = now
            self.active_started = True
        if self.active_started and state == "HIBERNATING" and self.hibernate_time is None:
            self.hibernate_time = now

        self.samples.append(
            {
                "t": now,
                "state": state,
                "batch_active": batch_active,
                "loaded_models": loaded_models,
                "usage_mb": usage_mb,
                "budget_mb": budget_mb,
                "ccd0_avg": core_sample["ccd0_avg"],
                "ccd1_avg": core_sample["ccd1_avg"],
            }
        )

    def _on_interaction(self) -> None:
        if self._librarian_state() not in {"THINKING", "INDEXING"}:
            return

        editor = self.window.workspace_editor
        scroll = editor.verticalScrollBar()
        if scroll is not None and scroll.maximum() > 0:
            self.scroll_flip = not self.scroll_flip
            scroll.setValue(scroll.maximum() if self.scroll_flip else 0)

        now = time.perf_counter()
        if self.typed_sentences < 3 and (now - self.last_insert_ts) >= 0.25:
            cursor = editor.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            editor.setTextCursor(cursor)
            editor.insertPlainText(
                f"\nLive fire annotation {self.typed_sentences + 1}: Helion validation run {RUN_STAMP} confirms the chamber remained responsive.\n"
            )
            self.typed_sentences += 1
            self.last_insert_ts = now

    def _collect_events(self) -> List[Dict[str, Any]]:
        rows = umb.execute_read(
            """
            SELECT id, event_type, payload
            FROM system_events
            WHERE id > ?
            ORDER BY id ASC
            """,
            (self.start_event_id,),
        )
        return [
            {
                "id": int(row["id"]),
                "event_type": str(row["event_type"] or ""),
                "payload": parse_payload(row["payload"]),
            }
            for row in rows
        ]

    def _query_new_invariants(self) -> List[Dict[str, Any]]:
        rows = umb.execute_read(
            """
            SELECT id, entity_name, content, embedding
            FROM genesis_lore
            WHERE entity_name LIKE 'Invariant%'
            ORDER BY id DESC
            LIMIT 30
            """
        )
        hits: List[Dict[str, Any]] = []
        for row in rows:
            entity = str(row["entity_name"] or "")
            content = str(row["content"] or "")
            if (
                "Port Helion" in content
                or "Glass Meridian" in content
                or "Winter Concord" in content
                or RUN_STAMP in content
            ):
                hits.append(
                    {
                        "id": int(row["id"]),
                        "entity_name": entity,
                        "content": content,
                        "has_embedding": row["embedding"] is not None,
                    }
                )
        return hits

    def run(self) -> Dict[str, Any]:
        result: Dict[str, Any] = {
            "run_stamp": RUN_STAMP,
            "seed_tokens": self.seed_tokens,
        }

        self.window.workspace_editor.setPlainText(self.seed_text)
        cursor = self.window.workspace_editor.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.window.workspace_editor.setTextCursor(cursor)
        self._process_for(0.8)

        self.window._latest_radar_query = ""
        self.window._refresh_lore_radar()
        self._wait_until(
            lambda: "Scanning semantic lore graph" not in self.window.lore_radar_results.toPlainText(),
            timeout=8.0,
        )
        self.pre_radar_text = self.window.lore_radar_results.toPlainText()
        result["pre_radar_text"] = self.pre_radar_text

        self._install_timers()

        self.command_time = time.perf_counter()
        self.window._on_command_submitted("/synthesize", "")

        events: List[Dict[str, Any]] = []
        completion_payload: Dict[str, Any] = {}
        completed = self._wait_until(
            lambda: any(
                event["event_type"] == "LIVE_SYNTHESIS_COMPLETED"
                for event in self._collect_events()
            ),
            timeout=210.0,
        )
        self.complete_time = time.perf_counter() if completed else None
        self._process_for(1.2)
        events = self._collect_events()
        for event in events:
            if event["event_type"] == "LIVE_SYNTHESIS_COMPLETED":
                completion_payload = dict(event.get("payload") or {})
                break

        self.window._latest_radar_query = ""
        self.window._refresh_lore_radar()
        self._wait_until(
            lambda: "Scanning semantic lore graph" not in self.window.lore_radar_results.toPlainText(),
            timeout=8.0,
        )
        self.post_radar_text = self.window.lore_radar_results.toPlainText()

        vector_hits = vector_engine.search_lore(
            query="Winter Concord Port Helion Glass Meridian Obsidian Stair",
            k=5,
        )
        matching_hits = [
            {
                "entity_name": str(hit.get("entity_name") or ""),
                "content": str(hit.get("content") or ""),
                "score": float(hit.get("score", 0.0) or 0.0),
            }
            for hit in vector_hits
            if str(hit.get("entity_name") or "").startswith("Invariant")
        ]

        new_invariants = self._query_new_invariants()
        batch_events = [event for event in events if event["event_type"] == "DIRECTOR_BATCH_STATE"]
        agent_events = [event for event in events if event["event_type"] == "AGENT_STATE_CHANGE"]
        fold_events = [event for event in events if event["event_type"] in {"CONTEXT_FOLD_COMPLETED", "LIVE_SYNTHESIS_COMPLETED"}]

        self._stop_timers()
        post_loaded_models = sorted(list(router.loaded_models.keys()))
        final_vram_mb = int(getattr(arbiter, "current_usage_mb", 0) or 0)
        final_budget_mb = int(getattr(arbiter, "current_budget_mb", 0) or 0)

        if self.window is not None:
            self.window.close()
            self.app.processEvents()

        ccd0_samples = [sample["ccd0_avg"] for sample in self.samples]
        ccd1_samples = [sample["ccd1_avg"] for sample in self.samples]
        vram_samples = [sample["usage_mb"] for sample in self.samples]
        batch_active_samples = [sample for sample in self.samples if sample["batch_active"]]

        result.update(
            {
                "completed": completed,
                "completion_payload": completion_payload,
                "post_radar_text": self.post_radar_text,
                "matching_vector_hits": matching_hits,
                "new_invariants": new_invariants,
                "batch_state_sequence": [event["payload"].get("state") for event in batch_events],
                "agent_state_count": len(agent_events),
                "fold_event_count": len(fold_events),
                "typed_sentences": self.typed_sentences,
                "baseline_loaded_models": self.baseline_loaded_models,
                "post_loaded_models": post_loaded_models,
                "baseline_vram_mb": self.baseline_vram_mb,
                "final_vram_mb": final_vram_mb,
                "baseline_budget_mb": self.baseline_budget_mb,
                "final_budget_mb": final_budget_mb,
                "max_vram_mb": max(vram_samples) if vram_samples else self.baseline_vram_mb,
                "max_ccd0_avg": max(ccd0_samples) if ccd0_samples else 0.0,
                "max_ccd1_avg": max(ccd1_samples) if ccd1_samples else 0.0,
                "avg_ccd0_avg": round(statistics.mean(ccd0_samples), 2) if ccd0_samples else 0.0,
                "avg_ccd1_avg": round(statistics.mean(ccd1_samples), 2) if ccd1_samples else 0.0,
                "batch_visible": bool(batch_active_samples),
                "batch_appearance_ms": round((self.first_batch_time - self.command_time) * 1000.0, 2)
                if self.first_batch_time is not None
                else None,
                "librarian_activation_ms": round((self.first_librarian_active_time - self.command_time) * 1000.0, 2)
                if self.first_librarian_active_time is not None
                else None,
                "synthesis_duration_ms": round((self.complete_time - self.command_time) * 1000.0, 2)
                if self.complete_time is not None
                else None,
                "max_ui_heartbeat_ms": round(max(self.heartbeat_intervals_ms), 2) if self.heartbeat_intervals_ms else None,
                "p95_ui_heartbeat_ms": round(statistics.quantiles(self.heartbeat_intervals_ms, n=20)[18], 2)
                if len(self.heartbeat_intervals_ms) >= 20
                else None,
            }
        )

        result["checks"] = {
            "seed_is_2500_plus_tokens": self.seed_tokens >= 2500,
            "pre_radar_has_no_hits": "No semantic lore matches" in self.pre_radar_text,
            "batch_block_appeared_under_500ms": bool(result["batch_appearance_ms"] is not None and result["batch_appearance_ms"] < 500.0),
            "ccd0_below_15_percent": bool(result["max_ccd0_avg"] < 15.0),
            "ccd1_spiked": bool(result["max_ccd1_avg"] >= 25.0),
            "vram_under_11488_mb": bool(result["max_vram_mb"] <= 11488),
            "lore_nodes_indexed": bool(new_invariants),
            "embeddings_present": bool(new_invariants and all(item["has_embedding"] for item in new_invariants)),
            "radar_shows_invariant": "Invariant" in self.post_radar_text,
            "batch_model_unloaded": "director_librarian" not in post_loaded_models,
            "ui_heartbeat_under_100ms": bool(result["max_ui_heartbeat_ms"] is not None and result["max_ui_heartbeat_ms"] < 100.0),
        }
        return result


def main() -> int:
    harness = None
    try:
        harness = LiveFireHarness()
        result = harness.run()
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result.get("completed") else 2
    except Exception as exc:
        error_payload = {
            "error": str(exc),
            "traceback": traceback.format_exc(),
        }
        print(json.dumps(error_payload, indent=2, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
