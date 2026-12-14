"""Kokoro TTS engine — neural-quality local speech (Phase 3 upgrade).

82M-param model on CPU/ONNX, natural prosody far beyond piper. Affect
coloring: arousal quickens speech rate; sadness slows it.
"""

from __future__ import annotations

import io
import wave
from pathlib import Path

import numpy as np

DEFAULT_MODEL = "models/kokoro-v1.0.onnx"
DEFAULT_VOICES = "models/voices-v1.0.bin"
DEFAULT_VOICE = "af_heart"  # warm natural female
SAMPLE_RATE = 24000


class KokoroTTS:
    def __init__(self, model: str = DEFAULT_MODEL, voices: str = DEFAULT_VOICES, voice: str = DEFAULT_VOICE):
        from kokoro_onnx import Kokoro
        self.kokoro = Kokoro(model, voices)
        self.voice = voice

    def synthesize(self, text: str, valence: float = 0.0, arousal: float = 0.3) -> bytes:
        """Synthesize text to WAV bytes (24kHz 16-bit mono), prosody colored by affect."""
        if not text.strip():
            return b""
        speed = 1.0 + (arousal - 0.3) * 0.25
        if valence < -0.2:
            speed -= 0.08  # sadness slows
        speed = max(0.8, min(1.3, speed))
        samples, sr = self.kokoro.create(text, voice=self.voice, speed=speed, lang="en-us")
        pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(sr)
            wav.writeframes(pcm.tobytes())
        return buf.getvalue()
