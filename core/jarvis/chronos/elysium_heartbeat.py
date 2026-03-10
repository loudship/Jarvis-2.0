import time
import json
import logging
import threading
from typing import Dict, Any
from core.jarvis.os_bridge.affinity_manager import affinity
from core.jarvis.umb.umb_daemon import umb

# Clinical, low-overhead logging
logging.basicConfig(level=logging.INFO, format='[%(asctime)s] [CHRONOS-HEARTBEAT] %(message)s')
logger = logging.getLogger("Chronos_Heartbeat")

class ElysiumHeartbeat:
    """
    V4 Cognitive Continuity Engine.
    Runs an asynchronous tick to calculate emotional decay and environmental context,
    committing state to the UMB without interrupting realtime inference lanes.
    """
    def __init__(self, tick_interval_seconds: int = 60):
        self.tick_interval = tick_interval_seconds
        self._active = False
        self.worker_thread = None
        
        # Baseline V4 Affective Matrix
        self.current_state = {
            "arousal": 0.5,     # 0.0 (Lethargic) to 1.0 (Highly active)
            "valence": 0.5,     # 0.0 (Negative) to 1.0 (Positive)
            "focus_target": "idle",
            "memory_load_pressure": 0.0
        }

    def start(self):
        """Ignites the autonomous heartbeat."""
        if self._active:
            return
        self._active = True
        # Explicitly spawning as a daemon thread to yield to MMCSS-protected audio/haptic lanes
        self.worker_thread = threading.Thread(
            target=self._lifecycle_loop, 
            daemon=True, 
            name="Elysium_Chronos_Tick"
        )
        self.worker_thread.start()
        logger.info(f"Heartbeat online. Tick interval: {self.tick_interval}s. UMB linked.")

    def stop(self):
        """Gracefully suspends the heartbeat."""
        self._active = False
        if self.worker_thread:
            self.worker_thread.join(timeout=2.0)
        logger.info("Heartbeat suspended.")

    def _lifecycle_loop(self):
        """The continuous physical passage of time for the AI."""
        affinity.enforce_thread_realtime()
        while self._active:
            self._apply_temporal_decay()
            self._commit_state_to_umb()
            
            # Sleep aggressively to preserve Ryzen cycles for the Inference Router
            time.sleep(self.tick_interval)

    def _apply_temporal_decay(self):
        """
        Simulates the passage of time. 
        Arousal naturally decays toward baseline (0.5) if no external stimuli are received.
        """
        decay_rate = 0.05
        baseline = 0.5
        
        if self.current_state["arousal"] > baseline:
            self.current_state["arousal"] = max(baseline, self.current_state["arousal"] - decay_rate)
        elif self.current_state["arousal"] < baseline:
            self.current_state["arousal"] = min(baseline, self.current_state["arousal"] + decay_rate)

    def inject_stimulus(self, valence_shift: float, arousal_shift: float, source: str):
        """
        External modules (like the UI or Genesis indexer) call this to alter the AI's state.
        """
        self.current_state["valence"] = max(0.0, min(1.0, self.current_state["valence"] + valence_shift))
        self.current_state["arousal"] = max(0.0, min(1.0, self.current_state["arousal"] + arousal_shift))
        self.current_state["focus_target"] = source
        logger.debug(f"Stimulus received from {source}. State updated.")
        # Force an immediate off-cycle commit on major shifts
        self._commit_state_to_umb()

    def _commit_state_to_umb(self):
        """
        Serializes the affective vector and offloads it to the Universal Memory Bus queue.
        Zero blocking on the main thread.
        """
        query = """
            INSERT INTO cognitive_state (timestamp, module, payload) 
            VALUES (?, ?, ?)
        """
        payload = json.dumps(self.current_state)
        params = (time.time(), "elysium_chronos", payload)
        
        # Fire and forget to the UMB
        umb.commit_async(query, params)

# Global instantiated heartbeat for the orchestrator to import
heartbeat = ElysiumHeartbeat()



