from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Any, Callable

from core.jarvis.os_bridge.affinity_manager import affinity

logger = logging.getLogger("Jarvis_Ear")


class JarvisEar(threading.Thread):
    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        chunk_size: int = 512,
        silence_threshold: float = 0.5,
        silence_duration_s: float = 1.0,
        pre_roll_s: float = 0.35,
        input_device_index: int | None = None,
        whisper_model_size: str = "small",
        whisper_device: str = "cpu",
        whisper_compute_type: str = "int8",
        transcription_logger: Callable[[str], None] | None = None,
        pyaudio_module: Any | None = None,
        whisper_model: Any | None = None,
        vad_model: Any | None = None,
    ) -> None:
        super().__init__(daemon=True, name="JarvisEar_CCD1")
        self.sample_rate = int(sample_rate)
        self.chunk_size = int(chunk_size)
        self.silence_threshold = float(silence_threshold)
        self.silence_duration_s = float(silence_duration_s)
        self.pre_roll_s = float(pre_roll_s)
        self.input_device_index = input_device_index
        self.whisper_model_size = str(whisper_model_size)
        self.whisper_device = str(whisper_device)
        self.whisper_compute_type = str(whisper_compute_type)
        self.transcription_logger = transcription_logger

        self._pyaudio_module = pyaudio_module
        self._audio_interface = None
        self._stream = None
        self._whisper_model = whisper_model
        self._vad_model = vad_model
        self._torch = None
        self._numpy = None
        self._stop_event = threading.Event()
        self._lane_warning_emitted = False

        self._chunk_duration_s = self.chunk_size / float(self.sample_rate)
        self._pre_roll_chunks = max(1, int(round(self.pre_roll_s / self._chunk_duration_s)))
        self._silence_chunks = max(1, int(round(self.silence_duration_s / self._chunk_duration_s)))
        self._ring_buffer: deque[bytes] = deque(maxlen=self._pre_roll_chunks)
        self._segment_buffer = bytearray()
        self._speech_active = False
        self._silent_chunks = 0

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        lane_ok = bool(affinity.pin_current_thread_to_ccd1_background())
        if not lane_ok and not self._lane_warning_emitted:
            logger.warning("JarvisEar is running without confirmed CCD1 background affinity.")
            self._lane_warning_emitted = True
        try:
            self._bootstrap_audio_device()
        except (ImportError, RuntimeError, OSError) as exc:
            logger.fatal("JarvisEar bootstrap failed: %s", exc)
            self._reset_audio_stream()
            from core.jarvis.umb.umb_daemon import umb

            umb.emit_telemetry("sensory_status", "offline")
            return
        while not self._stop_event.is_set():
            try:
                stream = self._ensure_stream_open()
                chunk = stream.read(self.chunk_size, exception_on_overflow=False)
                self._process_chunk(chunk)
            except Exception as exc:
                logger.warning("JarvisEar loop fault: %s", exc)
                self._reset_audio_stream()
                time.sleep(0.25)
        self._reset_audio_stream()

    def _bootstrap_audio_device(self) -> None:
        self._ensure_runtime_ready()
        self._ensure_stream_open()

    def _ensure_runtime_ready(self) -> None:
        if self._pyaudio_module is None:
            import pyaudio  # type: ignore

            self._pyaudio_module = pyaudio
        if self._whisper_model is None:
            from faster_whisper import WhisperModel  # type: ignore

            self._whisper_model = WhisperModel(
                self.whisper_model_size,
                device=self.whisper_device,
                compute_type=self.whisper_compute_type,
            )
        if self._vad_model is None or self._torch is None:
            import torch  # type: ignore

            self._torch = torch
            vad_result = torch.hub.load(
                repo_or_dir="snakers4/silero-vad",
                model="silero_vad",
                force_reload=False,
            )
            self._vad_model = vad_result[0] if isinstance(vad_result, tuple) else vad_result
            if hasattr(self._vad_model, "eval"):
                self._vad_model.eval()
        if self._numpy is None:
            import numpy as np  # type: ignore

            self._numpy = np

    def _ensure_stream_open(self):
        if self._stream is not None:
            return self._stream
        if self._audio_interface is None:
            self._audio_interface = self._pyaudio_module.PyAudio()
        self._stream = self._audio_interface.open(
            format=self._pyaudio_module.paInt16,
            channels=1,
            rate=self.sample_rate,
            input=True,
            frames_per_buffer=self.chunk_size,
            input_device_index=self.input_device_index,
        )
        return self._stream

    def _reset_audio_stream(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop_stream()
            except Exception:
                pass
            try:
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        if self._audio_interface is not None:
            try:
                self._audio_interface.terminate()
            except Exception:
                pass
            self._audio_interface = None

    def _process_chunk(self, chunk: bytes) -> str | None:
        if not chunk:
            return None
        self._ring_buffer.append(bytes(chunk))
        probability = self._speech_probability(chunk)

        if self._speech_active:
            self._segment_buffer.extend(chunk)
            if probability < self.silence_threshold:
                self._silent_chunks += 1
            else:
                self._silent_chunks = 0
            if self._silent_chunks >= self._silence_chunks:
                segment = bytes(self._segment_buffer)
                self._speech_active = False
                self._silent_chunks = 0
                self._segment_buffer = bytearray()
                return self._transcribe_pcm(segment)
            return None

        if probability >= self.silence_threshold:
            self._speech_active = True
            self._silent_chunks = 0
            self._segment_buffer = bytearray(b"".join(self._ring_buffer))
        return None

    def _speech_probability(self, chunk: bytes) -> float:
        self._ensure_runtime_ready()
        samples = self._numpy.frombuffer(chunk, dtype=self._numpy.int16).astype(self._numpy.float32) / 32768.0
        audio_tensor = self._torch.from_numpy(samples)
        with self._torch.no_grad():
            probability = self._vad_model(audio_tensor, self.sample_rate)
        if hasattr(probability, "item"):
            probability = probability.item()
        return float(probability)

    def _transcribe_pcm(self, pcm_bytes: bytes) -> str | None:
        self._ensure_runtime_ready()
        if not pcm_bytes:
            return None
        audio = self._numpy.frombuffer(pcm_bytes, dtype=self._numpy.int16).astype(self._numpy.float32) / 32768.0
        segments, _info = self._whisper_model.transcribe(audio, vad_filter=False)
        text = " ".join(str(getattr(segment, "text", "") or "").strip() for segment in segments).strip()
        if not text:
            return None
        self._emit_transcription(text)
        return text

    def _emit_transcription(self, text: str) -> None:
        payload = str(text or "").strip()
        if not payload:
            return
        if self.transcription_logger is not None:
            self.transcription_logger(payload)
            return
        from core.jarvis.umb.umb_daemon import umb

        umb.log_event("voice_transcription", {"text": payload})


__all__ = ["JarvisEar"]
