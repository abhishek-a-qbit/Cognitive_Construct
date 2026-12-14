"""Piper TTS engine (Megaplan SS5). Local, CPU, fast enough to overlap
with LLM streaming. Prosody is nudged by affect state — crude but audible:
high arousal quickens speech, negative valence flattens it.
"""

from __future__ import annotations

import io
import wave
from pathlib import Path

from piper import PiperVoice

DEFAULT_VOICE = "models/en_IN-indian-female.onnx"


class PiperTTS:
    def __init__(self, voice_path: str | Path = DEFAULT_VOICE):
        self.voice = PiperVoice.load(str(voice_path))

    def synthesize(self, text: str, valence: float = 0.0, arousal: float = 0.3) -> bytes:
        """Synthesize text to WAV bytes, prosody colored by affect.

        length_scale: <1 faster (high arousal), >1 slower (sadness/calm)
        noise_scale / noise_w: control variability/energy slightly
        """
        if not text.strip():
            return b""
        length_scale = 1.0 - (arousal - 0.3) * 0.25
        if valence < -0.2:
            length_scale += 0.1  # sadness slows
        length_scale = max(0.75, min(1.3, length_scale))
        noise_scale = 0.667 + max(0.0, valence) * 0.1  # brighter when positive

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav:
            try:
                self.voice.synthesize_wav(
                    text, wav,
                    length_scale=length_scale,
                    noise_scale=noise_scale,
                )
            except TypeError:
                # older API without prosody kwargs
                self.voice.synthesize_wav(text, wav)
        return buf.getvalue()

    def synthesize_sentences(self, text: str, **kwargs) -> list[bytes]:
        """Split into sentences for pipelined playback (Megaplan SS3.3)."""
        import re
        parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text) if p.strip()]
        return [self.synthesize(p, **kwargs) for p in parts] or [self.synthesize(text, **kwargs)]
