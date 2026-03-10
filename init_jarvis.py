import sys
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).parent
sys.path.append(str(ROOT))
os.environ["PYTHONPATH"] = str(ROOT)


def bootstrap():
    print("=" * 60)
    print("JARVIS 2.0 : APEX SOVEREIGN MATRIX - INITIALIZING")
    print("=" * 60)

    print(f"[BOOT] Validating Hardware Envelope...")
    try:
        # Verify the GLM Shield is active
        subprocess.run([sys.executable, "-m", "core.jarvis.watchdog.verify_boot"], check=True)
    except Exception as e:
        print(f"\n[CRITICAL] Hardware Validation Failed: {e}")
        sys.exit(1)

    print("\n[BOOT] Igniting Autonomy Engines...")
    try:
        from core.jarvis.chronos.elysium_heartbeat import heartbeat
        from core.jarvis.chronos.nocturnal_forge import forge

        heartbeat.start()
        forge.start()
    except Exception as e:
        print(f"[ERROR] Engine ignition failed: {e}")

    print("\n[BOOT] Launching Sovereign Shell...")
    try:
        from core.jarvis.interface.jarvis_shell import main as launch_shell

        sys.exit(launch_shell())
    except Exception as e:
        print(f"[CRITICAL] UI Launch Failed: {e}")
    finally:
        # Graceful Resource Reclamation
        try:
            from core.jarvis.chronos.elysium_heartbeat import heartbeat
            from core.jarvis.chronos.nocturnal_forge import forge

            heartbeat.stop()
            forge.stop()
        except Exception:
            pass


if __name__ == "__main__":
    bootstrap()
