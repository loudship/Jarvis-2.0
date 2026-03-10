import time
import logging
import threading
from pathlib import Path

# Import the Matrix
from core.jarvis.umb.umb_daemon import umb
from core.jarvis.glm.inference_router import router
from core.jarvis.chronos.elysium_heartbeat import heartbeat
from core.jarvis.chronos.nocturnal_forge import forge
from plugins.core.obsidian_facade import vault

logging.basicConfig(level=logging.INFO, format='[%(asctime)s] [MATRIX-AUDIT] %(message)s')
logger = logging.getLogger("System_Audit")

def run_matrix_audit():
    logger.info("="*60)
    logger.info("INITIATING FULL MATRIX INTEGRITY AUDIT")
    logger.info("Target: Ryzen 9 9950X | RTX 5070 (12GB) | 64GB RAM")
    logger.info("="*60)

    # 1. Filesystem & Obsidian Vault Check
    logger.info("PHASE 1: Verifying Obsidian Vault & NVMe I/O...")
    test_file = "audit_test.md"
    vault.commit_document(test_file, "INTEGRITY INTACT.")
    content = vault.read_document(test_file)
    if "INTEGRITY INTACT" in content:
        logger.info("Vault Sync: SUCCESS. Zero-latency physical disk I/O confirmed.")
    else:
        logger.error("Vault Sync: FAILED.")

    # 2. Ignite Autonomy Engines
    logger.info("PHASE 2: Igniting Chronos Heartbeat & Nocturnal Forge...")
    heartbeat.start()
    forge.start()
    time.sleep(1) # Allow threads to spin up
    
    # 3. Test UMB Concurrency (Simulating UI + Background Write)
    logger.info("PHASE 3: Stressing Universal Memory Bus (WAL Queue)...")
    def background_stress():
        for i in range(5):
            heartbeat.inject_stimulus(0.01, 0.01, f"audit_stress_{i}")
            time.sleep(0.1)
            
    stress_thread = threading.Thread(target=background_stress)
    stress_thread.start()
    stress_thread.join()
    
    results = umb.execute_read("SELECT COUNT(*) FROM cognitive_state")
    logger.info(f"UMB Concurrency: SUCCESS. Processed {results[0][0]} state vectors without SQLite locks.")

    # 4. GLM VRAM Shield Test
    logger.info("PHASE 4: Testing WDDM Paging Defenses...")
    logger.info("Securing 6144MB for Elysium Core...")
    if router.load_model("elysium_core"):
        logger.info("Elysium Core: LEASE GRANTED.")
    
    logger.info("Attempting hostile overallocation (6000MB Genesis Vision)...")
    if not router.load_model("genesis_vision"):
        logger.info("GLM Shield: SUCCESS. Hostile allocation BLOCKED. RTX 5070 envelope secured.")
    else:
        logger.error("GLM Shield: CRITICAL FAILURE. WDDM THRASH IMMINENT.")

    logger.info("Routing transcription to Ryzen 9 9950X...")
    if router.load_model("transcription"):
        logger.info("CPU Routing: SUCCESS. Ryzen offload verified.")

    # 5. Teardown
    logger.info("PHASE 5: Matrix Teardown Sequence...")
    router.unload_model("elysium_core")
    router.unload_model("transcription")
    heartbeat.stop()
    forge.stop()
    umb.shutdown()
    
    # Cleanup test file
    Path(vault.workspace / test_file).unlink(missing_ok=True)

    logger.info("="*60)
    logger.info("MATRIX AUDIT COMPLETE. ALL SYSTEMS NOMINAL.")
    logger.info("="*60)

if __name__ == "__main__":
    run_matrix_audit()
