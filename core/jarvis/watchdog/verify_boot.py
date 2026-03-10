import time
import logging
from core.jarvis.glm.inference_router import router
from core.jarvis.glm.vram_arbiter import glm
from core.jarvis.umb.umb_daemon import umb
from core.jarvis.chronos.elysium_heartbeat import heartbeat

# Clinical logging for the test sequence
logging.basicConfig(level=logging.INFO, format='[%(asctime)s] [INTEGRATION-TEST] %(message)s')
logger = logging.getLogger("System_Test")

def execute_full_diagnostic():
    logger.info("INITIATING V4 ARCHITECTURE SYSTEM DIAGNOSTIC...")
    logger.info("Target Hardware: Ryzen 9 9950X | RTX 5070 (12GB) | 64GB RAM")
    print("-" * 60)

    # 1. Ignite the Biological Clock
    logger.info("PHASE 1: Igniting Chronos Heartbeat...")
    heartbeat.start()
    time.sleep(1) # Let the background thread spin up
    
    # Inject a stimulus to force a UMB database write
    heartbeat.inject_stimulus(valence_shift=0.2, arousal_shift=0.3, source="diagnostic_test")
    time.sleep(1) # Allow UMB queue to process

    # 2. Test VRAM Shield - Baseline Load
    logger.info("PHASE 2: Allocating Primary Elysium Core...")
    router.load_model("elysium_core") # Should request 6144MB and SUCCEED

    # 3. Test VRAM Shield - Stress Fracture (OOM Prevention)
    logger.info("PHASE 3: Attempting to force a WDDM Thrash Event...")
    logger.info("Attempting to load Genesis Vision (FLUX.1 - 6000MB)...")
    success = router.load_model("genesis_vision") 
    if not success:
        logger.info("SUCCESS: GLM successfully blocked the VRAM overallocation. WDDM thrash prevented.")
    else:
        logger.error("CRITICAL FAILURE: GLM allowed VRAM budget breach!")

    # 4. Test CPU Routing Mandate
    logger.info("PHASE 4: Allocating Realtime Transcription...")
    router.load_model("transcription") # Should route to Ryzen 9950X (0MB VRAM) and SUCCEED

    # 5. Verify UMB Integrity
    logger.info("PHASE 5: Verifying Universal Memory Bus Integrity...")
    results = umb.execute_read("SELECT timestamp, module, payload FROM cognitive_state ORDER BY id DESC LIMIT 1")
    if results:
        logger.info(f"UMB Read Successful. Latest state: {results[0][2]}")
    else:
        logger.error("UMB Read Failed. Database empty or locked.")

    print("-" * 60)
    logger.info("DIAGNOSTIC COMPLETE. INITIATING TEARDOWN.")
    
    # Teardown Sequence
    router.unload_model("elysium_core")
    router.unload_model("transcription")
    if success: # Just in case it failed the test and loaded it
        router.unload_model("genesis_vision")
        
    heartbeat.stop()
    umb.shutdown()
    logger.info("System gracefully spun down. All resources released.")

if __name__ == "__main__":
    execute_full_diagnostic()