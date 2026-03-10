import json
import logging
import requests
from PyQt6.QtCore import QThread, pyqtSignal
from core.jarvis.glm.inference_router import router
from core.jarvis.umb.umb_daemon import umb # NEW: Import the UMB for Lore Retrieval

logger = logging.getLogger("LLM_Worker")

class LLMStreamWorker(QThread):
    """
    RAG-Enabled Local Inference Thread.
    Retrieves local lore from the UMB and dynamically injects it into the LLM context
    while strictly respecting the RTX 5070 VRAM leases.
    """
    token_received = pyqtSignal(str)
    generation_complete = pyqtSignal()
    error_occurred = pyqtSignal(str)

    def __init__(self, prompt: str, model_id: str = "elysium_core"):
        super().__init__()
        self.user_prompt = prompt
        self.model_key = model_id
        self.ollama_tag = "qwen2.5:32b" # Local LLM target

    def _retrieve_lore_context(self) -> str:
        """
        Fast keyword/context retrieval from the UMB database.
        In a full vector implementation, this maps to sqlite-vec embeddings.
        """
        logger.info("Querying UMB for relevant lore context...")
        
        # Extract simplistic keywords from the prompt to find matching lore
        words = self.user_prompt.lower().replace("?", "").replace(".", "").split()
        context_blocks = []
        
        # A clinical, offline SQL search against the Genesis Lore we seeded earlier
        for word in words:
            if len(word) < 4: continue # Skip stop words
            query = "SELECT entity_name, content FROM genesis_lore WHERE LOWER(entity_name) LIKE ? OR LOWER(content) LIKE ? LIMIT 2"
            results = umb.execute_read(query, (f"%{word}%", f"%{word}%"))
            
            for name, content in results:
                block = f"[{name}]: {content}"
                if block not in context_blocks:
                    context_blocks.append(block)
        
        if not context_blocks:
            return "No specific lore retrieved."
            
        return "\n".join(context_blocks)

    def run(self):
        # 1. Enforce the VRAM Shield
        has_lease = router.load_model(self.model_key)
        if not has_lease:
            self.error_occurred.emit("\n[SYSTEM FAULT: GLM DENIED VRAM LEASE. WDDM THRASH PREVENTED.]\n")
            return

        # 2. RAG Context Assembly
        retrieved_lore = self._retrieve_lore_context()
        if retrieved_lore != "No specific lore retrieved.":
            logger.info(f"RAG Bridge Active. Injected {len(retrieved_lore)} bytes of local lore.")
            self.token_received.emit(f"\n[SYSTEM: Retrieved Local Context -> {retrieved_lore[:50]}...]\n")

        system_prompt = (
            "You are Jarvis, the V4 Sovereign Matrix. You are an expert computational novelist and worldbuilder.\n"
            "Use the following retrieved project lore to answer the user's query accurately. "
            "Do NOT invent lore that contradicts this context.\n\n"
            f"=== RETRIEVED LORE ===\n{retrieved_lore}\n======================\n"
        )

        # 3. Execute Local Streaming Inference
        try:
            url = "http://127.0.0.1:11434/api/generate"
            payload = {
                "model": self.ollama_tag,
                "prompt": f"<|im_start|>system\n{system_prompt}<|im_end|>\n<|im_start|>user\n{self.user_prompt}<|im_end|>\n<|im_start|>assistant\n",
                "stream": True,
                "options": {
                    "num_ctx": 8192,
                    "num_gpu": 99 # Force RTX 5070
                }
            }

            with requests.post(url, json=payload, stream=True, timeout=10) as response:
                response.raise_for_status()
                for line in response.iter_lines():
                    if line:
                        chunk = json.loads(line)
                        if "response" in chunk:
                            self.token_received.emit(chunk["response"])
                            
        except requests.exceptions.ConnectionError:
            self.error_occurred.emit("\n[SYSTEM FAULT: OLLAMA UNREACHABLE ON PORT 11434]\n")
        except Exception as e:
            self.error_occurred.emit(f"\n[INFERENCE EXCEPTION: {str(e)}]\n")
        finally:
            self.generation_complete.emit()
