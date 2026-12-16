"""FastAPI server: web UI + WebSocket bridge to the mind.

Run:  python -m cognitive_construct.server.app
Then open http://localhost:8741

Concurrency model: there is ONE mind, so there is one cognitive lock and one
idle loop for the whole server, no matter how many tabs are open. Every
cognitive cycle (conversation, idle thought, sleep) runs under the lock — the
workspace stays a single serial bottleneck (Megaplan SS4.1). Speech runs as a
separate cancellable task per connection so the socket keeps listening while
she talks: a new message, a hush, or barge-in cuts her off immediately.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import re
import sys
import time
from contextlib import asynccontextmanager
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

log = logging.getLogger("construct")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)

mind = Mind(name="Ada", data_dir="data", creator="Abhishek")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Load and warm Kokoro in the background so her first sentence doesn't
    pay the model-load cost (~2s) mid-conversation."""
    async def warm():
        try:
            await asyncio.to_thread(lambda: get_tts().synthesize("Hello."))
        except Exception:
            log.exception("TTS preload failed — will load on first use")
    asyncio.create_task(warm())
    yield


app = FastAPI(title="Cognitive Construct", lifespan=lifespan)

# One mind → one lock, one idle loop, a registry of everyone listening.
mind_lock = asyncio.Lock()
clients: dict[WebSocket, dict] = {}
_idle_task: asyncio.Task | None = None
_utt_ids = itertools.count(1)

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


# ---------- speech ----------

def speakable(text: str) -> str:
    """What the voice should actually say: markdown and LaTeX are for the eyes.
    Display math is left to the screen; inline math is read as plain symbols."""
    t = re.sub(r"\$\$.*?\$\$|\\\[.*?\\\]", " ", text, flags=re.DOTALL)
    t = re.sub(r"```.*?```", " ", t, flags=re.DOTALL)

    def inline(m: re.Match) -> str:
        s = m.group(1) or m.group(2) or ""
        s = re.sub(r"\\([a-zA-Z]+)", r"\1", s)
        return re.sub(r"[{}^_\\]", " ", s)

    t = re.sub(r"\$(.+?)\$|\\\((.+?)\\\)", inline, t)
    t = re.sub(r"[*_`#>]+", "", t)
    return re.sub(r"\s+", " ", t).strip()


def split_sentences(text: str) -> list[str]:
    """Chunk speech into sentences so the first one plays while the rest
    synthesize. Tiny fragments merge forward — one-word clips sound choppy."""
    parts = [p.strip() for p in re.split(r"(?<=[.!?…])\s+", text) if p.strip()]
    chunks: list[str] = []
    for p in parts:
        if chunks and len(chunks[-1]) < 25:
            chunks[-1] += " " + p
        else:
            chunks.append(p)
    # Time-to-first-sound is what the listener feels: if the opening sentence
    # is long, break it at its first clause boundary so she starts sooner.
    if chunks and len(chunks[0]) > 90:
        m = re.search(r"^(.{25,90}?[,;:—])\s+(.+)$", chunks[0])
        if m:
            chunks[0:1] = [m.group(1), m.group(2)]
    return chunks


async def speak(ws: WebSocket, text: str) -> None:
    """Sentence-streamed speech: each chunk is synthesized, viseme-analysed,
    and sent as {header json, wav bytes}. The client queues chunks and plays
    them back-to-back; synthesis of chunk N+1 overlaps playback of chunk N."""
    from cognitive_construct.voice.lipsync import visemes_for_wav

    chunks = split_sentences(speakable(text))
    if not chunks:
        return
    utt = next(_utt_ids)
    tts = get_tts()
    v, a = mind.affect.valence, mind.affect.arousal

    def synth(i: int) -> asyncio.Task:
        return asyncio.create_task(asyncio.to_thread(tts.synthesize, chunks[i], v, a))

    # Pipelined: Kokoro synthesizes chunk N+1 while Rhubarb analyses chunk N,
    # so the next clip is ready before the current one finishes playing.
    pending = synth(0)
    try:
        for i in range(len(chunks)):
            wav = await pending
            pending = synth(i + 1) if i + 1 < len(chunks) else None
            if not wav:
                continue
            cues = await visemes_for_wav(wav)
            await ws.send_json({"type": "audio", "utt": utt, "seq": i,
                                "last": i == len(chunks) - 1, "cues": cues})
            await ws.send_bytes(wav)
    finally:
        if pending is not None:
            pending.cancel()


def start_speech(ws: WebSocket, text: str) -> None:
    """Speech as a cancellable task — the socket keeps listening meanwhile."""
    ctl = clients.get(ws)
    if ctl is None:
        return
    cancel_speech(ws)
    ctl["speech"] = asyncio.create_task(_speak_safely(ws, text))


async def _speak_safely(ws: WebSocket, text: str) -> None:
    try:
        await speak(ws, text)
    except asyncio.CancelledError:
        pass
    except Exception:
        log.exception("speech failed")


def cancel_speech(ws: WebSocket) -> None:
    ctl = clients.get(ws)
    task = ctl and ctl.get("speech")
    if task and not task.done():
        task.cancel()


# ---------- the idle mind (one per server, not per tab) ----------

async def idle_loop() -> None:
    """Default-mode cognition. Thinks only when nobody is mid-conversation
    (never queues behind the lock), and only voices a thought to tabs that
    haven't hushed her. Errors are logged and survived — a mind that silently
    stops thinking is worse than one that hiccups."""
    while True:
        await asyncio.sleep(5)
        if not clients or mind_lock.locked():
            continue
        if all(ctl["paused"] for ctl in clients.values()):
            continue
        try:
            async with mind_lock:
                bc = await mind.idle_tick()
            if bc is None or not bc.say:
                continue
            payload = {
                "type": "idle",
                "say": bc.say,
                "inner": bc.inner_thought,
                "latency": round(bc.latency, 1),
                "expression": bc.expression,
                "whiteboard": bc.whiteboard,
            }
            for ws, ctl in list(clients.items()):
                if ctl["paused"]:
                    continue
                try:
                    await ws.send_json(payload)
                    start_speech(ws, bc.say)
                    await ws.send_json({"type": "state", "state": mind.status()})
                except Exception:
                    pass  # that tab is gone; the registry cleans up on disconnect
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("idle cycle failed — continuing")


# ---------- conversation ----------

async def respond(ws: WebSocket, text: str) -> None:
    """One full cognitive cycle, then speech as a separate cancellable task."""
    try:
        mind.last_interaction = time.time()
        cancel_speech(ws)  # she stops talking when you start
        async with mind_lock:
            bc = await mind.perceive(text)
        await ws.send_json({
            "type": "say",
            "say": bc.say,
            "inner": bc.inner_thought,
            "latency": round(bc.latency, 1),
            "expression": bc.expression,
            "whiteboard": bc.whiteboard,
        })
        if bc.say and not clients.get(ws, {}).get("paused"):
            start_speech(ws, bc.say)
        await ws.send_json({"type": "state", "state": mind.status()})
    except (WebSocketDisconnect, RuntimeError):
        pass
    except Exception:
        log.exception("cognitive cycle failed")
        try:
            await ws.send_json({"type": "error", "error": "her thoughts scattered — try again"})
        except Exception:
            pass


async def hear(ws: WebSocket, pcm: bytes) -> None:
    cancel_speech(ws)  # barge-in: speaking over her stops her server-side too
    await ws.send_json({"type": "hearing"})
    try:
        text = await asyncio.to_thread(get_stt().transcribe_pcm16_bytes, pcm)
    except Exception as exc:
        await ws.send_json({"type": "stt_error", "error": str(exc)})
        return
    await ws.send_json({"type": "heard", "text": text})
    if text.strip():
        await respond(ws, text)


async def sleep_cycle(ws: WebSocket) -> None:
    try:
        cancel_speech(ws)
        await ws.send_json({"type": "sleeping"})
        async with mind_lock:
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
    except Exception:
        log.exception("sleep failed")


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    global _idle_task
    await ws.accept()
    ctl = {"paused": False, "speech": None, "tasks": set()}
    clients[ws] = ctl
    if _idle_task is None or _idle_task.done():
        _idle_task = asyncio.create_task(idle_loop())
    await ws.send_json({"type": "state", "state": mind.status()})

    def spawn(coro) -> None:
        # The receive loop never awaits cognition — it must stay responsive
        t = asyncio.create_task(coro)
        ctl["tasks"].add(t)
        t.add_done_callback(ctl["tasks"].discard)

    try:
        while True:
            packet = await ws.receive()
            if packet.get("type") == "websocket.disconnect":
                break

            # Binary frame = a complete utterance of 16kHz mono int16 PCM
            if packet.get("bytes") is not None:
                spawn(hear(ws, packet["bytes"]))
                continue

            if packet.get("text") is None:
                continue
            msg = json.loads(packet["text"])
            mtype = msg.get("type")

            if mtype == "pause":
                ctl["paused"] = bool(msg.get("paused"))
                if ctl["paused"]:
                    cancel_speech(ws)
            elif mtype == "interrupt":
                cancel_speech(ws)
            elif mtype == "message":
                text = str(msg.get("text", "")).strip()
                if text:
                    spawn(respond(ws, text))
            elif mtype == "sleep":
                spawn(sleep_cycle(ws))

    except WebSocketDisconnect:
        pass
    finally:
        cancel_speech(ws)
        for t in list(ctl["tasks"]):
            t.cancel()
        clients.pop(ws, None)
        if not clients and _idle_task:
            _idle_task.cancel()
        mind.save_state()


app.mount("/static", StaticFiles(directory=str(FRONTEND)), name="static")


def main():
    print(f"Cognitive Construct — {mind.name} is awake at http://localhost:{PORT}")
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
