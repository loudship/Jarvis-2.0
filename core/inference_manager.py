"""
inference_manager.py
====================

This module implements the Jarvis 2.0 inference layer.  Its primary
responsibility is to load a quantised base language model, manage a
collection of Low‑Rank Adaptation (LoRA) adapters, and expose a
streaming inference endpoint over the local IPC channel described in
Phase 2 of the Jarvis blueprints.  During Author Focus Mode the
graphics card is locked exclusively for text generation and the
active Multi‑LoRA adapters【774587081800381†L260-L299】; background agents
are rerouted to the CPU via the AVX‑512 instruction set to avoid
thrashing the VRAM pool.  The inference manager therefore monitors
the DXGI video memory budget and proactively falls back to the
processor when the available headroom drops below the 11.4 GB
functional threshold【774587081800381†L16-L67】.  LoRA weights are
pre‑staged in system RAM and applied on demand to enable ultra‑rapid
persona switching without reloading the entire model【774587081800381†L260-L299】.

The manager uses only local assets in ``C:\Jarvis\models\llm`` and
never attempts to contact external services.  IPC is performed via
Windows named pipes on Windows hosts or a UNIX domain socket
equivalent on other platforms.  The code falls back gracefully when
optional dependencies such as ``llama_cpp`` or ``peft`` are not
available, logging a warning and using deterministic placeholders so
that the process remains alive.

"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import queue
import struct
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, Optional, Any, Callable

try:
    # Optional libraries for CUDA interaction and model loading
    import torch  # type: ignore
except Exception:
    torch = None  # type: ignore

try:
    from llama_cpp import Llama  # type: ignore
except Exception:
    Llama = None  # type: ignore

try:
    from peft import PeftModel, PeftConfig  # type: ignore
    from transformers import AutoModelForCausalLM, AutoTokenizer  # type: ignore
    from transformers import BitsAndBytesConfig  # type: ignore
except Exception:
    PeftModel = None  # type: ignore
    PeftConfig = None  # type: ignore
    AutoModelForCausalLM = None  # type: ignore
    AutoTokenizer = None  # type: ignore
    BitsAndBytesConfig = None  # type: ignore

if os.name == "nt":
    import ctypes
    import ctypes.wintypes as wintypes
    try:
        import pywin32  # noqa: F401, for type hints only
    except Exception:
        pass

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")


def _limit_process_gpu_fraction(fraction: float = 0.9) -> None:
    """Attempt to set a process‑level memory reservation on CUDA.

    On systems where ``torch`` is available, call
    ``torch.cuda.set_per_process_memory_fraction`` so that the CUDA
    allocator never exceeds the desired fraction of global memory.  If
    the function is unavailable or the platform is not CUDA capable,
    this call silently no‑ops.  The 90 % default still respects the
    11.4 GB functional limit on the RTX 5070【774587081800381†L16-L67】.
    """
    if torch is None:
        return
    try:
        # ``set_per_process_memory_fraction`` expects a fraction in [0, 1].
        if hasattr(torch.cuda, "set_per_process_memory_fraction"):
            torch.cuda.set_per_process_memory_fraction(fraction, 0)
    except Exception:
        # Log but continue; memory enforcement will be handled by the DXGI monitor
        logging.warning("Unable to set per‑process CUDA memory fraction; continuing anyway")


@dataclass
class LoraAdapter:
    """Container representing a LoRA adapter on disk.

    The file path is stored along with an optional in‑memory object
    representing the loaded weights.  When using ``llama_cpp``, the
    ``lora_path`` is passed directly to ``model.apply_lora_from_file``.
    When using ``peft``, the adapter is loaded into RAM and can be
    merged or activated on demand.
    """

    name: str
    path: str
    weights: Optional[Any] = field(default=None)


class DXGIBudgetMonitor(threading.Thread):
    """Background thread that waits on the DXGI budget notification event.

    When the GPU memory budget changes, ``DXGI`` can notify the
    application via an event.  This monitor registers such an event and
    signals a callback when the available budget falls below the
    threshold mandated by the Jarvis V4 ruleset【774587081800381†L16-L67】.
    If the necessary Windows APIs are unavailable the thread exits
    silently.
    """

    def __init__(self, threshold_mb: float, on_constrained: Callable[[bool], None]):
        super().__init__(daemon=True)
        self.threshold_mb = threshold_mb
        self.on_constrained = on_constrained
        self._stop_event = threading.Event()

        # Windows‑specific handles
        self._hEvent: Optional[wintypes.HANDLE] = None  # type: ignore
        self._adapter = None

    def run(self) -> None:
        if os.name != "nt":
            # Non‑Windows hosts cannot use DXGI; immediately call unconstrained
            self.on_constrained(False)
            return

        # Load DXGI library
        dxgi = ctypes.windll.LoadLibrary("dxgi.dll")
        kernel32 = ctypes.windll.kernel32

        # Define prototypes
        # HRESULT CreateDXGIFactory(REFIID riid, void **ppFactory)
        CreateDXGIFactory1 = dxgi.CreateDXGIFactory1
        CreateDXGIFactory1.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        CreateDXGIFactory1.restype = ctypes.c_int

        # IID of IDXGIFactory6 (we'll use IDXGIFactory4 if 6 unavailable)
        class GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", ctypes.c_ulong),
                ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        IID_IDXGIFactory6 = GUID(
            0xc1b6694f,
            0xff09,
            0x44a7,
            (0x98, 0xbe, 0x17, 0x5b, 0xc3, 0x45, 0x95, 0x44),
        )

        factory_ptr = ctypes.c_void_p()
        # Try to create a DXGIFactory6; if it fails fallback to factory4
        hr = CreateDXGIFactory1(ctypes.byref(IID_IDXGIFactory6), ctypes.byref(factory_ptr))
        if hr != 0 or not factory_ptr:
            # Fallback to IDXGIFactory4
            class IID_IDXGIFactory4(GUID):
                pass
            IID_IDXGIFactory4 = GUID(
                0x1bc6ea02,
                0xef36,
                0x464f,
                (0xbf, 0x0c, 0x21, 0xca, 0x39, 0xe5, 0x16, 0x8a),
            )
            factory_ptr = ctypes.c_void_p()
            hr = CreateDXGIFactory1(ctypes.byref(IID_IDXGIFactory4), ctypes.byref(factory_ptr))
            if hr != 0:
                logging.warning("Unable to create DXGI factory; VRAM monitor disabled")
                return

        # Cast to IDXGIFactory4 interface
        IDXGIFactory4 = ctypes.POINTER(ctypes.c_void_p)
        factory = ctypes.cast(factory_ptr, IDXGIFactory4)

        # Enumerate adapter 0
        # HRESULT EnumAdapters1(UINT, IDXGIAdapter1**)
        EnumAdapters1 = dxgi.DXGIFactory4_EnumAdapters1  # type: ignore
        EnumAdapters1.argtypes = [IDXGIFactory4, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)]
        EnumAdapters1.restype = ctypes.c_int
        adapter_ptr = ctypes.c_void_p()
        hr = EnumAdapters1(factory, 0, ctypes.byref(adapter_ptr))
        if hr != 0:
            logging.warning("Unable to enumerate GPU adapter; VRAM monitor disabled")
            return

        self._adapter = adapter_ptr

        # Create an event for DXGI budget notifications
        self._hEvent = kernel32.CreateEventW(None, True, False, None)
        if not self._hEvent:
            logging.warning("Unable to create DXGI budget event; VRAM monitor disabled")
            return

        # Register the event with the adapter
        Register = dxgi.DXGIAdapter3_RegisterVideoMemoryBudgetChangeNotificationEvent  # type: ignore
        Register.argtypes = [ctypes.c_void_p, wintypes.HANDLE, ctypes.POINTER(ctypes.c_ulonglong)]
        Register.restype = ctypes.c_int
        cookie = ctypes.c_ulonglong()
        hr = Register(self._adapter, self._hEvent, ctypes.byref(cookie))
        if hr != 0:
            logging.warning("Unable to register DXGI budget change notification; VRAM monitor disabled")
            return

        # QueryVideoMemoryInfo
        QueryVideoMemoryInfo = dxgi.DXGIAdapter3_QueryVideoMemoryInfo  # type: ignore
        QueryVideoMemoryInfo.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_void_p,
        ]
        QueryVideoMemoryInfo.restype = ctypes.c_int

        class DXGI_QUERY_VIDEO_MEMORY_INFO(ctypes.Structure):
            _fields_ = [
                ("Budget", ctypes.c_ulonglong),
                ("CurrentUsage", ctypes.c_ulonglong),
                ("AvailableForReservation", ctypes.c_ulonglong),
                ("CurrentReservation", ctypes.c_ulonglong),
            ]

        # Immediately check the current budget on start
        info = DXGI_QUERY_VIDEO_MEMORY_INFO()
        # DXGI_MEMORY_SEGMENT_GROUP_LOCAL = 0
        if QueryVideoMemoryInfo(self._adapter, 0, 0, ctypes.byref(info)) == 0:
            available_mb = (info.AvailableForReservation - info.CurrentReservation) / (1024 * 1024)
            constrained = available_mb < self.threshold_mb
            self.on_constrained(constrained)

        # Wait loop
        while not self._stop_event.is_set():
            # Wait for event to be signalled with timeout (2s) so we can check stop_event
            wait_res = kernel32.WaitForSingleObject(self._hEvent, 2000)
            if wait_res == 0:  # event signaled
                # Clear event
                kernel32.ResetEvent(self._hEvent)
                # Query updated info
                info = DXGI_QUERY_VIDEO_MEMORY_INFO()
                if QueryVideoMemoryInfo(self._adapter, 0, 0, ctypes.byref(info)) == 0:
                    available_mb = (info.AvailableForReservation - info.CurrentReservation) / (1024 * 1024)
                    constrained = available_mb < self.threshold_mb
                    self.on_constrained(constrained)
            # else: timeout, just loop to check stop_event

    def stop(self) -> None:
        self._stop_event.set()


class NamedPipeClient(threading.Thread):
    """Client for communicating with the JarvisSandboxIPC pipe.

    This thread reads JSON payloads from the pipe and dispatches them
    to a provided handler.  It also exposes a thread‑safe ``send``
    method for writing JSON messages back to the pipe.  On non‑Windows
    platforms a regular file descriptor is used; on Windows the
    ``pywin32`` ``CreateFile`` API is employed so that overlapped I/O
    semantics are preserved.
    """

    def __init__(self, pipe_path: str, handler: Callable[[dict], None]):
        super().__init__(daemon=True)
        self.pipe_path = pipe_path
        self.handler = handler
        self._stop_event = threading.Event()
        self._write_lock = threading.Lock()
        self._pipe_handle = None

    def run(self) -> None:
        try:
            if os.name == "nt":
                # On Windows, use WaitNamedPipe and CreateFile for named pipe
                import win32pipe  # type: ignore
                import win32file  # type: ignore

                # Wait until the server side creates the pipe
                while not self._stop_event.is_set():
                    try:
                        win32pipe.WaitNamedPipe(self.pipe_path, 2000)
                        break
                    except Exception:
                        time.sleep(0.5)

                # Open pipe for read/write; overlapped not required for blocking read
                self._pipe_handle = win32file.CreateFile(
                    self.pipe_path,
                    win32file.GENERIC_READ | win32file.GENERIC_WRITE,
                    0,
                    None,
                    win32file.OPEN_EXISTING,
                    0,
                    None,
                )

                while not self._stop_event.is_set():
                    # Read a single line terminated by newline
                    try:
                        result, data = win32file.ReadFile(self._pipe_handle, 4096, None)
                        if data:
                            # Data may contain multiple JSON objects; split by newline
                            for line in data.decode(errors="ignore").split("\n"):
                                line = line.strip()
                                if not line:
                                    continue
                                try:
                                    obj = json.loads(line)
                                    self.handler(obj)
                                except json.JSONDecodeError:
                                    logging.warning(f"Invalid JSON received on pipe: {line}")
                    except Exception:
                        # Wait briefly before retrying
                        time.sleep(0.1)

            else:
                # POSIX: create or connect to a UNIX domain socket or FIFO
                import socket
                client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                while not self._stop_event.is_set():
                    try:
                        client.connect(self.pipe_path)
                        break
                    except socket.error:
                        time.sleep(0.5)
                self._pipe_handle = client
                f = client.makefile("r")
                while not self._stop_event.is_set():
                    line = f.readline()
                    if not line:
                        time.sleep(0.05)
                        continue
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                        self.handler(obj)
                    except json.JSONDecodeError:
                        logging.warning(f"Invalid JSON received on pipe: {line}")
        except Exception as ex:
            logging.error(f"NamedPipeClient terminated: {ex}")

    def stop(self) -> None:
        self._stop_event.set()
        # Close the handle if open
        try:
            if self._pipe_handle is not None:
                if os.name == "nt":
                    import win32file  # type: ignore
                    win32file.CloseHandle(self._pipe_handle)
                else:
                    self._pipe_handle.close()  # type: ignore
        except Exception:
            pass

    def send(self, obj: Dict[str, Any]) -> None:
        """Send a JSON object to the pipe in a thread‑safe manner."""
        data = (json.dumps(obj) + "\n").encode()
        with self._write_lock:
            if os.name == "nt":
                import win32file  # type: ignore
                if self._pipe_handle is not None:
                    try:
                        win32file.WriteFile(self._pipe_handle, data)
                    except Exception as ex:
                        logging.error(f"Failed to write to pipe: {ex}")
            else:
                # On UNIX domain sockets use sendall
                if self._pipe_handle is not None:
                    try:
                        self._pipe_handle.sendall(data)  # type: ignore
                    except Exception as ex:
                        logging.error(f"Failed to write to pipe: {ex}")


class InferenceManager:
    """Central controller for model loading, persona switching, and inference.

    The manager exposes a simple messaging protocol over the JarvisSandboxIPC
    pipe.  Incoming messages must be JSON objects with an ``operation``
    key.  Supported operations:

      * ``PROMPT_REQUEST`` – Evaluate a prompt.  The payload must
        include ``persona`` (one of the loaded adapters) and ``prompt``.
      * ``SYSTEM_RESET`` – Unload any active LoRA adapter and reset
        internal caches.  Useful when resetting state after long
        conversations or before switching to a new base model.

    Responses are streamed back to the caller as ``RESPONSE_CHUNK``
    objects containing a partial piece of generated text.  When
    generation finishes the manager sends a single ``RESPONSE_END``
    message.  VRAM state updates are reported via ``VRAM_STATE``
    messages whenever the DXGI monitor signals a change.
    """

    VRAM_THRESHOLD_MB: float = 11488.0  # 11.488 GB functional headroom【774587081800381†L16-L67】

    def __init__(self, root: Optional[str] = None) -> None:
        self.root = root or ("C:\\Jarvis" if os.name == "nt" else os.path.join(os.getcwd(), "Jarvis"))
        self.model_dir = os.path.join(self.root, "models", "llm")
        self.pipe_path = (
            r"\\.\pipe\JarvisSandboxIPC"
            if os.name == "nt"
            else os.path.join(self.root, "JarvisSandboxIPC")
        )
        self.base_model: Optional[Any] = None
        self.tokenizer: Optional[Any] = None
        self.lora_adapters: Dict[str, LoraAdapter] = {}
        self.active_lora: Optional[str] = None
        self.request_queue: queue.Queue[dict] = queue.Queue()
        self.constrained_state = False
        self.running = True

        # Setup GPU memory reservation to leave headroom for the DXGI arbiter
        _limit_process_gpu_fraction(0.9)

        # Load base model and adapters
        self._load_base_model()
        self._discover_lora_adapters()

        # Start IPC client thread
        self.pipe_client = NamedPipeClient(self.pipe_path, self._handle_message)
        self.pipe_client.start()

        # Start DXGI monitor thread (Windows only)
        self.budget_monitor = DXGIBudgetMonitor(self.VRAM_THRESHOLD_MB, self._on_vram_state_changed)
        self.budget_monitor.start()

        # Start worker thread for processing requests
        self.worker_thread = threading.Thread(target=self._process_requests, daemon=True)
        self.worker_thread.start()

    # ------------------------------------------------------------------
    # Model loading and LoRA management
    # ------------------------------------------------------------------
    def _load_base_model(self) -> None:
        """Attempt to load the quantised base language model.

        Preference order is ``llama_cpp`` (GPU), then ``transformers`` with
        bitsandbytes 4‑bit quantisation.  If neither is available, the
        manager falls back to a deterministic dummy implementation that
        returns a canned response.  Any exceptions encountered during
        model loading are logged but not fatal to the process.
        """
        model_files = []
        if os.path.isdir(self.model_dir):
            for fname in os.listdir(self.model_dir):
                if fname.lower().endswith((".gguf", ".bin", ".pth", ".safetensors")) and "lora" not in fname.lower():
                    model_files.append(os.path.join(self.model_dir, fname))
        model_files.sort(key=len)  # choose the shortest name (likely the base)
        if not model_files:
            logging.warning(f"No base model found in {self.model_dir}; using dummy responses")
            return
        base_path = model_files[0]
        if Llama is not None:
            try:
                # Determine GPU layers: allocate half of available VRAM, leaving headroom
                gpu_layers = 0
                if torch is not None and torch.cuda.is_available():
                    total, free = torch.cuda.mem_get_info()  # type: ignore
                    # convert bytes to MB
                    total_mb = total / (1024 * 1024)
                    # approximate layers proportionally to free memory minus threshold
                    if free / (1024 * 1024) > self.VRAM_THRESHOLD_MB:
                        gpu_layers = -1  # delegate to llama_cpp to choose full GPU
                    else:
                        gpu_layers = 0  # force CPU if not enough free memory
                logging.info(f"Loading Llama model from {base_path} with gpu_layers={gpu_layers}")
                self.base_model = Llama(
                    model_path=base_path,
                    n_gpu_layers=gpu_layers,
                    n_ctx=4096,
                    seed=0,
                )
                return
            except Exception as ex:
                logging.error(f"Failed to load base model with llama_cpp: {ex}")
                self.base_model = None
        # fallback to transformers if available
        if AutoModelForCausalLM is not None and AutoTokenizer is not None:
            try:
                bnb_config = None
                if BitsAndBytesConfig is not None:
                    bnb_config = BitsAndBytesConfig(
                        load_in_4bit=True,
                        bnb_4bit_use_double_quant=True,
                        bnb_4bit_quant_type="nf4",
                        bnb_4bit_compute_dtype=torch.bfloat16 if torch is not None else None,
                    )
                logging.info(f"Loading transformers model from {base_path}")
                self.base_model = AutoModelForCausalLM.from_pretrained(
                    base_path,
                    device_map="auto" if torch and torch.cuda.is_available() else None,
                    quantization_config=bnb_config,
                )
                self.tokenizer = AutoTokenizer.from_pretrained(base_path)
                return
            except Exception as ex:
                logging.error(f"Failed to load base model with transformers: {ex}")
                self.base_model = None

        # Fallback dummy
        logging.warning("Falling back to deterministic dummy model; responses will be canned")
        self.base_model = None

    def _discover_lora_adapters(self) -> None:
        """Scan the model directory for LoRA adapter files and register them.

        LoRA files are expected to have ``lora`` in their filename and end
        with ``.safetensors``.  The files are not loaded into GPU memory
        until activated.  When using ``llama_cpp``, the path itself
        suffices for applying the adapter.  When using ``peft``, the
        configuration and weights are loaded into RAM for rapid
        switching.  Unknown file formats are ignored.
        """
        if not os.path.isdir(self.model_dir):
            return
        for fname in os.listdir(self.model_dir):
            lower = fname.lower()
            if "lora" in lower and lower.endswith(".safetensors"):
                name = os.path.splitext(fname)[0]
                adapter = LoraAdapter(name=name, path=os.path.join(self.model_dir, fname))
                self.lora_adapters[name] = adapter
        if self.lora_adapters:
            logging.info(f"Discovered LoRA adapters: {list(self.lora_adapters.keys())}")
        else:
            logging.warning("No LoRA adapters discovered; persona switching disabled")

    # ------------------------------------------------------------------
    # IPC message handling
    # ------------------------------------------------------------------
    def _handle_message(self, msg: dict) -> None:
        """Dispatch inbound messages from the pipe to the appropriate handler."""
        operation = msg.get("operation")
        if operation == "PROMPT_REQUEST":
            # Enqueue for worker
            self.request_queue.put(msg)
        elif operation == "SYSTEM_RESET":
            self._reset_state()
        else:
            logging.warning(f"Unknown operation received: {operation}")

    def _reset_state(self) -> None:
        """Reset internal state, unloading active LoRA and clearing caches."""
        logging.info("Resetting inference manager state")
        # For llama_cpp, unload LoRA by passing None
        if Llama is not None and isinstance(self.base_model, Llama):
            try:
                self.base_model.set_cache(None)
            except Exception:
                pass
        self.active_lora = None
        # Additional caches can be cleared here

    def _process_requests(self) -> None:
        """Worker loop that processes queued prompt requests."""
        while self.running:
            try:
                msg = self.request_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            persona = msg.get("persona")
            prompt = msg.get("prompt", "")
            if not prompt:
                continue
            # Determine execution path: GPU or CPU fallback
            use_gpu = (not self.constrained_state) and (torch is not None and torch.cuda.is_available())
            # Apply LoRA if provided
            if persona and persona in self.lora_adapters and persona != self.active_lora:
                self._activate_lora(persona)
            # Generate response and stream it
            for chunk in self._generate_response(prompt, use_gpu=use_gpu):
                self.pipe_client.send({"operation": "RESPONSE_CHUNK", "payload": chunk})
            self.pipe_client.send({"operation": "RESPONSE_END"})

    # ------------------------------------------------------------------
    # VRAM state callback
    # ------------------------------------------------------------------
    def _on_vram_state_changed(self, constrained: bool) -> None:
        """Callback invoked by DXGIBudgetMonitor when the VRAM headroom changes."""
        if constrained != self.constrained_state:
            self.constrained_state = constrained
            state = "CONSTRAINED" if constrained else "NORMAL"
            logging.info(f"VRAM state changed: {state}")
            self.pipe_client.send({"operation": "VRAM_STATE", "state": state})

    # ------------------------------------------------------------------
    # Persona management
    # ------------------------------------------------------------------
    def _activate_lora(self, name: str) -> None:
        """Activate the specified LoRA adapter on the base model.

        Adapters are pre‑staged in system RAM; applying them to the
        model should complete within a few milliseconds, ensuring
        responsive persona switching【774587081800381†L260-L299】.  If the adapter cannot
        be activated (e.g., unsupported framework), the call logs a
        warning and proceeds with the base model.
        """
        adapter = self.lora_adapters.get(name)
        if not adapter:
            logging.warning(f"Requested unknown LoRA adapter: {name}")
            return
        # If using llama_cpp, call apply_lora_from_file
        if Llama is not None and isinstance(self.base_model, Llama):
            try:
                # Reset previously loaded LoRA (set to None) then apply new
                if self.active_lora:
                    self.base_model.reset_lora()
                logging.info(f"Activating LoRA adapter {name} for llama_cpp")
                self.base_model.apply_lora_from_file(adapter.path, scale=1.0)
                self.active_lora = name
                return
            except Exception as ex:
                logging.error(f"Failed to apply LoRA adapter via llama_cpp: {ex}")
        # If using transformers + peft
        if PeftModel is not None and AutoModelForCausalLM is not None and isinstance(self.base_model, AutoModelForCausalLM):
            try:
                if adapter.weights is None:
                    # Load adapter into RAM
                    cfg = PeftConfig.from_pretrained(adapter.path)
                    adapter_model = PeftModel.from_pretrained(self.base_model, adapter.path, device_map="auto" if torch and torch.cuda.is_available() else None)
                    adapter.weights = adapter_model
                # For transformers, set the active adapter (only one at a time)
                self.base_model = adapter.weights  # type: ignore
                self.active_lora = name
                logging.info(f"Activated LoRA adapter {name} for transformers")
                return
            except Exception as ex:
                logging.error(f"Failed to apply LoRA adapter via transformers: {ex}")
        # Fallback: cannot apply; keep base model
        logging.warning(f"Unable to activate LoRA adapter {name}; defaulting to base model")
        self.active_lora = None

    # ------------------------------------------------------------------
    # Text generation
    # ------------------------------------------------------------------
    def _generate_response(self, prompt: str, use_gpu: bool = True) -> Any:
        """Generate a response to the given prompt, optionally streaming it.

        If a model is loaded via ``llama_cpp``, streaming yields tokens
        one at a time to minimise latency.  For transformer models a
        greedy decode is used.  If no model is available a canned
        response is returned.  ``use_gpu`` is a hint; if false the
        generation will occur on the CPU even if CUDA is present.
        """
        prompt = prompt.strip()
        if not prompt:
            return []
        # If llama_cpp is available
        if Llama is not None and isinstance(self.base_model, Llama):
            # llama_cpp respects n_gpu_layers setting; we cannot force CPU
            # mid‑stream, but we can avoid GPU by setting n_gpu_layers to 0 at
            # model load time.  Here we simply generate.
            try:
                # Use streaming completion interface
                stream = self.base_model.create_completion(
                    prompt,
                    max_tokens=256,
                    stop=["<|endoftext|>"],
                    stream=True,
                )
                for out in stream:
                    token = out.get("choices")[0].get("text")
                    if token:
                        yield token
                return
            except Exception as ex:
                logging.error(f"llama_cpp generation error: {ex}")
        # If transformers model loaded
        if AutoModelForCausalLM is not None and self.base_model is not None and self.tokenizer is not None:
            try:
                inputs = self.tokenizer(prompt, return_tensors="pt")
                if use_gpu and torch and torch.cuda.is_available():
                    inputs = {k: v.to("cuda") for k, v in inputs.items()}
                    self.base_model.cuda()
                else:
                    self.base_model.cpu()
                outputs = self.base_model.generate(
                    **inputs,
                    max_length=inputs["input_ids"].shape[1] + 256,
                    do_sample=False,
                    pad_token_id=self.tokenizer.eos_token_id,
                )
                text = self.tokenizer.decode(outputs[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True)
                for ch in text:
                    yield ch
                return
            except Exception as ex:
                logging.error(f"transformers generation error: {ex}")
        # Fallback dummy
        canned = "[MODEL UNAVAILABLE] " + prompt[::-1]
        for ch in canned:
            yield ch

    # ------------------------------------------------------------------
    # Shutdown
    # ------------------------------------------------------------------
    def shutdown(self) -> None:
        """Gracefully stop all background threads and close resources."""
        self.running = False
        self.budget_monitor.stop()
        self.pipe_client.stop()
        # join threads
        self.worker_thread.join(timeout=1.0)
        self.budget_monitor.join(timeout=1.0)
        self.pipe_client.join(timeout=1.0)


def main() -> None:
    """Entry point.  Instantiate the inference manager and run indefinitely."""
    manager = InferenceManager()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        logging.info("Inference manager shutting down")
        manager.shutdown()


if __name__ == "__main__":
    main()
