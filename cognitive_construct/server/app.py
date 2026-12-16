"""FastAPI server: web UI + WebSocket bridge to the mind.

Run:  python -m cognitive_construct.server.app
Then open http://localhost:8741
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from cognitive_construct.brain.cycle import Mind  # noqa: E402
from cognitive_construct.brain.sleep import consolidate  # noqa: E402

FRONTEND = Path(__file__).resolve().parent.parent.parent / "frontend"
PORT = 8741

app = FastAPI(title="Cognitive Construct")
mind = Mind(name="Ada", data_dir="data")

# Voice engines are loaded lazily on first use — they cost RAM/VRAM even when idle
_tts = None
_stt = None


def get_tts():
    global _tts
    if _tts is None:
        from cognitive_construct.voice.tts.kokoro_engine import KokoroTTS
        _tts = KokoroTTS()
    return _tts


def get_stt():
    global _stt
    if _stt is None:
        from cognitive_construct.voice.stt.whisper_engine import WhisperSTT
        _stt = WhisperSTT(model_size="base", device="cpu")
    return _stt


@app.get("/")
async def index():
    return FileResponse(str(FRONTEND / "index.html"))


@app.get("/state")
async def state():
    return mind.status()


async def speak(ws: WebSocket, text: str):
    """Synthesize speech + Rhubarb visemes and stream both to the client."""
    wav = await asyncio.to_thread(
        get_tts().synthesize, text,
        mind.affect.valence, mind.affect.arousal,
    )
    if wav:
        # Rhubarb viseme track first, so the client has it before playback
        from cognitive_construct.voice.lipsync import visemes_for_wav
        visemes = await visemes_for_wav(wav)
        if visemes:
            await ws.send_json({"type": "visemes", "cues": visemes})
        await ws.send_bytes(wav)


async def idle_loop(ws: WebSocket, ctl: dict):
    """Push unprompted idle cognition to the client when the mind wanders.
    Respects the user's pause control — a paused mind stays silent."""
    try:
        while True:
            await asyncio.sleep(5)
            if ctl.get("paused"):
                continue
            bc = await mind.idle_tick()
            # Private thoughts stay private — the client only hears her when
            # she actually chooses to speak. The wandering mind is hers.
            if bc is not None and bc.say:
                await ws.send_json({
                    "type": "idle",
                    "say": bc.say,
                    "inner": bc.inner_thought,
                    "latency": round(bc.latency, 1),
                    "expression": bc.expression,
                })
                if bc.say:
                    await speak(ws, bc.say)
                await ws.send_json({"type": "state", "state": mind.status()})
    except (WebSocketDisconnect, RuntimeError, asyncio.CancelledError):
        pass
    except Exception:
        pass


async def respond(ws: WebSocket, text: str, lock: asyncio.Lock, voice: bool):
    """One full cognitive cycle + optional speech synthesis, streamed to client."""
    mind.last_interaction = time.time()
    async with lock:
        bc = await mind.perceive(text)
    await ws.send_json({
        "type": "say",
        "say": bc.say,
        "inner": bc.inner_thought,
        "latency": round(bc.latency, 1),
        "expression": bc.expression,
        "whiteboard": bc.whiteboard,
    })
    if voice and bc.say:
        await speak(ws, bc.say)
    await ws.send_json({"type": "state", "state": mind.status()})


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    await ws.send_json({"type": "state", "state": mind.status()})
    ctl = {"paused": False}  # user pause control — she stops talking when asked
    idle_task = asyncio.create_task(idle_loop(ws, ctl))
    # A lock so user messages and sleep never interleave workspace jobs
    lock = asyncio.Lock()

    try:
        while True:
            packet = await ws.receive()

            # Binary frame = a complete utterance of 16kHz mono int16 PCM
            if packet.get("bytes") is not None:
                pcm = packet["bytes"]
                await ws.send_json({"type": "hearing"})
                try:
                    text = await asyncio.to_thread(get_stt().transcribe_pcm16_bytes, pcm)
                except Exception as exc:
                    await ws.send_json({"type": "stt_error", "error": str(exc)})
                    continue
                await ws.send_json({"type": "heard", "text": text})
                if text.strip():
                    await respond(ws, text, lock, voice=True)
                continue

            if packet.get("text") is None:
                continue
            msg = json.loads(packet["text"])
            mtype = msg.get("type")

            if mtype == "pause":
                ctl["paused"] = bool(msg.get("paused"))
                continue

            if mtype == "message":
                text = str(msg.get("text", "")).strip()
                if not text:
                    continue
                await respond(ws, text, lock, voice=True)

            elif mtype == "sleep":
                await ws.send_json({"type": "sleeping"})
                async with lock:
                    report = await consolidate(mind)
                await ws.send_json({
                    "type": "slept",
                    "facts_added": report.facts_added,
                    "routines_learned": report.routines_learned,
                    "episodes": report.episodes_consolidated,
                    "duration": round(report.duration),
                    "narrative": mind.narrative_self,
                    "dream": report.dream,
                    "trait_drift": report.trait_drift,
                })
                await ws.send_json({"type": "state", "state": mind.status()})

    except WebSocketDisconnect:
        pass
    finally:
        idle_task.cancel()
        mind.save_state()


app.mount("/static", StaticFiles(directory=str(FRONTEND)), name="static")


def main():
    print(f"Cognitive Construct — {mind.name} is awake at http://localhost:{PORT}")
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
