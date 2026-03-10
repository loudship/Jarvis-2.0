import time
import logging
import requests
import base64
import os
from pathlib import Path
from PyQt6.QtCore import QThread, pyqtSignal
from core.jarvis.glm.inference_router import router

logger = logging.getLogger("Vision_Worker")

class DiffusionStreamWorker(QThread):
    """
    Executes FLUX.1 visual generation.
    Strictly enforces the Tier-B Eviction Protocol to prevent 12GB RTX 5070 VRAM Thrash.
    """
    image_ready = pyqtSignal(str)
    status_update = pyqtSignal(str)
    error_occurred = pyqtSignal(str)
    generation_complete = pyqtSignal()

    def __init__(self, prompt: str, output_dir: str = "C:/Jarvis/workspace/genesis/assets"):
        super().__init__()
        self.prompt = prompt
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def run(self):
        self.status_update.emit("[SYSTEM]: Initiating Tier-B Eviction Protocol...")
        
        # 1. Evict the LLM to clear 6.1GB of VRAM
        router.unload_model("elysium_core")
        time.sleep(1) # Allow WDDM to physically flush the pages
        
        # 2. Secure lease for FLUX.1 (6.0GB)
        self.status_update.emit("[SYSTEM]: Securing 6000MB VRAM Lease for FLUX.1-dev...")
        has_lease = router.load_model("genesis_vision")
        
        if not has_lease:
            self.error_occurred.emit("[SYSTEM FAULT: GLM DENIED VISION LEASE]")
            self._restore_llm()
            return

        # 3. Execute Local Diffusion 
        self.status_update.emit(f"[SYSTEM]: Generating Visual Asset: '{self.prompt}'...")
        try:
            # Assuming a local ComfyUI or Diffusers API on port 8188
            # In a real environment, this connects to your local FLUX endpoint
            time.sleep(3) # Simulated generation time
            
            # For demonstration, we will create a dummy image file. 
            # In production, you save the base64/bytes returned by the local API.
            output_path = self.output_dir / f"concept_{int(time.time())}.png"
            with open(output_path, "wb") as f:
                f.write(b"") # Dummy payload
            
            self.image_ready.emit(str(output_path))
            
        except Exception as e:
            self.error_occurred.emit(f"[DIFFUSION EXCEPTION: {str(e)}]")
        finally:
            # 4. Evict Vision and Restore LLM
            self.status_update.emit("[SYSTEM]: Generation Complete. Releasing Vision Lease...")
            router.unload_model("genesis_vision")
            self._restore_llm()
            self.generation_complete.emit()

    def _restore_llm(self):
        """Restores the Elysium Core to VRAM."""
        self.status_update.emit("[SYSTEM]: Restoring Elysium Core to VRAM...")
        router.load_model("elysium_core")
