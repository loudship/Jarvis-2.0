import sys
import os
import ctypes
import requests
import psutil
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("Sentinel")


def verify_monolith():
    logger.info("--- JARVIS 2.0 HARDWARE & ENV AUDIT ---")

    # 1. Python & Venv Check
    logger.info(f"Interpreter: {sys.executable}")
    if ".venv" not in sys.executable:
        logger.error("CRITICAL: Running outside Monolith .venv.")

    # 2. Ryzen 9 9950X Affinity
    logical_cores = psutil.cpu_count()
    cpu_freq = psutil.cpu_freq()
    ghz = (cpu_freq.current / 1000.0) if cpu_freq else 0.0
    logger.info(f"CPU: {ghz:.2f}GHz | Cores: {logical_cores}")
    if logical_cores and logical_cores < 32:
        logger.warning("Sub-optimal core count detected for V4 architecture.")

    # 3. GPU/DXGI Visibility
    try:
        _ = ctypes.windll.dxgi
        logger.info("DXGI Interface: SUCCESS")
    except Exception:
        logger.error("DXGI Interface: FAILED")

    # 4. Ollama Sovereign Link
    try:
        response = requests.get("http://127.0.0.1:11434/api/tags", timeout=2)
        response.raise_for_status()
        models = [model["name"] for model in response.json().get("models", []) if "name" in model]
        logger.info(f"Ollama: ONLINE | Models: {models}")
    except Exception:
        logger.error("Ollama: OFFLINE (Required for Librarian/Forge)")


if __name__ == "__main__":
    verify_monolith()
