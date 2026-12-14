"""faster-whisper STT engine (Megaplan SS5).

Accepts raw float32 PCM numpy arrays — no av dependency (broken on some
platforms); the browser captures PCM directly, and test harnesses decode
WAV trivially with the stdlib wave module.

Device strategy: GPU if it fits alongside the resident workspace model,
CPU otherwise (base int8 on CPU is ~0.4x realtime — acceptable for short
utterances; see Megaplan SS3.3 latency budget).
"""

from __future__ import annotations

import numpy as np


class WhisperSTT:
    def __init__(self, model_size: str = "base", device: str = "cpu"):
        from faster_whisper import WhisperModel

        compute = "int8" if device == "cpu" else "int8_float16"
        self.model = WhisperModel(model_size, device=device, compute_type=compute)
        self.device = device

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        """audio: float32 mono PCM in [-1,1] at sample_rate (whisper wants 16k)."""
        if audio.dtype != np.float32:
            audio = audio.astype(np.float32)
        if len(audio) < sample_rate * 0.3:  # too short to be speech
            return ""
        segments, _ = self.model.transcribe(
            audio, beam_size=1, language="en",
            vad_filter=True,
        )
        return " ".join(s.text for s in segments).strip()

    def transcribe_pcm16_bytes(self, data: bytes, sample_rate: int = 16000) -> str:
        audio = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
        return self.transcribe(audio, sample_rate)
