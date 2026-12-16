"""Rhubarb lip-sync (Megaplan SS6 v2): offline viseme extraction.

Runs the rhubarb binary on synthesized WAV, producing a timed viseme track
(shapes A-H, X) that the browser maps onto the 3D avatar's viseme morphs. Far beyond
amplitude flapping — the mouth shapes follow actual speech sounds.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path

RHUBARB = Path("vendor_bin/rhubarb/rhubarb.exe")


async def visemes_for_wav(wav_bytes: bytes) -> list[dict]:
    """Returns [{start, end, shape}] for a wav file, or [] on any failure."""
    if not RHUBARB.exists() or not wav_bytes:
        return []
    tmp_in = tmp_out = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            f.write(wav_bytes)
            tmp_in = f.name
        tmp_out = tmp_in + ".json"
        proc = await asyncio.create_subprocess_exec(
            str(RHUBARB), "-f", "json", "--recognizer", "phonetic",
            "-o", tmp_out, tmp_in,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.wait(), timeout=30)
        data = json.loads(Path(tmp_out).read_text(encoding="utf-8"))
        return [
            {"start": c["start"], "end": c["end"], "shape": c["value"]}
            for c in data.get("mouthCues", [])
        ]
    except Exception:
        return []
    finally:
        for p in (tmp_in, tmp_out):
            if p:
                try:
                    Path(p).unlink()
                except OSError:
                    pass
