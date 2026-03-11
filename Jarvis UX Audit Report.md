# Jarvis UX Audit Report

Audit completed: March 10, 2026
Workspace: `C:\Jarvis`

## Executive Summary
Jarvis 2.0 received a combined UX and systems audit focused on live-fire pipeline behavior, Lore boot semantics, node interactivity, CCD1 affinity discipline, and GPU safety under the current InferenceRouter + watchdog architecture.

The low-hanging issues identified during the audit were fixed immediately:
- Lore services no longer boot as an import-time side effect.
- Child node failures now preserve traceback and exit-code detail instead of collapsing into a generic missing-result failure.
- The Matrix UI now exposes explicit pipeline stop controls.
- Running nodes now render a lightweight pulse state instead of only a static status badge.
- The plugin system now exports typed config schema for inspector-driven node controls.
- The InferenceRouter now enforces an 11.4 GB functional VRAM guard before loading new GPU residency.

Verification passed after the changes. The current regression suite completed successfully with `Ran 40 tests in 4.603s` and `OK` as captured in `C:\Jarvis\test_output.txt`.

## Verified Passes
### Lore boot semantics
Current behavior: Lore services now start through an explicit, idempotent `ensure_lore_services_started()` path instead of starting during `umb_daemon.py` import.

User impact: Project boot remains automatic, but secondary imports and tooling no longer double-start watcher, vector, and embedding services.

Code location: `C:\Jarvis\core\jarvis\umb\umb_daemon.py`, `C:\Jarvis\core\jarvis\ui\matrix\app.py`, `C:\Jarvis\core\jarvis\ui\main_window.py`

### Live-fire traceback visibility
Current behavior: `dag_runner.py` now preserves worker traceback text, process exit code, and failure kind when a child node fails or exits without a result payload.

User impact: Hidden tracebacks are now surfaced into pipeline diagnostics instead of disappearing behind a generic orchestration error.

Code location: `C:\Jarvis\core\jarvis\orchestrator\dag_runner.py`

### Runaway pipeline stop affordance
Current behavior: The Matrix surface now includes a `Stop Pipeline` control in both the main window and canvas toolbar, and `/pipeline_cancel` is wired through the command orchestrator.

User impact: The user can actively recover control from a hung or runaway pipeline from the UI instead of waiting for a timeout.

Code location: `C:\Jarvis\core\jarvis\ui\main_window.py`, `C:\Jarvis\core\jarvis\ui\matrix\canvas.py`, `C:\Jarvis\core\jarvis\orchestrator\command_orchestrator.py`

### Execution pulse state
Current behavior: Running nodes now animate with a lightweight pulse in the graphics layer while preserving the static state pill for completed, failed, and idle states.

User impact: Execution state is visually legible on the canvas without implying that node-status signals were dropped.

Code location: `C:\Jarvis\core\jarvis\ui\matrix\graphics.py`

### Edge-release background handling
Current behavior: Releasing a wire over the background cleanly cancels the preview path, while releasing over a valid input anchor completes the edge.

User impact: The canvas no longer feels sticky or ambiguous during failed wire drops.

Code location: `C:\Jarvis\core\jarvis\ui\matrix\graphics.py`

### CCD1 affinity discipline
Current behavior: The EmbeddingRouter worker explicitly calls `pin_current_thread_to_ccd1_background()` and now emits a warning if a future execution path runs without confirmed CCD1 affinity. Digestor remains a helper invoked inside that worker path.

User impact: Lore ingestion stays off CCD0 today, and future drift away from the CCD1 wall becomes visible in logs.

Code location: `C:\Jarvis\core\jarvis\umb\embedding_router.py`, `C:\Jarvis\core\jarvis\umb\digestor.py`, `C:\Jarvis\core\jarvis\os_bridge\affinity_manager.py`

### VRAM safety guard
Current behavior: The WDDM watchdog remains attached to the InferenceRouter trim path, and the router now rejects new GPU residency if projected usage would exceed the 11.4 GB functional threshold.

User impact: Queued prompt bursts are less likely to drive the 5070 into WDDM shared-memory thrash before the trim callback can react.

Code location: `C:\Jarvis\core\jarvis\glm\inference_router.py`, `C:\Jarvis\core\jarvis\glm\wddm_watchdog.py`

## Critical Gaps
### Librarian retrieval is not yet a single shared semantic service
Current behavior: The Librarian plugin now supports `semantic`, `sql`, and `hybrid` retrieval modes and can call `vector_engine.search_lore(...)`, but that happens inside the node worker process. LoreWatcher ingestion and the canonical VectorEngine worker remain owned by the UMB process.

User impact: `faiss_lock` and the VectorEngine worker queue correctly protect the shared in-process engine, but the active Librarian path is not yet a single shared retrieval authority across watcher writes and node execution. The architecture is safer than the earlier SQL-only state, but still not the final sovereign memory service.

Code location: `C:\Jarvis\core\jarvis\plugins\nodes\librarian.py`, `C:\Jarvis\core\jarvis\umb\vector_engine.py`

Planned remediation: Move Librarian retrieval behind a shared IPC or service boundary backed by the central VectorEngine instance, then re-audit write/search contention against that single authority.

### Omni-Agent knobs are surfaced in UI, but not yet driving a real model generation lane
Current behavior: Omni-Agent now exposes typed `temperature` and `top_k` fields and carries them through execution metadata, but the plugin still returns a structured local synthesis instead of a true llama-backed sampling call.

User impact: The user can set the knobs, but the controls are not yet steering real generation behavior.

Code location: `C:\Jarvis\core\jarvis\plugins\nodes\omni_agent.py`

Planned remediation: Bind the config schema values into the true inference request path so temperature and top-k shape actual token generation.

### Node inspector schema is useful, but still first-generation
Current behavior: The Matrix inspector now supports `bool`, `select`, `int`, `float`, and `text` fields generated from plugin config schema.

User impact: This unlocks the first wave of node knobs and dials, but richer controls such as grouped advanced sections, sliders, multiline prompt editors, validation hints, and per-port conditional config are still missing.

Code location: `C:\Jarvis\core\jarvis\plugins\base.py`, `C:\Jarvis\core\jarvis\ui\matrix\node_catalog.py`, `C:\Jarvis\core\jarvis\ui\matrix\canvas.py`

Planned remediation: Extend the config schema contract and inspector renderer with richer widget types and validation metadata.

### Digestor does not own a dedicated worker thread
Current behavior: Digestor is a helper object, not a service thread. Its CCD1 execution guarantee currently comes from being called inside the EmbeddingRouter worker.

User impact: The current architecture is safe, but a future direct Digestor caller could bypass the CCD1 lane unless it is deliberately guarded.

Code location: `C:\Jarvis\core\jarvis\umb\digestor.py`, `C:\Jarvis\core\jarvis\umb\embedding_router.py`

Planned remediation: Keep Digestor owned by a CCD1 worker or add a stronger explicit lane assertion for any future direct entrypoints.

## Low-Hanging Fixes Applied
### Import-time lore boot removed
Applied in `C:\Jarvis\core\jarvis\umb\umb_daemon.py`.

Result: Lore services now start once through `ensure_lore_services_started()` and can be shut down cleanly without duplicate boot.

### Failure detail preservation added
Applied in `C:\Jarvis\core\jarvis\orchestrator\dag_runner.py`.

Result: Worker traceback text, exit code, and failure type are retained for logging, diagnostics, and audit visibility.

### Stop pipeline affordance added
Applied in `C:\Jarvis\core\jarvis\orchestrator\command_orchestrator.py`, `C:\Jarvis\core\jarvis\ui\main_window.py`, and `C:\Jarvis\core\jarvis\ui\matrix\canvas.py`.

Result: The user can cancel active pipelines from the UI and through `/pipeline_cancel`.

### Running-state pulse added
Applied in `C:\Jarvis\core\jarvis\ui\matrix\graphics.py`.

Result: Executing nodes are visibly active on the canvas.

### Plugin config schema added
Applied in `C:\Jarvis\core\jarvis\plugins\base.py`, `C:\Jarvis\core\jarvis\ui\matrix\node_catalog.py`, `C:\Jarvis\core\jarvis\plugins\nodes\omni_agent.py`, `C:\Jarvis\core\jarvis\plugins\nodes\librarian.py`, and `C:\Jarvis\core\jarvis\plugins\nodes\user_input.py`.

Result: The plugin layer now exports typed UI controls for the first real node inspector.

### VRAM functional threshold guard added
Applied in `C:\Jarvis\core\jarvis\glm\inference_router.py`.

Result: New GPU loads are denied before projected usage exceeds the 11.4 GB functional ceiling.

## Node System: Planned Fixes
1. Move Librarian retrieval to a shared memory-service boundary backed by the authoritative VectorEngine process instead of process-local plugin imports.
2. Wire Omni-Agent config schema values into the true llama-backed generation path so `temperature` and `top_k` affect live inference.
3. Expand the config schema to support richer widget types such as multiline text, slider/range controls, grouped advanced sections, and validation hints.
4. Add per-node execution affordances such as `retry node`, `skip node`, and a focused execution inspector/history panel.
5. Add stronger semantic retrieval controls for Librarian, including explicit hybrid-ranking behavior and clearer UI language around similarity threshold semantics.

## Evidence and Repro Notes
- Regression verification output: `C:\Jarvis\test_output.txt`
- Final suite result: `Ran 40 tests in 4.603s` and `OK`
- New diagnostics now emitted by the system include:
  - `PIPELINE_NODE_FAILURE_DETAIL` for worker traceback and exit-code preservation
  - `INFERENCE_ROUTER_LOAD_DENIED` for functional-threshold VRAM denial
- Lore write/search concurrency note:
  - The shared VectorEngine uses a worker queue plus `faiss_lock`, which protects FAISS lifecycle inside the shared process.
  - The current Librarian plugin is improved, but it is not yet the final shared semantic retrieval path. That architectural gap remains the highest-priority node-system follow-up.
- Live-fire UX note:
  - The canvas running-state pulse is a visual affordance layered on top of the existing node-status flow. The status path was not missing; the affordance was.
- Edge-release note:
  - Releasing over a valid input anchor now snaps correctly.
  - Releasing over the background remains a clean cancel path and is considered correct behavior.
