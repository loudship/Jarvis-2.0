from __future__ import annotations

import ctypes
import logging
import os
import queue
import threading
import time
from typing import Iterable, Optional

from PyQt6.QtCore import QObject, QThread, pyqtSignal

try:
    import numpy as np
except ImportError:
    np = None  # type: ignore

try:
    import sounddevice as sd
except ImportError:
    sd = None  # type: ignore

try:
    from faster_whisper import WhisperModel
except ImportError:
    WhisperModel = None  # type: ignore

try:
    import pyttsx3
except ImportError:
    pyttsx3 = None  # type: ignore

logger = logging.getLogger("Elysium_Audio")


def _register_mmcss(profile: str) -> Optional[ctypes.c_void_p]:
    """Register the current thread under a Windows MMCSS profile."""
    if os.name != "nt":
        return None

    try:
        avrt = ctypes.windll.avrt
        avrt.AvSetMmThreadCharacteristicsW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint)]
        avrt.AvSetMmThreadCharacteristicsW.restype = ctypes.c_void_p

        task_index = ctypes.c_uint(0)
        for candidate in (profile, "Audio"):
            handle = avrt.AvSetMmThreadCharacteristicsW(candidate, ctypes.byref(task_index))
            if handle:
                logger.info("MMCSS enabled for thread with profile '%s'", candidate)
                return ctypes.c_void_p(handle)

        logger.warning("MMCSS registration failed for profile '%s'", profile)
    except Exception as exc:
        logger.warning("MMCSS registration fault: %s", exc)

    return None


def _revert_mmcss(handle: Optional[ctypes.c_void_p]) -> None:
    if os.name != "nt" or not handle:
        return

    try:
        avrt = ctypes.windll.avrt
        avrt.AvRevertMmThreadCharacteristics.argtypes = [ctypes.c_void_p]
        avrt.AvRevertMmThreadCharacteristics.restype = ctypes.c_int
        avrt.AvRevertMmThreadCharacteristics(handle)
    except Exception as exc:
        logger.debug("MMCSS revert fault: %s", exc)


class STTWorker(QThread):
    """Continuous microphone listener with VAD and optional faster-whisper transcription."""

    speech_recognized = pyqtSignal(str)
    worker_status = pyqtSignal(str)

    def __init__(
        self,
        model_name_or_path: str = "small",
        sample_rate: int = 16000,
        block_duration_ms: int = 30,
        vad_threshold: float = 0.015,
        phrase_silence_seconds: float = 0.6,
        min_phrase_seconds: float = 0.35,
        language: Optional[str] = None,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self.model_name_or_path = model_name_or_path
        self.sample_rate = sample_rate
        self.block_duration_ms = block_duration_ms
        self.vad_threshold = vad_threshold
        self.phrase_silence_seconds = phrase_silence_seconds
        self.min_phrase_seconds = min_phrase_seconds
        self.language = language

        self._stop_event = threading.Event()
        self._ducked_event = threading.Event()
        self._whisper_model = None
        self._last_stub_emit = 0.0

    def start_listening(self) -> None:
        if self.isRunning():
            return
        self._stop_event.clear()
        self.start()

    def stop_listening(self) -> None:
        self._stop_event.set()

    def set_ducking(self, enabled: bool) -> None:
        if enabled:
            self._ducked_event.set()
        else:
            self._ducked_event.clear()

    def _load_model(self) -> None:
        if WhisperModel is None:
            self.worker_status.emit("[ELYSIUM AUDIO] faster-whisper unavailable; STT stub enabled.")
            self._whisper_model = None
            return

        try:
            self._whisper_model = WhisperModel(
                self.model_name_or_path,
                device="cpu",
                compute_type="int8",
            )
            self.worker_status.emit("[ELYSIUM AUDIO] STT model online (CPU INT8, VRAM impact 0MB).")
        except Exception as exc:
            self._whisper_model = None
            self.worker_status.emit(f"[ELYSIUM AUDIO] STT model load failed; stub active. {exc}")

    @staticmethod
    def _rms_energy(block) -> float:
        if np is not None:
            block_f32 = block.astype(np.float32, copy=False)
            return float(np.sqrt(np.mean(np.square(block_f32))))

        total = 0.0
        count = 0
        for item in block:
            try:
                sample = float(item[0])
            except Exception:
                sample = float(item)
            total += sample * sample
            count += 1

        if count == 0:
            return 0.0
        return (total / count) ** 0.5

    @staticmethod
    def _concat_blocks(blocks: Iterable):
        if np is not None:
            return np.concatenate(
                [chunk.reshape(-1).astype(np.float32, copy=False) for chunk in blocks],
                axis=0,
            )

        samples = []
        for block in blocks:
            for item in block:
                try:
                    samples.append(float(item[0]))
                except Exception:
                    samples.append(float(item))
        return samples

    def _transcribe(self, audio_samples) -> str:
        if self._whisper_model is not None and np is not None:
            try:
                segments, _ = self._whisper_model.transcribe(
                    audio_samples,
                    language=self.language,
                    beam_size=1,
                    best_of=1,
                    condition_on_previous_text=False,
                    vad_filter=True,
                    without_timestamps=True,
                )

                parts = []
                for segment in segments:
                    text = segment.text.strip()
                    if text:
                        parts.append(text)
                return " ".join(parts).strip()
            except Exception as exc:
                logger.warning("STT transcription fault: %s", exc)
                return ""

        now = time.monotonic()
        if now - self._last_stub_emit < 2.5:
            return ""

        self._last_stub_emit = now
        return "Audio detected. Local STT stub is active."

    def run(self) -> None:
        mmcss_handle = _register_mmcss("Pro Audio")
        self._load_model()

        if sd is None:
            self.worker_status.emit("[ELYSIUM AUDIO] sounddevice unavailable; microphone listener offline.")
            while not self._stop_event.is_set():
                time.sleep(0.2)
            _revert_mmcss(mmcss_handle)
            return

        block_size = max(256, int(self.sample_rate * self.block_duration_ms / 1000.0))
        frame_seconds = block_size / float(self.sample_rate)

        in_phrase = False
        silence_elapsed = 0.0
        phrase_blocks = []

        try:
            with sd.InputStream(
                samplerate=self.sample_rate,
                channels=1,
                dtype="float32",
                blocksize=block_size,
            ) as stream:
                self.worker_status.emit("[ELYSIUM AUDIO] STT microphone stream online.")

                while not self._stop_event.is_set():
                    if self._ducked_event.is_set():
                        in_phrase = False
                        silence_elapsed = 0.0
                        phrase_blocks.clear()
                        time.sleep(0.03)
                        continue

                    block, overflowed = stream.read(block_size)
                    if overflowed:
                        logger.debug("STT audio input overflow detected")

                    energy = self._rms_energy(block)
                    has_voice = energy >= self.vad_threshold

                    if has_voice:
                        in_phrase = True
                        silence_elapsed = 0.0
                        phrase_blocks.append(block.copy())
                        continue

                    if not in_phrase:
                        continue

                    phrase_blocks.append(block.copy())
                    silence_elapsed += frame_seconds

                    if silence_elapsed < self.phrase_silence_seconds:
                        continue

                    phrase_audio = self._concat_blocks(phrase_blocks)
                    phrase_blocks.clear()
                    in_phrase = False
                    silence_elapsed = 0.0

                    duration_seconds = len(phrase_audio) / float(self.sample_rate)
                    if duration_seconds < self.min_phrase_seconds:
                        continue

                    transcript = self._transcribe(phrase_audio).strip()
                    if transcript:
                        self.speech_recognized.emit(transcript)

        except Exception as exc:
            self.worker_status.emit(f"[ELYSIUM AUDIO] STT stream fault: {exc}")
        finally:
            _revert_mmcss(mmcss_handle)


class TTSWorker(QThread):
    """Queued local text-to-speech worker with MMCSS thread protection."""

    audio_playback_started = pyqtSignal(str)
    audio_playback_finished = pyqtSignal(str)
    worker_status = pyqtSignal(str)

    def __init__(self, speech_rate: int = 185, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.speech_rate = speech_rate

        self._stop_event = threading.Event()
        self._queue: "queue.Queue[Optional[str]]" = queue.Queue()

    def start_worker(self) -> None:
        if self.isRunning():
            return
        self._stop_event.clear()
        self.start()

    def stop_worker(self) -> None:
        self._stop_event.set()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass

    def enqueue_text(self, text: str) -> None:
        payload = text.strip()
        if not payload:
            return
        self._queue.put(payload)

    def clear_pending(self) -> None:
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                return

    @staticmethod
    def _stub_speak(text: str) -> None:
        simulated_seconds = max(0.2, min(5.0, len(text) / 22.0))
        time.sleep(simulated_seconds)

    def run(self) -> None:
        mmcss_handle = _register_mmcss("Audio")
        engine = None

        if pyttsx3 is None:
            self.worker_status.emit("[ELYSIUM AUDIO] pyttsx3 unavailable; using local TTS timing stub.")
        else:
            try:
                engine = pyttsx3.init()
                engine.setProperty("rate", self.speech_rate)
                self.worker_status.emit("[ELYSIUM AUDIO] Local TTS engine online (CPU lane, VRAM 0MB).")
            except Exception as exc:
                engine = None
                self.worker_status.emit(f"[ELYSIUM AUDIO] TTS engine init failed; stub active. {exc}")

        try:
            while not self._stop_event.is_set():
                try:
                    text = self._queue.get(timeout=0.2)
                except queue.Empty:
                    continue

                if text is None:
                    continue

                payload = text.strip()
                if not payload:
                    continue

                self.audio_playback_started.emit(payload)
                try:
                    if engine is not None:
                        engine.say(payload)
                        engine.runAndWait()
                    else:
                        self._stub_speak(payload)
                except Exception as exc:
                    logger.warning("TTS playback fault: %s", exc)
                finally:
                    self.audio_playback_finished.emit(payload)
        finally:
            if engine is not None:
                try:
                    engine.stop()
                except Exception:
                    pass
            _revert_mmcss(mmcss_handle)


class ElysiumAudioManager(QObject):
    """Orchestrates MMCSS-protected STT/TTS workers for the ELYSIUM voice link."""

    speech_recognized = pyqtSignal(str)
    audio_playback_started = pyqtSignal(str)
    audio_playback_finished = pyqtSignal(str)
    status_update = pyqtSignal(str)

    VRAM_RESERVED_MB = 0

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._enabled = False

        self.stt_worker = STTWorker(parent=self)
        self.tts_worker = TTSWorker(parent=self)

        self.stt_worker.speech_recognized.connect(self.speech_recognized.emit)
        self.stt_worker.worker_status.connect(self.status_update.emit)

        self.tts_worker.audio_playback_started.connect(self._on_tts_started)
        self.tts_worker.audio_playback_finished.connect(self._on_tts_finished)
        self.tts_worker.worker_status.connect(self.status_update.emit)

    def start_link(self) -> None:
        if self._enabled:
            return

        self._enabled = True
        self.tts_worker.start_worker()
        self.stt_worker.start_listening()
        self.status_update.emit(
            "[ELYSIUM AUDIO] Link online. MMCSS lanes armed; VRAM lease impact = 0MB."
        )

    def stop_link(self) -> None:
        if not self._enabled and not self.stt_worker.isRunning() and not self.tts_worker.isRunning():
            return

        self._enabled = False
        self.stt_worker.stop_listening()
        self.tts_worker.stop_worker()
        self.tts_worker.clear_pending()

        if self.stt_worker.isRunning() and not self.stt_worker.wait(2500):
            logger.warning("STT worker did not stop within timeout")
        if self.tts_worker.isRunning() and not self.tts_worker.wait(3000):
            logger.warning("TTS worker did not stop within timeout")

        self.status_update.emit("[ELYSIUM AUDIO] Link offline.")

    def queue_tts(self, text: str) -> None:
        if not self._enabled:
            return

        if not self.tts_worker.isRunning():
            self.tts_worker.start_worker()

        self.tts_worker.enqueue_text(text)

    def shutdown(self) -> None:
        self.stop_link()

    def _on_tts_started(self, text: str) -> None:
        self.stt_worker.set_ducking(True)
        self.audio_playback_started.emit(text)

    def _on_tts_finished(self, text: str) -> None:
        self.stt_worker.set_ducking(False)
        self.audio_playback_finished.emit(text)


__all__ = ["ElysiumAudioManager", "STTWorker", "TTSWorker"]
