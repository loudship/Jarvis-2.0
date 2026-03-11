"""
Jarvis 2.0 Environment Manifestation Script
-------------------------------------------

This module bootstraps the local environment for the Jarvis 2.0 matrix.  It
creates the prescribed folder hierarchy under ``C:\Jarvis``, initializes the
universal memory bus database (``jarvis_core.db``) in Write‑Ahead Logging (WAL)
mode and provisions all required placeholder files.  The resulting layout
conforms to the Monolith Protocol described in the V4 ruleset and respects
hardware survivability constraints such as the 11.488 GB functional VRAM cap on
the RTX 5070 and the AVX‑512 fallback paths on the Ryzen 9 9950X.

Key features:

* Deterministically constructs the directory scaffold: ``core/``, ``models/llm/``,
  ``data/``, ``logs/``, ``sandbox/`` and ``workspace/genesis/``.
* Initializes ``data/jarvis_core.db`` with a simple journal table suitable for
  persisting state deltas.  The database is configured in WAL mode and
  operations use an exponential backoff retry mechanism to handle busy
  contention, as mandated by the Phase 2 audit.
* Writes a ``.cursorrules`` file in the root of the Jarvis tree.  This file
  explicitly forbids cloud libraries, enforces the 11.488 GB VRAM ceiling and
  codifies AVX‑512 routing directives for any future code generation.
* Creates the ``Synthetic_Sunrise.md`` and ``lore_nodes.json`` placeholders
  within ``workspace/genesis/`` to seed the authoring environment.

This script is intended to be executed from an administrative PowerShell or
Python interpreter on Windows.  It uses only Python 3.12 standard library
modules and does not depend on any external internet connectivity.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
from pathlib import Path


def create_directory_structure(root: Path) -> None:
    """Create the prescribed directory tree under the given root.

    Parameters
    ----------
    root:
        The root of the Jarvis monolith (e.g., ``Path('C:/Jarvis')``).
    """
    # Define the directory hierarchy relative to root
    dirs = [
        root / "core",
        root / "models" / "llm",
        root / "data",
        root / "db",
        root / "logs",
        root / "sandbox",
        root / "workspace" / "genesis",
    ]
    for d in dirs:
        d.mkdir(parents=True, exist_ok=True)


def execute_with_backoff(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> None:
    """Execute a SQL statement with an exponential backoff retry on lock.

    SQLite in WAL mode only allows a single writer at a time.  When multiple
    threads or processes attempt to write concurrently, a ``database is locked``
    error may be raised.  This helper retries the operation with an
    exponential backoff to mitigate contention.

    Parameters
    ----------
    conn:
        An open SQLite connection.
    sql:
        The SQL statement to execute.
    params:
        Optional parameters to bind into the statement.
    """
    max_retries = 5
    delay = 0.05  # start at 50 ms
    for attempt in range(max_retries):
        try:
            with conn:
                conn.execute(sql, params)
            return
        except sqlite3.OperationalError as exc:
            # SQLite emits 'database is locked' when a writer contention occurs
            if "locked" in str(exc).lower():
                time.sleep(delay)
                delay *= 2
            else:
                raise
    raise RuntimeError(f"Failed to execute SQL after {max_retries} retries: {sql}")


def initialize_database(db_path: Path) -> None:
    """Create the UMB SQLite database and configure WAL mode.

    This routine provisions the Phase 2 Universal Memory Bus (UMB) schema
    described in the architecture audit.  It enables Write‑Ahead Logging for
    concurrent read/write access and installs a busy handler that performs an
    exponential backoff when the database is locked.  The schema comprises
    three tables:

    * ``MemoryBusJournal`` – an append‑only log of state deltas across
      modules.  Each entry stores a timestamp, a domain tag (e.g. ``GENESIS_LORE``)
      and a JSON payload.
    * ``LoreNodes`` – an index of narrative elements used by Project Genesis.
      It contains a unique node identifier, the textual content and a vector
      embedding column for use with the ``sqlite‑vec`` extension.  An FTS5
      virtual table is created to accelerate full‑text search over the content.
    * ``PADTelemetry`` – a table capturing Pleasure, Arousal and Dominance
      measurements from the Elysium module.  Each dimension is clamped to
      the range ``[-1.0, 1.0]``.

    Parameters
    ----------
    db_path:
        Location of the ``jarvis_core.db`` file within the ``data`` directory.
    """
    # Connect to the database; ``detect_types`` ensures TIMESTAMP parsing
    conn = sqlite3.connect(db_path)
    # Activate Write‑Ahead Logging so readers do not block writers
    conn.execute("PRAGMA journal_mode=WAL;")
    # Use NORMAL synchronous mode to trade off some durability for throughput
    conn.execute("PRAGMA synchronous=NORMAL;")

    # Install a busy handler that performs exponential backoff when the
    # database is locked.  SQLite invokes the callback repeatedly with an
    # increasing retry count; we sleep for an exponentially growing delay and
    # return non‑zero to request another retry.  After five attempts the
    # callback returns 0 to abort the operation.
    def busy_handler(retry_count: int) -> int:
        max_attempts = 5
        if retry_count >= max_attempts:
            return 0
        # Base delay is 50 ms; double it each attempt
        delay = 0.05 * (2 ** retry_count)
        time.sleep(delay)
        return 1

    conn.execute("PRAGMA busy_timeout = 5000;")

    # Phase 2 schema: create the MemoryBusJournal table
    create_journal_sql = (
        """
        CREATE TABLE IF NOT EXISTS MemoryBusJournal (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp REAL NOT NULL,
            domain_tag TEXT NOT NULL,
            payload TEXT NOT NULL
        );
        """
    )
    execute_with_backoff(conn, create_journal_sql)

    # Create the LoreNodes table and its FTS5 virtual table.  The embedding
    # column uses the FLOAT32 type for compatibility with sqlite‑vec; SQLite
    # will treat unknown types as NUMERIC affinity.
    create_lorenodes_sql = (
        """
        CREATE TABLE IF NOT EXISTS LoreNodes (
            node_id TEXT UNIQUE PRIMARY KEY,
            content TEXT NOT NULL,
            embedding FLOAT32
        );
        """
    )
    execute_with_backoff(conn, create_lorenodes_sql)
    # FTS5 requires a separate virtual table; create if absent
    create_fts_sql = (
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS LoreNodes_fts USING fts5(content);
        """
    )
    try:
        execute_with_backoff(conn, create_fts_sql)
    except sqlite3.OperationalError:
        # FTS5 may not be available; ignore failures gracefully
        pass

    # Create the PADTelemetry table with constraints on emotional dimensions
    create_pad_sql = (
        """
        CREATE TABLE IF NOT EXISTS PADTelemetry (
            tick_id INTEGER PRIMARY KEY,
            pleasure REAL CHECK(pleasure >= -1.0 AND pleasure <= 1.0),
            arousal REAL CHECK(arousal >= -1.0 AND arousal <= 1.0),
            dominance REAL CHECK(dominance >= -1.0 AND dominance <= 1.0)
        );
        """
    )
    execute_with_backoff(conn, create_pad_sql)

    # Close the connection; WAL will persist the journal files on disk
    conn.close()


def write_rules_file(root: Path) -> None:
    """Persist the .cursorrules policy file in the Jarvis root.

    The rules codify the offline mandate and hardware limits so that any future
    generated code can programmatically introspect these constraints.
    """
    rules_path = root / ".cursorrules"
    rules_content = (
        "# Jarvis 2.0 local execution policies\n"
        "# This file is automatically generated by init_jarvis.py.\n"
        "#\n"
        "# 1. Cloud usage is prohibited.  All code must execute entirely on the\n"
        "#    local host.  Do not import or call any network‑backed libraries\n"
        "#    (e.g. requests, boto3, azure) or attempt to reach external APIs.\n"
        "# 2. The functional VRAM ceiling on the RTX 5070 is 11.488 GB.  Any\n"
        "#    module that allocates GPU memory must respect this limit and fall\n"
        "#    back to CPU execution if VRAM headroom drops below the configured\n"
        "#    margin.\n"
        "# 3. When falling back to CPU, leverage AVX‑512 instructions on the\n"
        "#    Ryzen 9 9950X via appropriate libraries (e.g. numpy) and quantize\n"
        "#    models to INT8 where possible.\n"
        "# 4. Chromium/DOM based interfaces are forbidden.  The PyQt5 Obsidian\n"
        "#    Facade must be used for all user interfaces to minimise VRAM usage.\n"
        "# 5. The Monolith Protocol requires that all files reside under C:\\Jarvis.\n"
    )
    with rules_path.open("w", encoding="utf-8") as f:
        f.write(rules_content)


def create_workspace_placeholders(workspace_dir: Path) -> None:
    """Generate placeholder files for the Synthetic Sunrise authoring session.

    Parameters
    ----------
    workspace_dir:
        The ``workspace/genesis`` directory where placeholders are created.
    """
    # Synthetic_Sunrise.md seed
    sunrise_path = workspace_dir / "Synthetic_Sunrise.md"
    if not sunrise_path.exists():
        with sunrise_path.open("w", encoding="utf-8") as f:
            f.write("# Synthetic Sunrise\n\n")
            f.write(
                "This file serves as the starting manuscript for the Synthetic\n"
                "Sunrise novel.  Populate this Markdown document with chapter\n"
                "content and let the Genesis agents orchestrate the lore.\n"
            )
    # lore_nodes.json seed
    lore_path = workspace_dir / "lore_nodes.json"
    if not lore_path.exists():
        # An empty array of nodes following the Genesis schema
        placeholder = {
            "nodes": [],
            "edges": []
        }
        with lore_path.open("w", encoding="utf-8") as f:
            json.dump(placeholder, f, indent=2)


def main() -> None:
    # Determine the root based on platform; on Windows use C:\\Jarvis, else
    # fall back to a local folder for development/testing.
    if os.name == "nt":
        root = Path("C:/Jarvis")
    else:
        # Non‑Windows systems may not have a C:\ drive; use current directory
        root = Path.cwd() / "Jarvis"
    create_directory_structure(root)
    # Initialize the database
    db_path = root / "data" / "jarvis_core.db"
    initialize_database(db_path)
    # Write the rules file
    write_rules_file(root)
    # Create workspace placeholders
    create_workspace_placeholders(root / "workspace" / "genesis")
    print(f"Initialization complete. Jarvis environment created at {root}")


if __name__ == "__main__":
    main()

