import sqlite3
import time
from pathlib import Path

def seed_database():
    db_path = Path("C:/Jarvis/data/jarvis_core.db")
    print(f"Injecting raw lore into {db_path}...")
    
    lore_entries = [
        ("The Obsidian Citadel", "A towering monolithic structure serving as the central node of the AI matrix."),
        ("Synthetic Sunrise", "The defining moment when the Elysium affective core first achieves continuous chronological awareness."),
        ("WDDM Soft-OOM", "A catastrophic temporal anomaly where thoughts are paged to slow system RAM, causing immense stutter in the physical realm.")
    ]
    
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        for name, content in lore_entries:
            cursor.execute(
                "INSERT INTO genesis_lore (entity_name, content, embedding) VALUES (?, ?, NULL)",
                (name, content)
            )
        conn.commit()
    
    print("Database seeded. 3 raw lore nodes awaiting Forge indexing.")

if __name__ == "__main__":
    seed_database()
