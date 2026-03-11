from __future__ import annotations

import unittest
from unittest import mock

from core.jarvis.sensory.audio_listener import JarvisEar


class _Segment:
    def __init__(self, text: str):
        self.text = text


class FakeWhisperModel:
    def transcribe(self, audio, vad_filter=False):
        return ([_Segment("hello from jarvis")], {"language": "en"})


class JarvisEarTests(unittest.TestCase):
    def test_process_chunk_transcribes_after_sustained_silence(self) -> None:
        heard: list[str] = []
        ear = JarvisEar(
            chunk_size=512,
            silence_duration_s=0.064,
            pre_roll_s=0.032,
            transcription_logger=heard.append,
            whisper_model=FakeWhisperModel(),
            vad_model=object(),
            pyaudio_module=object(),
        )
        chunk = (b"\x01\x00" * 512)

        with mock.patch.object(ear, "_speech_probability", side_effect=[0.9, 0.9, 0.1, 0.1]), mock.patch.object(
            ear, "_ensure_runtime_ready", return_value=None
        ), mock.patch.object(ear, "_numpy", create=True) as numpy_module:
            import numpy as np

            numpy_module.frombuffer = np.frombuffer
            numpy_module.int16 = np.int16
            numpy_module.float32 = np.float32
            result = None
            for _ in range(4):
                result = ear._process_chunk(chunk)

        self.assertEqual("hello from jarvis", result)
        self.assertEqual(["hello from jarvis"], heard)
        self.assertFalse(ear._speech_active)
        self.assertEqual(0, ear._silent_chunks)

    def test_run_emits_fatal_offline_telemetry_when_bootstrap_fails(self) -> None:
        ear = JarvisEar(
            transcription_logger=lambda _text: None,
            whisper_model=FakeWhisperModel(),
            vad_model=object(),
            pyaudio_module=object(),
        )
        fake_umb = mock.Mock()

        with mock.patch(
            "core.jarvis.sensory.audio_listener.affinity.pin_current_thread_to_ccd1_background",
            return_value=True,
        ), mock.patch.object(
            ear,
            "_bootstrap_audio_device",
            side_effect=OSError("device unavailable"),
        ), mock.patch.object(
            ear,
            "_ensure_stream_open",
        ) as ensure_stream_open, mock.patch(
            "core.jarvis.sensory.audio_listener.logger"
        ) as fake_logger, mock.patch(
            "core.jarvis.umb.umb_daemon.umb",
            fake_umb,
        ):
            result = ear.run()

        self.assertIsNone(result)
        ensure_stream_open.assert_not_called()
        fake_logger.fatal.assert_called_once()
        fake_umb.emit_telemetry.assert_called_once_with("sensory_status", "offline")


if __name__ == "__main__":
    unittest.main()
