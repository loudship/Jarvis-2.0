import sys
import os
import subprocess
from pathlib import Path

# Force the Monolith Root into the system path
ROOT = str(Path(__file__).parent.absolute())
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

def bootstrap():
    """
    Initializes the Jarvis 2.0 Environment.
    Validates physical laws (VRAM/CPU) before launching the UI.
    """
    print("="*60)
    print("JARVIS 2.0 : APEX SOVEREIGN MATRIX - INITIALIZING")
    print("="*60)

    # 1. Path Verification
    os.environ["PYTHONPATH"] = ROOT
    
    # 2. Hardware Integrity Check (Verify Boot)
    print(f"[BOOT] Validating Hardware Envelope...")
    try:
        # Running the diagnostic we just passed in Step 1
        subprocess.run(
            [sys.executable, "-m", "core.jarvis.watchdog.verify_boot"],
            check=True
        )
    except subprocess.CalledProcessError:
        print("\n[CRITICAL] Hardware Validation Failed. See GLM logs.")
        sys.exit(1)

    # 3. Ignite Autonomy Engines
    print("\n[BOOT] Igniting Autonomy Engines...")
    from core.jarvis.chronos.elysium_heartbeat import heartbeat
    from core.jarvis.chronos.nocturnal_forge import forge
    
    heartbeat.start()
    forge.start()

    # 4. Launch the Genesis Writer's Chamber
    print("\n[BOOT] Launching Genesis UI...")
    try:
        from core.jarvis.ui.genesis.main_window import boot_ui
        boot_ui()
    except Exception as e:
        print(f"[CRITICAL] UI Launch Failed: {e}")
    finally:
        # Graceful teardown on UI close
        heartbeat.stop()
        forge.stop()

if __name__ == "__main__":
    bootstrap()
