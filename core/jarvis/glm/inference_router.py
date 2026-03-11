from __future__ import annotations

import gc
import importlib
import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple
from uuid import uuid4

from core.jarvis.glm.contracts import BudgetSnapshot, LeasePriority, LeaseRequest
from core.jarvis.glm.residency_adapters import InferenceRouterResidencyAdapter
from core.jarvis.glm.vram_arbiter import glm as default_glm
from core.jarvis.glm.wddm_watchdog import WDDMWatchdog
from core.jarvis.umb.umb_daemon import umb

try:
    from llama_cpp import Llama  # type: ignore
except Exception:  # pragma: no cover - optional dependency in tests/dev
    Llama = None  # type: ignore[assignment]

logger = logging.getLogger("Inference_Router")

DEFAULT_MODELS_ROOT = Path(r"C:\Jarvis\models\llm")
DEFAULT_HF_MODELS_ROOT = Path(r"C:\Jarvis\models\hf")
DEFAULT_VISION_MODELS_ROOT = Path(r"C:\Jarvis\models\vision")
DEFAULT_FLUX_MODEL_PATH = DEFAULT_HF_MODELS_ROOT / "FLUX.1-dev"
DEFAULT_VISION_MODEL_PATH = DEFAULT_VISION_MODELS_ROOT / "llava.gguf"
DEFAULT_MMPROJ_MODEL_PATH = DEFAULT_VISION_MODELS_ROOT / "mmproj.gguf"
DEFAULT_CONTEXT_WINDOW = 4096
DEFAULT_N_GPU_LAYERS = 44
DEFAULT_N_THREADS = 32
DEFAULT_FLASH_ATTN = True
DEFAULT_SHARED_VRAM_PRESSURE_MB = 500
FUNCTIONAL_VRAM_THRESHOLD_MB = 11488
VALID_ACTIVE_MODEL_TYPES = frozenset({"llm", "vision", "flux", "none"})


@dataclass
class ModelResidency:
    model_key: str
    model_id: str
    backend: str
    model_path: str
    estimated_vram_mb: int
    lease_key: str
    llama_instance: Any | None = None
    target: str = "cpu"
    lane: str = "batch"
    system_prompt_tokens: int = 0
    input_ids: list[int] = field(default_factory=list)
    n_tokens: int = 0
    last_used_at: float = field(default_factory=time.time)
    loaded_at: float = field(default_factory=time.time)
    n_gpu_layers: int = DEFAULT_N_GPU_LAYERS
    n_threads: int = DEFAULT_N_THREADS
    flash_attn: bool = DEFAULT_FLASH_ATTN
    context_window: int = DEFAULT_CONTEXT_WINDOW


def _default_registry(models_root: Path) -> Dict[str, Dict[str, object]]:
    return {
        "elysium_core": {
            "id": "Qwen3.5-35B-A3B-MoE",
            "model_path": str(models_root / "Qwen3.5-35B-A3B-MoE.gguf"),
            "footprint_mb": 6144,
            "lane": "realtime",
            "target": "gpu",
            "backend": "llama_cpp",
            "context_window": DEFAULT_CONTEXT_WINDOW,
        },
        "genesis_vision": {
            "id": "FLUX.1-dev",
            "model_path": str(DEFAULT_FLUX_MODEL_PATH),
            "footprint_mb": 6000,
            "lane": "batch",
            "target": "gpu",
            "backend": "flux_diffusers",
        },
        "vision_vlm": {
            "id": "llava-v1.5-7b",
            "model_path": str(DEFAULT_VISION_MODEL_PATH),
            "mmproj_path": str(DEFAULT_MMPROJ_MODEL_PATH),
            "footprint_mb": 5632,
            "lane": "batch",
            "target": "gpu",
            "backend": "llama_cpp_vision",
            "context_window": DEFAULT_CONTEXT_WINDOW,
        },
        "transcription": {
            "id": "faster-whisper-large-v3-turbo",
            "footprint_mb": 0,
            "lane": "realtime",
            "target": "cpu",
            "backend": "cpu_placeholder",
        },
    }


class InferenceRouter:
    def __init__(
        self,
        registry: Mapping[str, Mapping[str, object]] | None = None,
        lease_manager: Any | None = None,
        watchdog: Any | None = None,
        models_root: str | Path | None = None,
        base_url: str | None = None,
        eviction_deadline_ms: int = 50,
    ):
        self.base_url = str(base_url or "").rstrip("/")
        self.eviction_deadline_ms = int(eviction_deadline_ms)
        self.models_root = Path(models_root) if models_root is not None else DEFAULT_MODELS_ROOT
        self.lease_manager = lease_manager or default_glm
        self.registry: Dict[str, Dict[str, object]] = {
            key: dict(value) for key, value in (registry or _default_registry(self.models_root)).items()
        }
        self.loaded_models: Dict[str, Dict[str, object]] = {}
        self.active_models: Dict[str, str] = {}
        self.default_n_gpu_layers = DEFAULT_N_GPU_LAYERS
        self.default_n_threads = DEFAULT_N_THREADS
        self.default_flash_attn = DEFAULT_FLASH_ATTN
        self.shared_pressure_threshold_mb = DEFAULT_SHARED_VRAM_PRESSURE_MB
        self.functional_vram_threshold_mb = FUNCTIONAL_VRAM_THRESHOLD_MB
        self._lock = threading.RLock()
        self._residencies: Dict[str, ModelResidency] = {}
        self._watchdog = watchdog
        self._active_llama_key = ""
        self._last_trim_at = 0.0
        self._pressure_events = 0
        self.model: Any | None = None
        self._model: Any | None = None
        self._flux_pipeline: Any | None = None
        self._flux_model_key = ""
        self._vision_model: Any | None = None
        self._vision_chat_handler: Any | None = None
        self._vision_model_key = ""
        self.active_model_type = "none"
        self._residency_adapter = InferenceRouterResidencyAdapter(self)

    @staticmethod
    def _supports_true_host_offload(backend: str) -> bool:
        return str(backend or "").strip().lower() == "flux_diffusers"

    def _register_glm_adapter(self, model_key: str) -> None:
        register_fn = getattr(self.lease_manager, "register_adapter", None)
        if callable(register_fn):
            try:
                register_fn(str(model_key), self._residency_adapter)
            except Exception:
                logger.debug("Router: GLM adapter registration failed for %s.", model_key, exc_info=True)

    def _emit_budget_sample(self, sample: BudgetSnapshot) -> None:
        handle_sample = getattr(self.lease_manager, "handle_wddm_sample", None)
        if callable(handle_sample):
            try:
                handle_sample(sample)
            except Exception:
                logger.debug("Router: WDDM sample delivery failed.", exc_info=True)

    def _note_lease_activity(self, model_key: str) -> None:
        touch_fn = getattr(self.lease_manager, "touch_lease", None)
        if callable(touch_fn):
            try:
                touch_fn(str(model_key))
            except Exception:
                logger.debug("Router: lease activity touch failed for %s.", model_key, exc_info=True)

    def _resolve_manifest(
        self,
        model_key_or_id: str,
        lane: Optional[str],
        runtime_overrides: Mapping[str, object] | None = None,
    ) -> Tuple[str, Dict[str, object]]:
        if model_key_or_id in self.registry:
            model_key = model_key_or_id
            manifest = dict(self.registry[model_key])
        else:
            model_key = str(model_key_or_id)
            manifest = {"id": str(model_key_or_id), "footprint_mb": 0, "lane": lane or "batch"}

        if lane:
            manifest["lane"] = lane

        for key, value in dict(runtime_overrides or {}).items():
            if value in (None, ""):
                continue
            if key == "n_ctx":
                manifest["context_window"] = int(value)
                continue
            manifest[str(key)] = value

        model_id = str(manifest.get("id") or model_key)
        target = str(manifest.get("target") or ("gpu" if int(manifest.get("footprint_mb", 0) or 0) > 0 else "cpu"))
        manifest["target"] = target.lower()

        backend = str(manifest.get("backend") or "").strip().lower()
        if not backend:
            if manifest["target"] == "cpu" and int(manifest.get("footprint_mb", 0) or 0) <= 0:
                backend = "cpu_placeholder"
            elif str(manifest.get("model_path") or model_id).lower().endswith(".gguf"):
                backend = "llama_cpp"
            elif int(manifest.get("footprint_mb", 0) or 0) > 0:
                backend = "lease_only"
            else:
                backend = "cpu_placeholder"
        manifest["backend"] = backend

        raw_model_path = str(manifest.get("model_path") or manifest.get("path") or "").strip()
        if not raw_model_path:
            if backend == "llama_cpp":
                raw_model_path = model_id if model_id.lower().endswith(".gguf") else str(self.models_root / f"{model_id}.gguf")
            elif backend == "flux_diffusers":
                raw_model_path = str(DEFAULT_FLUX_MODEL_PATH)
            elif backend == "llama_cpp_vision":
                raw_model_path = str(DEFAULT_VISION_MODEL_PATH)
        manifest["model_path"] = raw_model_path

        if backend == "llama_cpp_vision":
            raw_mmproj_path = str(manifest.get("mmproj_path") or "").strip() or str(DEFAULT_MMPROJ_MODEL_PATH)
            manifest["mmproj_path"] = raw_mmproj_path

        return model_key, manifest

    def _build_llama_kwargs(self, manifest: Mapping[str, object]) -> Dict[str, object]:
        model_path = str(manifest.get("model_path") or "").strip()
        if not model_path:
            raise ValueError("llama_cpp manifests require a local GGUF model_path.")
        return {
            "model_path": model_path,
            "n_gpu_layers": int(manifest.get("n_gpu_layers", self.default_n_gpu_layers) or self.default_n_gpu_layers),
            "n_threads": int(manifest.get("n_threads", self.default_n_threads) or self.default_n_threads),
            "flash_attn": bool(manifest.get("flash_attn", self.default_flash_attn)),
            "n_ctx": int(manifest.get("context_window", manifest.get("n_ctx", DEFAULT_CONTEXT_WINDOW)) or DEFAULT_CONTEXT_WINDOW),
            "use_mmap": bool(manifest.get("use_mmap", True)),
            "use_mlock": bool(manifest.get("use_mlock", True)),
            "verbose": bool(manifest.get("verbose", False)),
        }

    @staticmethod
    def _model_type_for_backend(backend: str) -> str:
        normalized = str(backend or "").strip().lower()
        if normalized == "llama_cpp":
            return "llm"
        if normalized == "llama_cpp_vision":
            return "vision"
        if normalized == "flux_diffusers":
            return "flux"
        return "none"

    @staticmethod
    def _normalize_path(path_like: str | Path) -> str:
        return Path(path_like).expanduser().resolve().as_posix()

    def _empty_torch_cache(self) -> None:
        try:
            torch = importlib.import_module("torch")
            cuda = getattr(torch, "cuda", None)
            if cuda is not None and hasattr(cuda, "empty_cache"):
                cuda.empty_cache()
        except Exception:
            logger.debug("Router: torch.cuda.empty_cache unavailable.", exc_info=True)

    def _backend_ready_locked(self, model_key: str, backend: str) -> bool:
        normalized = str(backend or "").strip().lower()
        if normalized == "llama_cpp":
            residency = self._residencies.get(model_key)
            return residency is not None and residency.llama_instance is not None
        if normalized == "llama_cpp_vision":
            return self._vision_model_key == model_key and self._vision_model is not None and self._vision_chat_handler is not None
        if normalized == "flux_diffusers":
            return self._flux_model_key == model_key and self._flux_pipeline is not None
        return True

    def _refresh_active_model_type_locked(self) -> None:
        if self._flux_pipeline is not None:
            self.active_model_type = "flux"
            return
        if self._vision_model is not None:
            self.active_model_type = "vision"
            return
        if self._current_active_llama_locked() is not None:
            self.active_model_type = "llm"
            return
        self.active_model_type = "none"

    def _public_meta_from_residency(self, residency: ModelResidency) -> Dict[str, object]:
        return {
            "model_id": residency.model_id,
            "model_path": residency.model_path,
            "footprint_mb": residency.estimated_vram_mb,
            "lane": residency.lane,
            "target": residency.target,
            "backend": residency.backend,
            "loaded_at": residency.loaded_at,
            "last_used_at": residency.last_used_at,
            "n_gpu_layers": residency.n_gpu_layers,
            "n_threads": residency.n_threads,
            "flash_attn": residency.flash_attn,
            "context_window": residency.context_window,
            "system_prompt_tokens": residency.system_prompt_tokens,
            "n_tokens": residency.n_tokens,
        }

    def _sync_public_meta_locked(self, model_key: str) -> None:
        residency = self._residencies.get(model_key)
        if residency is not None:
            self.loaded_models[model_key] = self._public_meta_from_residency(residency)

    def _manifest_matches_loaded(self, existing_meta: Mapping[str, object], manifest: Mapping[str, object]) -> bool:
        backend = str(manifest.get("backend") or "").strip().lower()
        if str(existing_meta.get("backend") or "") != backend:
            return False
        if str(existing_meta.get("target") or "") != str(manifest.get("target") or ""):
            return False
        if str(existing_meta.get("model_path") or "") != str(manifest.get("model_path") or ""):
            return False
        if str(existing_meta.get("mmproj_path") or "") != str(manifest.get("mmproj_path") or ""):
            return False
        if backend == "flux_diffusers":
            return True
        if int(existing_meta.get("context_window", DEFAULT_CONTEXT_WINDOW) or DEFAULT_CONTEXT_WINDOW) != int(manifest.get("context_window", manifest.get("n_ctx", DEFAULT_CONTEXT_WINDOW)) or DEFAULT_CONTEXT_WINDOW):
            return False
        if int(existing_meta.get("n_gpu_layers", self.default_n_gpu_layers) or self.default_n_gpu_layers) != int(manifest.get("n_gpu_layers", self.default_n_gpu_layers) or self.default_n_gpu_layers):
            return False
        if int(existing_meta.get("n_threads", self.default_n_threads) or self.default_n_threads) != int(manifest.get("n_threads", self.default_n_threads) or self.default_n_threads):
            return False
        if bool(existing_meta.get("flash_attn", self.default_flash_attn)) != bool(manifest.get("flash_attn", self.default_flash_attn)):
            return False
        return True
    def _current_active_llama_locked(self) -> ModelResidency | None:
        if self._active_llama_key and self._active_llama_key in self._residencies:
            active = self._residencies[self._active_llama_key]
            if active.llama_instance is not None:
                self.model = active.llama_instance
                self._model = active.llama_instance
                return active

        candidates = [item for item in self._residencies.values() if item.llama_instance is not None]
        if not candidates:
            self.model = None
            self._model = None
            return None
        active = max(candidates, key=lambda item: item.last_used_at)
        self._active_llama_key = active.model_key
        self.model = active.llama_instance
        self._model = active.llama_instance
        return active

    def _projected_gpu_usage_mb(self, requested_mb: int) -> int:
        requested = max(0, int(requested_mb or 0))
        usage_fn = getattr(self.lease_manager, "_get_wddm_current_usage", None)
        if callable(usage_fn):
            try:
                current_usage = int(usage_fn())
            except Exception:
                current_usage = None
        else:
            current_usage = None

        if current_usage is None:
            current_allocated = int(getattr(self.lease_manager, "current_allocated_mb", 0) or 0)
            envelope = getattr(self.lease_manager, "envelope", None)
            overhead = int(getattr(envelope, "WDDM_OVERHEAD_MB", 0) or 0)
            current_usage = current_allocated + overhead

        return int(current_usage) + requested

    def _within_functional_vram_threshold(self, model_key: str, requested_mb: int) -> bool:
        projected_usage = self._projected_gpu_usage_mb(requested_mb)
        if projected_usage <= int(self.functional_vram_threshold_mb):
            return True
        logger.warning(
            "Router: Functional VRAM threshold would be exceeded for %s (%sMB > %sMB).",
            model_key,
            projected_usage,
            self.functional_vram_threshold_mb,
        )
        umb.log_event(
            "INFERENCE_ROUTER_LOAD_DENIED",
            {
                "module_id": model_key,
                "requested_mb": int(requested_mb or 0),
                "projected_usage_mb": int(projected_usage),
                "functional_threshold_mb": int(self.functional_vram_threshold_mb),
            },
        )
        return False

    def verify_lease(self, model_key: str, required_mb: int) -> bool:
        if int(required_mb or 0) <= 0:
            return True
        leased = int(getattr(self.lease_manager, "active_leases", {}).get(model_key, 0))
        return leased >= int(required_mb)

    def ensure_vram_clearance(self, target_model_type: str) -> None:
        target = str(target_model_type or "none").strip().lower()
        if target not in VALID_ACTIVE_MODEL_TYPES:
            raise ValueError(f"Unsupported target_model_type '{target_model_type}'.")

        with self._lock:
            self._refresh_active_model_type_locked()
            if target == self.active_model_type:
                return
            unload_targets = [
                key
                for key, meta in list(self.loaded_models.items())
                if self._model_type_for_backend(str(meta.get("backend") or "")) != "none"
            ]

        for model_key in unload_targets:
            self.unload_model(model_key)

        gc.collect()
        with self._lock:
            self._refresh_active_model_type_locked()
            if target != self.active_model_type:
                self.active_model_type = "none"

    def _request_lease(self, model_key: str, requested_mb: int, priority: str = "realtime") -> bool:
        if int(requested_mb or 0) <= 0:
            return True

        request_fn = getattr(self.lease_manager, "request_lease", None)
        if not callable(request_fn):
            logger.error("Router: GLM request_lease API unavailable.")
            return False

        manifest = dict(self.registry.get(model_key, {}))
        backend = str(manifest.get("backend") or "").strip().lower() or "legacy"
        lease_request = LeaseRequest(
            lease_id=str(model_key),
            module_id=str(model_key),
            model_key=str(model_key),
            backend=backend,
            priority=LeasePriority.coerce(priority),
            requested_vram_mb=int(requested_mb),
            requested_host_ram_mb=int(requested_mb if self._supports_true_host_offload(backend) else 0),
            can_offload_to_host=self._supports_true_host_offload(backend),
            requested_at=time.time(),
            deadline_ms=self.eviction_deadline_ms,
        )

        try:
            decision = request_fn(request=lease_request)
            if hasattr(decision, "granted"):
                return bool(decision.granted)
            if isinstance(decision, bool):
                return decision
        except TypeError:
            pass
        except Exception as exc:
            logger.error("Router: GLM typed lease request failed for %s: %s", model_key, exc)
            return False

        try:
            return bool(
                request_fn(
                    module_id=model_key,
                    requested_mb=int(requested_mb),
                    priority=str(priority),
                    backend=backend,
                    can_offload_to_host=self._supports_true_host_offload(backend),
                    requested_host_ram_mb=int(requested_mb if self._supports_true_host_offload(backend) else 0),
                    deadline_ms=self.eviction_deadline_ms,
                )
            )
        except TypeError:
            pass

        for args in ((model_key, int(requested_mb), str(priority)), (model_key, int(requested_mb)), (model_key,)):
            try:
                return bool(request_fn(*args))
            except TypeError:
                continue
            except Exception as exc:
                logger.error("Router: GLM lease request failed for %s: %s", model_key, exc)
                return False

        logger.error("Router: Unsupported GLM request_lease signature.")
        return False

    def _release_lease(self, model_key: str) -> None:
        release_fn = getattr(self.lease_manager, "release_lease", None)
        if not callable(release_fn):
            return
        try:
            release_fn(model_key)
            return
        except TypeError:
            pass
        except Exception:
            return
        try:
            release_fn(module_id=model_key)
        except Exception:
            return

    def _ensure_watchdog_running_locked(self) -> None:
        active = self._current_active_llama_locked()
        if active is None:
            return
        if self._watchdog is None:
            emergency_handler = getattr(self.lease_manager, "handle_emergency_evict", None)
            jarvis_usage_provider = getattr(self.lease_manager, "jarvis_gpu_usage_mb", None)
            self._watchdog = WDDMWatchdog(
                on_shared_pressure=self.handle_shared_vram_pressure,
                on_sample=self._emit_budget_sample,
                on_emergency_evict=emergency_handler if callable(emergency_handler) else None,
                jarvis_usage_provider=jarvis_usage_provider if callable(jarvis_usage_provider) else None,
                poll_interval_s=0.1,
                shared_spike_mb=self.shared_pressure_threshold_mb,
            )
        start_fn = getattr(self._watchdog, "start", None)
        is_alive_fn = getattr(self._watchdog, "is_alive", None)
        try:
            already_running = bool(is_alive_fn()) if callable(is_alive_fn) else False
        except Exception:
            already_running = False
        if callable(start_fn) and not already_running:
            start_fn()

    def _stop_watchdog_locked(self) -> None:
        if self._current_active_llama_locked() is not None or self._watchdog is None:
            return
        stop_fn = getattr(self._watchdog, "stop", None)
        if callable(stop_fn):
            try:
                stop_fn()
            except Exception:
                logger.debug("Router: Watchdog stop failed.", exc_info=True)

    def _evict_non_realtime(self) -> None:
        deadline = time.perf_counter() + (self.eviction_deadline_ms / 1000.0)
        with self._lock:
            eviction_candidates = [
                key
                for key, meta in list(self.loaded_models.items())
                if str(meta.get("lane", "batch")).lower() != "realtime"
            ]
        for key in eviction_candidates:
            self.unload_model(key)
            if time.perf_counter() >= deadline:
                logger.warning("Router: Eviction deadline reached (%sms).", self.eviction_deadline_ms)
                break

    def attach_watchdog(self, watchdog: Any) -> None:
        with self._lock:
            self._watchdog = watchdog
            if self._current_active_llama_locked() is not None:
                self._ensure_watchdog_running_locked()

    def update_context_state(self, model_key: str, input_ids: Iterable[int], system_prompt_tokens: int, n_tokens: int | None = None) -> bool:
        with self._lock:
            residency = self._residencies.get(model_key)
            if residency is None:
                return False
            tokens = [int(token) for token in input_ids]
            token_count = int(n_tokens if n_tokens is not None else len(tokens))
            residency.system_prompt_tokens = max(0, int(system_prompt_tokens))
            residency.input_ids = list(tokens[:token_count])
            residency.n_tokens = max(0, token_count)
            residency.last_used_at = time.time()
            model = residency.llama_instance
            if model is not None:
                try:
                    model.n_tokens = residency.n_tokens
                except Exception:
                    logger.debug("Router: Could not update model.n_tokens for %s.", model_key, exc_info=True)
                buffer = getattr(model, "input_ids", None)
                if buffer is not None:
                    try:
                        buffer[: residency.n_tokens] = residency.input_ids[: residency.n_tokens]
                    except Exception:
                        logger.debug("Router: Could not update model.input_ids for %s.", model_key, exc_info=True)
            self._sync_public_meta_locked(model_key)
            return True

    @staticmethod
    def _tokenize_text(model: Any, text: str) -> list[int]:
        content = str(text or "")
        if not content:
            return []
        tokenize = getattr(model, "tokenize", None)
        if not callable(tokenize):
            return []
        payload = content.encode("utf-8")
        try:
            tokens = tokenize(payload, add_bos=False)
        except TypeError:
            try:
                tokens = tokenize(payload)
            except Exception:
                return []
        except Exception:
            return []
        return [int(token) for token in list(tokens or [])]

    @staticmethod
    def _extract_stream_text(chunk: Any) -> str:
        if chunk is None:
            return ""
        if isinstance(chunk, str):
            return chunk
        if isinstance(chunk, bytes):
            return chunk.decode("utf-8", errors="ignore")
        if isinstance(chunk, Mapping):
            if "choices" in chunk:
                choices = chunk.get("choices") or []
                if choices:
                    first = choices[0] or {}
                    if isinstance(first, Mapping):
                        return str(first.get("text") or first.get("delta", {}).get("content") or "")
            return str(chunk.get("text") or chunk.get("response") or "")
        return str(chunk)

    def stream_generate(
        self,
        model_id: str,
        prompt: str,
        *,
        system_prompt: str = "",
        temperature: float,
        top_k: int,
        context_window: int,
        max_tokens: int = 768,
        lane: Optional[str] = None,
    ):
        runtime_overrides = {"context_window": int(context_window)}
        if not self.load_model(model_id, lane=lane, runtime_overrides=runtime_overrides):
            raise RuntimeError(f"Inference router could not load model '{model_id}'.")

        with self._lock:
            residency = self._residencies.get(str(model_id))
            if residency is None or residency.llama_instance is None:
                raise RuntimeError(f"Inference router has no active llama residency for '{model_id}'.")
            model = residency.llama_instance
            residency.last_used_at = time.time()
            self._active_llama_key = residency.model_key
            self.model = model
            self._model = model
            self.active_model_type = "llm"

        system_text = str(system_prompt or "").strip()
        user_text = str(prompt or "").strip()
        system_block = f"<|im_start|>system\n{system_text}\n<|im_end|>\n" if system_text else ""
        full_prompt = f"{system_block}<|im_start|>user\n{user_text}\n<|im_end|>\n<|im_start|>assistant\n"
        create_completion = getattr(model, "create_completion", None)
        generation_kwargs = {"max_tokens": int(max_tokens), "temperature": float(temperature), "top_k": int(top_k), "stream": True, "echo": False}
        iterator = create_completion(full_prompt, **generation_kwargs) if callable(create_completion) else model(full_prompt, **generation_kwargs)

        emitted_chunks: list[str] = []
        for chunk in iterator:
            text = self._extract_stream_text(chunk)
            if text:
                emitted_chunks.append(text)
                yield text

        response_text = "".join(emitted_chunks)
        prompt_tokens = self._tokenize_text(model, full_prompt)
        response_tokens = self._tokenize_text(model, response_text)
        if prompt_tokens or response_tokens:
            self.update_context_state(str(model_id), list(prompt_tokens) + list(response_tokens), system_prompt_tokens=len(self._tokenize_text(model, system_block)), n_tokens=len(prompt_tokens) + len(response_tokens))
        else:
            with self._lock:
                active = self._residencies.get(str(model_id))
                if active is not None:
                    active.last_used_at = time.time()
                    self._sync_public_meta_locked(str(model_id))

    @staticmethod
    def _extract_chat_response_text(response: Any) -> str:
        if isinstance(response, Mapping):
            choices = list(response.get("choices") or [])
            if choices:
                first = choices[0] or {}
                if isinstance(first, Mapping):
                    message = first.get("message")
                    if isinstance(message, Mapping):
                        return str(message.get("content") or "").strip()
                    return str(first.get("text") or first.get("message") or "").strip()
            return str(response.get("text") or response.get("response") or "").strip()
        return str(response or "").strip()

    def generate_image(self, prompt: str, *, steps: int, guidance_scale: float, seed: int, model_key: str = "genesis_vision") -> str:
        prompt_text = str(prompt or "").strip()
        if not prompt_text:
            raise ValueError("Image generation prompt is required.")
        if not self.load_model(model_key, lane="batch"):
            raise RuntimeError(f"Inference router could not load model '{model_key}'.")
        with self._lock:
            pipe = self._flux_pipeline
            if pipe is None or self._flux_model_key != str(model_key):
                raise RuntimeError(f"Inference router has no active FLUX residency for '{model_key}'.")
            self.loaded_models[str(model_key)] = {**self.loaded_models.get(str(model_key), {}), "last_used_at": time.time()}
            self.active_model_type = "flux"
        torch = importlib.import_module("torch")
        generator = None
        numeric_seed = int(seed)
        if numeric_seed >= 0:
            generator = torch.Generator(device="cpu")
            generator.manual_seed(numeric_seed)
        output_dir = Path(r"C:\Jarvis\workspace\output")
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"gen_{uuid4().hex}.png"
        result = pipe(prompt=prompt_text, num_inference_steps=max(1, int(steps)), guidance_scale=float(guidance_scale), generator=generator)
        images = getattr(result, "images", None) or (list(result) if isinstance(result, (list, tuple)) else [])
        if not images:
            raise RuntimeError("FLUX pipeline returned no images.")
        image = images[0]
        save_fn = getattr(image, "save", None)
        if not callable(save_fn):
            raise RuntimeError("FLUX pipeline returned an image object without a save() method.")
        save_fn(output_path)
        return self._normalize_path(output_path)

    def analyze_image(self, image_path: str, prompt: str, *, model_key: str = "vision_vlm") -> str:
        image_file = Path(str(image_path or "").strip()).expanduser()
        if not image_file.exists():
            raise FileNotFoundError(f"Image path does not exist: {image_file}")
        prompt_text = str(prompt or "").strip() or "Describe this image."
        if not self.load_model(model_key, lane="batch"):
            raise RuntimeError(f"Inference router could not load model '{model_key}'.")
        with self._lock:
            model = self._vision_model
            if model is None or self._vision_model_key != str(model_key):
                raise RuntimeError(f"Inference router has no active vision residency for '{model_key}'.")
            self.loaded_models[str(model_key)] = {**self.loaded_models.get(str(model_key), {}), "last_used_at": time.time()}
            self.active_model_type = "vision"
        response = model.create_chat_completion(
            messages=[{"role": "user", "content": [{"type": "image_url", "image_url": {"url": image_file.resolve().as_uri()}}, {"type": "text", "text": prompt_text}]}],
            max_tokens=512,
            temperature=0.2,
            top_k=40,
            stream=False,
        )
        return self._extract_chat_response_text(response)

    def handle_shared_vram_pressure(self, shared_usage_mb: float, local_usage_mb: float) -> bool:
        if float(shared_usage_mb or 0.0) <= float(self.shared_pressure_threshold_mb):
            return False

        with self._lock:
            now = time.time()
            if now - self._last_trim_at < 0.25:
                return False

        trimmed = self.trim_kv_cache(keep_tokens=256, drop_tokens=512)
        if trimmed:
            with self._lock:
                self._last_trim_at = time.time()
                self._pressure_events += 1
            logger.warning(
                "Router: Shared VRAM pressure detected (shared=%sMB, local=%sMB). KV cache trimmed.",
                int(shared_usage_mb),
                int(local_usage_mb),
            )
        return trimmed

    def trim_kv_cache(self, keep_tokens: int = 256, drop_tokens: int = 512) -> bool:
        with self._lock:
            residency = self._current_active_llama_locked()
            if residency is None or residency.llama_instance is None:
                return False

            model = residency.llama_instance
            ctx = getattr(model, "_ctx", None)
            kv_cache_seq_rm = getattr(ctx, "kv_cache_seq_rm", None)
            kv_cache_seq_shift = getattr(ctx, "kv_cache_seq_shift", None)
            if not callable(kv_cache_seq_rm) or not callable(kv_cache_seq_shift):
                logger.warning("Router: llama-cpp KV cache bindings unavailable for trim.")
                return False

            system_prompt_tokens = max(0, int(residency.system_prompt_tokens))
            keep_tokens = max(0, int(keep_tokens))
            drop_tokens = max(0, int(drop_tokens))
            protected_tokens = system_prompt_tokens + keep_tokens
            n_tokens = int(getattr(model, "n_tokens", residency.n_tokens or len(residency.input_ids)))

            if drop_tokens <= 0 or n_tokens <= protected_tokens + drop_tokens:
                return False

            try:
                kv_cache_seq_rm(-1, protected_tokens, protected_tokens + drop_tokens)
                kv_cache_seq_shift(0, protected_tokens + drop_tokens, n_tokens, -drop_tokens)
            except Exception:
                logger.exception("Router: KV trim failed for %s.", residency.model_key)
                return False

            buffer = getattr(model, "input_ids", None)
            if buffer is not None:
                try:
                    buffer[protected_tokens : n_tokens - drop_tokens] = buffer[protected_tokens + drop_tokens : n_tokens]
                except Exception:
                    logger.debug("Router: model.input_ids shift failed; syncing from residency cache.", exc_info=True)

            source_ids = residency.input_ids[:n_tokens]
            if not source_ids and buffer is not None:
                try:
                    source_ids = [int(token) for token in buffer[:n_tokens]]
                except Exception:
                    source_ids = []

            residency.input_ids = source_ids[:protected_tokens] + source_ids[protected_tokens + drop_tokens : n_tokens]
            residency.n_tokens = n_tokens - drop_tokens
            residency.last_used_at = time.time()

            try:
                model.n_tokens = residency.n_tokens
            except Exception:
                logger.debug("Router: Failed to update model.n_tokens after trim.", exc_info=True)

            if buffer is not None and residency.input_ids:
                try:
                    buffer[: residency.n_tokens] = residency.input_ids[: residency.n_tokens]
                except Exception:
                    logger.debug("Router: Failed to resync model.input_ids after trim.", exc_info=True)

            self._sync_public_meta_locked(residency.model_key)
            self.model = model
            self._model = model
            return True

    def _load_flux_pipeline_from_manifest(self, model_key: str, manifest: Mapping[str, object]) -> bool:
        model_path = Path(str(manifest.get("model_path") or "")).expanduser()
        if not model_path.exists():
            logger.error("Router: FLUX model path not found for %s: %s", model_key, model_path)
            self._release_lease(model_key)
            return False

        pipe = None
        try:
            torch = importlib.import_module("torch")
            diffusers = importlib.import_module("diffusers")
            flux_pipeline_cls = getattr(diffusers, "FluxPipeline", None)
            if flux_pipeline_cls is None:
                raise RuntimeError("diffusers.FluxPipeline is unavailable.")
            pipe = flux_pipeline_cls.from_pretrained(str(model_path), torch_dtype=getattr(torch, "float16"))
            if hasattr(pipe, "enable_attention_slicing"):
                try:
                    pipe.enable_attention_slicing("max")
                except TypeError:
                    pipe.enable_attention_slicing()
            if hasattr(pipe, "enable_model_cpu_offload"):
                pipe.enable_model_cpu_offload()
            elif hasattr(pipe, "to"):
                pipe.to("cuda")
            if hasattr(pipe, "set_progress_bar_config"):
                pipe.set_progress_bar_config(disable=True)
        except Exception as exc:
            if pipe is not None:
                try:
                    del pipe
                except Exception:
                    pass
            gc.collect()
            self._empty_torch_cache()
            self._release_lease(model_key)
            logger.error("Router: Failed to initialize FLUX pipeline %s: %s", model_key, exc)
            return False

        with self._lock:
            self._flux_pipeline = pipe
            self._flux_model_key = model_key
            self.loaded_models[model_key] = {
                "model_id": str(manifest.get("id") or model_key),
                "model_path": self._normalize_path(model_path),
                "footprint_mb": int(manifest.get("footprint_mb", 0) or 0),
                "lane": str(manifest.get("lane", "batch")).lower(),
                "target": str(manifest.get("target", "gpu")).lower(),
                "backend": "flux_diffusers",
                "loaded_at": time.time(),
                "last_used_at": time.time(),
            }
            self.active_models[model_key] = str(manifest.get("target", "gpu")).lower()
            self.active_model_type = "flux"
        logger.info("Router: %s resident via FLUX diffusers on GPU.", str(manifest.get("id") or model_key))
        return True

    def _load_vision_model_from_manifest(self, model_key: str, manifest: Mapping[str, object]) -> bool:
        if Llama is None:
            self._release_lease(model_key)
            logger.error("Router: llama_cpp is not installed; cannot load vision model %s.", model_key)
            return False

        model_path = Path(str(manifest.get("model_path") or "")).expanduser()
        mmproj_path = Path(str(manifest.get("mmproj_path") or "")).expanduser()
        if not model_path.exists():
            self._release_lease(model_key)
            logger.error("Router: Vision GGUF not found for %s: %s", model_key, model_path)
            return False
        if not mmproj_path.exists():
            self._release_lease(model_key)
            logger.error("Router: Vision mmproj not found for %s: %s", model_key, mmproj_path)
            return False

        vision_model = None
        chat_handler = None
        try:
            chat_formats = importlib.import_module("llama_cpp.llama_chat_format")
            handler_cls = getattr(chat_formats, "Llava15ChatHandler", None)
            if handler_cls is None:
                raise RuntimeError("llama_cpp Llava15ChatHandler is unavailable.")
            chat_handler = handler_cls(clip_model_path=str(mmproj_path), verbose=bool(manifest.get("verbose", False)))
            llama_kwargs = self._build_llama_kwargs(manifest)
            vision_model = Llama(
                **llama_kwargs,
                chat_handler=chat_handler,
                chat_format="llava",
            )
        except Exception as exc:
            if vision_model is not None:
                close_fn = getattr(vision_model, "close", None)
                if callable(close_fn):
                    try:
                        close_fn()
                    except Exception:
                        logger.debug("Router: Vision llama close failed during init cleanup.", exc_info=True)
            vision_model = None
            chat_handler = None
            gc.collect()
            self._release_lease(model_key)
            logger.error("Router: Failed to initialize vision model %s: %s", model_key, exc)
            return False

        with self._lock:
            self._vision_model = vision_model
            self._vision_chat_handler = chat_handler
            self._vision_model_key = model_key
            self.loaded_models[model_key] = {
                "model_id": str(manifest.get("id") or model_key),
                "model_path": self._normalize_path(model_path),
                "mmproj_path": self._normalize_path(mmproj_path),
                "footprint_mb": int(manifest.get("footprint_mb", 0) or 0),
                "lane": str(manifest.get("lane", "batch")).lower(),
                "target": str(manifest.get("target", "gpu")).lower(),
                "backend": "llama_cpp_vision",
                "loaded_at": time.time(),
                "last_used_at": time.time(),
                "n_gpu_layers": int(manifest.get("n_gpu_layers", self.default_n_gpu_layers) or self.default_n_gpu_layers),
                "n_threads": int(manifest.get("n_threads", self.default_n_threads) or self.default_n_threads),
                "flash_attn": bool(manifest.get("flash_attn", self.default_flash_attn)),
                "context_window": int(manifest.get("context_window", manifest.get("n_ctx", DEFAULT_CONTEXT_WINDOW)) or DEFAULT_CONTEXT_WINDOW),
            }
            self.active_models[model_key] = str(manifest.get("target", "gpu")).lower()
            self.active_model_type = "vision"
        logger.info("Router: %s resident via llama-cpp vision on GPU.", str(manifest.get("id") or model_key))
        return True

    def load_model(self, model_id: str, lane: Optional[str] = None, runtime_overrides: Mapping[str, object] | None = None) -> bool:
        model_key, manifest = self._resolve_manifest(model_id, lane, runtime_overrides)
        lane_value = str(manifest.get("lane", "batch")).lower()
        target = str(manifest.get("target", "cpu")).lower()
        backend = str(manifest.get("backend", "cpu_placeholder")).lower()
        footprint_mb = int(manifest.get("footprint_mb", 0) or 0)
        physical_model_id = str(manifest.get("id") or model_id)
        model_type = self._model_type_for_backend(backend)

        if lane_value == "realtime":
            if not hasattr(self.lease_manager, "register_adapter"):
                self._evict_non_realtime()

        reload_existing = False
        with self._lock:
            existing_meta = self.loaded_models.get(model_key)
            if existing_meta is not None and self._manifest_matches_loaded(existing_meta, manifest) and self._backend_ready_locked(model_key, backend):
                updated_meta = dict(existing_meta)
                updated_meta["last_used_at"] = time.time()
                self.loaded_models[model_key] = updated_meta
                self.active_models[model_key] = str(updated_meta.get("target", target))
                residency = self._residencies.get(model_key)
                if backend == "llama_cpp" and residency is not None:
                    residency.last_used_at = time.time()
                    if residency.llama_instance is not None:
                        self._active_llama_key = model_key
                        self.model = residency.llama_instance
                        self._model = residency.llama_instance
                elif backend == "llama_cpp_vision":
                    self.active_model_type = "vision"
                elif backend == "flux_diffusers":
                    self.active_model_type = "flux"
                else:
                    self._refresh_active_model_type_locked()
                self._note_lease_activity(model_key)
                return True
            if existing_meta is not None:
                reload_existing = True

        if reload_existing:
            self.unload_model(model_key)

        if backend == "cpu_placeholder" or (target == "cpu" and footprint_mb <= 0 and not str(manifest.get("model_path") or "").strip()):
            with self._lock:
                self.loaded_models[model_key] = {
                    "model_id": physical_model_id,
                    "model_path": str(manifest.get("model_path") or ""),
                    "footprint_mb": footprint_mb,
                    "lane": lane_value,
                    "target": "cpu",
                    "backend": backend,
                    "loaded_at": time.time(),
                    "last_used_at": time.time(),
                }
                self.active_models[model_key] = "cpu"
                self._refresh_active_model_type_locked()
            logger.info("Router: %s marked active on CPU lane.", physical_model_id)
            return True

        if target == "gpu" and model_type != "none":
            self.ensure_vram_clearance(model_type)

        if target == "gpu" and footprint_mb > 0 and not self._within_functional_vram_threshold(model_key, footprint_mb):
            return False

        self._register_glm_adapter(model_key)
        if not self._request_lease(model_key=model_key, requested_mb=footprint_mb, priority=lane_value):
            logger.error("Router: Lease denied for %s.", model_key)
            return False

        if not self.verify_lease(model_key=model_key, required_mb=footprint_mb):
            logger.error("Router: Lease verification failed for %s.", model_key)
            self._release_lease(model_key)
            return False

        if backend == "lease_only":
            with self._lock:
                self.loaded_models[model_key] = {
                    "model_id": physical_model_id,
                    "model_path": str(manifest.get("model_path") or ""),
                    "footprint_mb": footprint_mb,
                    "lane": lane_value,
                    "target": target,
                    "backend": "lease_only",
                    "loaded_at": time.time(),
                    "last_used_at": time.time(),
                }
                self.active_models[model_key] = target
                self._refresh_active_model_type_locked()
            logger.info("Router: %s secured GLM lease-only residency.", physical_model_id)
            return True

        if backend == "flux_diffusers":
            return self._load_flux_pipeline_from_manifest(model_key, manifest)

        if backend == "llama_cpp_vision":
            return self._load_vision_model_from_manifest(model_key, manifest)

        if backend != "llama_cpp":
            self._release_lease(model_key)
            logger.error("Router: Unsupported backend '%s' for %s.", backend, model_key)
            return False

        if Llama is None:
            self._release_lease(model_key)
            logger.error("Router: llama_cpp is not installed; cannot load %s.", model_key)
            return False

        llama_instance = None
        try:
            llama_kwargs = self._build_llama_kwargs(manifest)
            model_path = Path(str(llama_kwargs["model_path"])).expanduser()
            if not model_path.exists():
                raise FileNotFoundError(f"GGUF not found: {model_path}")
            llama_kwargs["model_path"] = str(model_path)
            llama_instance = Llama(**llama_kwargs)
        except Exception as exc:
            if llama_instance is not None:
                close_fn = getattr(llama_instance, "close", None)
                if callable(close_fn):
                    try:
                        close_fn()
                    except Exception:
                        logger.debug("Router: llama_cpp close failed during init cleanup.", exc_info=True)
            self._release_lease(model_key)
            logger.error("Router: Failed to initialize llama_cpp model %s: %s", model_key, exc)
            return False

        residency = ModelResidency(
            model_key=model_key,
            model_id=physical_model_id,
            backend="llama_cpp",
            model_path=self._normalize_path(llama_kwargs["model_path"]),
            estimated_vram_mb=footprint_mb,
            lease_key=model_key,
            llama_instance=llama_instance,
            target=target,
            lane=lane_value,
            n_gpu_layers=int(llama_kwargs["n_gpu_layers"]),
            n_threads=int(llama_kwargs["n_threads"]),
            flash_attn=bool(llama_kwargs["flash_attn"]),
            context_window=int(llama_kwargs["n_ctx"]),
            n_tokens=int(getattr(llama_instance, "n_tokens", 0)),
        )

        with self._lock:
            self._residencies[model_key] = residency
            self._sync_public_meta_locked(model_key)
            self.active_models[model_key] = target
            self._active_llama_key = model_key
            self.model = llama_instance
            self._model = llama_instance
            self.active_model_type = "llm"
            self._ensure_watchdog_running_locked()

        logger.info("Router: %s resident via llama-cpp on %s.", physical_model_id, target.upper())
        return True

    def unload_model(self, model_id: str, release_lease: bool = True) -> None:
        model_key = str(model_id)
        with self._lock:
            model_meta = dict(self.loaded_models.get(model_key, {}))
            residency = self._residencies.get(model_key)
            flux_model = self._flux_pipeline if self._flux_model_key == model_key else None
            vision_model = self._vision_model if self._vision_model_key == model_key else None
            vision_chat_handler = self._vision_chat_handler if self._vision_model_key == model_key else None

        if not model_meta and residency is None and flux_model is None and vision_model is None and model_key in self.registry:
            _, manifest = self._resolve_manifest(model_key, None, None)
            model_meta = {
                "model_id": str(manifest.get("id") or model_key),
                "footprint_mb": int(manifest.get("footprint_mb", 0) or 0),
                "lane": str(manifest.get("lane", "batch")),
                "target": str(manifest.get("target", "gpu")),
                "backend": str(manifest.get("backend", "lease_only")),
                "model_path": str(manifest.get("model_path") or ""),
                "mmproj_path": str(manifest.get("mmproj_path") or ""),
            }

        if not model_meta and residency is None and flux_model is None and vision_model is None:
            return

        physical_model_id = str(model_meta.get("model_id") or (residency.model_id if residency else model_key))
        backend = str(model_meta.get("backend") or (residency.backend if residency else "lease_only")).lower()
        target = str(model_meta.get("target") or (residency.target if residency else "gpu")).lower()
        footprint_mb = int(model_meta.get("footprint_mb", residency.estimated_vram_mb if residency else 0) or 0)

        close_watchdog = False
        if backend == "llama_cpp" and residency is not None and residency.llama_instance is not None:
            close_fn = getattr(residency.llama_instance, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    logger.debug("Router: llama-cpp close failed for %s.", model_key, exc_info=True)
            with self._lock:
                self._residencies.pop(model_key, None)
                if self._active_llama_key == model_key:
                    self._active_llama_key = ""
                self.model = None
                if hasattr(self, "_model"):
                    try:
                        del self._model
                    except Exception:
                        pass
                self._model = None
                close_watchdog = True
            gc.collect()
        elif backend == "llama_cpp":
            with self._lock:
                self._residencies.pop(model_key, None)
                if self._active_llama_key == model_key:
                    self._active_llama_key = ""
                self.model = None
                if hasattr(self, "_model"):
                    try:
                        del self._model
                    except Exception:
                        pass
                self._model = None
                close_watchdog = True
            gc.collect()

        if backend == "llama_cpp_vision" and vision_model is not None:
            close_fn = getattr(vision_model, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    logger.debug("Router: Vision llama close failed for %s.", model_key, exc_info=True)
            with self._lock:
                self._vision_model = None
                self._vision_chat_handler = None
                self._vision_model_key = ""
            try:
                del vision_model
            except Exception:
                pass
            if vision_chat_handler is not None:
                try:
                    del vision_chat_handler
                except Exception:
                    pass
            gc.collect()

        if backend == "flux_diffusers" and flux_model is not None:
            with self._lock:
                self._flux_pipeline = None
                self._flux_model_key = ""
            try:
                del flux_model
            except Exception:
                pass
            gc.collect()
            self._empty_torch_cache()

        if release_lease and target == "gpu" and footprint_mb > 0:
            self._release_lease(model_key)

        with self._lock:
            self.loaded_models.pop(model_key, None)
            self.active_models.pop(model_key, None)
            if backend == "llama_cpp":
                next_active = self._current_active_llama_locked()
                self.model = next_active.llama_instance if next_active is not None else None
                self._model = next_active.llama_instance if next_active is not None else None
            self._refresh_active_model_type_locked()
            if close_watchdog:
                self._stop_watchdog_locked()

        logger.info("Router: Unloaded %s from %s.", physical_model_id, target.upper())


LocalInferenceRouter = InferenceRouter
router = InferenceRouter()


__all__ = ["InferenceRouter", "LocalInferenceRouter", "ModelResidency", "router"]
